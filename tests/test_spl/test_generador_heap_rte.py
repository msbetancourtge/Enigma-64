"""
Generador SPL v3 — montículo dinámico, punteros, errores en tiempo de ejecución
y enlace reubicable del runtime (Integrante 4, proyecto Enigma-64 RTE).

Contratos del plan verificados:
  - Emisión de null, new T (RT_ALLOC), delete p (RT_FREE), gc() (RT_GC_COLLECT),
    p->campo (RT_CHECK_NULL + offset), RT_HEAP_INIT(HEAP, tam_heap, politica)
    y reserva .bss HEAP, <tam_heap>.
  - Rutinas base reubicables RT_ERROR(R1=codigo, R2=linea) y
    RT_CHECK_NULL(R1=ptr, R2=linea) en spl/compilador/rt_errores.py con salida
    exacta por pantalla MMIO (0xFF001010) y HLT para los 5 errores canónicos.
  - Enlace reubicable en distintas direcciones base (0x00200000, 0x00210000) y
    detección automática de módulos en enigma64/runtime/ (RT_CHECK_STACK).
  - Banderas CLI y opciones de API --politica-heap y --tam-heap.
"""

from __future__ import annotations

import io
import re
from pathlib import Path
from typing import Optional, Sequence, Tuple

import pytest

from enigma64 import CPU, BancoRegistros, CargadorEnigma, Perifericos, RAMMemory
from enigma64.ensamblador import ensamblar_modulo
from spl.compilador import (
    CompiladorSPL,
    ERR_CHOQUE,
    ERR_DOUBLE_FREE,
    ERR_NULL,
    ERR_OOM,
    ERR_RECURSION,
    MENSAJES_ERROR_RUNTIME,
    POLITICAS_HEAP,
    RUTINA_ALLOC,
    RUTINA_CHECK_NULL,
    RUTINA_ERROR,
    RUTINA_FREE,
    RUTINA_GC_COLLECT,
    RUTINA_HEAP_INIT,
    SIMBOLO_HEAP,
    TAMANO_HEAP_DEFECTO,
    TAMANO_HEAP_MAX,
    TAMANO_HEAP_MIN,
    modulo_rt_errores,
    validar_opciones_heap,
)
from spl.compilador.__main__ import _ejecutar_modo_compilador, parse_args
from spl.compilador.generador import (
    RUTINA_CHECK_STACK,
    GeneradorCodigoSPL,
    ensamblar_programa_completo,
    generar_programa_completo,
)
from spl.compilador.parser import CompiladorParser
from spl.compilador.semantico import AnalizadorSemantico
from spl.enlazador import EnlazadorEnigma
from spl.enlazador.objeto import ModuloObjeto

RAIZ = Path(__file__).resolve().parent.parent.parent
QUICKSORT_RTE = RAIZ / "spl" / "compilador" / "ejemplos" / "rte" / "quicksort_anidado.spl"


# ---------------------------------------------------------------------------
# Stub reubicable mínimo del runtime de heap/GC para pruebas E2E en CPU
# (no toca enigma64/runtime/, reservado a Integrantes 5 y 6)
#
# Telemetría en STUB_META (80 bytes, palabras de 8 B):
#   +0  : base del heap recibida en RT_HEAP_INIT
#   +8  : tam_heap recibido
#   +16 : politica recibida (0=first-fit, 1=best-fit)
#   +24 : bump pointer actual
#   +32 : limite del heap (base + tam_heap)
#   +40 : contador de llamadas a RT_ALLOC
#   +48 : ultimo tamano pedido en RT_ALLOC
#   +56 : contador de llamadas a RT_FREE
#   +64 : ultimo ptr pasado a RT_FREE
#   +72 : contador de llamadas a RT_GC_COLLECT
# ---------------------------------------------------------------------------

