"""Integración del recolector ensamblador con CPU, runtime y modelo Python."""

from __future__ import annotations

import pytest

from enigma64 import CPU, BancoRegistros, CargadorEnigma, Perifericos, RAMMemory
from enigma64.runtime import POLITICA_BEST_FIT, POLITICA_FIRST_FIT, leer_bloques_heap, leer_estado_heap, modulo_rt_gc, verificar_invariantes
from enigma64.runtime.modelo_gc import BloqueInstantanea, verificar_recoleccion
from spl.compilador import CompiladorSPL
from tests.test_rt_heap import alloc, correr, escribir


def _enlazar_ciclo() -> list[str]:
    """Conecta los dos payloads usando las direcciones guardadas en RANURAS."""
    return [
        "    LA R4, RANURAS+0",
        "    LOAD R1, [R4 + 0]",
        "    LA R4, RANURAS+8",
        "    LOAD R3, [R4 + 0]",
        "    STORE R3, [R1 + 0]",
        "    STORE R1, [R3 + 0]",
    ]


def _limpiar_pila_y_recolectar(raiz: bool = False) -> list[str]:
    """Limpia palabras residuales de llamadas previas y llama el GC.

    El banco de pruebas conserva sus direcciones de referencia en RANURAS,
    fuera del intervalo estático configurado para el programa ensamblador.
    Se limpia la parte superior de la pila para evitar que basura de marcos ya
    retornados convierta esos valores antiguos en raíces conservadoras.
    """
    codigo: list[str] = []
    # Cada dirección se materializa antes de escribir para evitar dependencia
    # de una instrucción de almacenamiento con desplazamiento grande.
    for i in range(1, 65):
        codigo += [f"    ADDI R4, SP, {-8 * i}", "    STORE R0, [R4 + 0]"]
    if raiz:
        codigo += [
            "    LA R4, RANURAS+0",
            "    LOAD R5, [R4 + 0]",  # RT_GC_COLLECT debe escanear registros guardados
        ]
    codigo += [f"    ADDI R{i}, R0, 0" for i in range(1, 5)]
    if not raiz:
        codigo.append("    ADDI R5, R0, 0")
    codigo += [
        "    CALL RT_GC_COLLECT",
        "    LA R4, RANURAS+16",
        "    STORE R5, [R4 + 0]",
    ]
    return codigo


def _ciclo(raiz: bool = False):
    cuerpo = [*alloc(0, 8), *alloc(1, 8), *_enlazar_ciclo(), *_limpiar_pila_y_recolectar(raiz)]
    return correr(cuerpo, modulo_gc=modulo_rt_gc())


def _comparar_con_modelo(m, raices: tuple[int, ...] = ()) -> None:
    ptr_a, ptr_b = m.ranura(0), m.ranura(1)
    instantanea = [
        BloqueInstantanea(ptr_a - 24, 8, True, (ptr_b,)),
        BloqueInstantanea(ptr_b - 24, 8, True, (ptr_a,)),
    ]
    esperado = verificar_recoleccion(instantanea, raices)
    cabeceras_ocupadas = {b.hdr for b in m.bloques if b.ocupado}
    assert cabeceras_ocupadas == esperado.supervivientes
    assert sum(b.tamano for b in m.bloques if not b.ocupado) >= esperado.bytes_utiles_reclamables
    assert m.estado["bytes_ocupados"] == sum(
        b.tamano_util for b in instantanea if b.cabecera in esperado.supervivientes
    )


def test_ciclo_aislado_se_reclama_en_cpu():
    m = _ciclo()
    _comparar_con_modelo(m)
    assert [b.ocupado for b in m.bloques] == [False]
    assert m.estado["bytes_ocupados"] == 0
    assert m.estado["n_gc"] == 0  # llamada explícita, no llamada automática de RT_ALLOC
    assert m.invariantes() == []


