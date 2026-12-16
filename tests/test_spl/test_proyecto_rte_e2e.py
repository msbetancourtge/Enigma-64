"""
Pruebas de extremo a extremo (E2E) del Proyecto Final — Enigma-64 RTE (SPL v3).
Responsabilidad: Integrante 7 (Alejandro Argüello Muñoz).

Valida:
  1. Escenario 1: Quicksort anidado (Aho Fig. 7.11 d) — enlaces vs display.
  2. Escenario 2: Fragmentación del montículo — first-fit vs best-fit.
  3. Escenario 3: Basura con ciclos A -> B -> C -> A — GC tricolor (explícito y
     automático al agotarse el montículo).
  4. Escenario 4: Los 5 errores en tiempo de ejecución reportados por MMIO
     (0xFF001010) con número de línea fuente (puntero nulo, doble liberación,
     recursión infinita, memoria agotada y choque pila-montículo).
  5. Regresión de los 5 programas del Taller # 02 con la pila en 0xF0000000.
  6. Integración con OrquestadorSPL, CLI (python -m spl --rte) y GUI Noctua (VistaRTE).
"""

from __future__ import annotations

import pytest

from enigma64 import CPU, BancoRegistros, CargadorEnigma, Perifericos, RAMMemory
from enigma64.runtime import (
    ERR_CHOQUE,
    SIMBOLO_ESTADO_HEAP,
    leer_bloques_heap,
    leer_estado_heap,
    modulo_rt_gc,
    modulo_rt_heap,
    verificar_invariantes,
)
from enigma64.runtime.modelo_gc import BloqueInstantanea, verificar_recoleccion
from enigma64.ui import servicio
from spl.__main__ import main as spl_cli_main
from spl.compilador import CompiladorSPL
from spl.compilador.generador import SIMBOLO_DISPLAY, ensamblar_programa_completo
from spl.compilador.rt_errores import MENSAJES_ERROR_RUNTIME
from spl.pipeline import (
    DIR_PROGRAMAS_PROYECTO,
    PROGRAMAS_PROYECTO_RTE,
    OrquestadorSPL,
)


# ---------------------------------------------------------------------------
# Escenario 1: Quicksort anidado (enlaces vs display)
# ---------------------------------------------------------------------------

class TestEscenario1QuicksortAnidado:
    def test_enlaces_y_display_ordenan_y_muestran_diferencia_de_costo(self):
        orq = OrquestadorSPL()
        res_enlaces = orq.ejecutar_escenario_rte(1, modo_acceso="enlaces")
        res_display = orq.ejecutar_escenario_rte(1, modo_acceso="display")

        assert res_enlaces.exito and res_display.exito
        assert res_enlaces.ejecucion is not None and res_display.ejecucion is not None
        assert res_enlaces.ejecucion.valor_retorno == 119
        assert res_display.ejecucion.valor_retorno == 119
        assert res_enlaces.ejecucion.salida_mmio == ""
        assert res_display.ejecucion.salida_mmio == ""

        # En modo display existe el símbolo DISPLAY; el número de instrucciones
        # difiere según el balance entre llamadas frecuentes (exchange/partition)
        # y profundidad de anidamiento (Aho §7.3.6).
        assert SIMBOLO_DISPLAY in res_display.compilacion.enlace.simbolos
        assert SIMBOLO_DISPLAY not in res_enlaces.compilacion.enlace.simbolos
        assert res_display.ejecucion.instrucciones_ejecutadas != res_enlaces.ejecucion.instrucciones_ejecutadas


# ---------------------------------------------------------------------------
# Escenario 2: Fragmentación del montículo (first-fit vs best-fit)
# ---------------------------------------------------------------------------

class TestEscenario2FragmentacionFit:
    def test_first_fit_vs_best_fit_producen_layouts_distintos_e_invariantes_ok(self):
        orq = OrquestadorSPL()
        res_ff = orq.ejecutar_escenario_rte(2, politica_heap="first-fit")
        res_bf = orq.ejecutar_escenario_rte(2, politica_heap="best-fit")

        assert res_ff.exito and res_bf.exito
        assert res_ff.ejecucion.valor_retorno == 410
        assert res_bf.ejecucion.valor_retorno == 410
        assert res_ff.ejecucion.salida_mmio == ""
        assert res_bf.ejecucion.salida_mmio == ""

        ins_ff = servicio.inspeccionar_rte(res_ff.ejecucion, politica_heap="first-fit")
        ins_bf = servicio.inspeccionar_rte(res_bf.ejecucion, politica_heap="best-fit")

        assert ins_ff.heap_activo and ins_bf.heap_activo
        assert ins_ff.invariantes_heap == []
        assert ins_bf.invariantes_heap == []

        # En best-fit, F(64B) cabe exactamente en C(64B) y G(128B) reutiliza A(128B),
        # generando menos fragmentos libres que first-fit (que parte A en dos y crece al final).
        libres_ff = sum(1 for b in ins_ff.bloques_heap if not b.ocupado)
        libres_bf = sum(1 for b in ins_bf.bloques_heap if not b.ocupado)
        assert libres_bf < libres_ff
        assert len(ins_bf.bloques_heap) < len(ins_ff.bloques_heap)


