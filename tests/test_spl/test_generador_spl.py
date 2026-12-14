"""
Suite de pruebas del Generador de Código SPL - Parte 1 (expresiones, ALU y FPU IEEE 754).
Taller 02, Literales d y e - Integrante 5.

Cada prueba recorre el pipeline real:
    Lexer -> Parser LALR(1) -> AnalizadorSemantico -> GeneradorCodigoSPL
    -> ensamblador de Enigma-64 -> CPU (5 fases) -> lectura de R5 (RV)

La expresión bajo prueba se escribe como el valor de `return` de una función
cuyo tipo de retorno coincide con el de la expresión, de modo que el AST que
recibe el generador es el mismo que producirá el compilador completo.
"""

from __future__ import annotations

import math
import random
import struct
from typing import Dict, Optional, Tuple

import pytest

from enigma64.cpu import CPU, DivisionPorCero, _INSTRUCTIONS
from enigma64.memoria import RAMMemory
from enigma64.registros import BancoRegistros
from spl.compilador import AnalizadorSemantico, CompiladorParser
from spl.compilador.ast_nodos import Identificador, LiteralEntero, SentenciaReturn
from spl.compilador.generador import (
    DIRECCION_BASE_CODIGO,
    DIRECCION_PILA_INICIAL,
    MASK64,
    EmisorASM,
    ErrorGeneracion,
    GeneracionPendiente,
    GeneradorCodigoSPL,
    a_con_signo_64,
    bits_a_float,
    descomponer_constante_64,
    ensamblar_programa,
    ensamblar_programa_completo,
    float_a_bits,
    generar_programa_expresion,
)

INT64_MAX = (1 << 63) - 1
INT64_MIN = -(1 << 63)
NAN_BITS = 0x7FF8000000000000


# ---------------------------------------------------------------------------
# Utilidades de prueba
# ---------------------------------------------------------------------------

def compilar_expresion(expr: str, tipo: str, globales: str = "", locales: str = ""):
    """Devuelve (nodo de la expresión anotado, tablas léxicas, firma de la función)."""
    fuente = f"{globales}\n{tipo} probe() {{ {locales} return {expr}; }}"
    parser = CompiladorParser()
    ast, errores = parser.analizar(fuente)
    assert not parser.errores_lexicos, parser.errores_lexicos
    assert not errores, errores
    resultado = AnalizadorSemantico(tablas_lexicas=parser.tablas, exigir_main=False).analizar(ast)
    assert resultado.exito, resultado.errores
    ret = next(n for n in ast.recorrer() if isinstance(n, SentenciaReturn))
    return ret.valor, parser.tablas, resultado.tabla.funciones["probe"]


def ejecutar_asm(asm: str, memoria: Optional[Dict[object, int]] = None) -> CPU:
    ens = ensamblar_programa_completo(asm)   # modulo reubicable enlazado en 0x00200000
    ram = RAMMemory()
    banco = BancoRegistros()
    cpu = CPU(ram=ram, banco=banco)
    for i, byte in enumerate(ens.binario_usuario):
        ram.mem_write(ens.direccion_base + i, byte, 1, check_alignment=False)
    for direccion, valor in (memoria or {}).items():
        if isinstance(direccion, tuple):   # ("DATOS", desplazamiento): global del programa
            direccion = ens.direccion_datos + direccion[1]
        ram.mem_write(direccion, valor & MASK64, 8)
    cpu.banco.pc = DIRECCION_BASE_CODIGO
    cpu.ejecutar(max_ciclos=20_000_000)
    return cpu


def evaluar(
    expr: str,
    tipo: str = "int",
    globales: str = "",
    memoria: Optional[Dict[int, int]] = None,
    locales: str = "",
):
    """Compila y ejecuta expr en la CPU; devuelve el valor de R5 interpretado según tipo."""
    nodo, tablas, firma = compilar_expresion(expr, tipo, globales, locales)
    asm = generar_programa_expresion(nodo, tablas, tam_marco=firma.tam_locales)
    r5 = ejecutar_asm(asm, memoria).banco.leer(5)
    if tipo == "float":
        return bits_a_float(r5)
    return a_con_signo_64(r5)