def test_ciclo_alcanzable_desde_pila_se_conserva_en_cpu():
    m = _ciclo(raiz=True)
    _comparar_con_modelo(m, (m.ranura(0),))
    assert sum(b.ocupado for b in m.bloques) == 2
    assert m.estado["bytes_ocupados"] == 16
    assert m.ranura(2) == 0
    assert m.invariantes() == []


def test_raiz_en_region_estatica_conserva_objeto_en_cpu():
    cuerpo = [*alloc(0, 8), *_limpiar_pila_y_recolectar()]
    m = correr(cuerpo, modulo_gc=modulo_rt_gc(), raices_estaticas=True)
    assert sum(b.ocupado for b in m.bloques) == 1
    assert m.estado["bytes_ocupados"] == 8
    assert m.ranura(2) == 0
    assert m.invariantes() == []


def test_recoleccion_real_libera_carga_util_reportada():
    m = _ciclo()
    # El resultado de la llamada queda en R5; se valida el efecto persistente
    # en el estado porque el programa termina después de RT_GC_COLLECT.
    assert m.estado["bytes_ocupados"] == 0
    assert m.estado["n_alloc"] == 2
    assert m.ranura(2) == 16


def _limpiar_pila_y_recolectar_con_registro(ranura_resultado: int, pre_gc: list[str] | None = None) -> list[str]:
    """Limpia palabras residuales en pila, ejecuta pre_gc y llama a RT_GC_COLLECT."""
    codigo: list[str] = []
    for i in range(1, 65):
        codigo += [f"    ADDI R4, SP, {-8 * i}", "    STORE R0, [R4 + 0]"]
    codigo += [f"    ADDI R{i}, R0, 0" for i in range(1, 6)]
    if pre_gc:
        codigo += pre_gc
    codigo += [
        "    CALL RT_GC_COLLECT",
        f"    LA R4, RANURAS+{8 * ranura_resultado}",
        "    STORE R5, [R4 + 0]",
    ]
    return codigo


def test_ciclo_tres_nodos_aislado_se_reclama_en_cpu():
    cuerpo = [
        *alloc(0, 8),
        *alloc(1, 8),
        *alloc(2, 8),
        "    LA R4, RANURAS+0",
        "    LOAD R1, [R4 + 0]",
        "    LA R4, RANURAS+8",
        "    LOAD R2, [R4 + 0]",
        "    LA R4, RANURAS+16",
        "    LOAD R3, [R4 + 0]",
        "    STORE R2, [R1 + 0]",
        "    STORE R3, [R2 + 0]",
        "    STORE R1, [R3 + 0]",
        *_limpiar_pila_y_recolectar_con_registro(3),
    ]
    m = correr(cuerpo, modulo_gc=modulo_rt_gc())
    a, b, c = m.ranura(0), m.ranura(1), m.ranura(2)
    instantanea = [
        BloqueInstantanea(a - 24, 8, True, (b,)),
        BloqueInstantanea(b - 24, 8, True, (c,)),
        BloqueInstantanea(c - 24, 8, True, (a,)),
    ]
    esperado = verificar_recoleccion(instantanea, ())
    assert {blk.hdr for blk in m.bloques if blk.ocupado} == esperado.supervivientes == set()
    assert esperado.reclamables == {a - 24, b - 24, c - 24}
    assert esperado.bytes_utiles_reclamables == 24
    assert m.ranura(3) == 24
    assert m.estado["bytes_ocupados"] == 0
    assert [blk.ocupado for blk in m.bloques] == [False]
    assert m.invariantes() == []


