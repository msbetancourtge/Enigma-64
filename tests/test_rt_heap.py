"""
Administrador de memoria del runtime Enigma-64 RTE: enigma64/runtime/rt_heap.asm
(Proyecto Final SPL v3 — Integrante 5).

Se ejecuta el ensamblador real en la CPU de Enigma-64 y se contrasta con el
modelo de referencia en Python (ModeloMonticulo):

  - RT_HEAP_INIT: un único bloque libre con etiquetas de frontera.
  - RT_ALLOC: redondeo a 8 B, división, payload en cero, first-fit / best-fit.
  - RT_FREE: fusión inmediata hacia adelante y hacia atrás.
  - Errores con la línea fuente por MMIO: puntero nulo, puntero inválido,
    doble liberación (también tras una fusión), memoria agotada (después de
    invocar RT_GC_COLLECT), choque pila-montículo y recursión infinita.
  - Contrato de registros (R1..R4, SP y BP se conservan) y gancho del GC.
  - Secuencias aleatorias: CPU == modelo, bloque a bloque.
  - Programas SPL v3 completos compilados con el runtime real.
"""

from __future__ import annotations

import random
from typing import Dict, List, Optional, Sequence, Tuple

import pytest

from enigma64 import CPU, BancoRegistros, CargadorEnigma, Perifericos, RAMMemory
from enigma64.ensamblador import ensamblar_modulo
from enigma64.runtime import (
    CODIGO_RT_GC_NULO_ASM,
    ERR_CHOQUE,
    ERR_DOUBLE_FREE,
    ERR_NULL,
    ERR_OOM,
    ERR_PTR_INVALIDO,
    ERR_RECURSION,
    FLAG_LIBERADO,
    LIMITE_PILA_DEFECTO,
    POLITICA_BEST_FIT,
    POLITICA_FIRST_FIT,
    POLITICAS,
    RUTINAS_RT_HEAP_EXPORTADAS,
    SIMBOLO_ESTADO_HEAP,
    SOBRECARGA_BLOQUE,
    TAM_BLOQUE_MINIMO,
    TAM_CABECERA,
    ErrorModeloHeap,
    ModeloMonticulo,
    leer_bloques_heap,
    leer_estado_heap,
    modulo_rt_gc,
    modulo_rt_heap,
    rt_gc_disponible,
    verificar_invariantes,
)
from spl.compilador import CompiladorSPL
from spl.compilador import rt_errores
from spl.compilador.generador import RUTINA_CHECK_STACK, ensamblar_programa_completo

MENSAJES = rt_errores.MENSAJES_ERROR_RUNTIME


# ---------------------------------------------------------------------------
# Banco de pruebas: un programa ensamblador que llama al runtime
# ---------------------------------------------------------------------------

def _cargar(reg: str, valor: int) -> List[str]:
    """reg = valor (hasta 32 bits sin signo) con ADDI/SHL, como hace el generador."""
    if -0x8000 <= valor <= 0x7FFF:
        return [f"    ADDI {reg}, R0, {valor}"]
    alto, bajo = (valor >> 16) & 0xFFFF, valor & 0xFFFF
    lineas = [f"    ADDI {reg}, R0, {alto >> 4}", f"    SHL {reg}, {reg}, 4",
              f"    ADDI {reg}, {reg}, {alto & 0xF}", f"    SHL {reg}, {reg}, 16"]
    while bajo:                       # ADDI suma un inmediato de 16 bits con signo
        paso = min(bajo, 0x7FFF)
        lineas.append(f"    ADDI {reg}, {reg}, {paso}")
        bajo -= paso
    return lineas


class Maquina:
    """Resultado de correr un programa de prueba con el runtime real enlazado."""

    def __init__(self, ram, banco, perif, simbolos: Dict[str, int], pasos: int) -> None:
        self.ram, self.banco, self.perif, self.simbolos, self.pasos = ram, banco, perif, simbolos, pasos

    @property
    def pantalla(self) -> str:
        return self.perif.pantalla.obtener_texto().strip()

    def palabra(self, direccion: int) -> int:
        return self.ram.mem_read(direccion, 8)[0]

    def ranura(self, k: int) -> int:
        return self.palabra(self.simbolos["RANURAS"] + 8 * k)

    @property
    def estado(self) -> Dict[str, int]:
        return leer_estado_heap(self.ram, self.simbolos[SIMBOLO_ESTADO_HEAP])

    @property
    def bloques(self):
        return leer_bloques_heap(self.ram, self.simbolos[SIMBOLO_ESTADO_HEAP])

    @property
    def lista(self) -> List[Tuple[int, int, bool]]:
        return [(b.hdr, b.tamano, b.ocupado) for b in self.bloques]

    def invariantes(self) -> List[str]:
        est = self.estado
        return verificar_invariantes(self.bloques, est["base"], est["fin"])