def f64(valor: float) -> int:
    return float_a_bits(valor)


def global_(desplazamiento: int) -> Tuple[str, int]:
    """Global DATOS + desplazamiento; ejecutar_asm la resuelve con la dirección que fijó el enlazador."""
    return ("DATOS", desplazamiento)


# Tras SP = BP = DIRECCION_PILA_INICIAL (0xF0000000), ENTER deja BP en DIRECCION_PILA_INICIAL - 8
BP_MARCO = DIRECCION_PILA_INICIAL - 8


# ---------------------------------------------------------------------------
# 1. Carga de constantes de 64 bits (ADDI + SHL)
# ---------------------------------------------------------------------------

def _simular_carga(superior: int, digitos) -> int:
    r = superior & MASK64
    for d in digitos:
        r = ((r << 16) + d) & MASK64
    return r


class TestCargaConstantes:
    @pytest.mark.parametrize("valor", [
        0, 1, -1, 0x7FFF, 0x8000, -0x8000, -0x8001, 0xFFFF, 0x10000,
        0x00200000, 0x00201000, 0x7FFF8000, INT64_MAX, INT64_MIN,
        0x4004000000000000, 0xFFFF0000FFFF0000, 0x8000800080008000,
    ])
    def test_descomposicion_reconstruye_el_valor(self, valor):
        superior, digitos = descomponer_constante_64(valor)
        assert -0x8000 <= superior <= 0x7FFF
        assert all(-0x8000 <= d <= 0x7FFF for d in digitos)
        assert len(digitos) <= 3
        assert _simular_carga(superior, digitos) == valor & MASK64

    def test_descomposicion_aleatoria(self):
        rnd = random.Random(2026)
        for _ in range(2000):
            valor = rnd.getrandbits(64)
            assert _simular_carga(*descomponer_constante_64(valor)) == valor

    @pytest.mark.parametrize("valor", [
        0, 42, -1, 0x8000, 0xFFFF, 0x123456789ABCDEF0 & INT64_MAX, INT64_MAX, INT64_MIN + 1,
    ])
    def test_carga_en_cpu(self, valor):
        # El lexer no tiene literales negativos: -N es ExpresionUnaria plegada en compilación
        assert evaluar(str(valor)) == valor

    def test_constante_pequena_usa_una_sola_instruccion(self):
        gen = GeneradorCodigoSPL()
        gen.cargar_constante("R5", 100)
        assert [l.texto for l in gen.emisor.lineas] == ["ADDI R5, R0, 0x0064"]

    def test_constante_de_64_bits_usa_a_lo_sumo_7_instrucciones(self):
        gen = GeneradorCodigoSPL()
        gen.cargar_constante("R5", 0x8000800080008000)
        assert len(gen.emisor.lineas) <= 7


# ---------------------------------------------------------------------------
# 2. Expresiones enteras de 64 bits
# ---------------------------------------------------------------------------

