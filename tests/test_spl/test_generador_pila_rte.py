"""
Generador SPL v3 — pila, funciones anidadas y enlaces de acceso (Integrante 3, proyecto RTE).

Contratos del plan que se prueban:
  - Pila: SP inicial 0xF0000000 (STACK_END de enigma64/cargador.py), primer dato en 0xEFFFFFF8.
  - Marco: [BP+0] BP anterior, [BP+8] retorno, [BP+16] enlace de acceso, [BP+24] 5.º arg en adelante.
  - Emisión diferida: cada función anidada se emite tras el epílogo de su padre.
  - Enlaces de acceso (Aho Fig. 7.11): caso 1 hija directa, caso 2 misma profundidad, caso 3 subir k.
  - Modo 'display' (--modo-acceso display): DISPLAY[d] en la zona estática, guardado en [BP+16].
  - RT_CHECK_STACK(R1 = SP, R2 = línea) en cada prólogo cuando se enlaza el runtime.
Cada programa se compila, se enlaza y corre en la CPU Enigma-64 hasta HLT.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from enigma64 import CPU, BancoRegistros, CargadorEnigma, RAMMemory
from enigma64.cargador import STACK_END
from enigma64.ensamblador import ensamblar_modulo
from enigma64.fpu import modulo_fpu
from spl.compilador import CompiladorSPL
from spl.compilador.generador import (
    DIRECCION_PILA_INICIAL,
    MODOS_ACCESO,
    OFFSET_ENLACE_ACCESO,
    RUTINA_CHECK_STACK,
    GeneradorCodigoSPL,
    generar_programa_completo,
)
from spl.enlazador import EnlazadorEnigma

RAIZ = Path(__file__).resolve().parent.parent.parent
PROGRAMAS_TALLER02 = sorted((RAIZ / "spl" / "compilador" / "programas_taller02").glob("*.spl"))
RETORNOS_TALLER02 = {
    "prog1_euclides": 21,
    "prog2_newton_ieee754": 5.0,
    "prog3_vectores_busqueda": 4,
    "prog4_matrices_2d": 41,
    "prog5_tda_registros": 40.5,
}

# Aho, Fig. 7.11 (d): con estos datos la cadena sort -> quicksort(1,9) -> quicksort(1,3) ->
# partition(1,3) -> exchange(1,3) ocurre tal cual (a[1..9], como en el libro).
# partition (profundidad 3) usa 'a' y 'pivote' de sort (profundidad 1) y llama a exchange (2).
QUICKSORT_ANIDADO = """\
void sort(int a[], int n) {
    int pivote = 0;

    void exchange(int i, int j) {
        int t = a[i];
        a[i] = a[j];
        a[j] = t;
    }

    void quicksort(int m, int n_qs) {
        int i = m;

        int partition(int y, int z) {
            int v = a[z];
            int k = y - 1;
            int j;
            for (j = y; j < z; j++) {
                if (a[j] <= v) {
                    k++;
                    exchange(k, j);
                }
            }
            exchange(k + 1, z);
            pivote = k + 1;
            return k + 1;
        }

        if (n_qs > m) {
            i = partition(m, n_qs);
            quicksort(m, i - 1);
            quicksort(i + 1, n_qs);
        }
    }

    quicksort(1, n);
}