def correr(
    cuerpo: Sequence[str],
    tam_heap: int = 4096,
    politica: int = POLITICA_FIRST_FIT,
    ranuras: int = 16,
    iniciar: bool = True,
    modulo_gc=None,
    max_pasos: int = 400_000,
    raices_estaticas: bool = False,
) -> Maquina:
    """SP = 0xF0000000, RT_HEAP_INIT(HEAPT, tam_heap, politica), cuerpo y HLT."""
    lineas = ["SPL_INICIO:", *_cargar("SP", 0xF0000000), "    ADD BP, SP, R0"]
    if iniciar:
        lineas += ["    LA R1, HEAPT", *_cargar("R2", tam_heap), f"    ADDI R3, R0, {politica}",
                   "    LA R4, RANURAS" if raices_estaticas else "    ADD R4, R1, R2",
                   "    CALL RT_HEAP_INIT"]
    lineas += list(cuerpo) + ["    HLT", f".bss RANURAS, {8 * ranuras}", f".bss HEAPT, {max(tam_heap, 8)}"]
    # Esta batería verifica el administrador de heap de forma aislada; los
    # escenarios de marcar-y-barrer y la integración con el GC real viven en
    # tests/test_rt_gc.py. Mantener el recolector nulo aquí permite probar que
    # RT_ALLOC invoca el gancho antes de informar memoria agotada.
    gc = modulo_gc if modulo_gc is not None else ensamblar_modulo(
        CODIGO_RT_GC_NULO_ASM, "rt_gc_nulo", exportar=("RT_GC_COLLECT",), entrada=None
    )
    ens = ensamblar_programa_completo("\n".join(lineas) + "\n", modulos_runtime_extra=[modulo_rt_heap(), gc])
    ram, banco, perif = RAMMemory(), BancoRegistros(), Perifericos()
    cpu = CPU(ram=ram, banco=banco, perifericos=perif)
    CargadorEnigma(ram=ram, banco=banco, cpu=cpu).cargar_binario(
        ens.enlace.binario, direccion_destino=ens.direccion_base, configurar_cpu=True)
    pasos = 0
    while not cpu.detenido:
        assert pasos < max_pasos, f"sin HLT en {max_pasos} instrucciones"
        cpu.paso_instruccion()
        pasos += 1
    return Maquina(ram, banco, perif, dict(ens.enlace.simbolos), pasos)


# Operaciones del banco de pruebas (cada una deja R5 en una ranura o usa una ranura)

def alloc(k: int, n: int, linea: int = 1) -> List[str]:
    return [*_cargar("R1", n), f"    ADDI R2, R0, {linea}", "    CALL RT_ALLOC",
            f"    LA R4, RANURAS+{8 * k}", "    STORE R5, [R4 + 0]"]


def free(k: int, linea: int = 1, delta: int = 0) -> List[str]:
    return [f"    LA R4, RANURAS+{8 * k}", "    LOAD R1, [R4 + 0]", f"    ADDI R1, R1, {delta}",
            f"    ADDI R2, R0, {linea}", "    CALL RT_FREE"]


def free_directo(valor: int, linea: int = 1) -> List[str]:
    return [*_cargar("R1", valor), f"    ADDI R2, R0, {linea}", "    CALL RT_FREE"]


def escribir(k: int, palabras: int, valor: int) -> List[str]:
    lineas = [f"    LA R4, RANURAS+{8 * k}", "    LOAD R4, [R4 + 0]", f"    ADDI R3, R0, {valor}"]
    return lineas + [f"    STORE R3, [R4 + {8 * i}]" for i in range(palabras)]


def error_esperado(codigo: int, linea: int) -> str:
    return f"ERROR[L{linea}]: {MENSAJES[codigo]}"


# ---------------------------------------------------------------------------
# 1. Contrato compartido con el compilador (Integrante 4) y el GC (Integrante 6)
# ---------------------------------------------------------------------------