class TestAritmeticaEntera:
    @pytest.mark.parametrize("expr, esperado", [
        ("3 + 4 * 2", 11),
        ("(3 + 4) * 2", 14),
        ("10 - 3 - 2", 5),          # asociatividad izquierda
        ("100 / 7", 14),
        ("-7 / 2", -3),             # truncado hacia cero (hardware), no -4
        ("7 / -2", -3),
        ("17 % 5", 2),
        ("-7 % 3", -1),             # signo del dividendo, como en C
        ("7 % -3", 1),
        ("2 * 3 + 4 * 5 - 6 / 2", 23),
        ("-(-5)", 5),
        ("+8", 8),
        ("9223372036854775807 + 1", INT64_MIN),   # envoltura de 64 bits
    ])
    def test_literales(self, expr, esperado):
        assert evaluar(expr) == esperado

    def test_variables_globales(self):
        globales = "int a; int b;"
        memoria = {global_(0): 20, global_(8): -6}
        assert evaluar("a * b + a / b - a % b", globales=globales, memoria=memoria) == 20 * -6 + -3 - 2

    def test_variable_local_relativa_a_bp(self):
        # x es la primera local: [BP - 8] relativo a R7/BP
        memoria = {BP_MARCO - 8: 41}
        assert evaluar("x + 1", locales="int x;", memoria=memoria) == 42

    def test_expresion_profunda_usa_la_pila(self):
        globales = "int a; int b; int c; int d;"
        memoria = {global_(0): 2, global_(8): 3, global_(16): 4, global_(24): 5}
        expr = "(a + b) * (c + d) - (a * b + c * d)"
        assert evaluar(expr, globales=globales, memoria=memoria) == 45 - 26
        nodo, tablas, _ = compilar_expresion(expr, "int", globales)
        asm = generar_programa_expresion(nodo, tablas)
        assert "PUSH R5" in asm and "POP R1" in asm

    def test_division_por_cero_llega_a_la_cpu(self):
        with pytest.raises(DivisionPorCero):
            evaluar("a / b", globales="int a; int b;", memoria={global_(0): 1, global_(8): 0})

    def test_char_y_bool_son_enteros(self):
        assert evaluar("'A' + 1") == 66
        assert evaluar("true + true") == 2

    def test_sizeof_resuelto_en_compilacion(self):
        assert evaluar("sizeof(int)") == 8
        assert evaluar("sizeof(v)", globales="int v[10];") == 80

    def test_const_global_se_lee_de_memoria(self):
        # Sin optimizaciones: una constante con nombre se lee de memoria como cualquier global
        nodo, tablas, _ = compilar_expresion("C * 2", "int", "const int C = 21;")
        asm = generar_programa_expresion(nodo, tablas)
        assert "LOAD" in asm.split("HLT")[0]
        assert evaluar("C * 2", globales="const int C = 21;", memoria={global_(0): 21}) == 42
        assert ejecutar_en_cpu(compilar_expresion_spl("C * 2", "const int C = 21;"))[0] == 42


class TestOperadoresDeBits:
    @pytest.mark.parametrize("expr, esperado", [
        ("12 & 10", 8),
        ("12 | 10", 14),
        ("12 ^ 10", 6),
        ("~0", -1),
        ("~5", -6),
        ("1 << 10", 1024),
        ("1 << 63", INT64_MIN),
        ("-16 >> 2", -4),           # ASR: conserva el signo
        ("1024 >> 3", 128),
    ])
    def test_literales(self, expr, esperado):
        assert evaluar(expr) == esperado

    @pytest.mark.parametrize("valor, n, op, esperado", [
        (1, 0, "<<", 1),
        (3, 5, "<<", 96),
        (-64, 3, ">>", -8),
        (1, 64, "<<", 1),           # cantidad & 63
        (1, 63, "<<", INT64_MIN),
    ])
    def test_desplazamiento_variable(self, valor, n, op, esperado):
        memoria = {global_(0): valor, global_(8): n}
        assert evaluar(f"a {op} n", globales="int a; int n;", memoria=memoria) == esperado


# ---------------------------------------------------------------------------
# 3. Comparaciones y lógica
# ---------------------------------------------------------------------------

PARES_ENTEROS = [
    (0, 0), (1, 2), (2, 1), (-1, 1), (1, -1), (-5, -5),
    (INT64_MIN, INT64_MAX), (INT64_MAX, INT64_MIN),   # desbordan la resta de CMP
    (INT64_MIN, 1), (INT64_MAX, -1),
]
OPERADORES_REL = {
    "==": lambda a, b: a == b, "!=": lambda a, b: a != b,
    "<": lambda a, b: a < b, "<=": lambda a, b: a <= b,
    ">": lambda a, b: a > b, ">=": lambda a, b: a >= b,
}