int main() {
    int a[10] = {0, 2, 3, 7, 6, 9, 8, 5, 1, 4};
    int ok = 1;
    int i;
    sort(a, 9);
    for (i = 1; i < 9; i++) {
        if (a[i] > a[i + 1]) {
            ok = 0;
        }
    }
    return ok * 100 + a[1] * 10 + a[9];
}
"""

# Argumentos 5.º y 6.º de una anidada ([BP+24], [BP+32]) junto con el parámetro de la contenedora.
SEIS_ARGUMENTOS = """\
int f(int x) {
    int g(int a, int b, int c, int d, int e, int h) {
        return a + b + c + d + e * 10 + h * 100 + x;
    }
    return g(1, 2, 3, 4, 5, 6);
}
int main() { return f(100); }
"""

# Anidada recursiva que escribe una local de su contenedora.
RECURSION_ANIDADA = """\
int suma_hasta(int n) {
    int total = 0;
    void acumular(int k) {
        if (k > 0) {
            total = total + k;
            acumular(k - 1);
        }
    }
    acumular(n);
    return total;
}
int main() { return suma_hasta(10); }
"""


def _compilar(fuente: str, modo: str = "enlaces"):
    comp = CompiladorSPL(modo_acceso=modo).compilar_texto(fuente)
    assert comp.ok, [str(e) for e in comp.errores]
    return comp


def _correr(fuente: str, modo: str = "enlaces", paso_a_paso: bool = False):
    c = CompiladorSPL(modo_acceso=modo)
    comp = c.compilar_texto(fuente)
    assert comp.ok, [str(e) for e in comp.errores]
    ej = c.ejecutar(comp, paso_a_paso=paso_a_paso)
    assert ej.detenido
    return comp, ej


def _palabra(ram: RAMMemory, direccion: int) -> int:
    return ram.mem_read(direccion, 8)[0]


def _lineas_codigo(asm: str):
    """Instrucciones sin comentarios ni sangría, en orden."""
    return [l.split(";")[0].strip() for l in asm.splitlines() if l.split(";")[0].strip()]


def _sin_verificacion_de_pila(codigo):
    """
    Quita de cada prólogo el trío ADD R1, SP, R0 · ADDI R2, R0, <línea> · CALL RT_CHECK_STACK.
    Con el runtime de enigma64/runtime/ enlazado (Integrante 5) la verificación va activa en
    todo programa; las pruebas de forma del marco miran el resto del prólogo.
    """
    salida = []
    for linea in codigo:
        if linea == f"CALL {RUTINA_CHECK_STACK}":
            assert salida[-2:-1] == ["ADD R1, SP, R0"] and salida[-1].startswith("ADDI R2, R0, ")
            del salida[-2:]
            continue
        salida.append(linea)
    return salida


# --------------------------------------------------------------------------------------
# Pila 0xF0000000 y contrato del marco
# --------------------------------------------------------------------------------------

class TestPilaYMarco:
    def test_la_pila_del_compilador_es_stack_end_del_cargador(self):
        assert DIRECCION_PILA_INICIAL == STACK_END == 0xF0000000
        assert OFFSET_ENLACE_ACCESO == 16

    @pytest.mark.parametrize("modo", MODOS_ACCESO)
    def test_primer_dato_en_0xEFFFFFF8_y_pila_balanceada(self, modo):
        comp, ej = _correr("int main() { int a = 5; return a + 1; }", modo, paso_a_paso=True)
        assert ej.valor_retorno == 6
        inicio = next(i for i, p in enumerate(ej.traza) if p.instruccion.startswith("ADD BP, SP, R0"))
        pila = [p.registros["SP"] for p in ej.traza[inicio:]]
        assert pila[0] == 0xF0000000                                  # SP inicial = STACK_END
        assert next(sp for sp in pila if sp != 0xF0000000) == 0xEFFFFFF8   # primer dato apilado
        # marco de main (ENTER 8); si el runtime está enlazado, RT_CHECK_STACK usa además
        # 24 B por debajo del marco: su dirección de retorno y el respaldo de R3 y R4
        extra = 24 if RUTINA_CHECK_STACK in comp.rutinas_runtime else 0
        assert min(pila) == 0xEFFFFFE8 - 8 - extra
        assert ej.registros_finales["R6"] == 0xF0000000

    @pytest.mark.parametrize("modo", MODOS_ACCESO)
    def test_marco_de_main_bp_retorno_y_enlace(self, modo):
        comp, ej = _correr("int main() { return 7; }", modo, paso_a_paso=True)
        bp_main = next(p.registros["BP"] for p in ej.traza if p.instruccion.startswith("ENTER"))
        assert bp_main == 0xEFFFFFE8
        retorno = next(p.pc for p in ej.traza if p.instruccion.startswith("ADDI SP, SP, 8")
                       or p.instruccion.startswith("ADDI SP, SP, 0x0008"))
        assert _palabra(ej.ram, bp_main + 0) == 0xF0000000      # [BP+0]  BP anterior (enlace de control)
        assert _palabra(ej.ram, bp_main + 8) == retorno         # [BP+8]  dirección de retorno
        assert _palabra(ej.ram, bp_main + 16) == 0              # [BP+16] enlace (o DISPLAY[1]) = 0

    @pytest.mark.parametrize("modo", MODOS_ACCESO)
    def test_argumentos_5_y_6_en_bp_24_y_bp_32_de_una_anidada(self, modo):
        comp, ej = _correr(SEIS_ARGUMENTOS, modo)
        assert ej.valor_retorno == 1 + 2 + 3 + 4 + 50 + 600 + 100
        asm = comp.asm_usuario
        assert "[BP + 24]" in asm and "[BP + 32]" in asm
        # el llamador libera 2 argumentos de pila + el enlace de acceso
        assert "ADDI SP, SP, 0x0018" in asm


# --------------------------------------------------------------------------------------
# Funciones anidadas: emisión diferida y los 3 casos de enlace de acceso
# --------------------------------------------------------------------------------------

class TestEnlacesDeAcceso:
    def setup_method(self):
        self.asm = _compilar(QUICKSORT_ANIDADO).asm_usuario
        self.codigo = _sin_verificacion_de_pila(_lineas_codigo(self.asm))

    def _antes_del_call(self, etiqueta: str, n: int):
        """Las n instrucciones previas a cada CALL etiqueta (las que preparan [BP+16])."""
        return [tuple(self.codigo[i - n:i]) for i, l in enumerate(self.codigo) if l == f"CALL {etiqueta}"]

    def test_emision_diferida_cada_anidada_tras_el_epilogo_de_su_padre(self):
        etiquetas = [l.split(":")[0] for l in self.asm.splitlines()
                     if l.startswith("FN_") or l.startswith("L_RET_")]
        assert etiquetas == [
            "FN_sort", "L_RET_SORT_0",
            "FN_sort__exchange", "L_RET_SORT__EXCHANGE_0",
            "FN_sort__quicksort", "L_RET_SORT__QUICKSORT_0",
            "FN_sort__quicksort__partition", "L_RET_SORT__QUICKSORT__PARTITION_0",
            "FN_main", "L_RET_MAIN_0",
        ]

    def test_primer_nivel_apila_enlace_nulo(self):
        assert self._antes_del_call("FN_main", 1) == [("PUSH R0",)]
        assert self._antes_del_call("FN_sort", 1) == [("PUSH R0",)]

    def test_caso_1_hija_directa_apila_el_bp_del_llamador(self):
        assert self._antes_del_call("FN_sort__quicksort__partition", 1) == [("PUSH BP",)]
        # sort -> quicksort es caso 1; quicksort -> quicksort es caso 2
        assert ("PUSH BP",) in self._antes_del_call("FN_sort__quicksort", 1)

    def test_caso_2_misma_profundidad_reusa_el_enlace_del_llamador(self):
        recursivas = [c for c in self._antes_del_call("FN_sort__quicksort", 2) if c != ("POP R2", "PUSH BP")]
        assert recursivas == [("LOAD R5, [BP + 16]", "PUSH R5")] * 2

    def test_caso_3_sube_dos_enlaces_desde_partition_hasta_sort(self):
        assert self._antes_del_call("FN_sort__exchange", 3) == [
            ("LOAD R5, [BP + 16]", "LOAD R5, [R5 + 16]", "PUSH R5"),
        ] * 2

    def test_partition_lee_las_variables_de_sort_por_dos_enlaces(self):
        i = self.codigo.index("FN_sort__quicksort__partition:")
        # a[z]: 'a' es el parámetro 0 de sort, respaldado en [BP_sort - 16] (sort tiene 8 B de locales)
        assert self.codigo[i + 4:i + 7] == ["LOAD R5, [BP + 16]", "LOAD R5, [R5 + 16]", "LOAD R5, [R5 - 16]"]
        # pivote = k + 1: la local de sort se escribe en [BP_sort - 8]
        j = self.codigo.index("STORE R5, [R3 - 8]")
        assert self.codigo[j - 2:j] == ["LOAD R3, [BP + 16]", "LOAD R3, [R3 + 16]"]
        assert "DISPLAY" not in self.asm

    def test_cada_llamada_libera_el_enlace_al_volver(self):
        for i, linea in enumerate(self.codigo):
            if linea.startswith("CALL FN_"):
                assert self.codigo[i + 1] == "ADDI SP, SP, 0x0008"


class TestEjecucionAnidada:
    @pytest.mark.parametrize("modo", MODOS_ACCESO)
    def test_quicksort_anidado_de_aho_ordena_en_ram(self, modo):
        comp, ej = _correr(QUICKSORT_ANIDADO, modo)
        assert ej.valor_retorno == 100 + 1 * 10 + 9        # ordenado, min 1, max 9
        assert ej.registros_finales["R6"] == 0xF0000000

    @pytest.mark.parametrize("modo", MODOS_ACCESO)
    def test_anidada_recursiva_escribe_la_local_de_su_contenedora(self, modo):
        comp, ej = _correr(RECURSION_ANIDADA, modo)
        assert ej.valor_retorno == 55

    @pytest.mark.parametrize("ruta", PROGRAMAS_TALLER02, ids=lambda r: r.stem)
    @pytest.mark.parametrize("modo", MODOS_ACCESO)
    def test_regresion_taller02_en_ambos_modos(self, ruta, modo):
        c = CompiladorSPL(modo_acceso=modo)
        comp = c.compilar_archivo(ruta)
        assert comp.ok, [str(e) for e in comp.errores]
        assert c.ejecutar(comp).valor_retorno == RETORNOS_TALLER02[ruta.stem]


class TestFigura711d:
    """
    Se detiene la CPU en el epílogo de exchange(1,3) y se recorre la pila real por los
    enlaces de control ([BP+0]): exchange, partition(1,3), quicksort(1,3), quicksort(1,9),
    sort, main. Lo que cada marco guarda en [BP+16] es la Fig. 7.11 (d) de Aho.
    """

    def _detener_en_exchange_1_3(self, modo: str):
        c = CompiladorSPL(modo_acceso=modo)
        comp = c.compilar_texto(QUICKSORT_ANIDADO)
        assert comp.ok, [str(e) for e in comp.errores]
        ram, banco = RAMMemory(), BancoRegistros()
        cpu = CPU(ram=ram, banco=banco)
        CargadorEnigma(ram=ram, banco=banco, cpu=cpu).cargar_binario(
            comp.binario_e64, direccion_destino=comp.direccion_base, configurar_cpu=True)
        lineas = comp.asm_completo.splitlines()
        n_epilogo = next(i for i, l in enumerate(lineas, 1) if l.startswith("L_RET_SORT__EXCHANGE_0:"))
        epilogo = min((l, d) for d, l in comp.mapa_pc.items() if l > n_epilogo)[1]
        # exchange tiene la local t: i en [BP-16] y j en [BP-24] (respaldo de R1, R2)
        while not (banco.pc == epilogo and _palabra(ram, banco.leer(7) - 16) == 1
                   and _palabra(ram, banco.leer(7) - 24) == 3):
            cpu.paso_instruccion()
            assert not cpu.detenido
        marcos, bp = [], banco.leer(7)
        while bp != STACK_END:
            marcos.append(bp)
            bp = _palabra(ram, bp)                     # [BP+0]: enlace de control
        assert len(marcos) == 6
        # foto de la pila y del DISPLAY en este instante; luego el programa sigue hasta HLT
        display = comp.enlace.simbolos.get("DISPLAY", 0)
        direcciones = list(range(banco.leer(6), STACK_END, 8)) + [display + 8 * d for d in range(4)]
        foto = {d: _palabra(ram, d) for d in direcciones}
        cpu.ejecutar(max_ciclos=200_000)
        assert cpu.detenido and banco.leer(5) == 119
        return foto, display, marcos

    @pytest.mark.parametrize("modo", MODOS_ACCESO)
    def test_la_cadena_de_activacion_es_la_de_la_figura(self, modo):
        foto, _, (exchange, partition, qs13, qs19, sort, main) = self._detener_en_exchange_1_3(modo)
        # quicksort tiene la local i (m en [BP-16], n en [BP-24]); partition, v k j (y en [BP-32], z en [BP-40])
        assert [foto[qs19 - 16], foto[qs19 - 24]] == [1, 9]
        assert [foto[qs13 - 16], foto[qs13 - 24]] == [1, 3]
        assert [foto[partition - 32], foto[partition - 40]] == [1, 3]
        assert main == 0xEFFFFFE8

    def test_enlaces_de_acceso_de_la_figura_711d(self):
        foto, _, (exchange, partition, qs13, qs19, sort, main) = self._detener_en_exchange_1_3("enlaces")
        enlace = {bp: foto[bp + 16] for bp in (exchange, partition, qs13, qs19, sort, main)}
        assert enlace[exchange] == sort        # caso 3: partition subió 2 enlaces
        assert enlace[partition] == qs13       # caso 1: hija directa de quicksort(1,3)
        assert enlace[qs13] == sort            # caso 2: quicksort -> quicksort
        assert enlace[qs19] == sort            # caso 1: hija directa de sort
        assert enlace[sort] == enlace[main] == 0

    def test_display_de_la_misma_activacion(self):
        foto, display, (exchange, partition, qs13, qs19, sort, main) = self._detener_en_exchange_1_3("display")
        assert [foto[display + 8 * d] for d in (1, 2, 3)] == [sort, exchange, partition]
        guardado = {bp: foto[bp + 16] for bp in (exchange, partition, qs13, qs19, sort, main)}
        assert guardado[exchange] == qs13      # DISPLAY[2] que exchange restaura al volver
        assert guardado[qs13] == qs19          # DISPLAY[2] que quicksort(1,3) restaura
        assert guardado[partition] == 0        # partition(1,9) ya había restaurado DISPLAY[3]
        assert guardado[sort] == main          # main (profundidad 1) fijó DISPLAY[1] antes de llamar a sort
        assert guardado[qs19] == guardado[main] == 0


# --------------------------------------------------------------------------------------
# Modo display
# --------------------------------------------------------------------------------------

class TestModoDisplay:
    def setup_method(self):
        self.asm = _compilar(QUICKSORT_ANIDADO, "display").asm_usuario
        self.codigo = _sin_verificacion_de_pila(_lineas_codigo(self.asm))

    def test_display_en_la_zona_estatica_con_una_entrada_por_profundidad(self):
        assert ".bss DISPLAY, 32" in self.codigo     # profundidades 0..3

    def test_prologo_fija_y_epilogo_restaura_display(self):
        i = self.codigo.index("FN_sort__quicksort__partition:")
        assert self.codigo[i + 4:i + 6] == ["LA R5, DISPLAY+24", "STORE BP, [R5 + 0]"]
        j = self.codigo.index("L_RET_SORT__QUICKSORT__PARTITION_0:")
        assert self.codigo[j + 1:j + 6] == [
            "LOAD R4, [BP + 16]", "LA R3, DISPLAY+24", "STORE R4, [R3 + 0]", "LEAVE", "RET",
        ]

    def test_llamador_apila_el_display_vigente_del_llamado(self):
        i = self.codigo.index("CALL FN_sort__exchange")
        assert self.codigo[i - 3:i] == ["LA R5, DISPLAY+16", "LOAD R5, [R5 + 0]", "PUSH R5"]

    def test_variable_de_sort_se_lee_con_display_1(self):
        i = self.codigo.index("FN_sort__quicksort__partition:")
        assert self.codigo[i + 6:i + 9] == ["LA R5, DISPLAY+8", "LOAD R5, [R5 + 0]", "LOAD R5, [R5 - 16]"]
        j = self.codigo.index("STORE R5, [R3 - 8]")
        assert self.codigo[j - 2:j] == ["LA R3, DISPLAY+8", "LOAD R3, [R3 + 0]"]
        assert "LOAD R5, [R5 + 16]" not in self.codigo and "LOAD R3, [R3 + 16]" not in self.codigo

    def test_sin_anidadas_display_tiene_solo_el_primer_nivel(self):
        asm = _compilar("int main() { return 1; }", "display").asm_usuario
        assert ".bss DISPLAY, 16" in _lineas_codigo(asm)

    def test_modo_invalido_es_error(self):
        with pytest.raises(ValueError):
            CompiladorSPL(modo_acceso="estatico")
        with pytest.raises(ValueError):
            GeneradorCodigoSPL(modo_acceso="estatico")


# --------------------------------------------------------------------------------------
# RT_CHECK_STACK en cada prólogo (lo activa quien enlaza el runtime)
# --------------------------------------------------------------------------------------

# Sustituto del runtime: guarda el último SP, la última línea y cuántas veces se llamó, y
# borra R1..R5 antes de volver (contrato: la rutina puede usarlos; conserva SP, BP y la pila).
RT_CHECK_STACK_PRUEBA = f"""\
{RUTINA_CHECK_STACK}:
    LA R3, RT_ESTADO+0
    STORE R1, [R3 + 0]
    STORE R2, [R3 + 8]
    LOAD R4, [R3 + 16]
    ADDI R4, R4, 1
    STORE R4, [R3 + 16]
    ADD R1, R0, R0
    ADD R2, R0, R0
    ADD R3, R0, R0
    ADD R4, R0, R0
    ADD R5, R0, R0
    RET