class TestContrato:
    def test_codigos_de_error_iguales_a_rt_errores(self):
        assert (ERR_RECURSION, ERR_CHOQUE, ERR_NULL, ERR_DOUBLE_FREE, ERR_OOM, ERR_PTR_INVALIDO) == (
            rt_errores.ERR_RECURSION, rt_errores.ERR_CHOQUE, rt_errores.ERR_NULL,
            rt_errores.ERR_DOUBLE_FREE, rt_errores.ERR_OOM, rt_errores.ERR_PTR_INVALIDO)
        assert MENSAJES[ERR_PTR_INVALIDO] == "puntero invalido"

    def test_politicas_iguales_a_las_del_compilador(self):
        assert POLITICAS == rt_errores.POLITICAS_HEAP

    def test_exporta_el_abi_y_el_estado(self):
        exportados = {s.nombre for s in modulo_rt_heap().exportaciones}
        assert set(RUTINAS_RT_HEAP_EXPORTADAS) | {SIMBOLO_ESTADO_HEAP} <= exportados
        assert {"RT_HEAP_INIT", "RT_ALLOC", "RT_FREE", "RT_CHECK_STACK"} <= exportados
        importados = {s.nombre for s in modulo_rt_heap().importaciones}
        assert importados == {"RT_ERROR", "RT_GC_COLLECT"}

    def test_el_compilador_descubre_el_runtime(self):
        modulos, fuentes = rt_errores.cargar_modulos_runtime_disponibles()
        assert [m.nombre for m in modulos] == ["rt_heap", "rt_gc"]
        assert [n for n, _ in fuentes] == ["rt_heap", "rt_gc"]
        assert rt_errores.runtime_disponible_define(RUTINA_CHECK_STACK)

    def test_recolector_nulo_mientras_no_exista_rt_gc(self):
        if rt_gc_disponible():
            pytest.skip("rt_gc.asm del Integrante 6 ya esta en el paquete")
        assert "RT_GC_COLLECT:" in CODIGO_RT_GC_NULO_ASM
        assert [s.nombre for s in modulo_rt_gc().exportaciones] == ["RT_GC_COLLECT"]


# ---------------------------------------------------------------------------
# 2. RT_HEAP_INIT
# ---------------------------------------------------------------------------

class TestInicializacion:
    def test_un_bloque_libre_que_ocupa_todo(self):
        m = correr([])
        est = m.estado
        heap = m.simbolos["HEAPT"]
        assert (est["base"], est["fin"], est["listo"], est["tope"]) == (heap, heap + 4096, 1, heap)
        (b,) = m.bloques
        assert (b.hdr, b.tamano, b.flags, b.sig, b.pie) == (heap, 4096 - SOBRECARGA_BLOQUE, 0, 0, 4064)
        assert m.invariantes() == []

    def test_tamano_se_trunca_a_multiplo_de_8(self):
        m = correr([], tam_heap=1003)
        assert m.estado["fin"] - m.estado["base"] == 1000
        assert m.bloques[0].tamano == 1000 - SOBRECARGA_BLOQUE

    def test_politica_y_metricas_en_cero(self):
        m = correr([], politica=POLITICA_BEST_FIT)
        est = m.estado
        assert est["politica"] == POLITICA_BEST_FIT
        assert all(est[c] == 0 for c in ("n_alloc", "n_free", "n_fusiones", "bytes_ocupados", "n_gc"))

    def test_montículo_menor_que_un_bloque_minimo_agota_al_reservar(self):
        m = correr(alloc(0, 8, linea=3), tam_heap=TAM_BLOQUE_MINIMO - 8)
        assert m.bloques == []
        assert m.pantalla == error_esperado(ERR_OOM, 3)

    def test_reservar_sin_inicializar_es_memoria_agotada(self):
        m = correr(alloc(0, 8, linea=9), iniciar=False)
        assert m.pantalla == error_esperado(ERR_OOM, 9)


# ---------------------------------------------------------------------------
# 3. RT_ALLOC
# ---------------------------------------------------------------------------