# ---------------------------------------------------------------------------
# Escenario 3: Basura con ciclos y GC tricolor marcar-y-barrer
# ---------------------------------------------------------------------------

class TestEscenario3BasuraCiclosGC:
    @pytest.mark.parametrize("politica", ["first-fit", "best-fit"])
    def test_ciclo_tres_nodos_reclamado_y_raiz_sobrevive(self, politica):
        orq = OrquestadorSPL()
        res = orq.ejecutar_escenario_rte(3, politica_heap=politica)

        assert res.exito
        ej = res.ejecucion
        assert ej.valor_retorno == 42
        assert ej.salida_mmio == ""

        simbolos = res.compilacion.enlace.simbolos
        est = leer_estado_heap(ej.ram, simbolos[SIMBOLO_ESTADO_HEAP])
        bloques = leer_bloques_heap(ej.ram, simbolos[SIMBOLO_ESTADO_HEAP])
        assert verificar_invariantes(bloques, est["base"], est["fin"]) == []

        # Se reservaron 4 nodos (raiz + A, B, C), sobrevivió solo raiz (16 B útiles)
        assert est["n_alloc"] == 4
        assert est["bytes_ocupados"] == 16
        ocupados = [b for b in bloques if b.ocupado]
        assert len(ocupados) == 1
        assert ocupados[0].nombre_color == "negro"

        # Metadatos del GC: 3 bloques reclamados, 48 bytes útiles liberados
        dir_meta = simbolos["RTG_META"]
        assert ej.ram.mem_read(dir_meta + 64, 8)[0] == 3
        assert ej.ram.mem_read(dir_meta + 72, 8)[0] == 48

        # Contrastar con el modelo de referencia Python (modelo_gc.py)
        raiz_hdr = ocupados[0].hdr
        inst = [
            BloqueInstantanea(raiz_hdr, 16, True, (42, 0)),
            BloqueInstantanea(raiz_hdr + 48, 16, True, (10, raiz_hdr + 96 + 24)),
            BloqueInstantanea(raiz_hdr + 96, 16, True, (20, raiz_hdr + 144 + 24)),
            BloqueInstantanea(raiz_hdr + 144, 16, True, (30, raiz_hdr + 48 + 24)),
        ]
        esperado = verificar_recoleccion(inst, (raiz_hdr + 24,))
        assert esperado.supervivientes == {raiz_hdr}
        assert len(esperado.reclamables) == 3

    def test_gc_automatico_al_agotarse_heap_con_ciclo(self):
        fuente = """\
struct BloqueCiclico {
    ref BloqueCiclico sig;
    int carga[600];
};
void fabricar_basura_ciclica() {
    ref BloqueCiclico a = new BloqueCiclico;
    ref BloqueCiclico b = new BloqueCiclico;
    ref BloqueCiclico c = new BloqueCiclico;
    a->sig = b;
    b->sig = c;
    c->sig = a;
}
int limpiar(int p1, int p2, int p3, int p4) {
    return p1 + p2 + p3 + p4;
}
int main() {
    fabricar_basura_ciclica();
    limpiar(1, 2, 3, 4);
    ref BloqueCiclico nuevo = new BloqueCiclico;
    nuevo->carga[0] = 77;
    return nuevo->carga[0];
}
"""
        comp = CompiladorSPL(tam_heap=16384).compilar_texto(fuente)
        assert comp.ok, [str(e) for e in comp.errores]
        ej = CompiladorSPL(tam_heap=16384).ejecutar(comp)
        assert ej.detenido
        assert ej.salida_mmio == ""
        assert ej.valor_retorno == 77
        est = leer_estado_heap(ej.ram, comp.enlace.simbolos[SIMBOLO_ESTADO_HEAP])
        assert est["n_gc"] >= 1


# ---------------------------------------------------------------------------
# Escenario 4: Los 5 errores en tiempo de ejecución con línea por MMIO
# ---------------------------------------------------------------------------

