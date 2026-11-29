"""
Generador de Código del Compilador SPL -> Ensamblador nativo de Enigma-64.
Parte 1: Expresiones, ALU de 64 bits y FPU IEEE 754 binary64.
Taller 02, Literales d y e - Integrante 5.

Contrato de entrada y salida (Matriz de Modularidad, etapa 5):
- Entrada: ProgramaAST anotado por AnalizadorSemantico (tipo_inferido y simbolo
  en cada nodo, nodos CoercionTipo ya insertados) + TablaNum de
  GestorTablasSimbolos (atributo patron_ieee754_hex de cada literal).
- Transformación: recorrido Visitante de cada expresión y emisión de
  instrucciones del ISA de Enigma-64. Las operaciones float se traducen a
  CALL hacia las subrutinas reales de enigma64/fpu/.
- Salida: texto programa.asm con comentarios de trazabilidad (línea fuente,
  base de cada dirección relativa y desplazamiento REL16 de cada salto).

Convención de evaluación (compatible con el ABI de la FPU):
- Toda expresión deja su valor en R5 (RV): entero de 64 bits con signo, 0/1 para
  bool, o el patrón IEEE 754 de 64 bits para float.
- En una operación binaria el operando izquierdo queda en R1 y el derecho en R2
  justo antes de operar, que es exactamente la entrada de FADD/FSUB/FMUL/FDIV/FCMP.
- Las subrutinas de la FPU modifican R1..R4, así que los resultados intermedios
  se preservan en la pila con PUSH/POP (relativos a R6/SP). Las hojas
  (literales y variables escalares) se cargan directamente en R1/R2 sin pila.
- R6 (SP) y R7 (BP) nunca se usan como temporales.

Reparto con la Parte 2 (Integrante 6): sentencias, funciones, marcos de pila,
acceso a vectores/matrices/TDA, llamadas, cadenas y parámetros se implementan
en esta misma clase. Mientras tanto, esos nodos lanzan GeneracionPendiente.
Puntos de extensión pensados para la Parte 2:
- operando_parametro(simbolo): ubicación del parámetro tras el prólogo.
- visitar_AccesoIndice / visitar_AccesoCampo / visitar_LlamadaFuncion /
  visitar_LiteralCadena: deben dejar el valor en R5 como el resto de expresiones.
- generar_expresion(expr) y generar_condicion(expr, etiqueta_falso): API que las
  sentencias usan para evaluar expresiones y condiciones.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Dict, List, Optional, Set, Tuple

from enigma64.ensamblador import _calcular_longitud, ensamblar
from spl.compilador.ast_nodos import (
    AccesoCampo,
    AccesoIndice,
    CoercionTipo,
    ExpresionBinaria,
    ExpresionUnaria,
    Identificador,
    LiteralBooleano,
    LiteralCadena,
    LiteralCaracter,
    LiteralEntero,
    LiteralFlotante,
    LlamadaFuncion,
    NodoAST,
    Sizeof,
    VisitanteAST,
)
from spl.compilador.semantico import BASE_DATOS_GLOBAL, SimboloVariable
from spl.compilador.tablas import GestorTablasSimbolos

# ---------------------------------------------------------------------------
# 1. Constantes de la arquitectura y del ABI
# ---------------------------------------------------------------------------

DIRECCION_BASE_CODIGO: int = 0x00200000
DIRECCION_PILA_INICIAL: int = 0x00400000
MASK64: int = (1 << 64) - 1
BIT_SIGNO_64: int = 1 << 63

IMM16_MIN: int = -0x8000
IMM16_MAX: int = 0x7FFF

# Subrutinas reales de enigma64/fpu/ (las etiquetas existen tal cual en los .s)
RUTINAS_FPU_ARITMETICAS: Dict[str, str] = {"+": "FADD", "-": "FSUB", "*": "FMUL", "/": "FDIV"}
RUTINA_FCMP: str = "FCMP"
RUTINA_INT_A_FLOAT: str = "FPU_INT_TO_FLOAT"     # fconv.s (el PDF la llama FCONV_INT_A_FLOAT)
RUTINA_FLOAT_A_INT: str = "FPU_FLOAT_TO_INT"     # fconv.s (el PDF la llama FCONV_FLOAT_A_INT)

# Operadores enteros que se traducen a una sola instrucción RR de la ALU
OPERACIONES_ALU_RR: Dict[str, str] = {
    "+": "ADD", "-": "SUB", "*": "MUL", "/": "DIV",
    "&": "AND", "|": "OR", "^": "XOR",
}

OPERADORES_COMPARACION = frozenset({"==", "!=", "<", "<=", ">", ">="})
OPERADORES_LOGICOS = frozenset({"&&", "||"})
OPERADORES_DESPLAZAMIENTO = frozenset({"<<", ">>"})

SALTOS_REL16 = frozenset({"JZ", "JNZ", "JC", "JNC", "JN", "JP", "JV", "JNV"})

# Columna en la que se alinean los comentarios del .asm emitido
_COLUMNA_COMENTARIO = 36


# ---------------------------------------------------------------------------
# 2. Errores
# ---------------------------------------------------------------------------

class ErrorGeneracion(Exception):
    """Error al traducir un nodo del AST a ensamblador de Enigma-64."""

    def __init__(self, mensaje: str, nodo: Optional[NodoAST] = None) -> None:
        self.linea = getattr(nodo, "linea", 0) if nodo is not None else 0
        self.columna = getattr(nodo, "columna", 0) if nodo is not None else 0
        posicion = f" (linea {self.linea}, columna {self.columna})" if self.linea else ""
        super().__init__(f"{mensaje}{posicion}")
        self.mensaje = mensaje


class GeneracionPendiente(ErrorGeneracion):
    """Construcción asignada a la Parte 2 del generador (Integrante 6)."""


# ---------------------------------------------------------------------------
# 3. Emisor de ensamblador con anotación de saltos REL16
# ---------------------------------------------------------------------------

@dataclass
class LineaASM:
    """Una línea del programa .asm: instrucción, etiqueta o comentario."""

    tipo: str               # 'instr' | 'etiqueta' | 'comentario'
    texto: str
    comentario: str = ""

    @property
    def mnemonico(self) -> str:
        return self.texto.split(None, 1)[0].upper() if self.tipo == "instr" else ""

    @property
    def operandos(self) -> str:
        partes = self.texto.split(None, 1)
        return partes[1].strip() if len(partes) > 1 else ""


class EmisorASM:
    """
    Acumula las líneas de ensamblador y las renderiza con comentarios alineados.

    Al renderizar calcula el tamaño de cada instrucción (1 a 5 bytes, tabla
    oficial del ensamblador) y anota en cada salto condicional el
    desplazamiento REL16 exacto relativo al PC de la instrucción siguiente
    (P + 3). El valor no depende de la dirección de carga porque el bloque
    de código es contiguo.
    """

    def __init__(self) -> None:
        self.lineas: List[LineaASM] = []
        self._contadores: Dict[str, int] = {}

    def instr(self, texto: str, comentario: str = "") -> None:
        self.lineas.append(LineaASM("instr", texto, comentario))

    def etiqueta(self, nombre: str, comentario: str = "") -> None:
        self.lineas.append(LineaASM("etiqueta", nombre, comentario))

    def comentario(self, texto: str) -> None:
        self.lineas.append(LineaASM("comentario", texto))

    def nueva_etiqueta(self, prefijo: str) -> str:
        """Etiqueta única L_<PREFIJO>_<k> (sin colisión con las de la FPU)."""
        k = self._contadores.get(prefijo, 0)
        self._contadores[prefijo] = k + 1
        return f"L_{prefijo}_{k}"

    def _desplazamientos_rel16(self) -> Dict[int, int]:
        """Índice de línea de cada salto REL16 local -> desplazamiento en bytes."""
        pc = 0
        etiquetas: Dict[str, int] = {}
        pcs: Dict[int, int] = {}
        for i, linea in enumerate(self.lineas):
            if linea.tipo == "etiqueta":
                etiquetas[linea.texto] = pc
            elif linea.tipo == "instr":
                pcs[i] = pc
                pc += _calcular_longitud(linea.mnemonico, [], i + 1)
        resultado: Dict[int, int] = {}
        for i, linea in enumerate(self.lineas):
            if linea.tipo == "instr" and linea.mnemonico in SALTOS_REL16:
                destino = etiquetas.get(linea.operandos)
                if destino is not None:
                    resultado[i] = destino - (pcs[i] + 3)
        return resultado

    def texto(self) -> str:
        rel16 = self._desplazamientos_rel16()
        salida: List[str] = []
        for i, linea in enumerate(self.lineas):
            if linea.tipo == "comentario":
                salida.append(f"    ; {linea.texto}" if linea.texto else "")
                continue
            cuerpo = f"{linea.texto}:" if linea.tipo == "etiqueta" else f"    {linea.texto}"
            comentario = linea.comentario
            if i in rel16:
                nota = f"REL16 {rel16[i]:+d} B (relativo al PC siguiente: P + 3)"
                comentario = f"{comentario} | {nota}" if comentario else nota
            if comentario:
                cuerpo = f"{cuerpo.ljust(_COLUMNA_COMENTARIO)}; {comentario}"
            salida.append(cuerpo.rstrip())
        return "\n".join(salida) + "\n"


# ---------------------------------------------------------------------------
# 4. Utilidades
# ---------------------------------------------------------------------------

def a_con_signo_64(valor: int) -> int:
    valor &= MASK64
    return valor - (1 << 64) if valor & BIT_SIGNO_64 else valor


def float_a_bits(valor: float) -> int:
    """Patrón IEEE 754 binary64 (Big-Endian) de un float de Python."""
    return struct.unpack(">Q", struct.pack(">d", float(valor)))[0]


def bits_a_float(bits: int) -> float:
    return struct.unpack(">d", struct.pack(">Q", bits & MASK64))[0]


def _imm(valor: int) -> str:
    """Formato del inmediato: decimal si es negativo, hexadecimal si no."""
    return str(valor) if valor < 0 else f"0x{valor:04X}"


def descomponer_constante_64(valor: int) -> Tuple[int, List[int]]:
    """
    Descompone un valor de 64 bits en un dígito superior y dígitos de 16 bits
    con signo, para cargarlo con ADDI (inmediato con extensión de signo) + SHL:

        R = superior; para d en digitos: R = (R << 16) + d

    Cada dígito está en [-32768, 32767]. Cuando un trozo de 16 bits tiene el bit
    15 encendido, ADDI lo resta en vez de sumarlo; el algoritmo lo compensa
    sumando 1 al trozo superior (la misma técnica que LUI/ADDI en RISC-V).
    """
    x = a_con_signo_64(valor)
    digitos: List[int] = []
    while not (IMM16_MIN <= x <= IMM16_MAX) and len(digitos) < 3:
        d = ((x & 0xFFFF) ^ 0x8000) - 0x8000
        digitos.append(d)
        x = (x - d) >> 16
    # Con 3 dígitos el superior queda en los bits 48..63: el acarreo que lo saca
    # del rango se descarta al desplazar (aritmética módulo 2^64).
    x = ((x & 0xFFFF) ^ 0x8000) - 0x8000
    digitos.reverse()
    return x, digitos


def texto_expresion(nodo: NodoAST) -> str:
    """Reconstruye el texto fuente aproximado de una expresión (para comentarios)."""
    if isinstance(nodo, LiteralEntero):
        return nodo.lexema or str(nodo.valor)
    if isinstance(nodo, LiteralFlotante):
        return nodo.lexema or repr(nodo.valor)
    if isinstance(nodo, LiteralBooleano):
        return "true" if nodo.valor else "false"
    if isinstance(nodo, LiteralCaracter):
        return nodo.lexema or repr(nodo.valor)
    if isinstance(nodo, LiteralCadena):
        return nodo.lexema or f'"{nodo.valor}"'
    if isinstance(nodo, Identificador):
        return nodo.nombre
    if isinstance(nodo, CoercionTipo):
        return f"({nodo.destino}){texto_expresion(nodo.expresion)}"
    if isinstance(nodo, ExpresionUnaria):
        return f"{nodo.operador}{texto_expresion(nodo.operando)}"
    if isinstance(nodo, ExpresionBinaria):
        return f"({texto_expresion(nodo.izquierda)} {nodo.operador} {texto_expresion(nodo.derecha)})"
    if isinstance(nodo, Sizeof):
        return "sizeof(...)"
    if isinstance(nodo, AccesoIndice):
        return f"{texto_expresion(nodo.base)}[{texto_expresion(nodo.indice)}]"
    if isinstance(nodo, AccesoCampo):
        return f"{texto_expresion(nodo.base)}{'->' if nodo.por_puntero else '.'}{nodo.campo}"
    if isinstance(nodo, LlamadaFuncion):
        args = ", ".join(texto_expresion(a) for a in nodo.argumentos)
        return f"{texto_expresion(nodo.funcion)}({args})"
    return type(nodo).__name__


# ---------------------------------------------------------------------------
# 5. Generador de código (Parte 1: expresiones)
# ---------------------------------------------------------------------------

class GeneradorCodigoSPL(VisitanteAST):
    """
    Traduce expresiones del AST anotado a ensamblador de Enigma-64.

    Uso típico (desde las sentencias de la Parte 2):
        gen = GeneradorCodigoSPL(tablas_lexicas=parser.tablas)
        gen.generar_expresion(sentencia_return.valor)      # valor en R5
        gen.generar_condicion(sentencia_if.condicion, etiqueta_else)
        print(gen.codigo_asm())
    """

    def __init__(
        self,
        tablas_lexicas: Optional[GestorTablasSimbolos] = None,
        emisor: Optional[EmisorASM] = None,
        plegar_constantes: bool = True,
    ) -> None:
        self.tablas = tablas_lexicas
        self.emisor = emisor if emisor is not None else EmisorASM()
        self.plegar_constantes = plegar_constantes
        self.rutinas_fpu_usadas: Set[str] = set()

    # ------------------------------------------------------------------
    # 5.1 API pública
    # ------------------------------------------------------------------

    def generar_expresion(self, expr: NodoAST) -> None:
        """Emite el código que evalúa expr y deja su valor en R5 (RV)."""
        self.emisor.comentario(
            f"[linea {expr.linea}] {texto_expresion(expr)}  -> R5 ({self._tipo(expr)})"
        )
        self.visitar(expr)

    def generar_condicion(self, expr: NodoAST, etiqueta_falso: str) -> None:
        """Evalúa expr como condición y salta a etiqueta_falso si es falsa (0 / ±0.0)."""
        self.generar_expresion(expr)
        self._probar_verdad(self._tipo(expr), "R5")
        self.emisor.instr(f"JZ {etiqueta_falso}", "condicion falsa")

    def codigo_asm(self) -> str:
        return self.emisor.texto()

    # ------------------------------------------------------------------
    # 5.2 Puntos de extensión para la Parte 2 (Integrante 6)
    # ------------------------------------------------------------------

    def operando_parametro(self, simbolo: SimboloVariable, nodo: NodoAST) -> Tuple[str, str]:
        """
        Devuelve (operando_memoria, comentario) de un parámetro escalar.

        Los parámetros llegan en R1..R4, pero esos registros se reutilizan al
        evaluar expresiones (y la FPU los destruye), así que el prólogo de la
        función debe copiarlos al marco. La convención de esa copia la define
        la Parte 2; este método debe sobrescribirse allí.
        """
        raise GeneracionPendiente(
            f"acceso al parametro '{simbolo.nombre}': el prologo que copia R1..R4 al marco "
            "pertenece a la Parte 2 del generador (Integrante 6)",
            nodo,
        )

    def visitar_AccesoIndice(self, nodo: AccesoIndice) -> None:
        raise GeneracionPendiente("acceso a vector/matriz (Parte 2, Integrante 6)", nodo)

    def visitar_AccesoCampo(self, nodo: AccesoCampo) -> None:
        raise GeneracionPendiente("acceso a campo de TDA (Parte 2, Integrante 6)", nodo)

    def visitar_LlamadaFuncion(self, nodo: LlamadaFuncion) -> None:
        raise GeneracionPendiente("llamada a funcion (Parte 2, Integrante 6)", nodo)

    def visitar_LiteralCadena(self, nodo: LiteralCadena) -> None:
        raise GeneracionPendiente("literal de cadena en la seccion de datos (Parte 2, Integrante 6)", nodo)

    def visitar_generico(self, nodo: NodoAST) -> None:
        raise GeneracionPendiente(f"generacion de '{type(nodo).__name__}' aun no implementada", nodo)

    # ------------------------------------------------------------------
    # 5.3 Tipos y constantes
    # ------------------------------------------------------------------

    def _tipo(self, nodo: NodoAST) -> str:
        tipo = nodo.tipo_inferido
        if tipo is None:
            raise ErrorGeneracion(
                f"'{type(nodo).__name__}' sin tipo_inferido: ejecute AnalizadorSemantico antes del generador",
                nodo,
            )
        if tipo == "<error>":
            raise ErrorGeneracion("no se genera codigo para un AST con errores semanticos", nodo)
        return tipo

    def _es_float(self, nodo: NodoAST) -> bool:
        return self._tipo(nodo) == "float"

    def _bits_literal_flotante(self, nodo: LiteralFlotante) -> Tuple[int, str]:
        """Patrón IEEE 754: primero desde TablaNum (patron_ieee754_hex), si no, se calcula."""
        if self.tablas is not None and nodo.simbolo_idx is not None:
            entrada = self.tablas.tabla_num.obtener(nodo.simbolo_idx)
            if entrada is not None and entrada.patron_ieee754_hex:
                return int(entrada.patron_ieee754_hex, 16), f"tablaNum[{nodo.simbolo_idx}]"
        return float_a_bits(nodo.valor), "calculado"

    def valor_constante(self, nodo: NodoAST) -> Optional[Tuple[int, str]]:
        """API pública: (valor de 64 bits, descripción) si nodo es constante en compilación."""
        return self._valor_constante(nodo)

    def _valor_constante(self, nodo: NodoAST) -> Optional[Tuple[int, str]]:
        """
        Si nodo es constante en compilación devuelve (valor de 64 bits, descripción).
        Para float el valor es el patrón IEEE 754.
        """
        if isinstance(nodo, LiteralEntero):
            return nodo.valor & MASK64, f"int {nodo.valor}"
        if isinstance(nodo, LiteralBooleano):
            return (1 if nodo.valor else 0), f"bool {'true' if nodo.valor else 'false'}"
        if isinstance(nodo, LiteralCaracter):
            return ord(nodo.valor), f"char {nodo.lexema or repr(nodo.valor)} = {ord(nodo.valor)}"
        if isinstance(nodo, LiteralFlotante):
            bits, origen = self._bits_literal_flotante(nodo)
            return bits, f"float {nodo.lexema or nodo.valor} = 0x{bits:016X} IEEE 754 ({origen})"
        if isinstance(nodo, Sizeof) and isinstance(nodo.simbolo, int):
            return nodo.simbolo, f"sizeof = {nodo.simbolo} B (resuelto en compilacion)"
        if isinstance(nodo, Identificador):
            sim = nodo.simbolo
            if (
                isinstance(sim, SimboloVariable)
                and sim.es_const
                and sim.valor_constante is not None
                and sim.tipo.es_escalar
            ):
                v = sim.valor_constante
                if sim.tipo.base == "float":
                    bits = float_a_bits(float(v))
                    return bits, f"const {nodo.nombre} = {float(v)} (0x{bits:016X})"
                entero = int(v) if not isinstance(v, str) else ord(v)
                return entero & MASK64, f"const {nodo.nombre} = {entero}"
            return None
        if not self.plegar_constantes:
            return None
        if isinstance(nodo, CoercionTipo) and nodo.destino == "float" and nodo.origen != "float":
            interno = self._valor_constante(nodo.expresion)
            if interno is not None:
                f = float(a_con_signo_64(interno[0]))
                bits = float_a_bits(f)
                return bits, f"coercion int->float en compilacion: {f} = 0x{bits:016X}"
            return None
        if isinstance(nodo, ExpresionUnaria) and nodo.operador in ("-", "+"):
            interno = self._valor_constante(nodo.operando)
            if interno is None:
                return None
            if nodo.operador == "+":
                return interno
            if self._es_float(nodo):
                bits = interno[0] ^ BIT_SIGNO_64
                return bits, f"float {bits_a_float(bits)} = 0x{bits:016X} (signo invertido)"
            v = (-a_con_signo_64(interno[0])) & MASK64
            return v, f"int {a_con_signo_64(v)}"
        return None

    def cargar_constante(self, reg: str, valor: int, comentario: str = "") -> None:
        """Carga un valor de 64 bits en reg con la secuencia ADDI + SHL."""
        superior, digitos = descomponer_constante_64(valor)
        self.emisor.instr(
            f"ADDI {reg}, R0, {_imm(superior)}",
            comentario or f"{reg} = 0x{valor & MASK64:X}",
        )
        desplazamiento = 0
        for d in digitos:
            desplazamiento += 16
            if d:
                self.emisor.instr(f"SHL {reg}, {reg}, {desplazamiento}", f"{reg} <<= {desplazamiento}")
                self.emisor.instr(f"ADDI {reg}, {reg}, {_imm(d)}", f"{reg} += {d}")
                desplazamiento = 0
        if desplazamiento:
            self.emisor.instr(f"SHL {reg}, {reg}, {desplazamiento}", f"{reg} <<= {desplazamiento}")

    # ------------------------------------------------------------------
    # 5.4 Direccionamiento de variables escalares
    # ------------------------------------------------------------------

    def _operando_variable(self, nodo: Identificador, reg_dir: str) -> Tuple[str, str]:
        """
        Emite (si hace falta) la preparación de la dirección en reg_dir y
        devuelve (operando_memoria, comentario con la base relativa).
        """
        sim = nodo.simbolo
        if not isinstance(sim, SimboloVariable):
            raise ErrorGeneracion(f"identificador '{nodo.nombre}' sin simbolo semantico", nodo)
        if not sim.tipo.es_escalar or sim.tipo.es_tda or sim.por_referencia:
            raise GeneracionPendiente(
                f"uso de '{nodo.nombre}' ({sim.tipo}) como valor: vectores, matrices y TDA "
                "pertenecen a la Parte 2 (Integrante 6)",
                nodo,
            )
        if sim.ubicacion == "global":
            direccion = BASE_DATOS_GLOBAL + sim.desplazamiento
            alta = (direccion + 0x8000) >> 16
            baja = direccion - (alta << 16)
            self.cargar_constante(reg_dir, alta << 16, f"{reg_dir} = 0x{alta << 16:08X} (base de direccion)")
            signo = "+" if baja >= 0 else "-"
            return (
                f"[{reg_dir} {signo} {abs(baja)}]",
                f"{nodo.nombre} @ 0x{direccion:08X} (base de datos 0x{BASE_DATOS_GLOBAL:08X} + {sim.desplazamiento})",
            )
        if sim.ubicacion == "local":
            k = sim.desplazamiento
            signo = "-" if k < 0 else "+"
            return f"[BP {signo} {abs(k)}]", f"{nodo.nombre} @ [BP {signo} {abs(k)}] (relativo a R7/BP)"
        return self.operando_parametro(sim, nodo)

    def _es_hoja(self, nodo: NodoAST) -> bool:
        """Hoja = se puede cargar en un registro sin usar R1..R5 como temporales."""
        if self._valor_constante(nodo) is not None:
            return True
        if isinstance(nodo, Identificador) and isinstance(nodo.simbolo, SimboloVariable):
            sim = nodo.simbolo
            return sim.tipo.es_escalar and not sim.tipo.es_tda and sim.ubicacion in ("global", "local")
        return False

    def _cargar_hoja(self, nodo: NodoAST, reg: str) -> None:
        """Carga una hoja en reg usando solo reg (también como registro de dirección)."""
        constante = self._valor_constante(nodo)
        if constante is not None:
            self.cargar_constante(reg, constante[0], f"{reg} = {constante[1]}")
            return
        assert isinstance(nodo, Identificador)
        operando, comentario = self._operando_variable(nodo, reg)
        self.emisor.instr(f"LOAD {reg}, {operando}", f"{reg} = {comentario}")

    def _evaluar_operandos(self, izq: NodoAST, der: NodoAST) -> None:
        """Deja izq en R1 y der en R2 (entrada del ABI de la FPU)."""
        if self._es_hoja(der):
            self.visitar(izq)
            self.emisor.instr("ADD R1, R5, R0", "R1 = operando izquierdo")
            self._cargar_hoja(der, "R2")
        elif self._es_hoja(izq):
            self.visitar(der)
            self.emisor.instr("ADD R2, R5, R0", "R2 = operando derecho")
            self._cargar_hoja(izq, "R1")
        else:
            self.visitar(izq)
            self.emisor.instr("PUSH R5", "preservar operando izquierdo (relativo a R6/SP)")
            self.visitar(der)
            self.emisor.instr("ADD R2, R5, R0", "R2 = operando derecho")
            self.emisor.instr("POP R1", "R1 = operando izquierdo (restaurado de la pila)")

    # ------------------------------------------------------------------
    # 5.5 Hojas: literales, sizeof e identificadores
    # ------------------------------------------------------------------

    def _visitar_constante(self, nodo: NodoAST) -> None:
        constante = self._valor_constante(nodo)
        assert constante is not None
        self.cargar_constante("R5", constante[0], f"R5 = {constante[1]}")

    visitar_LiteralEntero = _visitar_constante
    visitar_LiteralBooleano = _visitar_constante
    visitar_LiteralCaracter = _visitar_constante
    visitar_LiteralFlotante = _visitar_constante

    def visitar_Sizeof(self, nodo: Sizeof) -> None:
        if not isinstance(nodo.simbolo, int):
            raise ErrorGeneracion("sizeof sin tamano resuelto por el analizador semantico", nodo)
        self._visitar_constante(nodo)

    def visitar_Identificador(self, nodo: Identificador) -> None:
        self._tipo(nodo)
        self._cargar_hoja(nodo, "R5")

    # ------------------------------------------------------------------
    # 5.6 Coerción de tipos (IEEE 754)
    # ------------------------------------------------------------------

    def visitar_CoercionTipo(self, nodo: CoercionTipo) -> None:
        constante = self._valor_constante(nodo)
        if constante is not None:
            self.cargar_constante("R5", constante[0], f"R5 = {constante[1]}")
            return
        self.visitar(nodo.expresion)
        if nodo.destino == "float" and nodo.origen != "float":
            self._llamar_fpu(RUTINA_INT_A_FLOAT, mover_r5_a_r1=True,
                             comentario="R5 = (float) R1  [int64 -> IEEE 754]")
        elif nodo.destino != "float" and nodo.origen == "float":
            self._llamar_fpu(RUTINA_FLOAT_A_INT, mover_r5_a_r1=True,
                             comentario="R5 = (int) R1  [IEEE 754 -> int64, truncado a cero]")
        # int/char/bool entre sí comparten la palabra de 64 bits: no se emite nada

    def _llamar_fpu(self, rutina: str, mover_r5_a_r1: bool = False, comentario: str = "") -> None:
        if mover_r5_a_r1:
            self.emisor.instr("ADD R1, R5, R0", f"R1 = argumento de {rutina}")
        self.rutinas_fpu_usadas.add(rutina)
        self.emisor.instr(f"CALL {rutina}", comentario or f"enigma64/fpu: R5 = {rutina}(R1, R2)")

    # ------------------------------------------------------------------
    # 5.7 Expresiones unarias
    # ------------------------------------------------------------------

    def visitar_ExpresionUnaria(self, nodo: ExpresionUnaria) -> None:
        constante = self._valor_constante(nodo)
        if constante is not None:
            self.cargar_constante("R5", constante[0], f"R5 = {constante[1]}")
            return
        op = nodo.operador
        self.visitar(nodo.operando)
        if op == "+":
            return
        if op == "-":
            if self._es_float(nodo):
                # IEEE 754 §5.5.1: negate() solo invierte el bit de signo. Es exacto
                # para ±0, ±inf y NaN, a diferencia de FSUB(0.0, x) que da +0 para x = +0.
                self.emisor.instr("ADDI R1, R0, 1", "R1 = 1")
                self.emisor.instr("SHL R1, R1, 63", "R1 = 0x8000000000000000 (bit de signo)")
                self.emisor.instr("XOR R5, R5, R1", "R5 = -R5 (IEEE 754: invertir signo)")
            else:
                self.emisor.instr("SUB R5, R0, R5", "R5 = -R5 (complemento a dos)")
            return
        if op == "~":
            self.emisor.instr("NOT R5", "R5 = ~R5 (bit a bit)")
            return
        if op == "!":
            fin = self.emisor.nueva_etiqueta("NOT_FIN")
            self._probar_verdad(self._tipo(nodo.operando), "R5", destino="R1")
            self.emisor.instr("ADDI R5, R0, 1", "R5 = 1 (supone operando falso)")
            self.emisor.instr("CMP R1, R0", "operando == 0 ?")
            self.emisor.instr(f"JZ {fin}", "falso -> !x = 1")
            self.emisor.instr("ADDI R5, R0, 0", "verdadero -> !x = 0")
            self.emisor.etiqueta(fin)
            return
        raise ErrorGeneracion(f"operador unario no soportado: '{op}'", nodo)

    def _probar_verdad(self, tipo: str, reg: str, destino: Optional[str] = None) -> None:
        """
        Deja las banderas Z/N listas para saltar según la verdad de reg.
        Para float descarta el bit de signo (±0.0 son falsos). Si destino se
        indica, copia el valor probado allí en vez de modificar reg.
        """
        destino = destino or reg
        if tipo == "float":
            self.emisor.instr(f"SHL {destino}, {reg}, 1", f"descartar signo: ±0.0 -> 0 en {destino}")
        elif destino != reg:
            self.emisor.instr(f"ADD {destino}, {reg}, R0", f"{destino} = {reg}")
        else:
            self.emisor.instr(f"CMP {reg}, R0", f"{reg} == 0 ?")

    # ------------------------------------------------------------------
    # 5.8 Expresiones binarias
    # ------------------------------------------------------------------

    def visitar_ExpresionBinaria(self, nodo: ExpresionBinaria) -> None:
        op = nodo.operador
        if op in OPERADORES_LOGICOS:
            self._logica_cortocircuito(nodo)
            return
        if op in OPERADORES_COMPARACION:
            es_float = self._es_float(nodo.izquierda) or self._es_float(nodo.derecha)
            self._evaluar_operandos(nodo.izquierda, nodo.derecha)
            if es_float:
                self._comparar_flotantes(op)
            else:
                self._comparar_enteros(op)
            return
        if self._es_float(nodo):
            if op not in RUTINAS_FPU_ARITMETICAS:
                raise ErrorGeneracion(f"operador '{op}' no definido para float", nodo)
            self._evaluar_operandos(nodo.izquierda, nodo.derecha)
            rutina = RUTINAS_FPU_ARITMETICAS[op]
            self._llamar_fpu(rutina, comentario=f"R5 = R1 {op} R2 (IEEE 754, enigma64/fpu {rutina})")
            return
        if op in OPERADORES_DESPLAZAMIENTO:
            self._desplazamiento(nodo)
            return
        self._evaluar_operandos(nodo.izquierda, nodo.derecha)
        if op in OPERACIONES_ALU_RR:
            self.emisor.instr(f"{OPERACIONES_ALU_RR[op]} R5, R1, R2", f"R5 = R1 {op} R2 (ALU 64 b)")
            return
        if op == "%":
            self.emisor.instr("DIV R3, R1, R2", "R3 = R1 / R2 (truncado hacia cero)")
            self.emisor.instr("MUL R3, R3, R2", "R3 = (R1 / R2) * R2")
            self.emisor.instr("SUB R5, R1, R3", "R5 = R1 % R2 = R1 - (R1 / R2) * R2")
            return
        raise ErrorGeneracion(f"operador binario no soportado: '{op}'", nodo)

    def _desplazamiento(self, nodo: ExpresionBinaria) -> None:
        # '>>' sobre int con signo usa ASR (desplazamiento aritmético, conserva el signo)
        mnem = "SHL" if nodo.operador == "<<" else "ASR"
        constante = self._valor_constante(nodo.derecha)
        if constante is not None:
            n = constante[0] & 63
            self.visitar(nodo.izquierda)
            self.emisor.instr(f"{mnem} R5, R5, {n}", f"R5 = R5 {nodo.operador} {n}")
            return
        # La ISA solo tiene desplazamientos con inmediato: bucle de 1 bit por vuelta
        self._evaluar_operandos(nodo.izquierda, nodo.derecha)
        bucle = self.emisor.nueva_etiqueta("SHIFT_BUCLE")
        fin = self.emisor.nueva_etiqueta("SHIFT_FIN")
        self.emisor.instr("ADDI R3, R0, 63", "R3 = 63")
        self.emisor.instr("AND R2, R2, R3", "R2 = cantidad & 63")
        self.emisor.etiqueta(bucle, f"desplazamiento variable R1 {nodo.operador} R2")
        self.emisor.instr("CMP R2, R0", "quedan bits por desplazar?")
        self.emisor.instr(f"JZ {fin}", "R2 == 0 -> terminar")
        self.emisor.instr(f"{mnem} R1, R1, 1", f"R1 = R1 {nodo.operador} 1")
        self.emisor.instr("SUBI R2, R2, 1", "R2 -= 1")
        self.emisor.instr(f"JMP {bucle}", "siguiente bit (absoluto)")
        self.emisor.etiqueta(fin)
        self.emisor.instr("ADD R5, R1, R0", "R5 = resultado")

    # ------------------------------------------------------------------
    # 5.9 Comparaciones
    # ------------------------------------------------------------------

    def _comparar_enteros(self, op: str) -> None:
        """Compara R1 con R2 (enteros con signo de 64 bits) y deja 1/0 en R5."""
        if op in ("==", "!="):
            fin = self.emisor.nueva_etiqueta("CMP_FIN")
            self.emisor.instr("ADDI R5, R0, 0", "R5 = 0 (falso por defecto)")
            self.emisor.instr("CMP R1, R2", f"R1 {op} R2 ?  (Z = 1 si iguales)")
            self.emisor.instr(f"{'JNZ' if op == '==' else 'JZ'} {fin}", "condicion falsa -> R5 = 0")
            self.emisor.instr("ADDI R5, R0, 1", "condicion verdadera -> R5 = 1")
            self.emisor.etiqueta(fin)
            return
        # a < b, a > b = b < a, a <= b = !(b < a), a >= b = !(a < b)
        x, y = ("R1", "R2") if op in ("<", ">=") else ("R2", "R1")
        si, no = (1, 0) if op in ("<", ">") else (0, 1)
        self._menor_con_signo(x, y, si, no, op)

    def _menor_con_signo(self, x: str, y: str, si: int, no: int, op: str) -> None:
        """
        R5 = si cuando x < y (con signo), en otro caso R5 = no.

        CMP calcula x - y. Sin desbordamiento x < y equivale a N = 1; con
        desbordamiento (V = 1) el signo del resultado está invertido y x < y
        equivale a N = 0. Así la comparación es correcta en todo el rango de 64 bits.
        """
        ovf = self.emisor.nueva_etiqueta("CMP_OVF")
        verdadero = self.emisor.nueva_etiqueta("CMP_SI")
        fin = self.emisor.nueva_etiqueta("CMP_FIN")
        self.emisor.instr(f"ADDI R5, R0, {no}", f"R5 = {no} (valor si no se cumple)  [R1 {op} R2]")
        self.emisor.instr(f"CMP {x}, {y}", f"banderas de {x} - {y}")
        self.emisor.instr(f"JV {ovf}", "hubo desbordamiento con signo")
        self.emisor.instr(f"JN {verdadero}", f"sin V: N = 1 -> {x} < {y}")
        self.emisor.instr(f"JMP {fin}", f"{x} >= {y}")
        self.emisor.etiqueta(ovf)
        self.emisor.instr(f"JN {fin}", f"con V: N = 1 -> {x} >= {y}")
        self.emisor.etiqueta(verdadero)
        self.emisor.instr(f"ADDI R5, R0, {si}", f"R5 = {si} ({x} < {y})")
        self.emisor.etiqueta(fin)

    def _comparar_flotantes(self, op: str) -> None:
        """
        CALL FCMP: R5 = -1 (A < B), 0 (A == B), 1 (A > B) o 2 (unordered, NaN).
        Se traduce a 1/0 en R5 según IEEE 754: toda comparación con NaN es
        falsa salvo '!='.
        """
        self._llamar_fpu(RUTINA_FCMP, comentario="R5 = FCMP(R1, R2): -1 <, 0 ==, 1 >, 2 NaN")
        verdadero = self.emisor.nueva_etiqueta("FCMP_SI")
        fin = self.emisor.nueva_etiqueta("FCMP_FIN")
        self.emisor.instr("ADD R1, R5, R0", "R1 = resultado de FCMP")
        self.emisor.instr("ADDI R5, R0, 0", "R5 = 0 (falso por defecto)")
        if op in ("==", "!="):
            self.emisor.instr("CMP R1, R0", "FCMP == 0 ?")
            self.emisor.instr(f"{'JNZ' if op == '==' else 'JZ'} {fin}", "condicion falsa")
        elif op in ("<", ">"):
            esperado = -1 if op == "<" else 1
            self.emisor.instr(f"ADDI R2, R0, {esperado}", f"R2 = {esperado}")
            self.emisor.instr("CMP R1, R2", f"FCMP == {esperado} ?")
            self.emisor.instr(f"JNZ {fin}", "condicion falsa")
        else:  # '<=' o '>='
            esperado = -1 if op == "<=" else 1
            self.emisor.instr(f"ADDI R2, R0, {esperado}", f"R2 = {esperado}")
            self.emisor.instr("CMP R1, R2", f"FCMP == {esperado} ?")
            self.emisor.instr(f"JZ {verdadero}", "estrictamente cumple")
            self.emisor.instr("CMP R1, R0", "FCMP == 0 ?")
            self.emisor.instr(f"JNZ {fin}", "ni igual ni ordenado -> falso")
        self.emisor.etiqueta(verdadero)
        self.emisor.instr("ADDI R5, R0, 1", "condicion verdadera -> R5 = 1")
        self.emisor.etiqueta(fin)

    # ------------------------------------------------------------------
    # 5.10 Operadores lógicos con cortocircuito
    # ------------------------------------------------------------------

    def _logica_cortocircuito(self, nodo: ExpresionBinaria) -> None:
        es_and = nodo.operador == "&&"
        corto = self.emisor.nueva_etiqueta("AND_FALSO" if es_and else "OR_VERDADERO")
        fin = self.emisor.nueva_etiqueta("AND_FIN" if es_and else "OR_FIN")
        salto = "JZ" if es_and else "JNZ"
        motivo = "izquierdo falso -> no evaluar derecho" if es_and else "izquierdo verdadero -> no evaluar derecho"

        self.visitar(nodo.izquierda)
        self._probar_verdad(self._tipo(nodo.izquierda), "R5")
        self.emisor.instr(f"{salto} {corto}", motivo)
        self.visitar(nodo.derecha)
        self._probar_verdad(self._tipo(nodo.derecha), "R5")
        self.emisor.instr(f"{salto} {corto}", "derecho decide")
        self.emisor.instr(f"ADDI R5, R0, {1 if es_and else 0}", f"resultado {nodo.operador} = {1 if es_and else 0}")
        self.emisor.instr(f"JMP {fin}")
        self.emisor.etiqueta(corto)
        self.emisor.instr(f"ADDI R5, R0, {0 if es_and else 1}", f"resultado {nodo.operador} = {0 if es_and else 1}")
        self.emisor.etiqueta(fin)


# ---------------------------------------------------------------------------
# 6. Programa autónomo de una expresión (pruebas y traza paso a paso)
# ---------------------------------------------------------------------------

def generar_programa_expresion(
    expr: NodoAST,
    tablas_lexicas: Optional[GestorTablasSimbolos] = None,
    tam_marco: int = 0,
) -> str:
    """
    Programa completo que evalúa expr, deja el resultado en R5 y ejecuta HLT.

    Inicializa SP = BP = 0x00400000; si tam_marco > 0 abre un marco con
    ENTER tam_marco, de modo que las locales [BP - k] quedan relativas a
    BP = 0x00400000 - 8. Si la expresión usa la FPU, se enlaza al final el
    código fuente de enigma64/fpu/ en la misma unidad de ensamblado.
    """
    gen = GeneradorCodigoSPL(tablas_lexicas=tablas_lexicas)
    e = gen.emisor
    e.comentario("Programa SPL generado por GeneradorCodigoSPL (Integrante 5)")
    e.comentario(f"Codigo de usuario desde 0x{DIRECCION_BASE_CODIGO:08X}")
    e.etiqueta("SPL_INICIO")
    gen.cargar_constante("SP", DIRECCION_PILA_INICIAL, f"SP = 0x{DIRECCION_PILA_INICIAL:08X} (tope de pila)")
    e.instr("ADD BP, SP, R0", "BP = SP")
    if tam_marco > 0:
        e.instr(f"ENTER {tam_marco}", f"marco de {tam_marco} B: locales en [BP - k]")
    gen.generar_expresion(expr)
    e.instr("HLT", "resultado en R5 (RV)")
    asm = gen.codigo_asm()
    if gen.rutinas_fpu_usadas:
        from enigma64.fpu import CODIGO_FPU_ASM

        usadas = ", ".join(sorted(gen.rutinas_fpu_usadas))
        asm += f"\n; ===== Biblioteca FPU IEEE 754 (enigma64/fpu/) - rutinas usadas: {usadas} =====\n"
        asm += CODIGO_FPU_ASM
    return asm


def ensamblar_programa(asm: str, direccion_base: int = DIRECCION_BASE_CODIGO) -> bytes:
    """
    Ensambla el programa y verifica que el código no invada la sección de
    datos globales (0x00201000), donde el analizador semántico ubica las globales.
    """
    binario = ensamblar(asm, direccion_base=direccion_base)
    fin = direccion_base + len(binario)
    if direccion_base < BASE_DATOS_GLOBAL < fin:
        raise ErrorGeneracion(
            f"el codigo ocupa 0x{direccion_base:08X}..0x{fin:08X} e invade la base de datos "
            f"global 0x{BASE_DATOS_GLOBAL:08X}"
        )
    return binario


# ---------------------------------------------------------------------------
# 7. Compilación de una expresión SPL con sus declaraciones globales
# ---------------------------------------------------------------------------

#: Función envoltorio: la expresión se analiza como sentencia-expresión, así el
#: semántico infiere su tipo sin imponer un tipo de retorno.
_ENVOLTORIO = "spl_expresion_evaluada"


@dataclass
class VariableGlobal:
    """Global escalar del programa con su dirección absoluta en la sección de datos."""

    nombre: str
    tipo: str
    direccion: int
    desplazamiento: int
    valor_inicial: Optional[int] = None     # patrón de 64 bits (IEEE 754 si float)
    es_const: bool = False


@dataclass
class CompilacionExpresion:
    """Resultado completo de compilar una expresión (lo consumen la CLI y la GUI)."""

    ok: bool
    expresion: str
    declaraciones: str
    tipo: str = ""
    asm: str = ""
    binario: Optional[bytes] = None
    errores: List[Tuple[str, int, str]] = None          # (etapa, línea, mensaje)
    globales: List[VariableGlobal] = None
    mapa_pc: Dict[int, int] = None                       # dirección -> línea del .asm (base 1)
    fin_usuario: int = DIRECCION_BASE_CODIGO             # primera dirección tras el HLT de usuario
    rutinas_fpu: Tuple[str, ...] = ()
    direccion_base: int = DIRECCION_BASE_CODIGO

    def __post_init__(self) -> None:
        self.errores = list(self.errores or [])
        self.globales = list(self.globales or [])
        self.mapa_pc = dict(self.mapa_pc or {})

    @property
    def lineas_asm(self) -> List[str]:
        return self.asm.splitlines()

    def instruccion_en(self, direccion: int) -> str:
        """Texto de la instrucción (sin comentario) ensamblada en esa dirección."""
        linea = self.mapa_pc.get(direccion)
        if linea is None:
            return "?"
        return self.lineas_asm[linea - 1].split(";", 1)[0].strip()

    def global_(self, nombre: str) -> Optional[VariableGlobal]:
        return next((g for g in self.globales if g.nombre == nombre), None)


def mapa_pc_a_linea(asm: str, direccion_base: int = DIRECCION_BASE_CODIGO) -> Dict[int, int]:
    """
    Dirección de cada instrucción -> número de línea (base 1) en el texto .asm.
    Reproduce la primera pasada del ensamblador (comentarios ';'/'#', etiquetas
    'X:' y tabla oficial de longitudes 1..5 B).
    """
    import re

    mapa: Dict[int, int] = {}
    pc = direccion_base
    for numero, original in enumerate(asm.splitlines(), start=1):
        linea = re.split(r"[#;]", original)[0].strip()
        while ":" in linea:
            linea = linea.split(":", 1)[1].strip()
        if not linea:
            continue
        mapa[pc] = numero
        pc += _calcular_longitud(linea.split(None, 1)[0].upper(), [], numero)
    return mapa


def valor_a_bits(tipo: str, valor) -> int:
    """Convierte un valor de usuario (número o texto) al patrón de 64 bits de su tipo."""
    if isinstance(valor, str):
        texto = valor.strip()
        if tipo == "float":
            valor = float(texto)
        elif tipo == "bool" and texto.lower() in ("true", "false"):
            valor = texto.lower() == "true"
        elif tipo == "char" and len(texto) == 3 and texto[0] == texto[-1] == "'":
            valor = ord(texto[1])
        else:
            valor = int(texto, 0)
    if tipo == "float":
        return float_a_bits(float(valor))
    return int(valor) & MASK64


def interpretar_valor(tipo: str, bits: int):
    """Interpreta un patrón de 64 bits según el tipo SPL (float, int con signo, bool...)."""
    if tipo == "float":
        return bits_a_float(bits)
    return a_con_signo_64(bits)


def compilar_expresion_spl(
    expresion: str,
    declaraciones: str = "",
    direccion_base: int = DIRECCION_BASE_CODIGO,
) -> CompilacionExpresion:
    """
    Pipeline completo de una expresión: Lexer -> Parser -> Semántico -> Generador
    -> Ensamblador. Nunca lanza por un programa mal escrito: los errores vuelven
    en CompilacionExpresion.errores con su etapa y línea.
    """
    from spl.compilador.ast_nodos import Declarador, SentenciaExpresion
    from spl.compilador.parser import CompiladorParser
    from spl.compilador.semantico import AnalizadorSemantico

    resultado = CompilacionExpresion(ok=False, expresion=expresion, declaraciones=declaraciones,
                                     direccion_base=direccion_base)
    fuente = f"{declaraciones}\nvoid {_ENVOLTORIO}() {{\n{expresion.strip().rstrip(';')};\n}}\n"

    lineas_declaraciones = declaraciones.count("\n") + 1

    def registrar(etapa: str, linea: int, mensaje: str) -> None:
        # Las líneas posteriores a las declaraciones pertenecen al envoltorio:
        # se reportan como 'en la expresion' (línea 0) para no confundir al usuario.
        if linea > lineas_declaraciones:
            linea, mensaje = 0, f"en la expresion: {mensaje}"
        resultado.errores.append((etapa, linea, mensaje))

    parser = CompiladorParser()
    ast, errores_sintacticos = parser.analizar(fuente)
    for e in parser.errores_lexicos:
        registrar("lexico", getattr(e, "linea", 0), getattr(e, "mensaje", str(e)))
    for e in errores_sintacticos:
        registrar("sintactico", e.linea, e.mensaje)
    if resultado.errores:
        return resultado

    semantico = AnalizadorSemantico(tablas_lexicas=parser.tablas, exigir_main=False).analizar(ast)
    for e in semantico.errores:
        registrar("semantico", e.linea, e.mensaje)
    if resultado.errores:
        return resultado

    sentencia = next(n for n in ast.recorrer() if isinstance(n, SentenciaExpresion))
    expr = sentencia.expresion
    resultado.tipo = expr.tipo_inferido or ""

    # Globales escalares con su valor inicial constante (si lo tienen)
    auxiliar = GeneradorCodigoSPL(tablas_lexicas=parser.tablas)
    for decl in (n for n in ast.recorrer() if isinstance(n, Declarador)):
        sim = decl.simbolo
        if not (isinstance(sim, SimboloVariable) and sim.ubicacion == "global"):
            continue
        if not sim.tipo.es_escalar or sim.tipo.es_tda or not sim.tipo.es_primitivo:
            continue
        inicial = None
        if decl.inicializador is not None:
            constante = auxiliar.valor_constante(decl.inicializador)
            if constante is not None:
                inicial = constante[0]
                if sim.tipo.base == "float" and decl.inicializador.tipo_inferido != "float":
                    inicial = float_a_bits(float(a_con_signo_64(inicial)))
        resultado.globales.append(VariableGlobal(
            nombre=sim.nombre, tipo=str(sim.tipo), direccion=BASE_DATOS_GLOBAL + sim.desplazamiento,
            desplazamiento=sim.desplazamiento, valor_inicial=inicial, es_const=sim.es_const,
        ))

    try:
        asm = generar_programa_expresion(expr, parser.tablas)
        binario = ensamblar_programa(asm, direccion_base)
    except ErrorGeneracion as exc:
        resultado.errores.append(("generador", exc.linea, exc.mensaje))
        return resultado
    except Exception as exc:  # error del ensamblador
        resultado.errores.append(("ensamblador", 0, f"{type(exc).__name__}: {exc}"))
        return resultado

    resultado.asm = asm
    resultado.binario = binario
    resultado.mapa_pc = mapa_pc_a_linea(asm, direccion_base)
    lineas = asm.splitlines()
    hlt = next(pc for pc, n in sorted(resultado.mapa_pc.items())
               if lineas[n - 1].split(";", 1)[0].strip().upper() == "HLT")
    resultado.fin_usuario = hlt + 1
    resultado.rutinas_fpu = tuple(sorted(r for r in _RUTINAS_CONOCIDAS if f"CALL {r}" in asm.split("HLT")[0]))
    resultado.ok = True
    return resultado


_RUTINAS_CONOCIDAS = (*RUTINAS_FPU_ARITMETICAS.values(), RUTINA_FCMP, RUTINA_INT_A_FLOAT, RUTINA_FLOAT_A_INT)


# ---------------------------------------------------------------------------
# 8. Volcado binario estricto (0s y 1s) - mejora #2 de la retroalimentación
# ---------------------------------------------------------------------------

def formatear_binario(comp: CompilacionExpresion, incluir_fpu: bool = False) -> str:
    """
    Una fila por instrucción con su dirección, su tamaño real (1 a 5 B) y sus
    bits agrupados por byte:
        [Dir 0x00200000 | 4 B] 00010100 01010000 00000000 00101010 -> ADDI R5, R0, 42
    """
    if comp.binario is None:
        return ""
    direcciones = sorted(comp.mapa_pc)
    filas = [f"; Volcado binario (base de codigo usuario 0x{comp.direccion_base:08X})"]
    for i, direccion in enumerate(direcciones):
        if not incluir_fpu and direccion >= comp.fin_usuario:
            filas.append(f"; ... biblioteca FPU desde 0x{direccion:08X} "
                         f"({comp.direccion_base + len(comp.binario) - direccion} B, use --con-fpu)")
            break
        siguiente = direcciones[i + 1] if i + 1 < len(direcciones) else comp.direccion_base + len(comp.binario)
        crudo = comp.binario[direccion - comp.direccion_base:siguiente - comp.direccion_base]
        bits = " ".join(f"{b:08b}" for b in crudo)
        relativo = direccion - comp.direccion_base
        filas.append(
            f"[Dir 0x{direccion:08X} (+0x{relativo:04X}) | {len(crudo)} B] {bits.ljust(44)} -> "
            f"{comp.instruccion_en(direccion)}"
        )
    return "\n".join(filas) + "\n"


# ---------------------------------------------------------------------------
# 9. Traza paso a paso (instrucción por instrucción)
# ---------------------------------------------------------------------------

REGISTROS_TRAZA = ("R1", "R2", "R3", "R4", "R5", "SP", "BP")


@dataclass
class PasoTraza:
    """Estado de la máquina después de ejecutar una instrucción."""

    numero: int
    pc: int
    instruccion: str
    en_fpu: bool
    registros: Dict[str, int]
    banderas: Dict[str, int]
    detenido: bool = False

    def texto(self) -> str:
        regs = " ".join(f"{n}={a_con_signo_64(self.registros[n])}" if n not in ("SP", "BP")
                        else f"{n}=0x{self.registros[n]:08X}" for n in REGISTROS_TRAZA)
        flags = "".join(b if self.banderas.get(b) else "-" for b in ("Z", "N", "C", "V"))
        return f"{self.numero:>6}  0x{self.pc:08X}  {self.instruccion:<28} {flags}  {regs}"


def paso_desde_instantanea(comp: CompilacionExpresion, numero: int, pc: int,
                           instantanea: Dict, detenido: bool = False) -> PasoTraza:
    """Construye un PasoTraza a partir de BancoRegistros.snapshot() (formato oficial)."""
    regs = instantanea.get("registros", {})
    nombres = {"SP": "R6", "BP": "R7"}
    valores = {n: int(regs.get(nombres.get(n, n), {}).get("valor", 0)) for n in REGISTROS_TRAZA}
    return PasoTraza(
        numero=numero, pc=pc, instruccion=comp.instruccion_en(pc),
        en_fpu=pc >= comp.fin_usuario, registros=valores,
        banderas=dict(instantanea.get("banderas", {})), detenido=detenido,
    )


def ejecutar_en_cpu(
    comp: CompilacionExpresion,
    valores: Optional[Dict[str, object]] = None,
    trazar: bool = False,
    max_instrucciones: int = 2_000_000,
):
    """
    Carga el binario en una máquina nueva (RAM + banco + CPU de enigma64),
    siembra las globales y ejecuta hasta HLT.
    Devuelve (valor de R5 interpretado, bits de R5, lista de PasoTraza).
    """
    from enigma64.cpu import CPU
    from enigma64.memoria import RAMMemory
    from enigma64.registros import BancoRegistros

    if not comp.ok or comp.binario is None:
        raise ErrorGeneracion("la compilacion tiene errores; no se puede ejecutar")
    ram = RAMMemory()
    banco = BancoRegistros()
    cpu = CPU(ram=ram, banco=banco)
    for i, byte in enumerate(comp.binario):
        ram.mem_write(comp.direccion_base + i, byte, 1, check_alignment=False)
    for direccion, bits in valores_iniciales(comp, valores).items():
        ram.mem_write(direccion, bits, 8)
    banco.pc = comp.direccion_base

    traza: List[PasoTraza] = []
    n = 0
    while not cpu.detenido:
        if n >= max_instrucciones:
            raise ErrorGeneracion(f"la CPU no se detuvo en {max_instrucciones} instrucciones")
        pc = banco.pc
        cpu.paso_instruccion()
        n += 1
        if trazar:
            traza.append(paso_desde_instantanea(comp, n, pc, banco.snapshot(), cpu.detenido))
    bits = banco.leer(5)
    return interpretar_valor(comp.tipo, bits), bits, traza


def valores_iniciales(comp: CompilacionExpresion, valores: Optional[Dict[str, object]] = None) -> Dict[int, int]:
    """Dirección -> patrón de 64 bits de cada global (inicializador, luego valores del usuario)."""
    memoria: Dict[int, int] = {}
    for g in comp.globales:
        if g.valor_inicial is not None:
            memoria[g.direccion] = g.valor_inicial & MASK64
    for nombre, valor in (valores or {}).items():
        g = comp.global_(nombre)
        if g is None:
            raise ErrorGeneracion(f"'{nombre}' no es una variable global escalar del programa")
        memoria[g.direccion] = valor_a_bits(g.tipo, valor)
    return memoria


def resumir_traza(traza: List[PasoTraza], incluir_fpu: bool = False) -> List[PasoTraza]:
    """Oculta los pasos internos de la FPU: cada CALL se ve como un único paso."""
    return traza if incluir_fpu else [p for p in traza if not p.en_fpu]


# ---------------------------------------------------------------------------
# 10. CLI: python -m spl.compilador.generador
# ---------------------------------------------------------------------------

def _argumentos(argv=None):
    import argparse

    ap = argparse.ArgumentParser(
        prog="python -m spl.compilador.generador",
        description="Generador de codigo SPL -> Enigma-64 (expresiones, ALU 64 b y FPU IEEE 754)",
    )
    ap.add_argument("expresion", help='expresion SPL, p. ej. "g * 2.5 + k"')
    ap.add_argument("-d", "--declaraciones", default="",
                    help='declaraciones globales, p. ej. "float g = 4.0; int k = 3;"')
    ap.add_argument("-f", "--archivo", help="archivo .spl con las declaraciones globales (se preprocesa)")
    ap.add_argument("--emitir-pre", action="store_true",
                    help="con --archivo, guarda el codigo precompilado <archivo>.pre")
    ap.add_argument("-o", "--salida", help="guarda el .asm generado en este archivo")
    ap.add_argument("--binario", action="store_true", help="muestra el volcado binario 0/1 por instruccion")
    ap.add_argument("--ejecutar", action="store_true", help="ejecuta en la CPU y muestra R5")
    ap.add_argument("--paso-a-paso", action="store_true",
                    help="ejecuta mostrando registros y banderas tras cada instruccion")
    ap.add_argument("--con-fpu", action="store_true",
                    help="incluye las instrucciones internas de la FPU en --binario y --paso-a-paso")
    ap.add_argument("-v", "--valor", action="append", default=[], metavar="NOMBRE=VALOR",
                    help="valor inicial de una global (se puede repetir)")
    ap.add_argument("--sin-asm", action="store_true", help="no imprime el .asm en pantalla")
    return ap.parse_args(argv)


def main(argv=None) -> int:
    import sys

    args = _argumentos(argv)
    declaraciones = args.declaraciones
    if args.archivo:
        from spl.preprocesador.motor import exportar_archivo_pre, preprocesar_archivo

        if args.emitir_pre:
            ruta_pre, pre = exportar_archivo_pre(args.archivo)
            sys.stderr.write(f"[PREPROCESADOR] codigo precompilado emitido: {ruta_pre}\n")
        else:
            pre = preprocesar_archivo(args.archivo)
        declaraciones = f"{pre.texto}\n{declaraciones}"

    comp = compilar_expresion_spl(args.expresion, declaraciones)
    if not comp.ok:
        for etapa, linea, mensaje in comp.errores:
            donde = f"linea {linea}: " if linea else ""
            sys.stderr.write(f"[{etapa.upper()}] {donde}{mensaje}\n")
        return 1

    if args.salida:
        with open(args.salida, "w", encoding="utf-8") as f:
            f.write(comp.asm)
        sys.stderr.write(f"[GENERADOR] ensamblador guardado en {args.salida}\n")
    if not args.sin_asm:
        print(comp.asm if args.con_fpu else comp.asm.split("\n; ===== Biblioteca FPU")[0])
    print(f"; tipo de la expresion: {comp.tipo}  |  codigo: {len(comp.binario)} B en "
          f"0x{comp.direccion_base:08X}  |  rutinas FPU: {', '.join(comp.rutinas_fpu) or 'ninguna'}")
    for g in comp.globales:
        print(f";   global {g.tipo} {g.nombre} @ 0x{g.direccion:08X} "
              f"(base 0x{BASE_DATOS_GLOBAL:08X} + {g.desplazamiento})")
    if args.binario:
        print(formatear_binario(comp, incluir_fpu=args.con_fpu))

    if args.ejecutar or args.paso_a_paso:
        valores = dict(v.split("=", 1) for v in args.valor)
        try:
            valor, bits, traza = ejecutar_en_cpu(comp, valores, trazar=args.paso_a_paso)
        except Exception as exc:
            sys.stderr.write(f"[CPU] {type(exc).__name__}: {exc}\n")
            return 2
        if args.paso_a_paso:
            print(f"{'paso':>6}  {'PC':<10}  {'instruccion':<28} ZNCV  registros despues del paso")
            visibles = resumir_traza(traza, args.con_fpu)
            for paso in visibles:
                print(paso.texto())
            ocultos = len(traza) - len(visibles)
            if ocultos:
                print(f";   ({ocultos} instrucciones internas de la FPU ocultas; use --con-fpu)")
        print(f"; R5 (RV) = 0x{bits:016X} = {valor}  ({comp.tipo})")
    return 0


__all__ = [
    "VariableGlobal",
    "CompilacionExpresion",
    "compilar_expresion_spl",
    "mapa_pc_a_linea",
    "valor_a_bits",
    "interpretar_valor",
    "formatear_binario",
    "PasoTraza",
    "paso_desde_instantanea",
    "ejecutar_en_cpu",
    "valores_iniciales",
    "resumir_traza",
    "main",
    "DIRECCION_BASE_CODIGO",
    "DIRECCION_PILA_INICIAL",
    "RUTINAS_FPU_ARITMETICAS",
    "RUTINA_FCMP",
    "RUTINA_INT_A_FLOAT",
    "RUTINA_FLOAT_A_INT",
    "ErrorGeneracion",
    "GeneracionPendiente",
    "LineaASM",
    "EmisorASM",
    "GeneradorCodigoSPL",
    "MASK64",
    "a_con_signo_64",
    "descomponer_constante_64",
    "float_a_bits",
    "bits_a_float",
    "texto_expresion",
    "generar_programa_expresion",
    "ensamblar_programa",
]


if __name__ == "__main__":
    raise SystemExit(main())