class TestReserva:
    def test_primera_reserva_en_base_mas_24_alineada(self):
        m = correr(alloc(0, 16))
        heap = m.simbolos["HEAPT"]
        assert m.ranura(0) == heap + TAM_CABECERA and m.ranura(0) % 8 == 0
        assert m.lista == [(heap, 16, True), (heap + 48, 4096 - 48 - 32, False)]
        assert m.bloques[0].pie == 16 | 1
        assert m.invariantes() == []

    @pytest.mark.parametrize("pedido,real", [(1, 8), (8, 8), (13, 16), (0, 8), (-5, 8), (100, 104)])
    def test_redondeo_a_multiplo_de_8(self, pedido, real):
        m = correr(alloc(0, pedido))
        assert m.bloques[0].tamano == real
        assert m.estado["bytes_ocupados"] == real

    def test_reservas_consecutivas_son_contiguas(self):
        m = correr(alloc(0, 16) + alloc(1, 24) + alloc(2, 8))
        assert m.ranura(1) == m.ranura(0) + 16 + SOBRECARGA_BLOQUE
        assert m.ranura(2) == m.ranura(1) + 24 + SOBRECARGA_BLOQUE
        assert m.estado["n_alloc"] == 3 and m.estado["n_divisiones"] == 3

    def test_sin_division_si_el_sobrante_no_alcanza_un_bloque_minimo(self):
        # 256 B -> un bloque libre de 224; pedir 192 deja 32 < 40: se entrega entero
        m = correr(alloc(0, 192), tam_heap=256)
        assert m.lista == [(m.simbolos["HEAPT"], 224, True)]
        assert m.estado["n_divisiones"] == 0

    def test_division_con_sobrante_exacto_de_un_bloque_minimo(self):
        m = correr(alloc(0, 224 - TAM_BLOQUE_MINIMO), tam_heap=256)
        assert [t for _, t, _ in m.lista] == [184, 8]

    def test_payload_en_cero_aunque_se_reutilice(self):
        m = correr(alloc(0, 64) + escribir(0, 8, 0x5A5A) + free(0) + alloc(1, 64))
        assert m.ranura(1) == m.ranura(0)
        assert [m.palabra(m.ranura(1) + 8 * i) for i in range(8)] == [0] * 8

    def test_tope_y_pico_suben_y_no_bajan(self):
        m = correr(alloc(0, 64) + alloc(1, 64) + free(1) + free(0))
        est = m.estado
        heap = m.simbolos["HEAPT"]
        assert est["tope"] == heap + 2 * (64 + SOBRECARGA_BLOQUE)
        assert est["pico_ocupado"] == 128 and est["bytes_ocupados"] == 0

    def test_conserva_r1_a_r4_sp_y_bp(self):
        cuerpo = ["    ADDI R1, R0, 40", "    ADDI R2, R0, 77", "    ADDI R3, R0, 333", "    ADDI R4, R0, 444",
                  "    CALL RT_ALLOC", "    PUSH R5",
                  "    ADD R1, R5, R0", "    ADDI R3, R0, 555", "    ADDI R4, R0, 666",
                  "    CALL RT_FREE", "    POP R5"]
        m = correr(cuerpo)
        b = m.banco
        assert (b.leer(2), b.leer(3), b.leer(4)) == (77, 555, 666)
        assert b.leer(1) == b.leer(5) and b.leer(5) == m.simbolos["HEAPT"] + 24
        assert b.leer(6) == b.leer(7) == 0xF0000000


# ---------------------------------------------------------------------------
# 4. RT_FREE y fusión de bloques libres
# ---------------------------------------------------------------------------