STUB_HEAP_GC_ASM = f"""\
; Stub de pruebas E2E para RT_HEAP_INIT, RT_ALLOC, RT_FREE, RT_GC_COLLECT
RT_HEAP_INIT:
    LA R4, STUB_META+0
    STORE R1, [R4 + 0]
    STORE R2, [R4 + 8]
    STORE R3, [R4 + 16]
    STORE R1, [R4 + 24]
    ADD R5, R1, R2
    STORE R5, [R4 + 32]
    STORE R0, [R4 + 40]
    STORE R0, [R4 + 48]
    STORE R0, [R4 + 56]
    STORE R0, [R4 + 64]
    STORE R0, [R4 + 72]
    RET

RT_ALLOC:
    ; R1 = tamano_bytes, R2 = linea_fuente -> R5 = ptr
    LA R4, STUB_META+0
    LOAD R5, [R4 + 24]
    ADD R3, R5, R1
    LOAD R4, [R4 + 32]
    CMP R4, R3
    JN STUB_ALLOC_OOM
    LA R4, STUB_META+0
    STORE R3, [R4 + 24]
    LOAD R3, [R4 + 40]
    ADDI R3, R3, 1
    STORE R3, [R4 + 40]
    STORE R1, [R4 + 48]
    RET
STUB_ALLOC_OOM:
    ADDI R1, R0, {ERR_OOM}
    JMP RT_ERROR

RT_FREE:
    ; R1 = ptr, R2 = linea_fuente
    LA R4, STUB_META+0
    LOAD R3, [R4 + 56]
    ADDI R3, R3, 1
    STORE R3, [R4 + 56]
    STORE R1, [R4 + 64]
    RET

RT_GC_COLLECT:
    ; R1 = sp, R2 = bp
    LA R4, STUB_META+0
    LOAD R3, [R4 + 72]
    ADDI R3, R3, 1
    STORE R3, [R4 + 72]
    RET

.bss STUB_META, 80
"""

STUB_CHECK_STACK_ASM = """\
; Stub minimo que exporta RT_CHECK_STACK y cuenta invocaciones
RT_CHECK_STACK:
    LA R4, STUB_STK_CNT+0
    LOAD R3, [R4 + 0]
    ADDI R3, R3, 1
    STORE R3, [R4 + 0]
    RET

.bss STUB_STK_CNT, 8
"""


def _modulo_stub_heap_gc() -> ModuloObjeto:
    return ensamblar_modulo(
        STUB_HEAP_GC_ASM,
        "stub_heap_gc",
        exportar=(RUTINA_HEAP_INIT, RUTINA_ALLOC, RUTINA_FREE, RUTINA_GC_COLLECT),
        entrada=None,
    )


def _modulo_stub_check_stack() -> ModuloObjeto:
    return ensamblar_modulo(
        STUB_CHECK_STACK_ASM,
        "stub_check_stack",
        exportar=(RUTINA_CHECK_STACK,),
        entrada=None,
    )


def _texto_pantalla(perif: Perifericos) -> str:
    """Devuelve las líneas no vacías impresas en la pantalla MMIO."""
    return perif.pantalla.obtener_texto().strip()


def _ejecutar_con_perifericos(
    comp,
    max_instrucciones: int = 500_000,
) -> Tuple[CPU, BancoRegistros, RAMMemory, Perifericos]:
    """Carga comp.binario_e64 en una máquina con Perifericos (MMIO) y corre hasta HLT."""
    assert comp.ok and comp.binario_e64 is not None, [str(e) for e in comp.errores]
    ram = RAMMemory()
    banco = BancoRegistros()
    perif = Perifericos()
    cpu = CPU(ram=ram, banco=banco, perifericos=perif)
    cargador = CargadorEnigma(ram=ram, banco=banco, cpu=cpu)
    cargador.cargar_binario(
        comp.binario_e64,
        direccion_destino=comp.direccion_base,
        configurar_cpu=True,
    )
    pasos = 0
    while not cpu.detenido:
        assert pasos < max_instrucciones, f"CPU no alcanzo HLT en {max_instrucciones} pasos"
        cpu.paso_instruccion()
        pasos += 1
    return cpu, banco, ram, perif