class TestComparacionesEnteras:
    @pytest.mark.parametrize("op", list(OPERADORES_REL))
    @pytest.mark.parametrize("a, b", PARES_ENTEROS)
    def test_todas_las_combinaciones(self, a, b, op):
        memoria = {global_(0): a, global_(8): b}
        obtenido = evaluar(f"x {op} y", "bool", "int x; int y;", memoria)
        assert obtenido == int(OPERADORES_REL[op](a, b))


class TestLogica:
    @pytest.mark.parametrize("expr, esperado", [
        ("1 < 2 && 3 < 4", 1),
        ("1 < 2 && 3 > 4", 0),
        ("1 > 2 || 3 < 4", 1),
        ("1 > 2 || 3 > 4", 0),
        ("!0", 1),
        ("!7", 0),
        ("!(1 == 1)", 0),
        ("5 && 9", 1),              # normaliza a 0/1
        ("0 || -3", 1),
        ("true && !false", 1),
    ])
    def test_tablas_de_verdad(self, expr, esperado):
        assert evaluar(expr, "bool") == esperado

    def test_cortocircuito_and_no_evalua_el_derecho(self):
        memoria = {global_(0): 0, global_(8): 0}
        # Si se evaluara a / b, la CPU lanzaría DivisionPorCero
        assert evaluar("b != 0 && a / b > 1", "bool", "int a; int b;", memoria) == 0

    def test_cortocircuito_or_no_evalua_el_derecho(self):
        memoria = {global_(0): 0, global_(8): 0}
        assert evaluar("b == 0 || a / b > 1", "bool", "int a; int b;", memoria) == 1


# ---------------------------------------------------------------------------
# 4. Punto flotante IEEE 754 (FPU)
# ---------------------------------------------------------------------------

class TestPuntoFlotante:
    @pytest.mark.parametrize("expr, esperado", [
        ("1.5 + 2.25", 3.75),
        ("1.5 - 2.25", -0.75),
        ("1.5 * 2.0", 3.0),
        ("1.0 / 3.0", 1.0 / 3.0),
        ("2.5 * 4 + 1", 11.0),     # coerción int -> float en tiempo de ejecución (FPU_INT_TO_FLOAT)
        ("-(2.5)", -2.5),
        ("1.0e10 * 1.0e10", 1.0e20),
    ])
    def test_literales(self, expr, esperado):
        assert evaluar(expr, "float") == esperado

    def test_variables_y_coercion_en_tiempo_de_ejecucion(self):
        globales = "float g; int k;"
        memoria = {global_(0): f64(4.0), global_(8): 3}
        assert evaluar("g * 2.5 + k", "float", globales, memoria) == 13.0
        nodo, tablas, _ = compilar_expresion("g * 2.5 + k", "float", globales)
        asm = generar_programa_expresion(nodo, tablas)
        assert "CALL FPU_INT_TO_FLOAT" in asm
        assert "CALL FMUL" in asm and "CALL FADD" in asm

    def test_coercion_de_entero_negativo(self):
        assert evaluar("k + 0.5", "float", "int k;", {global_(0): -7}) == -6.5

    def test_operacion_compleja_contra_python(self):
        globales = "float a; float b; float c;"
        a, b, c = 3.7, -1.25, 0.1
        memoria = {global_(0): f64(a), global_(8): f64(b), global_(16): f64(c)}
        obtenido = evaluar("(a + b) * (a - b) / c", "float", globales, memoria)
        assert obtenido == (a + b) * (a - b) / c

    def test_patron_del_literal_viene_de_tabla_num(self):
        nodo, tablas, _ = compilar_expresion("2.5", "float")
        asm = generar_programa_expresion(nodo, tablas)
        assert "0x4004000000000000" in asm and "tablaNum[" in asm

    def test_negacion_de_cero_produce_menos_cero(self):
        r = evaluar("-g", "float", "float g;", {global_(0): f64(0.0)})
        assert r == 0.0 and math.copysign(1.0, r) == -1.0

    def test_negacion_en_tiempo_de_ejecucion(self):
        assert evaluar("-g", "float", "float g;", {global_(0): f64(3.5)}) == -3.5