class TestLiberacionYFusion:
    def test_liberar_el_unico_bloque_reconstruye_el_montículo(self):
        m = correr(alloc(0, 100) + free(0))
        assert m.lista == [(m.simbolos["HEAPT"], 4096 - SOBRECARGA_BLOQUE, False)]
        assert m.estado["n_fusiones"] == 1 and m.estado["n_free"] == 1

    def test_sin_vecinos_libres_no_hay_fusion(self):
        m = correr(alloc(0, 16) + alloc(1, 16) + alloc(2, 16) + free(1))
        assert [o for _, _, o in m.lista] == [True, False, True, False]
        assert m.bloques[1].flags == FLAG_LIBERADO
        assert m.estado["n_fusiones"] == 0
        assert m.invariantes() == []

    def test_fusion_hacia_adelante(self):
        m = correr(alloc(0, 16) + alloc(1, 16) + alloc(2, 16) + free(1) + free(0))
        assert m.lista[0] == (m.simbolos["HEAPT"], 16 + 32 + 16, False)
        assert m.estado["n_fusiones"] == 1

    def test_fusion_hacia_atras(self):
        m = correr(alloc(0, 16) + alloc(1, 16) + alloc(2, 16) + free(0) + free(1))
        assert m.lista[0] == (m.simbolos["HEAPT"], 16 + 32 + 16, False)
        assert m.estado["n_fusiones"] == 1

    def test_fusion_en_ambos_sentidos(self):
        m = correr(alloc(0, 16) + alloc(1, 24) + alloc(2, 32) + alloc(3, 8)
                   + free(0) + free(2) + free(1))
        assert m.lista[0] == (m.simbolos["HEAPT"], 16 + 24 + 32 + 2 * 32, False)
        assert m.estado["n_fusiones"] == 2
        assert m.invariantes() == []

    def test_liberar_todo_en_desorden_deja_un_solo_bloque(self):
        cuerpo = []
        for k in range(6):
            cuerpo += alloc(k, 8 * (k + 1))
        for k in (3, 0, 5, 1, 4, 2):
            cuerpo += free(k)
        m = correr(cuerpo)
        assert m.lista == [(m.simbolos["HEAPT"], 4096 - SOBRECARGA_BLOQUE, False)]
        assert m.estado["bytes_ocupados"] == 0


# ---------------------------------------------------------------------------
# 5. Políticas first-fit y best-fit (escenario 2: fragmentación)
# ---------------------------------------------------------------------------

def _fragmentar() -> List[str]:
    """Huecos de 64 B (abajo) y 32 B (arriba) separados por bloques vivos; luego pide 24 B."""
    return (alloc(0, 64) + alloc(1, 8) + alloc(2, 32) + alloc(3, 8)
            + free(0) + free(2) + alloc(4, 24))


class TestPoliticas:
    def test_first_fit_toma_el_primer_hueco(self):
        m = correr(_fragmentar(), politica=POLITICA_FIRST_FIT)
        assert m.ranura(4) == m.ranura(0)

    def test_best_fit_toma_el_hueco_mas_ajustado(self):
        m = correr(_fragmentar(), politica=POLITICA_BEST_FIT)
        assert m.ranura(4) == m.ranura(2)

    def test_best_fit_se_detiene_en_un_ajuste_exacto(self):
        cuerpo = (alloc(0, 32) + alloc(1, 8) + alloc(2, 32) + alloc(3, 8)
                  + free(0) + free(2) + alloc(4, 32))
        m = correr(cuerpo, politica=POLITICA_BEST_FIT)
        assert m.ranura(4) == m.ranura(0)          # el primero exacto gana (empate)

    @pytest.mark.parametrize("politica", [POLITICA_FIRST_FIT, POLITICA_BEST_FIT])
    def test_igual_que_el_modelo(self, politica):
        m = correr(_fragmentar(), politica=politica)
        modelo = ModeloMonticulo(m.simbolos["HEAPT"], 4096, politica)
        p = [modelo.reservar(n) for n in (64, 8, 32, 8)]
        modelo.liberar(p[0])
        modelo.liberar(p[2])
        assert modelo.reservar(24) == m.ranura(4)
        assert modelo.lista() == m.lista
        assert modelo.visitas == m.estado["visitas"]

    def test_best_fit_recorre_mas_bloques_que_first_fit(self):
        ff = correr(_fragmentar(), politica=POLITICA_FIRST_FIT).estado["visitas"]
        bf = correr(_fragmentar(), politica=POLITICA_BEST_FIT).estado["visitas"]
        assert bf > ff


# ---------------------------------------------------------------------------
# 6. Errores en tiempo de ejecución (con línea fuente por MMIO)
# ---------------------------------------------------------------------------