def _leer_meta(ram: RAMMemory, dir_meta: int) -> dict:
    campos = (
        "base",
        "tam",
        "politica",
        "bump",
        "limite",
        "alloc_count",
        "last_alloc_size",
        "free_count",
        "last_free_ptr",
        "gc_count",
    )
    return {nombre: ram.mem_read(dir_meta + 8 * idx, 8)[0] for idx, nombre in enumerate(campos)}


def _generar_asm_directo(
    fuente: str,
    politica_heap: str = "first-fit",
    tam_heap: int = TAMANO_HEAP_DEFECTO,
    modo_acceso: str = "enlaces",
) -> str:
    parser = CompiladorParser()
    ast, errs = parser.analizar(fuente)
    assert not errs, errs
    sem = AnalizadorSemantico(tablas_lexicas=parser.tablas).analizar(ast)
    assert sem.exito, [str(e) for e in sem.errores]
    asm, _fpu = generar_programa_completo(
        ast,
        sem,
        parser.tablas,
        modo_acceso=modo_acceso,
        politica_heap=politica_heap,
        tam_heap=tam_heap,
    )
    return asm


# ---------------------------------------------------------------------------
# 1. Validación de opciones de montículo
# ---------------------------------------------------------------------------

class TestOpcionesHeapYValidacion:
    def test_opciones_validas(self):
        assert validar_opciones_heap("first-fit", 16384) == ("first-fit", 16384)
        assert validar_opciones_heap("best-fit", 65536) == ("best-fit", 65536)
        assert validar_opciones_heap("best-fit", 32768) == ("best-fit", 32768)

    @pytest.mark.parametrize(
        "politica,tam",
        [
            ("next-fit", 16384),
            ("first-fit", TAMANO_HEAP_MIN - 8),
            ("first-fit", TAMANO_HEAP_MAX + 8),
            ("first-fit", 16385),
            ("best-fit", True),
        ],
    )
    def test_opciones_invalidas_lanzan_value_error(self, politica, tam):
        with pytest.raises(ValueError):
            validar_opciones_heap(politica, tam)
        with pytest.raises(ValueError):
            GeneradorCodigoSPL(politica_heap=politica, tam_heap=tam)
        with pytest.raises(ValueError):
            CompiladorSPL(politica_heap=politica, tam_heap=tam)


# ---------------------------------------------------------------------------
# 2. Emisión de ensamblador para null, new, delete, gc(), p->campo y HEAP
# ---------------------------------------------------------------------------

class TestEmisionASMHeapYPunteros:
    def test_programa_sin_heap_no_emite_bss_heap_ni_init(self):
        asm = _generar_asm_directo("int main() { return 42; }")
        assert f"CALL {RUTINA_HEAP_INIT}" not in asm
        assert f".bss {SIMBOLO_HEAP}" not in asm

    def test_emision_completa_new_delete_gc_null_y_flecha(self):
        fuente = """\
struct Nodo { int dato; ref Nodo sig; };
int main() {
    ref Nodo a = new Nodo;
    ref Nodo b = null;
    a->dato = 7;
    a->sig = b;
    delete a;
    gc();
    return 0;
}
"""
        asm_ff = _generar_asm_directo(fuente, politica_heap="first-fit", tam_heap=16384)
        assert f"LA R1, {SIMBOLO_HEAP}" in asm_ff
        assert "ADDI R3, R0, 0" in asm_ff
        assert f"CALL {RUTINA_HEAP_INIT}" in asm_ff
        assert f".bss {SIMBOLO_HEAP}, 16384" in asm_ff
        assert f"CALL {RUTINA_ALLOC}" in asm_ff
        assert f"CALL {RUTINA_CHECK_NULL}" in asm_ff
        assert f"CALL {RUTINA_FREE}" in asm_ff
        assert f"CALL {RUTINA_GC_COLLECT}" in asm_ff
        assert "ADDI R5, R0, 0" in asm_ff
        assert "ADD R1, SP, R0" in asm_ff
        assert "ADD R2, BP, R0" in asm_ff

        asm_bf = _generar_asm_directo(fuente, politica_heap="best-fit", tam_heap=32768)
        assert "ADDI R3, R0, 1" in asm_bf
        assert f".bss {SIMBOLO_HEAP}, 32768" in asm_bf

    def test_puntero_nulo_sin_new_no_exige_heap_init(self):
        fuente = """\
struct Nodo { int dato; };
int main() {
    ref Nodo p = null;
    return p->dato;
}
"""
        asm = _generar_asm_directo(fuente)
        assert f"CALL {RUTINA_CHECK_NULL}" in asm
        assert f"CALL {RUTINA_HEAP_INIT}" not in asm
        assert f".bss {SIMBOLO_HEAP}" not in asm