class TestEscenario4ErroresRuntimeMMIO:
    @pytest.mark.parametrize(
        "definiciones, fragmento_esperado",
        [
            (None, "puntero nulo"),
            ({"ERR_DOUBLE_FREE": "1"}, "doble liberacion"),
            ({"ERR_RECURSION": "1"}, "recursion infinita"),
            ({"ERR_OOM": "1"}, "memoria agotada"),
        ],
    )
    def test_cuatro_errores_spl_por_mmio_con_linea(self, definiciones, fragmento_esperado):
        orq = OrquestadorSPL()
        res = orq.ejecutar_escenario_rte(4, definiciones=definiciones)
        assert res.exito
        assert res.ejecucion is not None
        assert res.ejecucion.detenido
        assert "ERROR[L" in res.ejecucion.salida_mmio
        assert fragmento_esperado in res.ejecucion.salida_mmio

    def test_quinto_error_choque_pila_monticulo_por_mmio(self):
        """Verifica que RT_CHECK_STACK detecta choque pila-montículo con línea por MMIO."""
        codigo = "\n".join([
            "SPL_INICIO:",
            "    ADDI SP, R0, 1",
            "    SHL SP, SP, 16",
            "    ADDI SP, SP, -4096",
            "    SHL SP, SP, 16",
            "    ADD BP, SP, R0",
            "    LA R1, HEAP_TST",
            "    ADDI R2, R0, 4096",
            "    ADDI R3, R0, 0",
            "    ADD R4, R1, R2",
            "    CALL RT_HEAP_INIT",
            "    ADDI R1, R0, 64",
            "    ADDI R2, R0, 10",
            "    CALL RT_ALLOC",
            "    LA R1, HEAP_TST",     # SP <= tope del montículo -> choque pila-montículo
            "    ADDI R2, R0, 14",     # línea 14
            "    CALL RT_CHECK_STACK",
            "    HLT",
            ".bss HEAP_TST, 4096",
        ]) + "\n"
        ens = ensamblar_programa_completo(
            codigo, modulos_runtime_extra=[modulo_rt_heap(), modulo_rt_gc()]
        )
        ram, banco, perif = RAMMemory(), BancoRegistros(), Perifericos()
        cpu = CPU(ram=ram, banco=banco, perifericos=perif)
        CargadorEnigma(ram=ram, banco=banco, cpu=cpu).cargar_binario(
            ens.enlace.binario, direccion_destino=ens.direccion_base, configurar_cpu=True
        )
        pasos = 0
        while not cpu.detenido and pasos < 100_000:
            cpu.paso_instruccion()
            pasos += 1
        assert cpu.detenido
        esperado = f"ERROR[L14]: {MENSAJES_ERROR_RUNTIME[ERR_CHOQUE]}"
        assert perif.pantalla.obtener_texto().strip() == esperado


# ---------------------------------------------------------------------------
# Regresión: 5 programas del Taller # 02 con la pila en 0xF0000000
# ---------------------------------------------------------------------------

class TestRegresionTaller02EnRTE:
    def test_cinco_programas_taller02_sin_regresiones(self):
        orq = OrquestadorSPL()
        resultados = orq.ejecutar_todos_programas_taller02(paso_a_paso=False)
        assert len(resultados) == 5
        for res in resultados:
            assert res.exito, f"Falló {res.nombre}: {res.compilacion.errores}"
            assert res.ejecucion is not None
            assert res.ejecucion.detenido
            assert res.ejecucion.salida_mmio == ""


# ---------------------------------------------------------------------------
# Integración CLI y GUI Noctua (VistaRTE)
# ---------------------------------------------------------------------------

class TestIntegracionCLIyGUIRTE:
    def test_cuatro_archivos_escenarios_existen_y_cli_funciona(self, capsys):
        assert len(PROGRAMAS_PROYECTO_RTE) == 4
        for _, archivo, _ in PROGRAMAS_PROYECTO_RTE:
            assert (DIR_PROGRAMAS_PROYECTO / archivo).is_file()
        assert len(servicio.ejemplos_rte()) == 4

        rc = spl_cli_main(["--rte", "1", "--modo-acceso", "display"])
        assert rc == 0
        out = capsys.readouterr().out
        assert "119" in out

    def test_servicio_inspeccionar_rte_pila_heap_y_mmio(self):
        ruta_esc3 = DIR_PROGRAMAS_PROYECTO / "esc3_basura_ciclos_gc.spl"
        pipe = servicio.compilar(ruta_esc3.read_text(encoding="utf-8"), ruta=ruta_esc3)
        assert pipe.ok
        ej = servicio.ejecutar(pipe)
        resumen = servicio.inspeccionar_rte(ej, politica_heap="first-fit")
        assert resumen.heap_activo
        assert resumen.invariantes_heap == []
        assert resumen.conteo_colores["negro"] == 1
        assert resumen.salida_mmio == ""

        ruta_esc4 = DIR_PROGRAMAS_PROYECTO / "esc4_errores_runtime.spl"
        pipe4 = servicio.compilar(ruta_esc4.read_text(encoding="utf-8"), ruta=ruta_esc4)
        ej4 = servicio.ejecutar(pipe4)
        resumen4 = servicio.inspeccionar_rte(ej4)
        assert "puntero nulo" in resumen4.salida_mmio

    def test_ventana_noctua_ejecuta_escenario_rte(self):
        tk = pytest.importorskip("tkinter")
        from enigma64.ui.ventana import VentanaEnigma

        try:
            v = VentanaEnigma()
        except tk.TclError as exc:
            pytest.skip(f"Tk no disponible: {exc}")
        try:
            v.withdraw()
            v.elegir_ejemplo("esc3_basura_ciclos_gc.spl")
            assert v.compilar().ok
            v.rte.ejecutar.invoke()
            assert v.cuaderno.select() == str(v.rte)
            assert len(v.rte.tabla_heap.filas()) >= 1
            assert "GC[" in v.rte.resumen.cget("text")
        finally:
            v.destroy()