class TestErrores:
    def _falla(self, m: Maquina, codigo: int, linea: int) -> None:
        assert m.pantalla == error_esperado(codigo, linea)
        assert m.banco.leer(1) == codigo and m.banco.leer(2) == linea

    def test_liberar_null(self):
        self._falla(correr(free_directo(0, linea=12)), ERR_NULL, 12)

    def test_doble_liberacion(self):
        self._falla(correr(alloc(0, 16) + alloc(1, 16) + free(0) + free(0, linea=21)), ERR_DOUBLE_FREE, 21)

    def test_doble_liberacion_de_un_bloque_ya_fusionado(self):
        # B se fusiona con A: su cabecera ya no es un bloque; aun asi se reconoce la doble liberacion
        m = correr(alloc(0, 16) + alloc(1, 16) + alloc(2, 16) + free(0) + free(1) + free(1, linea=33))
        self._falla(m, ERR_DOUBLE_FREE, 33)

    def test_puntero_desalineado(self):
        self._falla(correr(alloc(0, 32) + free(0, linea=4, delta=4)), ERR_PTR_INVALIDO, 4)

    def test_puntero_en_medio_de_un_bloque_vivo(self):
        self._falla(correr(alloc(0, 64) + free(0, linea=5, delta=16)), ERR_PTR_INVALIDO, 5)

    def test_puntero_fuera_del_montículo(self):
        self._falla(correr(free_directo(0x00100000, linea=6)), ERR_PTR_INVALIDO, 6)
        self._falla(correr(free_directo(0x7FFF0000, linea=7)), ERR_PTR_INVALIDO, 7)

    def test_liberar_no_modifica_nada_si_el_puntero_es_invalido(self):
        m = correr(alloc(0, 64) + free(0, linea=5, delta=16))
        assert m.estado["n_free"] == 0 and m.bloques[0].ocupado

    def test_memoria_agotada_invoca_antes_al_recolector(self):
        m = correr(alloc(0, 3000) + alloc(1, 3000, linea=40), tam_heap=4096)
        self._falla(m, ERR_OOM, 40)
        assert m.estado["n_gc"] == 1 and m.estado["n_alloc"] == 1

    def test_si_el_recolector_libera_espacio_la_reserva_tiene_exito(self):
        # Recolector de prueba: libera el bloque de la ranura 0 con RT_HEAP_LIBERAR_BLOQUE
        gc = ensamblar_modulo(
            "RT_GC_COLLECT:\n"
            "    LA R4, RANURAS+0\n"
            "    LOAD R1, [R4 + 0]\n"
            "    SUBI R1, R1, 24\n"
            "    CALL RT_HEAP_LIBERAR_BLOQUE\n"
            "    LA R4, RECOGIDAS\n"
            "    ADDI R3, R0, 1\n"
            "    STORE R3, [R4 + 0]\n"
            "    RET\n"
            ".bss RECOGIDAS, 8\n",
            "rt_gc_prueba", exportar=("RT_GC_COLLECT",), entrada=None)
        m = correr(alloc(0, 3000) + alloc(1, 3000), tam_heap=4096, modulo_gc=gc)
        assert m.pantalla == ""
        assert m.ranura(1) == m.ranura(0)
        assert m.palabra(m.simbolos["RECOGIDAS"]) == 1 and m.estado["n_gc"] == 1
        assert m.invariantes() == []


# ---------------------------------------------------------------------------
# 7. RT_CHECK_STACK: choque pila-montículo y recursión infinita
# ---------------------------------------------------------------------------

def _check(sp: int, linea: int) -> List[str]:
    return [*_cargar("R1", sp), f"    ADDI R2, R0, {linea}", "    CALL RT_CHECK_STACK",
            "    LA R4, RANURAS+0", "    STORE R5, [R4 + 0]", "    ADDI R5, R0, 1",
            "    STORE R5, [R4 + 8]"]


class TestVerificacionDePila:
    def test_pila_normal_no_es_error(self):
        m = correr(_check(0xEFFFFF00, 3))
        assert m.pantalla == "" and m.ranura(1) == 1
        assert m.estado["limite_pila"] == LIMITE_PILA_DEFECTO == 0xEFFF0000

    def test_sp_en_el_tope_del_montículo_es_choque(self):
        m = correr(alloc(0, 64))
        tope = m.estado["tope"]
        m = correr(alloc(0, 64) + _check(tope, 14))
        assert m.pantalla == error_esperado(ERR_CHOQUE, 14)

    def test_sp_bajo_el_limite_es_recursion_infinita(self):
        m = correr(_check(LIMITE_PILA_DEFECTO - 8, 27))
        assert m.pantalla == error_esperado(ERR_RECURSION, 27)

    def test_justo_en_el_limite_aun_es_valido(self):
        assert correr(_check(LIMITE_PILA_DEFECTO, 2)).pantalla == ""

    def test_sin_montículo_solo_actua_el_limite(self):
        assert correr(_check(0x00300000, 8), iniciar=False).pantalla == error_esperado(ERR_RECURSION, 8)