# ---------------------------------------------------------------------------
# 3. Ejecución real en CPU + MMIO (0xFF001010) de RT_ERROR y RT_CHECK_NULL
# ---------------------------------------------------------------------------

class TestErroresRuntimeCPU:
    @pytest.mark.parametrize(
        "codigo,linea,esperado",
        [
            (ERR_RECURSION, 7, "ERROR[L7]: recursion infinita"),
            (ERR_CHOQUE, 42, "ERROR[L42]: choque pila-monticulo"),
            (ERR_NULL, 128, "ERROR[L128]: puntero nulo"),
            (ERR_DOUBLE_FREE, 9, "ERROR[L9]: doble liberacion"),
            (ERR_OOM, 0, "ERROR[L0]: memoria agotada"),
            (99, 5, "ERROR[L5]: error runtime"),
        ],
    )
    def test_rt_error_imprime_mensaje_exacto_en_mmio_y_detiene(self, codigo, linea, esperado):
        driver_asm = f"""\
INICIO:
    ADDI SP, R0, 0x00F0
    SHL SP, SP, 24
    ADD BP, SP, R0
    ADDI R1, R0, {codigo}
    ADDI R2, R0, {linea}
    CALL {RUTINA_ERROR}
    HLT
"""
        mod_driver = ensamblar_modulo(driver_asm, "driver", entrada="INICIO")
        enlace = EnlazadorEnigma([mod_driver, modulo_rt_errores()]).enlazar(0x00200000)

        ram = RAMMemory()
        banco = BancoRegistros()
        perif = Perifericos()
        cpu = CPU(ram=ram, banco=banco, perifericos=perif)
        CargadorEnigma(ram=ram, banco=banco, cpu=cpu).cargar_binario(
            enlace.binario, direccion_destino=0x00200000, configurar_cpu=True
        )
        pasos = 0
        while not cpu.detenido:
            assert pasos < 10_000
            cpu.paso_instruccion()
            pasos += 1

        assert _texto_pantalla(perif) == esperado
        assert banco.leer(1) == codigo
        assert banco.leer(2) == linea
        assert banco.leer(5) == codigo

    def test_rt_check_null_no_detiene_y_preserva_r1_si_ptr_valido(self):
        driver_asm = f"""\
INICIO:
    ADDI SP, R0, 0x00F0
    SHL SP, SP, 24
    ADD BP, SP, R0
    ADDI R1, R0, 0x1234
    ADDI R2, R0, 15
    CALL {RUTINA_CHECK_NULL}
    ADD R5, R1, R0
    HLT
"""
        mod_driver = ensamblar_modulo(driver_asm, "driver_ok", entrada="INICIO")
        enlace = EnlazadorEnigma([mod_driver, modulo_rt_errores()]).enlazar(0x00200000)

        ram = RAMMemory()
        banco = BancoRegistros()
        perif = Perifericos()
        cpu = CPU(ram=ram, banco=banco, perifericos=perif)
        CargadorEnigma(ram=ram, banco=banco, cpu=cpu).cargar_binario(
            enlace.binario, direccion_destino=0x00200000, configurar_cpu=True
        )
        while not cpu.detenido:
            cpu.paso_instruccion()

        assert _texto_pantalla(perif) == ""
        assert banco.leer(5) == 0x1234

    def test_spl_desreferencia_nula_lectura_imprime_linea_exacta(self):
        fuente = """\
struct Nodo { int dato; ref Nodo sig; };
int main() {
    ref Nodo p = null;
    int x = p->dato;
    return x;
}
"""
        comp = CompiladorSPL().compilar_texto(fuente)
        assert comp.ok, [str(e) for e in comp.errores]
        assert RUTINA_CHECK_NULL in comp.rutinas_runtime
        assert any(m.nombre == "rt_errores" for m in comp.ensamblado.modulos)

        cpu, banco, _ram, perif = _ejecutar_con_perifericos(comp)
        assert cpu.detenido
        assert _texto_pantalla(perif) == "ERROR[L4]: puntero nulo"
        assert banco.leer(1) == ERR_NULL
        assert banco.leer(2) == 4

    def test_spl_desreferencia_nula_escritura_imprime_linea_exacta(self):
        fuente = """\
struct Nodo { int dato; };
int main() {
    ref Nodo p = null;
    p->dato = 99;
    return 0;
}
"""
        comp = CompiladorSPL().compilar_texto(fuente)
        assert comp.ok, [str(e) for e in comp.errores]
        cpu, banco, _ram, perif = _ejecutar_con_perifericos(comp)
        assert cpu.detenido
        assert _texto_pantalla(perif) == "ERROR[L4]: puntero nulo"
        assert banco.leer(5) == ERR_NULL