PARES_FLOTANTES = [(1.0, 2.0), (2.0, 1.0), (-0.5, -0.5), (0.0, -0.0), (-3.0, 2.0)]


class TestComparacionesFlotantes:
    @pytest.mark.parametrize("op", list(OPERADORES_REL))
    @pytest.mark.parametrize("a, b", PARES_FLOTANTES)
    def test_todas_las_combinaciones(self, a, b, op):
        memoria = {global_(0): f64(a), global_(8): f64(b)}
        obtenido = evaluar(f"x {op} y", "bool", "float x; float y;", memoria)
        assert obtenido == int(OPERADORES_REL[op](a, b))

    @pytest.mark.parametrize("op, esperado", [
        ("==", 0), ("!=", 1), ("<", 0), ("<=", 0), (">", 0), (">=", 0),
    ])
    def test_nan_no_esta_ordenado(self, op, esperado):
        memoria = {global_(0): NAN_BITS, global_(8): f64(1.0)}
        assert evaluar(f"x {op} y", "bool", "float x; float y;", memoria) == esperado

    def test_comparacion_mixta_int_float(self):
        assert evaluar("2.5 < 3", "bool") == 1
        assert evaluar("k >= 2.5", "bool", "int k;", {global_(0): 2}) == 0

    @pytest.mark.parametrize("valor, esperado", [(0.0, 1), (-0.0, 1), (0.5, 0)])
    def test_negacion_logica_de_float(self, valor, esperado):
        assert evaluar("!g", "bool", "float g;", {global_(0): f64(valor)}) == esperado


# ---------------------------------------------------------------------------
# 5. Trazabilidad del .asm emitido
# ---------------------------------------------------------------------------

def _rel16_desde_binario(asm: str):
    """Decodifica los REL16 reales del binario recorriendo el código con la tabla de la CPU."""
    binario = ensamblar_programa(asm)
    resultados = []
    i = 0
    while i < len(binario):
        mnem, fmt, longitud = _INSTRUCTIONS[binario[i]]
        if fmt == "relative":
            resultados.append(int.from_bytes(binario[i + 1:i + 3], "big", signed=True))
        if mnem == "HLT":
            break
        i += longitud
    return resultados


class TestTrazabilidad:
    def test_comentarios_rel16_coinciden_con_el_binario(self):
        globales = "int x; int y;"
        nodo, tablas, _ = compilar_expresion("x < y && x != 0 || !y", "bool", globales)
        asm = generar_programa_expresion(nodo, tablas)
        anotados = [
            int(linea.split("REL16 ")[1].split(" B")[0])
            for linea in asm.split("HLT")[0].splitlines()
            if "REL16 " in linea
        ]
        assert anotados and anotados == _rel16_desde_binario(asm)
        assert "relativo al PC siguiente: P + 3" in asm

    def test_globales_indican_su_base(self):
        nodo, tablas, _ = compilar_expresion("k", "int", "int j; int k;")
        asm = generar_programa_expresion(nodo, tablas)
        assert "LA R5, DATOS+8" in asm and "k @ DATOS + 8" in asm

    def test_locales_indican_bp(self):
        nodo, tablas, firma = compilar_expresion("x", "int", locales="int x;")
        asm = generar_programa_expresion(nodo, tablas, tam_marco=firma.tam_locales)
        assert "[BP - 8] (relativo a R7/BP)" in asm

    def test_cabecera_con_linea_fuente(self):
        nodo, tablas, _ = compilar_expresion("1 + 2", "int")
        asm = generar_programa_expresion(nodo, tablas)
        assert "[linea 2] (1 + 2)  -> R5 (int)" in asm

    def test_programa_entero_no_enlaza_la_fpu(self):
        nodo, tablas, _ = compilar_expresion("1 + 2", "int")
        assert "FADD:" not in generar_programa_expresion(nodo, tablas)

    def test_programa_flotante_enlaza_la_fpu(self):
        nodo, tablas, _ = compilar_expresion("g + 1.0", "float", "float g;")
        asm = generar_programa_expresion(nodo, tablas)
        assert "FADD:" in asm and "rutinas usadas: FADD" in asm

    def test_etiquetas_unicas(self):
        e = EmisorASM()
        assert e.nueva_etiqueta("CMP_FIN") == "L_CMP_FIN_0"
        assert e.nueva_etiqueta("CMP_FIN") == "L_CMP_FIN_1"
        assert e.nueva_etiqueta("AND_FIN") == "L_AND_FIN_0"