# ---------------------------------------------------------------------------
# 8. Secuencias aleatorias: la CPU coincide con el modelo de referencia
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("semilla", [1, 2, 3])
@pytest.mark.parametrize("politica", [POLITICA_FIRST_FIT, POLITICA_BEST_FIT])
def test_secuencia_aleatoria_igual_al_modelo(semilla, politica):
    rnd = random.Random(semilla * 10 + politica)
    base_ficticia = 0x00400000          # el modelo solo usa la base para direcciones
    modelo = ModeloMonticulo(base_ficticia, 2048, politica)
    vivas: Dict[int, int] = {}
    cuerpo: List[str] = []
    esperadas: Dict[int, int] = {}
    for _ in range(45):
        libres = [k for k in range(12) if k not in vivas]
        if vivas and (not libres or rnd.random() < 0.45):
            k = rnd.choice(sorted(vivas))
            modelo.liberar(vivas.pop(k))
            cuerpo += free(k)
        else:
            k, n = rnd.choice(libres), rnd.randint(1, 160)
            try:
                ptr = modelo.reservar(n)
            except ErrorModeloHeap:
                continue
            vivas[k] = esperadas[k] = ptr
            cuerpo += alloc(k, n)
    m = correr(cuerpo, tam_heap=2048, politica=politica, ranuras=12)
    desplazamiento = m.simbolos["HEAPT"] - base_ficticia
    assert m.pantalla == ""
    assert m.lista == [(h + desplazamiento, t, o) for h, t, o in modelo.lista()]
    assert {k: m.ranura(k) for k in esperadas} == {k: p + desplazamiento for k, p in esperadas.items()}
    est = m.estado
    assert est["bytes_ocupados"] == modelo.bytes_ocupados
    assert (est["n_fusiones"], est["n_divisiones"], est["visitas"]) == (
        modelo.n_fusiones, modelo.n_divisiones, modelo.visitas)
    assert m.invariantes() == []


class TestModelo:
    def test_errores_del_modelo(self):
        mod = ModeloMonticulo(0x1000, 256)
        p = mod.reservar(16)
        with pytest.raises(ErrorModeloHeap) as e:
            mod.liberar(0)
        assert e.value.codigo == ERR_NULL
        with pytest.raises(ErrorModeloHeap) as e:
            mod.liberar(p + 8)
        assert e.value.codigo == ERR_PTR_INVALIDO
        mod.liberar(p)
        with pytest.raises(ErrorModeloHeap) as e:
            mod.liberar(p)
        assert e.value.codigo == ERR_DOUBLE_FREE
        with pytest.raises(ErrorModeloHeap) as e:
            mod.reservar(10_000)
        assert e.value.codigo == ERR_OOM
        assert mod.mayor_hueco == mod.bytes_libres == 256 - SOBRECARGA_BLOQUE


# ---------------------------------------------------------------------------
# 9. Programas SPL v3 con el runtime real (compilador de los Integrantes 1-4)
# ---------------------------------------------------------------------------

def _ejecutar_spl(fuente: str, max_pasos: int = 600_000, **opciones):
    comp = CompiladorSPL(**opciones).compilar_texto(fuente)
    assert comp.ok, [str(e) for e in comp.errores]
    ram, banco, perif = RAMMemory(), BancoRegistros(), Perifericos()
    cpu = CPU(ram=ram, banco=banco, perifericos=perif)
    CargadorEnigma(ram=ram, banco=banco, cpu=cpu).cargar_binario(
        comp.binario_e64, direccion_destino=comp.direccion_base, configurar_cpu=True)
    pasos = 0
    while not cpu.detenido:
        assert pasos < max_pasos, f"sin HLT en {max_pasos} instrucciones"
        cpu.paso_instruccion()
        pasos += 1
    return comp, Maquina(ram, banco, perif, dict(comp.enlace.simbolos), pasos)


LISTA_ENLAZADA = """\
struct Nodo { int dato; ref Nodo sig; };
int main() {
    ref Nodo cabeza = null;
    int i = 1;
    while (i <= 10) {
        ref Nodo n = new Nodo;
        n->dato = i;
        n->sig = cabeza;
        cabeza = n;
        i = i + 1;
    }
    int suma = 0;
    while (cabeza != null) {
        ref Nodo siguiente = cabeza->sig;
        suma = suma + cabeza->dato;
        delete cabeza;
        cabeza = siguiente;
    }
    return suma;
}
"""