# ---------------------------------------------------------------------------
# 4. Ejecución E2E con stub de montículo y GC (listas, TDA, anidadas, OOM)
# ---------------------------------------------------------------------------

class TestEjecucionE2EConStubHeap:
    @pytest.mark.parametrize("politica,cod_esperado,tam", [("first-fit", 0, 16384), ("best-fit", 1, 32768)])
    def test_lista_enlazada_new_flecha_delete_y_gc(self, politica, cod_esperado, tam):
        fuente = """\
struct Nodo { int dato; ref Nodo sig; };
int main() {
    ref Nodo a = new Nodo;
    ref Nodo b = new Nodo;
    a->dato = 10;
    a->sig = b;
    b->dato = 32;
    b->sig = null;
    int suma = a->dato + a->sig->dato;
    delete b;
    a = null;
    gc();
    return suma;
}
"""
        comp = CompiladorSPL(
            politica_heap=politica,
            tam_heap=tam,
            modulos_runtime_extra=[_modulo_stub_heap_gc()],
        ).compilar_texto(fuente)
        assert comp.ok, [str(e) for e in comp.errores]
        assert comp.direccion_heap is not None

        cpu, banco, ram, perif = _ejecutar_con_perifericos(comp)
        assert cpu.detenido
        assert _texto_pantalla(perif) == ""
        assert banco.leer(5) == 42

        dir_meta = comp.enlace.simbolos["STUB_META"]
        meta = _leer_meta(ram, dir_meta)
        assert meta["base"] == comp.direccion_heap
        assert meta["tam"] == tam
        assert meta["politica"] == cod_esperado
        assert meta["alloc_count"] == 2
        assert meta["last_alloc_size"] == 16
        assert meta["free_count"] == 1
        assert meta["last_free_ptr"] == comp.direccion_heap + 16
        assert meta["gc_count"] == 1

    def test_operaciones_compuestas_tda_anidado_y_arreglo_de_refs(self):
        fuente = """\
struct Punto { int x; int y; };
struct Caja { int contador; struct Punto origen; };

int main() {
    ref Caja cajas[2];
    cajas[0] = new Caja;
    cajas[1] = new Caja;
    cajas[0]->contador = 5;
    cajas[0]->contador += 10;
    cajas[0]->contador++;
    cajas[1]->origen.x = 20;
    cajas[1]->origen.y = 6;
    return cajas[0]->contador + cajas[1]->origen.x + cajas[1]->origen.y;
}
"""
        comp = CompiladorSPL(
            modulos_runtime_extra=[_modulo_stub_heap_gc()],
        ).compilar_texto(fuente)
        assert comp.ok, [str(e) for e in comp.errores]

        cpu, banco, _ram, perif = _ejecutar_con_perifericos(comp)
        assert cpu.detenido
        assert _texto_pantalla(perif) == ""
        assert banco.leer(5) == 42

    @pytest.mark.parametrize("modo", ["enlaces", "display"])
    def test_ref_en_funcion_contenedora_desde_anidada(self, modo):
        fuente = """\
struct Nodo { int dato; ref Nodo sig; };

int probar() {
    ref Nodo cabeza = new Nodo;
    cabeza->dato = 12;
    cabeza->sig = null;

    void agregar(int v) {
        ref Nodo nuevo = new Nodo;
        nuevo->dato = v;
        nuevo->sig = cabeza;
        cabeza = nuevo;
    }

    agregar(30);
    return cabeza->dato + cabeza->sig->dato;
}

int main() {
    return probar();
}
"""
        comp = CompiladorSPL(
            modo_acceso=modo,
            modulos_runtime_extra=[_modulo_stub_heap_gc()],
        ).compilar_texto(fuente)
        assert comp.ok, [str(e) for e in comp.errores]

        cpu, banco, _ram, perif = _ejecutar_con_perifericos(comp)
        assert cpu.detenido
        assert _texto_pantalla(perif) == ""
        assert banco.leer(5) == 42

    @pytest.mark.parametrize("modo", ["enlaces", "display"])
    def test_quicksort_anidado_ejemplo_rte_e2e(self, modo):
        assert QUICKSORT_RTE.is_file()
        comp = CompiladorSPL(
            modo_acceso=modo,
            modulos_runtime_extra=[_modulo_stub_heap_gc()],
        ).compilar_archivo(QUICKSORT_RTE)
        assert comp.ok, [str(e) for e in comp.errores]

        cpu, banco, ram, perif = _ejecutar_con_perifericos(comp)
        assert cpu.detenido
        assert _texto_pantalla(perif) == ""
        assert banco.leer(5) == 0

        meta = _leer_meta(ram, comp.enlace.simbolos["STUB_META"])
        assert meta["alloc_count"] == 2
        assert meta["free_count"] == 1
        assert meta["gc_count"] == 1

    def test_memoria_agotada_desde_rt_alloc_invoca_rt_error(self):
        # Cada Bloque mide 8192 bytes (1024 ints); con tam_heap=16384 el tercer new agota el heap
        fuente = """\
struct Bloque { int datos[1024]; };
int main() {
    ref Bloque a = new Bloque;
    ref Bloque b = new Bloque;
    ref Bloque c = new Bloque;
    return 0;
}
"""
        comp = CompiladorSPL(
            tam_heap=16384,
            modulos_runtime_extra=[_modulo_stub_heap_gc()],
        ).compilar_texto(fuente)
        assert comp.ok, [str(e) for e in comp.errores]

        cpu, banco, _ram, perif = _ejecutar_con_perifericos(comp)
        assert cpu.detenido
        assert _texto_pantalla(perif) == "ERROR[L5]: memoria agotada"
        assert banco.leer(1) == ERR_OOM
        assert banco.leer(2) == 5