# ---------------------------------------------------------------------------
# 6. Errores y límites con la Parte 2 (Integrante 6)
# ---------------------------------------------------------------------------

class TestErroresYPendientes:
    def test_ast_sin_anotar_es_error(self):
        gen = GeneradorCodigoSPL()
        with pytest.raises(ErrorGeneracion, match="AnalizadorSemantico"):
            gen.generar_expresion(LiteralEntero(valor=1, linea=1, columna=1))

    @pytest.mark.parametrize("globales, expr, tipo", [
        ("int v[4];", "v[1]", "int"),
        ("int f(int a) { return a; }", "f(2)", "int"),
        ("struct P { int x; }; struct P p;", "p.x", "int"),
    ])
    def test_construcciones_de_la_parte_2(self, globales, expr, tipo):
        parser = CompiladorParser()
        ast, _ = parser.analizar(f"{globales}\n{tipo} probe() {{ return {expr}; }}")
        sem = AnalizadorSemantico(tablas_lexicas=parser.tablas, exigir_main=False).analizar(ast)
        assert sem.exito, sem.errores
        fn_probe = next(f for f in ast.funciones() if f.nombre == "probe")
        ret = next(n for n in fn_probe.cuerpo.elementos if isinstance(n, SentenciaReturn))
        asm = generar_programa_expresion(ret.valor, parser.tablas)
        assert "HLT" in asm

    def test_parametros_requieren_el_prologo_de_la_parte_2(self):
        parser = CompiladorParser()
        ast, _ = parser.analizar("int f(int a) { return a + 1; }")
        AnalizadorSemantico(tablas_lexicas=parser.tablas, exigir_main=False).analizar(ast)
        ret = next(n for n in ast.recorrer() if isinstance(n, SentenciaReturn))
        with pytest.raises(GeneracionPendiente, match="prologo"):
            GeneradorCodigoSPL(parser.tablas).generar_expresion(ret.valor)

    def test_mas_de_4_kib_de_codigo_ya_no_choca_con_los_datos(self):
        asm = "SPL_INICIO:\n" + "ADD R1, R1, R1\n" * 1400 + "HLT\n.bss DATOS, 16\n"   # 4201 B > 0x1000
        ens = ensamblar_programa_completo(asm)
        assert len(ens.binario_usuario) == 4201
        assert ens.direccion_datos == DIRECCION_BASE_CODIGO + 4208   # tras el codigo, alineada a 8

    def test_imagen_que_invade_la_pila(self):
        asm = "ADD R1, R1, R1\n" * 1400   # 4200 B cargados 2 KiB antes del SP inicial
        with pytest.raises(ErrorGeneracion, match="invade la pila"):
            ensamblar_programa_completo(asm, (), DIRECCION_PILA_INICIAL - 0x800)


# ---------------------------------------------------------------------------
# 7. Compilación con contexto, volcado binario, traza y CLI
# ---------------------------------------------------------------------------