def test_ciclo_tres_nodos_con_raiz_se_conserva_en_cpu():
    cuerpo = [
        *alloc(0, 8),
        *alloc(1, 8),
        *alloc(2, 8),
        "    LA R4, RANURAS+0",
        "    LOAD R1, [R4 + 0]",
        "    LA R4, RANURAS+8",
        "    LOAD R2, [R4 + 0]",
        "    LA R4, RANURAS+16",
        "    LOAD R3, [R4 + 0]",
        "    STORE R2, [R1 + 0]",
        "    STORE R3, [R2 + 0]",
        "    STORE R1, [R3 + 0]",
        *_limpiar_pila_y_recolectar_con_registro(
            3,
            [
                "    LA R4, RANURAS+0",
                "    LOAD R5, [R4 + 0]",
                "    ADDI R4, R0, 0",
            ],
        ),
    ]
    m = correr(cuerpo, modulo_gc=modulo_rt_gc())
    a, b, c = m.ranura(0), m.ranura(1), m.ranura(2)
    instantanea = [
        BloqueInstantanea(a - 24, 8, True, (b,)),
        BloqueInstantanea(b - 24, 8, True, (c,)),
        BloqueInstantanea(c - 24, 8, True, (a,)),
    ]
    esperado = verificar_recoleccion(instantanea, (a,))
    assert {blk.hdr for blk in m.bloques if blk.ocupado} == esperado.supervivientes
    assert len(esperado.supervivientes) == 3
    assert m.ranura(3) == 0
    assert m.estado["bytes_ocupados"] == 24
    assert m.invariantes() == []


def test_referencia_interior_payload_conserva_solo_su_bloque_en_cpu():
    cuerpo = [
        *alloc(0, 16),
        *alloc(1, 8),
        *_limpiar_pila_y_recolectar_con_registro(
            2,
            [
                "    LA R4, RANURAS+0",
                "    LOAD R5, [R4 + 0]",
                "    ADDI R5, R5, 9",  # puntero interior desalineado dentro del payload de 16 B
                "    ADDI R4, R0, 0",
            ],
        ),
    ]
    m = correr(cuerpo, modulo_gc=modulo_rt_gc())
    a, b = m.ranura(0), m.ranura(1)
    instantanea = [
        BloqueInstantanea(a - 24, 16, True, (0, 0)),
        BloqueInstantanea(b - 24, 8, True, (0,)),
    ]
    esperado = verificar_recoleccion(instantanea, (a + 9,))
    assert {blk.hdr for blk in m.bloques if blk.ocupado} == esperado.supervivientes == {a - 24}
    assert esperado.reclamables == {b - 24}
    assert m.ranura(2) == 8
    assert m.estado["bytes_ocupados"] == 16
    assert m.invariantes() == []


def test_puntero_a_cabecera_no_conserva_bloque_en_cpu():
    cuerpo = [
        *alloc(0, 8),
        *_limpiar_pila_y_recolectar_con_registro(
            1,
            [
                "    LA R4, RANURAS+0",
                "    LOAD R5, [R4 + 0]",
                "    SUBI R5, R5, 8",  # apunta dentro de la cabecera, fuera del payload
                "    ADDI R4, R0, 0",
            ],
        ),
    ]
    m = correr(cuerpo, modulo_gc=modulo_rt_gc())
    a = m.ranura(0)
    esperado = verificar_recoleccion([BloqueInstantanea(a - 24, 8, True, (0,))], (a - 8,))
    assert {blk.hdr for blk in m.bloques if blk.ocupado} == esperado.supervivientes == set()
    assert m.ranura(1) == 8
    assert m.estado["bytes_ocupados"] == 0
    assert m.invariantes() == []


def test_falso_positivo_conservador_en_pila_retiene_bloque_en_cpu():
    cuerpo = [
        *alloc(0, 8),
        *alloc(1, 8),
        *[f"    ADDI R4, SP, {-8 * i}\n    STORE R0, [R4 + 0]" for i in range(1, 65)],
        "    LA R4, RANURAS+0",
        "    LOAD R3, [R4 + 0]",
        "    PUSH R3",  # entero/dato residual en pila que coincide con la dirección de A
        "    ADDI R1, R0, 0",
        "    ADDI R2, R0, 0",
        "    ADDI R3, R0, 0",
        "    ADDI R4, R0, 0",
        "    ADDI R5, R0, 0",
        "    CALL RT_GC_COLLECT",
        "    POP R3",
        "    LA R4, RANURAS+16",
        "    STORE R5, [R4 + 0]",
    ]
    # Expandimos las líneas para mantener el formato ensamblador válido
    cuerpo_limpio: list[str] = []
    for elem in cuerpo:
        cuerpo_limpio.extend(elem.splitlines())
    m = correr(cuerpo_limpio, modulo_gc=modulo_rt_gc())
    a, b = m.ranura(0), m.ranura(1)
    instantanea = [
        BloqueInstantanea(a - 24, 8, True, (0,)),
        BloqueInstantanea(b - 24, 8, True, (0,)),
    ]
    esperado = verificar_recoleccion(instantanea, (a,))
    assert {blk.hdr for blk in m.bloques if blk.ocupado} == esperado.supervivientes == {a - 24}
    assert esperado.reclamables == {b - 24}
    assert m.ranura(2) == 8
    assert m.estado["bytes_ocupados"] == 8
    assert m.invariantes() == []