# ---------------------------------------------------------------------------
# 5. Enlace reubicable y detección automática de enigma64/runtime/
# ---------------------------------------------------------------------------

class TestEnlaceReubicableYAutodeteccion:
    def test_reubicacion_heap_y_runtime_en_distintas_bases(self):
        fuente = """\
struct Nodo { int dato; ref Nodo sig; };
int main() {
    ref Nodo p = new Nodo;
    p->dato = 77;
    return p->dato;
}
"""
        c1 = CompiladorSPL(
            direccion_base=0x00200000,
            modulos_runtime_extra=[_modulo_stub_heap_gc()],
        ).compilar_texto(fuente)
        c2 = CompiladorSPL(
            direccion_base=0x00210000,
            modulos_runtime_extra=[_modulo_stub_heap_gc()],
        ).compilar_texto(fuente)
        assert c1.ok and c2.ok
        assert c1.direccion_heap is not None and c2.direccion_heap is not None
        assert c2.direccion_heap - c1.direccion_heap == 0x10000
        assert c1.direccion_heap > c1.direccion_base
        assert c1.direccion_heap >= c1.direccion_datos

        for comp in (c1, c2):
            cpu, banco, _ram, perif = _ejecutar_con_perifericos(comp)
            assert cpu.detenido
            assert _texto_pantalla(perif) == ""
            assert banco.leer(5) == 77

    def test_autodeteccion_de_rt_check_stack_activa_verificar_pila(self, monkeypatch):
        mod_stk = _modulo_stub_check_stack()
        falso_loader = lambda: ((mod_stk,), (("rt_heap", STUB_CHECK_STACK_ASM),))
        monkeypatch.setattr("spl.compilador.rt_errores.cargar_modulos_runtime_disponibles", falso_loader)
        monkeypatch.setattr("spl.compilador.generador.cargar_modulos_runtime_disponibles", falso_loader)

        fuente = """\
int doble(int x) { return x + x; }
int main() { return doble(21); }
"""
        comp = CompiladorSPL().compilar_texto(fuente)
        assert comp.ok, [str(e) for e in comp.errores]
        assert f"CALL {RUTINA_CHECK_STACK}" in comp.asm_usuario
        assert RUTINA_CHECK_STACK in comp.rutinas_runtime
        assert any(m.nombre == "stub_check_stack" for m in comp.ensamblado.modulos)

        cpu, banco, ram, _perif = _ejecutar_con_perifericos(comp)
        assert cpu.detenido
        assert banco.leer(5) == 42
        # main + doble -> al menos 2 verificaciones de pila
        dir_cnt = comp.enlace.simbolos["STUB_STK_CNT"]
        assert ram.mem_read(dir_cnt, 8)[0] == 2