from spl.compilador.generador import (  # noqa: E402
    compilar_expresion_spl,
    ejecutar_en_cpu,
    formatear_binario,
    main as cli_generador,
    mapa_pc_a_linea,
    resumir_traza,
    valores_iniciales,
)


class TestCompilacionConContexto:
    def test_infiere_el_tipo_sin_tipo_de_retorno(self):
        assert compilar_expresion_spl("1 + 2").tipo == "int"
        assert compilar_expresion_spl("1 + 2.0").tipo == "float"
        assert compilar_expresion_spl("1 < 2").tipo == "bool"

    @pytest.mark.parametrize("expr, decl, etapa", [
        ("x +* 1", "int x;", "sintactico"),
        ("y + 1", "int x;", "semantico"),
    ])
    def test_errores_por_etapa(self, expr, decl, etapa):
        c = compilar_expresion_spl(expr, decl)
        assert not c.ok and c.errores[0][0] == etapa

    def test_imagen_que_no_cabe_antes_de_la_pila_es_error_del_generador(self):
        # Sin globales: LA (HI16/LO16) no alcanza direcciones por encima de 0x7FFF7FFF
        c = compilar_expresion_spl("1.0 + 2.0", "", direccion_base=DIRECCION_PILA_INICIAL - 0x100)
        assert not c.ok and c.errores[0][0] == "generador" and "invade la pila" in c.errores[0][2]

    def test_mas_de_4_kib_con_fpu_compila(self):
        c = compilar_expresion_spl("1.0 + " + " + ".join(["a"] * 110), "float a;")
        assert c.ok and len(c.binario) > 0x1000 and c.direccion_datos >= c.direccion_base + len(c.binario)

    def test_error_en_la_expresion_no_reporta_la_linea_del_envoltorio(self):
        c = compilar_expresion_spl("y + 1", "int x;\nint z;")
        assert c.errores[0][1] == 0 and c.errores[0][2].startswith("en la expresion")

    def test_error_en_las_declaraciones_conserva_su_linea(self):
        c = compilar_expresion_spl("1", "int x;\nint x;")
        assert not c.ok and c.errores[0][1] == 2

    def test_globales_con_valor_inicial(self):
        c = compilar_expresion_spl("g + k", "float g = 4; int k = -3; float h;")
        g, k, h = c.globales
        assert (g.nombre, g.direccion, bits_a_float(g.valor_inicial)) == ("g", c.direccion_datos, 4.0)
        assert (k.direccion, a_con_signo_64(k.valor_inicial)) == (c.direccion_datos + 8, -3)
        assert h.valor_inicial is None

    def test_los_valores_del_usuario_reemplazan_al_inicializador(self):
        c = compilar_expresion_spl("g + k", "float g = 4.0; int k = 3;")
        memoria = valores_iniciales(c, {"k": "0x10", "g": "-0.5"})
        assert memoria[c.direccion_datos + 8] == 16 and bits_a_float(memoria[c.direccion_datos]) == -0.5
        assert ejecutar_en_cpu(c, {"k": 10})[0] == 14.0

    def test_mapa_pc_coincide_con_el_binario(self):
        c = compilar_expresion_spl("g * 2.5 + k", "float g = 4.0; int k = 3;")
        assert mapa_pc_a_linea(c.asm) == c.mapa_pc
        assert c.instruccion_en(DIRECCION_BASE_CODIGO).startswith("ADDI SP")
        assert c.instruccion_en(c.fin_usuario - 1) == "HLT"
        assert c.rutinas_fpu == ("FADD", "FMUL", "FPU_INT_TO_FLOAT")