FRAGMENTACION = """\
struct G { int d[8]; };
struct M { int d[4]; };
struct C { int a; };
struct T { int a; int b; int c; };
int main() {
    ref G a = new G;
    ref C s1 = new C;
    ref M b = new M;
    ref C s2 = new C;
    delete a;
    delete b;
    ref T x = new T;
    x->a = 7;
    return x->a;
}
"""


class TestProgramasSPL:
    def test_el_compilador_enlaza_rt_heap_y_la_verificacion_de_pila(self):
        comp = CompiladorSPL().compilar_texto(LISTA_ENLAZADA)
        assert [m.nombre for m in comp.ensamblado.modulos] == ["programa", "rt_heap", "rt_gc", "rt_errores"]
        assert f"CALL {RUTINA_CHECK_STACK}" in comp.asm_usuario
        assert {"RT_HEAP_INIT", "RT_ALLOC", "RT_FREE"} <= set(comp.rutinas_runtime)

    @pytest.mark.parametrize("politica", ["first-fit", "best-fit"])
    def test_lista_enlazada_se_crea_recorre_y_libera(self, politica):
        comp, m = _ejecutar_spl(LISTA_ENLAZADA, politica_heap=politica)
        assert m.pantalla == "" and m.banco.leer(5) == 55
        est = m.estado
        assert est["politica"] == POLITICAS[politica]
        assert (est["n_alloc"], est["n_free"], est["bytes_ocupados"]) == (10, 10, 0)
        assert est["fin"] - est["base"] == 16384 and est["base"] == comp.direccion_heap
        assert m.lista == [(est["base"], 16384 - SOBRECARGA_BLOQUE, False)]

    @pytest.mark.parametrize("politica", ["first-fit", "best-fit"])
    def test_fragmentacion_coincide_con_el_modelo(self, politica):
        comp, m = _ejecutar_spl(FRAGMENTACION, politica_heap=politica)
        assert m.banco.leer(5) == 7
        modelo = ModeloMonticulo(comp.direccion_heap, 16384, POLITICAS[politica])
        a, _s1, b, _s2 = (modelo.reservar(n) for n in (64, 8, 32, 8))
        modelo.liberar(a)
        modelo.liberar(b)
        x = modelo.reservar(24)
        assert x == (a if politica == "first-fit" else b)
        assert m.lista == modelo.lista()

    def test_doble_delete_reporta_su_linea(self):
        fuente = ("struct Nodo { int dato; };\nint main() {\n    ref Nodo p = new Nodo;\n"
                  "    delete p;\n    delete p;\n    return 0;\n}\n")
        _, m = _ejecutar_spl(fuente)
        assert m.pantalla == error_esperado(ERR_DOUBLE_FREE, 5)

    def test_delete_null_reporta_puntero_nulo(self):
        fuente = "struct Nodo { int dato; };\nint main() {\n    ref Nodo p = null;\n    delete p;\n    return 0;\n}\n"
        _, m = _ejecutar_spl(fuente)
        assert m.pantalla == error_esperado(ERR_NULL, 4)

    def test_memoria_agotada_reporta_la_linea_del_new(self):
        fuente = ("struct Bloque { int datos[1024]; };\nint main() {\n    ref Bloque a = new Bloque;\n"
                  "    ref Bloque b = new Bloque;\n    return 0;\n}\n")
        _, m = _ejecutar_spl(fuente)
        assert m.pantalla == error_esperado(ERR_OOM, 4)
        assert m.estado["n_gc"] == 1

    def test_recursion_infinita_se_detiene_con_la_linea_de_la_funcion(self):
        fuente = "int f(int n) {\n    return f(n + 1);\n}\nint main() {\n    return f(0);\n}\n"
        _, m = _ejecutar_spl(fuente, max_pasos=400_000)
        assert m.pantalla == error_esperado(ERR_RECURSION, 1)
        assert m.banco.leer(6) < LIMITE_PILA_DEFECTO + 256

    @pytest.mark.parametrize("modo", ["enlaces", "display"])
    def test_recursion_finita_no_se_ve_afectada(self, modo):
        fuente = "int f(int n) {\n    if (n <= 0) { return 0; }\n    return n + f(n - 1);\n}\nint main() {\n    return f(200);\n}\n"
        _, m = _ejecutar_spl(fuente, modo_acceso=modo)
        assert m.pantalla == "" and m.banco.leer(5) == 200 * 201 // 2