def test_gc_automatico_desde_rt_alloc_reintenta_y_reserva():
    cuerpo = [
        *alloc(0, 2000),
        *alloc(1, 1900),
        *[
            line
            for i in range(1, 65)
            for line in (f"    ADDI R4, SP, {-8 * i}", "    STORE R0, [R4 + 0]")
        ],
        "    ADDI R3, R0, 0",
        "    ADDI R4, R0, 0",
        "    ADDI R5, R0, 0",
        *alloc(2, 1900),
    ]
    m = correr(cuerpo, tam_heap=4096, modulo_gc=modulo_rt_gc())
    assert m.pantalla == ""
    assert m.estado["n_gc"] == 1
    assert m.estado["n_alloc"] == 3
    assert m.estado["bytes_ocupados"] == 1904
    assert sum(1 for blk in m.bloques if blk.ocupado) == 1
    assert m.invariantes() == []


@pytest.mark.parametrize("politica", ["first-fit", "best-fit"])
@pytest.mark.parametrize("tam_heap", [16384, 32768])
def test_spl_ciclo_tres_nodos_y_gc_explicito_con_modelo(politica, tam_heap):
    fuente = """\
struct Nodo { int dato; ref Nodo sig; };
void crear_ciclo() {
    ref Nodo a = new Nodo;
    ref Nodo b = new Nodo;
    ref Nodo c = new Nodo;
    a->dato = 10;
    b->dato = 20;
    c->dato = 30;
    a->sig = b;
    b->sig = c;
    c->sig = a;
}
int limpiar(int p1, int p2, int p3, int p4) {
    return p1 + p2 + p3 + p4;
}
int main() {
    crear_ciclo();
    limpiar(1, 2, 3, 4);
    gc();
    return 0;
}
"""
    comp = CompiladorSPL(politica_heap=politica, tam_heap=tam_heap).compilar_texto(fuente)
    assert comp.ok, [str(e) for e in comp.errores]
    ram, banco, perif = RAMMemory(), BancoRegistros(), Perifericos()
    cpu = CPU(ram=ram, banco=banco, perifericos=perif)
    CargadorEnigma(ram=ram, banco=banco, cpu=cpu).cargar_binario(
        comp.binario_e64, direccion_destino=comp.direccion_base, configurar_cpu=True
    )
    pasos = 0
    while not cpu.detenido:
        assert pasos < 400_000
        cpu.paso_instruccion()
        pasos += 1
    dir_estado = comp.enlace.simbolos["RT_HEAP_ESTADO"]
    est = leer_estado_heap(ram, dir_estado)
    bloques = leer_bloques_heap(ram, dir_estado)
    assert est["n_alloc"] == 3
    assert est["n_gc"] == 0
    assert est["bytes_ocupados"] == 0
    assert [blk.ocupado for blk in bloques] == [False]
    assert verificar_invariantes(bloques, est["base"], est["fin"]) == []
    dir_meta = comp.enlace.simbolos["RTG_META"]
    assert ram.mem_read(dir_meta + 64, 8)[0] == 3   # 3 bloques reclamados
    assert ram.mem_read(dir_meta + 72, 8)[0] == 48  # 3 * 16 B útiles