class TestVolcadoBinario:
    def test_cada_fila_reproduce_los_bytes_ensamblados(self):
        c = compilar_expresion_spl("a * b + 1", "int a; int b;")
        filas = [l for l in formatear_binario(c).splitlines() if l.startswith("[Dir")]
        reconstruido = bytes(
            int(b, 2) for fila in filas for b in fila.split("] ", 1)[1].split("->")[0].split()
        )
        assert reconstruido == c.binario[: c.fin_usuario - DIRECCION_BASE_CODIGO]
        assert filas[0].startswith("[Dir 0x00200000 (+0x0000) | 4 B] 00010100")

    def test_la_fpu_se_resume_salvo_que_se_pida(self):
        c = compilar_expresion_spl("g + 1.0", "float g;")
        assert "biblioteca FPU desde" in formatear_binario(c)
        completo = formatear_binario(c, incluir_fpu=True)
        assert "biblioteca FPU desde" not in completo and len(completo) > 10 * len(formatear_binario(c))


class TestTrazaPasoAPaso:
    def test_traza_completa_y_resumida(self):
        c = compilar_expresion_spl("g * 2.0", "float g = 3.0;")
        valor, bits, traza = ejecutar_en_cpu(c, trazar=True)
        assert valor == 6.0 and bits == f64(6.0)
        assert traza[0].pc == DIRECCION_BASE_CODIGO and traza[-1].instruccion == "HLT"
        visibles = resumir_traza(traza)
        assert all(not p.en_fpu for p in visibles)
        assert len(visibles) == sum(1 for d in c.mapa_pc if d < c.fin_usuario)
        assert len(traza) > len(visibles)
        assert "0x00200000  ADDI SP, R0, 0x0001" in traza[0].texto()   # SP = 0xF0000000

    def test_registros_de_la_traza(self):
        c = compilar_expresion_spl("40 + 2")
        _v, _b, traza = ejecutar_en_cpu(c, trazar=True)
        assert traza[-1].registros["R5"] == 42
        assert traza[-1].registros["SP"] == DIRECCION_PILA_INICIAL


class TestCLI:
    def test_compila_ejecuta_y_traza(self, capsys):
        codigo = cli_generador(["g * 2.5 + k", "-d", "float g = 4.0; int k = 3;",
                                "--binario", "--paso-a-paso", "--sin-asm"])
        salida = capsys.readouterr().out
        assert codigo == 0
        assert "[Dir 0x00200000 (+0x0000) | 4 B]" in salida
        assert "instrucciones internas de la FPU ocultas" in salida
        assert "R5 (RV) = 0x402A000000000000 = 13.0  (float)" in salida

    def test_guarda_el_asm(self, tmp_path, capsys):
        destino = tmp_path / "expr.asm"
        assert cli_generador(["1 + 2", "-o", str(destino), "--sin-asm"]) == 0
        assert "HLT" in destino.read_text(encoding="utf-8")

    def test_valores_por_linea_de_comandos(self, capsys):
        assert cli_generador(["a - b", "-d", "int a; int b;", "-v", "a=10", "-v", "b=4",
                              "--ejecutar", "--sin-asm"]) == 0
        assert "= 6  (int)" in capsys.readouterr().out

    def test_errores_devuelven_codigo_1(self, capsys):
        assert cli_generador(["x +* 1", "-d", "int x;"]) == 1
        assert "[SINTACTICO] en la expresion" in capsys.readouterr().err

    def test_fallo_en_la_cpu_devuelve_codigo_2(self, capsys):
        assert cli_generador(["a / b", "-d", "int a = 1; int b = 0;", "--ejecutar"]) == 2
        assert "DivisionPorCero" in capsys.readouterr().err

    def test_archivo_preprocesado_y_emision_pre(self, tmp_path, capsys):
        fuente = tmp_path / "datos.spl"
        fuente.write_text("#define ESCALA 4\nint k = ESCALA;\n", encoding="utf-8")
        assert cli_generador(["k * 10", "-f", str(fuente), "--emitir-pre",
                              "--ejecutar", "--sin-asm"]) == 0
        assert (tmp_path / "datos.pre").is_file()
        assert "= 40  (int)" in capsys.readouterr().out