.bss RT_ESTADO, 24
"""

FACTORIAL = """\
int fact(int n) {
    if (n <= 1) {
        return 1;
    }
    return n * fact(n - 1);
}
int main() {
    return fact(5);
}
"""


def _generar_con_verificacion(fuente: str, modo: str = "enlaces"):
    comp = _compilar(fuente, modo)
    asm, fpu = generar_programa_completo(comp.ast, comp.resultado_semantico, comp.tablas_lexicas,
                                         modo_acceso=modo, verificar_pila=True)
    return comp, asm, fpu


def _enlazar_y_correr(asm: str, fpu):
    modulos = [ensamblar_modulo(asm, "programa"),
               ensamblar_modulo(RT_CHECK_STACK_PRUEBA, "rt_prueba", exportar=(RUTINA_CHECK_STACK,), entrada=None)]
    if fpu:
        modulos.append(modulo_fpu())
    enlace = EnlazadorEnigma(modulos).enlazar(0x00200000)
    ram, banco = RAMMemory(), BancoRegistros()
    cpu = CPU(ram=ram, banco=banco)
    CargadorEnigma(ram=ram, banco=banco, cpu=cpu).cargar_binario(enlace.binario)
    cpu.ejecutar(max_ciclos=2_000_000)
    assert cpu.detenido
    estado = enlace.simbolos["RT_ESTADO"]
    return banco, [_palabra(ram, estado + 8 * i) for i in range(3)]


class TestVerificacionDePila:
    def test_por_omision_el_generador_no_la_emite(self):
        # verificar_pila=False por omisión en el generador; CompiladorSPL la activa solo si
        # enlaza un módulo que define RT_CHECK_STACK (prueba siguiente).
        comp = _compilar(FACTORIAL)
        asm, _ = generar_programa_completo(comp.ast, comp.resultado_semantico, comp.tablas_lexicas)
        assert RUTINA_CHECK_STACK not in asm

    def test_activa_si_y_solo_si_el_compilador_enlaza_quien_la_define(self):
        # Salvaguarda para quien enlace el runtime en compilador.py (Integrante 4): mientras
        # ningún módulo enlazado defina RT_CHECK_STACK, la llamada va apagada y todo programa
        # enlaza; en cuanto se enlace el runtime, hay que pasar verificar_pila=True.
        comp = _compilar(FACTORIAL)
        definida = any(s.nombre == RUTINA_CHECK_STACK
                       for m in comp.ensamblado.modulos for s in m.exportaciones)
        assert (f"CALL {RUTINA_CHECK_STACK}" in comp.asm_usuario) == definida, (
            "se enlaza un modulo que define RT_CHECK_STACK: pase verificar_pila=True a "
            "generar_programa_completo en compilador.py")

    def test_cada_prologo_pasa_sp_y_linea(self):
        comp, asm, _ = _generar_con_verificacion(FACTORIAL)
        codigo = _lineas_codigo(asm)
        for etiqueta in ("FN_fact:", "FN_main:"):
            i = codigo.index(etiqueta)
            fin = codigo.index(f"CALL {RUTINA_CHECK_STACK}", i)
            assert codigo[i + 1].startswith("ENTER")
            assert "ADD R1, SP, R0" in codigo[i + 2:fin]
            assert any(l.startswith("ADDI R2, R0, ") for l in codigo[i + 2:fin])
        assert codigo.count(f"CALL {RUTINA_CHECK_STACK}") == 2

    def test_enlazada_con_un_runtime_recibe_sp_linea_y_una_llamada_por_activacion(self):
        comp, asm, fpu = _generar_con_verificacion(FACTORIAL)
        banco, (ultimo_sp, ultima_linea, llamadas) = _enlazar_y_correr(asm, fpu)
        assert banco.leer(5) == 120
        assert llamadas == 1 + 5                 # main + fact(5..1)
        linea_fact = next(f.linea for f in comp.ast.funciones() if f.nombre == "fact")
        assert ultima_linea == linea_fact
        # fact(1): 5 marcos de fact (enlace + retorno + BP + 1 parametro = 32 B) bajo el de main
        sp_main = 0xEFFFFFE8
        assert ultimo_sp == sp_main - 5 * 32

    @pytest.mark.parametrize("modo", MODOS_ACCESO)
    def test_no_cambia_el_resultado_de_un_programa_anidado(self, modo):
        comp, asm, fpu = _generar_con_verificacion(QUICKSORT_ANIDADO, modo)
        banco, (_, _, llamadas) = _enlazar_y_correr(asm, fpu)
        assert banco.leer(5) == 119 and llamadas > 5


# --------------------------------------------------------------------------------------
# CLI del compilador
# --------------------------------------------------------------------------------------

def test_cli_modo_acceso_display(tmp_path):
    fuente = tmp_path / "anidado.spl"
    fuente.write_text(RECURSION_ANIDADA, encoding="utf-8")
    res = subprocess.run(
        [sys.executable, "-m", "spl.compilador", str(fuente), "--modo-acceso", "display", "--ejecutar"],
        capture_output=True, text=True, cwd=str(RAIZ),
    )
    assert res.returncode == 0, res.stderr
    assert ".bss DISPLAY" in res.stdout
    assert "R5 (RV) = 0x0000000000000037 = 55  (int)" in res.stdout