# ---------------------------------------------------------------------------
# 6. Banderas CLI --politica-heap y --tam-heap
# ---------------------------------------------------------------------------

class TestCLIHeapFlags:
    def test_parse_args_politica_y_tam_heap(self):
        args = parse_args(["--politica-heap", "best-fit", "--tam-heap", "32768", "demo.spl"])
        assert args.politica_heap == "best-fit"
        assert args.tam_heap == 32768
        assert args.entrada == "demo.spl"

    def test_cli_compila_con_flags_y_rechaza_tam_fuera_de_rango(self):
        fuente = "int main() { return 5; }\n"
        out = io.StringIO()
        err = io.StringIO()
        args_ok = parse_args(["--politica-heap", "best-fit", "--tam-heap", "32768", "--sin-asm"])
        rc = _ejecutar_modo_compilador(args_ok, fuente, out, err)
        assert rc == 0, err.getvalue()
        assert "retorno main: int" in out.getvalue()

        out_bad = io.StringIO()
        err_bad = io.StringIO()
        args_bad = parse_args(["--tam-heap", "1024", "--sin-asm"])
        rc_bad = _ejecutar_modo_compilador(args_bad, fuente, out_bad, err_bad)
        assert rc_bad == 1
        assert "fuera de rango" in err_bad.getvalue()
