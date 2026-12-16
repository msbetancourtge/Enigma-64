"""
Generador de Código del Compilador SPL -> Ensamblador nativo de Enigma-64.
Parte 1 (Integrante 5): Expresiones, ALU de 64 bits y FPU IEEE 754 binary64.
Parte 2 (Integrante 6): Funciones, marcos de pila (ENTER/LEAVE/RET), memoria
global/local, arreglos 1D, matrices 2D Row-Major, TDA (struct/tda), cadenas,
llamadas y estructuras de control de flujo.
Taller 02, Literales d y e.

Contrato de entrada y salida (Matriz de Modularidad, etapa 5):
- Entrada: ProgramaAST anotado por AnalizadorSemantico (tipo_inferido y simbolo
  en cada nodo, nodos CoercionTipo ya insertados) + TablaSimbolosSemantica +
  TablaNum de GestorTablasSimbolos (atributo patron_ieee754_hex de cada literal).
- Transformación: recorrido Visitante de todo el AST y emisión de instrucciones
  del ISA de Enigma-64. Las operaciones float se traducen a CALL hacia las
  subrutinas reales de enigma64/fpu/.
- Salida: texto programa.asm con comentarios de trazabilidad (línea fuente,
  base de cada dirección relativa y desplazamiento REL16 de cada salto). El
  texto es un módulo reubicable: las globales y las cadenas se direccionan con
  LA Rd, DATOS+desplazamiento y la zona se declara con `.bss DATOS, tamaño`;
  ensamblar_programa_completo lo ensambla como ModuloObjeto y el enlazador lo
  ubica (con la FPU como segundo módulo) en la dirección de carga elegida.

Convención de evaluación y ABI de Enigma-64:
- R0 = 0 cableado; R1..R4 = argumentos 1..4 (y temporales de expresión);
  R5 (RV) = valor de retorno y acumulador de expresiones; R6 (SP) = puntero de
  pila (inicia en 0xF0000000, el fin de la región de pila: el primer dato queda en
  0xEFFFFFF8); R7 (BP) = puntero de marco.
- Marco (contrato 2 del proyecto RTE): [BP + 0] = BP anterior (enlace de
  control), [BP + 8] = retorno, [BP + 16] = enlace de acceso, [BP + 24] en
  adelante = argumentos 5+. El llamador apila los argumentos 5+ de derecha a
  izquierda, luego el enlace de acceso, hace CALL y limpia la pila al volver.
- Funciones anidadas (SPL v3): cada una se emite tras el epílogo de su padre.
  Las variables de una contenedora se alcanzan siguiendo enlaces de acceso
  (modo 'enlaces', casos de Aho Fig. 7.11) o con DISPLAY[profundidad] en la
  zona estática (modo 'display'); en ese modo [BP + 16] guarda el DISPLAY que
  la función restaura al volver.
- Toda función respalda R1..R4 en su marco tras ENTER para evitar que las
  subrutinas FPU o expresiones los sobreescriban.
"""

from __future__ import annotations

import re
import struct
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Set, Tuple

from enigma64.cargador import STACK_END
from enigma64.ensamblador import _calcular_longitud, ensamblar_modulo
from spl.compilador.ast_nodos import (
    AccesoCampo,
    AccesoIndice,
    Asignacion,
    Bloque,
    ClausulaCase,
    ClausulaDefault,
    CoercionTipo,
    DeclaracionVariable,
    Declarador,
    DefinicionFuncion,
    DefinicionTDA,
    DefinicionTypedef,
    ExpresionBinaria,
    ExpresionUnaria,
    ExprNew,
    ExprNull,
    Identificador,
    IncrementoDecremento,
    ListaInicializadores,
    LiteralBooleano,
    LiteralCadena,
    LiteralCaracter,
    LiteralEntero,
    LiteralFlotante,
    LlamadaFuncion,
    NodoAST,
    ProgramaAST,
    SentenciaBreak,
    SentenciaContinue,
    SentenciaDelete,
    SentenciaDoWhile,
    SentenciaExpresion,
    SentenciaFor,
    SentenciaGC,
    SentenciaIf,
    SentenciaReturn,
    SentenciaSwitch,
    SentenciaVacia,
    SentenciaWhile,
    Sizeof,
    VisitanteAST,
)
from spl.compilador.rt_errores import (
    CODIGO_RT_ERRORES_ASM,
    POLITICAS_HEAP,
    RUTINA_ALLOC,
    RUTINA_CHECK_NULL,
    RUTINA_ERROR,
    RUTINA_FREE,
    RUTINA_GC_COLLECT,
    RUTINA_HEAP_INIT,
    RUTINA_PRINT_CHAR,
    RUTINA_PRINT_INT,
    RUTINA_PRINT_STR,
    SIMBOLO_HEAP,
    TAMANO_HEAP_DEFECTO,
    TAMANO_HEAP_MAX,
    TAMANO_HEAP_MIN,
    cargar_modulos_runtime_disponibles,
    modulo_rt_errores,
    simbolo_exportado_por,
    validar_opciones_heap,
)
from spl.compilador.semantico import (
    MAPA_ASIGNACION_COMPUESTA,
    SIMBOLO_DATOS,
    TAMANO_CABECERA_MATRIZ,
    TAMANO_PALABRA,
    DescriptorCampo,
    DescriptorTipoTDA,
    FirmaFuncion,
    ResultadoSemantico,
    SimboloVariable,
    TablaSimbolosSemantica,
    TipoResuelto,
)
from spl.compilador.tablas import GestorTablasSimbolos
from spl.enlazador.enlace import EnlazadorEnigma, ResultadoEnlace
from spl.enlazador.objeto import ModuloObjeto

# ---------------------------------------------------------------------------
# 1. Constantes de la arquitectura y del ABI
# ---------------------------------------------------------------------------

DIRECCION_BASE_CODIGO: int = 0x00200000   # direccion de carga por defecto (el programa es reubicable)
DIRECCION_PILA_INICIAL: int = STACK_END   # 0xF0000000 (enigma64/cargador.py); 1.er dato en 0xEFFFFFF8
OFFSET_ENLACE_ACCESO: int = 16            # [BP + 16]: enlace de acceso (o DISPLAY guardado)
SIMBOLO_DISPLAY: str = "DISPLAY"          # .bss: DISPLAY[d] = BP del marco activo de profundidad d
MODOS_ACCESO: Tuple[str, ...] = ("enlaces", "display")
RUTINA_CHECK_STACK: str = "RT_CHECK_STACK"   # runtime: choque pila-montículo y recursión infinita
MASK64: int = (1 << 64) - 1
BIT_SIGNO_64: int = 1 << 63

IMM16_MIN: int = -0x8000
IMM16_MAX: int = 0x7FFF

# Subrutinas reales de enigma64/fpu/ (las etiquetas existen tal cual en los .s)
RUTINAS_FPU_ARITMETICAS: Dict[str, str] = {"+": "FADD", "-": "FSUB", "*": "FMUL", "/": "FDIV"}
RUTINA_FCMP: str = "FCMP"
RUTINA_INT_A_FLOAT: str = "FPU_INT_TO_FLOAT"     # fconv.s (el PDF la llama FCONV_INT_A_FLOAT)
RUTINA_FLOAT_A_INT: str = "FPU_FLOAT_TO_INT"     # fconv.s (el PDF la llama FCONV_FLOAT_A_INT)
VALOR_FLOAT_UNO_BITS: int = 0x3FF0000000000000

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

_RE_DIMENSIONES_TIPO = re.compile(r"((?:\[\d*\])+)$")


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
    if isinstance(nodo, ExprNew):
        return f"new {nodo.tipo}"
    if isinstance(nodo, ExprNull):
        return "null"
    if isinstance(nodo, AccesoIndice):
        return f"{texto_expresion(nodo.base)}[{texto_expresion(nodo.indice)}]"
    if isinstance(nodo, AccesoCampo):
        return f"{texto_expresion(nodo.base)}{'->' if nodo.por_puntero else '.'}{nodo.campo}"
    if isinstance(nodo, LlamadaFuncion):
        args = ", ".join(texto_expresion(a) for a in nodo.argumentos)
        return f"{texto_expresion(nodo.funcion)}({args})"
    return type(nodo).__name__


def _parsear_tipo_inferido(texto: Optional[str]) -> TipoResuelto:
    """Reconstruye un TipoResuelto a partir de la cadena anotada en nodo.tipo_inferido."""
    if not texto or texto == "<error>":
        return TipoResuelto(base=texto or "void")
    dims: Tuple[Optional[int], ...] = ()
    base_txt = texto.strip()
    m = _RE_DIMENSIONES_TIPO.search(base_txt)
    if m:
        dims_str = m.group(1)
        base_txt = base_txt[: m.start()].strip()
        dims = tuple(
            int(part) if part else None
            for part in re.findall(r"\[(\d*)\]", dims_str)
        )
    if base_txt.startswith("ref "):
        referido = _parsear_tipo_inferido(base_txt[len("ref ") :].strip())
        return TipoResuelto(base="ref", dimensiones=dims, referido=referido)
    clase_tda: Optional[str] = None
    if base_txt.startswith("struct "):
        clase_tda = "struct"
        base_txt = base_txt[len("struct ") :].strip()
    elif base_txt.startswith("tda "):
        clase_tda = "tda"
        base_txt = base_txt[len("tda ") :].strip()
    return TipoResuelto(base=base_txt, dimensiones=dims, clase_tda=clase_tda)


#: Modo biblioteca: bandera (.bss local) que dice si el módulo ya inicializó sus
#: globales y cadenas, y rutina local que lo hace la primera vez que se llama a
#: una de sus funciones (una biblioteca no tiene punto de entrada propio).
SIMBOLO_MODULO_INICIADO = "SPL_MODULO_INICIADO"
RUTINA_INIT_MODULO = "SPL_INIT_MODULO"


def funciones_exportadas(programa: ProgramaAST) -> Tuple[str, ...]:
    """Etiquetas FN_<nombre> de las funciones de primer nivel definidas en el archivo."""
    return tuple(
        f"FN_{fn.nombre}" for fn in programa.funciones() if not fn.es_prototipo and fn.cuerpo is not None
    )


def _programa_usa_heap(programa: ProgramaAST) -> bool:
    """True si el AST usa operaciones de montículo dinámico (new, delete o gc())."""
    for nodo in programa.recorrer():
        if isinstance(nodo, (ExprNew, SentenciaDelete, SentenciaGC)):
            return True
    return False


# ---------------------------------------------------------------------------
# 5. Generador de código (Parte 1: expresiones + Parte 2: programa y memoria)
# ---------------------------------------------------------------------------

class GeneradorCodigoSPL(VisitanteAST):
    """
    Traduce el AST anotado (expresiones, declaraciones, memoria, TDA, control
    de flujo y funciones) a ensamblador nativo de Enigma-64.

    Uso típico:
        gen = GeneradorCodigoSPL(tablas_lexicas=parser.tablas, tabla_semantica=sem.tabla)
        asm = gen.generar_programa(ast, sem.tabla)
    """

    def __init__(
        self,
        tablas_lexicas: Optional[GestorTablasSimbolos] = None,
        emisor: Optional[EmisorASM] = None,
        tabla_semantica: Optional[TablaSimbolosSemantica] = None,
        modo_acceso: str = "enlaces",
        verificar_pila: bool = False,
        politica_heap: str = "first-fit",
        tam_heap: int = TAMANO_HEAP_DEFECTO,
        forzar_heap: bool = False,
        modo_biblioteca: bool = False,
    ) -> None:
        if modo_acceso not in MODOS_ACCESO:
            raise ValueError(f"modo de acceso '{modo_acceso}' invalido: use {' o '.join(MODOS_ACCESO)}")
        politica_ok, tam_ok = validar_opciones_heap(politica_heap, tam_heap)
        self.tablas = tablas_lexicas
        self.emisor = emisor if emisor is not None else EmisorASM()
        self.tabla_semantica = tabla_semantica
        self.modo_acceso = modo_acceso
        # RT_CHECK_STACK en cada prólogo: lo activa quien enlace el runtime (rt_heap.asm)
        self.verificar_pila = verificar_pila
        # Configuración del montículo dinámico (SPL v3 - Integrante 4)
        self.politica_heap: str = politica_ok
        self.tam_heap: int = tam_ok
        self.forzar_heap: bool = forzar_heap
        self.usa_heap: bool = forzar_heap
        # Biblioteca (.tobj): sin SPL_INICIO ni main; exporta sus funciones, el
        # programa que la enlaza es quien fija la pila e inicializa el montículo.
        self.modo_biblioteca: bool = modo_biblioteca
        self.rutinas_fpu_usadas: Set[str] = set()
        self.rutinas_runtime_usadas: Set[str] = set()
        self._anidadas_pendientes: List[DefinicionFuncion] = []

        # Estado de la Parte 2 (funciones, marcos, bucles y literales de cadena)
        self._funcion_actual: Optional[FirmaFuncion] = None
        self._etiqueta_retorno: Optional[str] = None
        self._tam_locales_actual: int = 0
        self._offsets_params_reg: Dict[int, int] = {}
        self._pila_bucles: List[Tuple[Optional[str], str]] = []
        self._cadenas_literales: List[Tuple[int, bytes]] = []
        self._mapa_cadenas: Dict[str, int] = {}
        self._offset_cadenas_actual: Optional[int] = None

    # ------------------------------------------------------------------
    # 5.1 API pública
    # ------------------------------------------------------------------

    def generar_programa(
        self,
        programa: ProgramaAST,
        tabla_semantica: Optional[TablaSimbolosSemantica] = None,
    ) -> str:
        """Traduce un ProgramaAST completo a texto ensamblador de Enigma-64."""
        if tabla_semantica is not None:
            self.tabla_semantica = tabla_semantica
        self.visitar(programa)
        return self.codigo_asm()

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
    # 5.2 Parámetros, tipos y utilidades de direccionamiento (Parte 2)
    # ------------------------------------------------------------------

    def _offset_parametro_bp(self, simbolo: SimboloVariable, nodo: NodoAST) -> int:
        """Desplazamiento respecto a R7/BP del parámetro dentro de la función actual."""
        if simbolo.base_relativa == "R7/BP":
            return simbolo.desplazamiento
        if self._delta_nivel(nodo) > 0:   # respaldo de R1..R4 en el marco de la contenedora
            duena = self.tabla_semantica.buscar_funcion(simbolo.funcion) if self.tabla_semantica else None
            if duena is None:
                raise ErrorGeneracion(f"parametro '{simbolo.nombre}' sin funcion duena", nodo)
            return -(duena.tam_locales + TAMANO_PALABRA * (simbolo.desplazamiento + 1))
        if self._funcion_actual is None:
            raise GeneracionPendiente(
                f"acceso al parametro '{simbolo.nombre}': el prologo que copia R1..R4 al marco "
                "pertenece a la Parte 2 del generador (Integrante 6)",
                nodo,
            )
        offset = self._offsets_params_reg.get(simbolo.desplazamiento)
        if offset is None:
            offset = -(self._tam_locales_actual + TAMANO_PALABRA * (simbolo.desplazamiento + 1))
        return offset

    def operando_parametro(self, simbolo: SimboloVariable, nodo: NodoAST, base: str = "BP") -> Tuple[str, str]:
        """Devuelve (operando_memoria, comentario) de un parámetro, relativo al BP de su marco."""
        k = self._offset_parametro_bp(simbolo, nodo)
        signo = "-" if k < 0 else "+"
        return (f"[{base} {signo} {abs(k)}]",
                f"parametro '{simbolo.nombre}' @ [{base} {signo} {abs(k)}] ({self._relativo_a(simbolo, base)})")

    # ------------------------------------------------------------------
    # Funciones anidadas: marco de una variable, enlace de acceso y display
    # ------------------------------------------------------------------

    @staticmethod
    def _delta_nivel(nodo: NodoAST) -> int:
        """Niveles entre el uso y la definición que anotó el semántico (0 = marco actual)."""
        return getattr(nodo, "delta_nivel", 0) or 0

    @staticmethod
    def _relativo_a(sim: SimboloVariable, base: str) -> str:
        return "relativo a R7/BP" if base == "BP" else f"relativo al BP de '{sim.funcion}' en {base}"

    def _marco_de(self, sim: SimboloVariable, nodo: NodoAST, reg: str) -> str:
        """
        Registro con el BP del marco donde vive sim (local o parámetro): BP si es
        de la función actual. Si es de una contenedora (delta_nivel = k > 0), deja
        ese BP en reg: en modo 'enlaces' sigue k enlaces de acceso desde [BP + 16];
        en modo 'display' lee DISPLAY[profundidad de sim].
        """
        k = self._delta_nivel(nodo)
        if k <= 0:
            return "BP"
        if self.modo_acceso == "display":
            self._cargar_direccion_display(reg, sim.profundidad)
            self.emisor.instr(f"LOAD {reg}, [{reg} + 0]",
                              f"{reg} = DISPLAY[{sim.profundidad}] = BP de '{sim.funcion}'")
            return reg
        for i in range(k):
            self.emisor.instr(f"LOAD {reg}, [{'BP' if i == 0 else reg} + {OFFSET_ENLACE_ACCESO}]",
                              f"{reg} = enlace de acceso {i + 1} de {k} (hacia '{sim.funcion}')")
        return reg

    def _cargar_direccion_display(self, reg: str, profundidad: int) -> None:
        """reg = &DISPLAY[profundidad] (LA: el enlazador ubica DISPLAY en la zona estática)."""
        self.emisor.instr(f"LA {reg}, {SIMBOLO_DISPLAY}+{TAMANO_PALABRA * profundidad}",
                          f"{reg} = &DISPLAY[{profundidad}] (reubicable)")

    def _apilar_enlace(self, profundidad: int, saltos: Optional[int], nombre: str) -> None:
        """
        Apila, justo antes del CALL, lo que el llamado encuentra en [BP + 16]. Solo
        usa R5: R1..R4 ya llevan los argumentos.
          - display: el DISPLAY[profundidad] vigente, que el llamado restaura al volver.
          - enlaces, llamado de primer nivel: 0 (no tiene función contenedora).
          - enlaces, Aho Fig. 7.11, saltos = prof_llamador - prof_llamado + 1:
            caso 1 (0): el BP del llamador; caso 2 (1): el enlace del llamador;
            caso 3 (k > 1): se sube k enlaces por la cadena de acceso.
        """
        if self.modo_acceso == "display":
            self._cargar_direccion_display("R5", profundidad)
            self.emisor.instr("LOAD R5, [R5 + 0]", f"R5 = DISPLAY[{profundidad}] vigente")
            self.emisor.instr("PUSH R5", f"[BP + 16] de {nombre}: DISPLAY[{profundidad}] a restaurar")
            return
        if profundidad <= 1:
            self.emisor.instr("PUSH R0", f"[BP + 16] de {nombre}: sin enlace de acceso (primer nivel)")
            return
        if saltos is None:
            raise ErrorGeneracion(f"llamada a '{nombre}' sin saltos_enlace del analizador semantico")
        if saltos == 0:
            self.emisor.instr("PUSH BP", f"enlace de acceso de {nombre} = BP del llamador (caso 1: hija directa)")
            return
        caso = "caso 2: misma profundidad" if saltos == 1 else f"caso 3: {saltos} enlaces"
        self.emisor.instr(f"LOAD R5, [BP + {OFFSET_ENLACE_ACCESO}]", f"R5 = enlace de acceso del llamador ({caso})")
        for _ in range(saltos - 1):
            self.emisor.instr(f"LOAD R5, [R5 + {OFFSET_ENLACE_ACCESO}]", "R5 = un nivel mas arriba en la cadena")
        self.emisor.instr("PUSH R5", f"enlace de acceso de {nombre}")

    def _emitir_verificacion_pila(self, linea: int, nombre: str) -> None:
        """
        RT_CHECK_STACK(R1 = SP, R2 = línea): el runtime detecta choque pila-montículo o
        recursión sin fin. Va tras respaldar R1..R4, así que la rutina puede usar R1..R5;
        debe conservar SP, BP y la pila y volver con RET.
        """
        self.emisor.instr("ADD R1, SP, R0", f"R1 = SP con el marco de {nombre} reservado")
        self.cargar_constante("R2", linea, f"R2 = linea {linea} (para el mensaje de error)")
        self.emisor.instr(f"CALL {RUTINA_CHECK_STACK}", "runtime: choque pila-monticulo o recursion infinita")

    def _profundidad_maxima(self) -> int:
        if self.tabla_semantica is None:
            return 1
        return max((f.profundidad for f in self.tabla_semantica.todas_las_funciones()), default=1)

    def _tipos_tda(self) -> Dict[str, DescriptorTipoTDA]:
        return self.tabla_semantica.tipos if self.tabla_semantica is not None else {}

    def _tipo_resuelto_de_nodo(self, nodo: NodoAST) -> TipoResuelto:
        if isinstance(nodo, Identificador) and isinstance(nodo.simbolo, SimboloVariable):
            return nodo.simbolo.tipo
        if isinstance(nodo, AccesoCampo) and isinstance(nodo.simbolo, DescriptorCampo):
            return nodo.simbolo.tipo
        return _parsear_tipo_inferido(nodo.tipo_inferido)

    def _tamano_elemento_tipo(self, tipo: TipoResuelto) -> int:
        return tipo.tamano_elemento(self._tipos_tda())

    def _sumar_constante_a_reg(self, dest: str, base: str, delta: int, comentario: str = "") -> None:
        """Emite dest = base + delta manejando deltas fuera de 16 bits con signo."""
        if delta == 0:
            if dest != base:
                self.emisor.instr(f"ADD {dest}, {base}, R0", comentario or f"{dest} = {base}")
            elif comentario:
                self.emisor.comentario(comentario)
            return
        if 0 < delta <= IMM16_MAX:
            self.emisor.instr(f"ADDI {dest}, {base}, {_imm(delta)}", comentario)
            return
        if IMM16_MIN <= delta < 0:
            # SUBI admite hasta +32767; para -32768 usamos ADDI negativo
            if abs(delta) <= IMM16_MAX:
                self.emisor.instr(f"SUBI {dest}, {base}, {_imm(abs(delta))}", comentario)
            else:
                self.emisor.instr(f"ADDI {dest}, {base}, {delta}", comentario)
            return
        scratch = "R4" if dest != "R4" and base != "R4" else "R3"
        self.cargar_constante(scratch, delta, f"{scratch} = {delta}")
        self.emisor.instr(f"ADD {dest}, {base}, {scratch}", comentario)

    def _cargar_direccion_datos(self, reg: str, desplazamiento: int, comentario: str = "") -> None:
        """reg = DATOS + desplazamiento (LA: el enlazador fija la dirección final)."""
        self.emisor.instr(f"LA {reg}, {SIMBOLO_DATOS}+{desplazamiento}", comentario)

    def _almacenar_en_global(self, reg_valor: str, desplazamiento: int, nombre: str) -> None:
        """Almacena reg_valor (que no debe ser R3) en la global DATOS + desplazamiento."""
        self._cargar_direccion_datos("R3", desplazamiento, f"R3 = dir de {nombre} (reubicable)")
        self.emisor.instr(
            f"STORE {reg_valor}, [R3 + 0]",
            f"{nombre} @ {SIMBOLO_DATOS} + {desplazamiento} = {reg_valor}",
        )

    def _almacenar_en_bp(self, reg_valor: str, offset: int, nombre: str) -> None:
        """Almacena reg_valor en [BP +/- offset] (relativo a R7/BP)."""
        if IMM16_MIN <= offset <= IMM16_MAX:
            signo = "-" if offset < 0 else "+"
            self.emisor.instr(
                f"STORE {reg_valor}, [BP {signo} {abs(offset)}]",
                f"{nombre} @ [BP {signo} {abs(offset)}] (relativo a R7/BP) = {reg_valor}",
            )
            return
        self._sumar_constante_a_reg("R3", "BP", offset, f"R3 = BP {offset:+d} (relativo a R7/BP)")
        self.emisor.instr(f"STORE {reg_valor}, [R3 + 0]", f"{nombre} = {reg_valor}")

    def _almacenar_en_base_mas_offset(
        self, reg_valor: str, reg_base: str, offset: int, comentario: str = ""
    ) -> None:
        """Almacena reg_valor en [reg_base + offset] respetando límites de Off16."""
        if IMM16_MIN <= offset <= IMM16_MAX:
            signo = "-" if offset < 0 else "+"
            self.emisor.instr(f"STORE {reg_valor}, [{reg_base} {signo} {abs(offset)}]", comentario)
            return
        scratch = "R4" if reg_base != "R4" and reg_valor != "R4" else "R2"
        self.cargar_constante(scratch, offset, f"{scratch} = offset {offset}")
        self.emisor.instr(f"ADD {scratch}, {reg_base}, {scratch}", f"{scratch} = dir efectiva")
        self.emisor.instr(f"STORE {reg_valor}, [{scratch} + 0]", comentario)

    def _emitir_direccion(self, nodo: NodoAST, reg: str = "R5") -> TipoResuelto:
        """
        Calcula la dirección efectiva de `nodo` (Identificador, AccesoIndice o
        AccesoCampo) y la deja en `reg` (por defecto R5). Devuelve su TipoResuelto.
        """
        if isinstance(nodo, Identificador):
            sim = nodo.simbolo
            if not isinstance(sim, SimboloVariable):
                raise ErrorGeneracion(f"identificador '{nodo.nombre}' sin simbolo semantico", nodo)
            if sim.ubicacion == "global":
                self._cargar_direccion_datos(
                    reg,
                    sim.desplazamiento,
                    f"{reg} = Base({nodo.nombre}) @ {SIMBOLO_DATOS} + {sim.desplazamiento}",
                )
                return sim.tipo
            base = self._marco_de(sim, nodo, reg)
            if sim.por_referencia:
                op, com = self.operando_parametro(sim, nodo, base)
                self.emisor.instr(f"LOAD {reg}, {op}", f"{reg} = dir base (por referencia) de {com}")
            elif sim.ubicacion == "local":
                signo = "-" if sim.desplazamiento < 0 else "+"
                self._sumar_constante_a_reg(
                    reg,
                    base,
                    sim.desplazamiento,
                    f"{reg} = Base({nodo.nombre}) @ [{base} {signo} {abs(sim.desplazamiento)}] "
                    f"({self._relativo_a(sim, base)})",
                )
            else:
                k = self._offset_parametro_bp(sim, nodo)
                signo = "-" if k < 0 else "+"
                self._sumar_constante_a_reg(
                    reg,
                    base,
                    k,
                    f"{reg} = dir param '{nodo.nombre}' @ [{base} {signo} {abs(k)}] ({self._relativo_a(sim, base)})",
                )
            return sim.tipo

        if isinstance(nodo, AccesoCampo):
            desc_campo: Optional[DescriptorCampo] = (
                nodo.simbolo if isinstance(nodo.simbolo, DescriptorCampo) else None
            )
            if nodo.por_puntero:
                # p->campo (SPL v3): evaluar puntero en montículo, verificar nulo y sumar offset
                self.generar_expresion(nodo.base)
                self._marcar_runtime(RUTINA_CHECK_NULL, RUTINA_ERROR)
                self.emisor.instr("ADD R1, R5, R0", f"R1 = ptr ({texto_expresion(nodo.base)})")
                self.cargar_constante("R2", nodo.linea, f"R2 = linea {nodo.linea} (chequeo puntero nulo)")
                self.emisor.instr(f"CALL {RUTINA_CHECK_NULL}", "verificar ptr != null (preserva R1)")
                if desc_campo is None:
                    t_ptr = self._tipo_resuelto_de_nodo(nodo.base)
                    t_tda = t_ptr.referido if t_ptr.es_ref else None
                    if t_tda is not None and t_tda.es_tda:
                        desc_tda = self._tipos_tda().get(t_tda.base)
                        if desc_tda is not None:
                            desc_campo = desc_tda.obtener_campo(nodo.campo)
                if desc_campo is None:
                    raise ErrorGeneracion(f"campo '->{nodo.campo}' sin descriptor semantico", nodo)
                self._sumar_constante_a_reg(
                    reg,
                    "R1",
                    desc_campo.offset,
                    f"{reg} = ptr + {desc_campo.offset} (->{nodo.campo}, campo en monticulo)",
                )
                return desc_campo.tipo

            t_base = self._emitir_direccion(nodo.base, "R5")
            if desc_campo is None and t_base.es_tda:
                desc_tda = self._tipos_tda().get(t_base.base)
                if desc_tda is not None:
                    desc_campo = desc_tda.obtener_campo(nodo.campo)
            if desc_campo is None:
                raise ErrorGeneracion(f"campo '.{nodo.campo}' sin descriptor semantico", nodo)
            self._sumar_constante_a_reg(
                reg,
                "R5",
                desc_campo.offset,
                f"{reg} = Base(TDA) + {desc_campo.offset} (.{nodo.campo}, relativo a instancia TDA)",
            )
            return desc_campo.tipo

        if isinstance(nodo, AccesoIndice):
            t_base = self._tipo_resuelto_de_nodo(nodo.base)
            tam_elem = self._tamano_elemento_tipo(t_base)
            self._emitir_direccion(nodo.base, "R5")
            self.emisor.instr("PUSH R5", "preservar direccion base en pila (relativo a R6/SP)")
            self.generar_expresion(nodo.indice)
            self.emisor.instr("POP R3", "R3 = direccion base recuperada")

            if len(t_base.dimensiones) == 2:
                dim_c = t_base.dimensiones[1]
                if dim_c is not None:
                    self.cargar_constante("R4", dim_c, f"R4 = {dim_c} columnas")
                else:
                    self.emisor.instr("LOAD R4, [R3 - 8]", "R4 = C desde cabecera [Base - 8]")
                self.emisor.instr("MUL R1, R5, R4", "R1 = fila * C")
                nota_idx = "fila * C"
            else:
                self.emisor.instr("ADD R1, R5, R0", "R1 = indice")
                nota_idx = "indice"

            if tam_elem == 8:
                self.emisor.instr("SHL R1, R1, 3", f"R1 = ({nota_idx}) << 3 (palabras de 8 B)")
            else:
                self.cargar_constante("R4", tam_elem, f"R4 = tamano elemento ({tam_elem} B)")
                self.emisor.instr("MUL R1, R1, R4", f"R1 = ({nota_idx}) * {tam_elem}")

            self.emisor.instr(
                f"ADD {reg}, R3, R1",
                f"{reg} = Base + desplazamiento (relativo a direccion base)",
            )
            return TipoResuelto(
                base=t_base.base,
                dimensiones=t_base.dimensiones[1:],
                es_const=t_base.es_const,
                clase_tda=t_base.clase_tda,
                referido=t_base.referido,
            )

        raise ErrorGeneracion(f"expresion sin direccion en memoria: '{type(nodo).__name__}'", nodo)

    def _copiar_bloque_memoria(
        self, reg_dst: str, reg_src: str, tamano_bytes: int, descripcion: str = ""
    ) -> None:
        """Copia un bloque alineado a 8 bytes desde [reg_src] hacia [reg_dst]."""
        for off in range(0, tamano_bytes, TAMANO_PALABRA):
            if IMM16_MIN <= off <= IMM16_MAX:
                self.emisor.instr(
                    f"LOAD R1, [{reg_src} + {off}]",
                    f"copiar {descripcion} +{off} B (rel. a origen)",
                )
                self.emisor.instr(
                    f"STORE R1, [{reg_dst} + {off}]",
                    f"copiar {descripcion} +{off} B (rel. a destino)",
                )
            else:
                self.cargar_constante("R2", off, f"R2 = offset {off}")
                self.emisor.instr(f"ADD R1, {reg_src}, R2", "dir origen")
                self.emisor.instr("LOAD R1, [R1 + 0]", f"leer +{off} B")
                self.emisor.instr(f"ADD R2, {reg_dst}, R2", "dir destino")
                self.emisor.instr("STORE R1, [R2 + 0]", f"escribir +{off} B")

    def _inicializar_subcabeceras_tda(
        self,
        tipo_tda: TipoResuelto,
        reg_base: str,
        offset_base: int = 0,
    ) -> None:
        """Inicializa [Base - 16]=F y [Base - 8]=C de cualquier matriz anidada en un TDA."""
        desc_tda = self._tipos_tda().get(tipo_tda.base)
        if desc_tda is None:
            return
        for campo in desc_tda.campos:
            if campo.tipo.es_matriz:
                filas = int(campo.tipo.dimensiones[0] or 1)
                cols = int(campo.tipo.dimensiones[1] or 1)
                off_datos = offset_base + campo.offset
                self.cargar_constante("R4", filas, f"cabecera {desc_tda.nombre}.{campo.nombre}: F = {filas}")
                self._almacenar_en_base_mas_offset(
                    "R4", reg_base, off_datos - 16,
                    f"[{reg_base} + {off_datos - 16}] = {filas} (cabecera F)",
                )
                self.cargar_constante("R4", cols, f"cabecera {desc_tda.nombre}.{campo.nombre}: C = {cols}")
                self._almacenar_en_base_mas_offset(
                    "R4", reg_base, off_datos - 8,
                    f"[{reg_base} + {off_datos - 8}] = {cols} (cabecera C)",
                )
            elif campo.tipo.es_tda and campo.tipo.es_escalar:
                self._inicializar_subcabeceras_tda(campo.tipo, reg_base, offset_base + campo.offset)
            elif campo.tipo.es_tda and campo.tipo.es_arreglo:
                dim = int(campo.tipo.dimensiones[0] or 0)
                tam_elem = self._tamano_elemento_tipo(campo.tipo)
                for idx in range(dim):
                    self._inicializar_subcabeceras_tda(
                        TipoResuelto(base=campo.tipo.base, clase_tda=campo.tipo.clase_tda),
                        reg_base,
                        offset_base + campo.offset + idx * tam_elem,
                    )

    def _cargar_base_simbolo(self, sim: SimboloVariable, reg: str, nombre: str) -> None:
        """Carga en reg la dirección base de una variable declarada (global o local)."""
        if sim.ubicacion == "global":
            self._cargar_direccion_datos(
                reg, sim.desplazamiento, f"{reg} = Base({nombre}) @ {SIMBOLO_DATOS} + {sim.desplazamiento}"
            )
        else:
            signo = "-" if sim.desplazamiento < 0 else "+"
            self._sumar_constante_a_reg(
                reg,
                "BP",
                sim.desplazamiento,
                f"{reg} = Base({nombre}) @ [BP {signo} {abs(sim.desplazamiento)}] (relativo a R7/BP)",
            )

    def _emitir_inicializacion_variable(self, decl: Declarador, es_global: bool) -> None:
        """Emite la inicialización en RAM/pila de una variable escalar, 1D, 2D o TDA."""
        sim = decl.simbolo
        if not isinstance(sim, SimboloVariable):
            raise ErrorGeneracion(f"declarador '{decl.nombre}' sin simbolo semantico", decl)
        tipo = sim.tipo

        # 1. Escalar primitivo o string
        if tipo.es_escalar and not tipo.es_tda:
            if decl.inicializador is None:
                return
            self.generar_expresion(decl.inicializador)
            if es_global:
                self._almacenar_en_global("R5", sim.desplazamiento, decl.nombre)
            else:
                self._almacenar_en_bp("R5", sim.desplazamiento, decl.nombre)
            return

        # 2. TDA escalar: inicializar cabeceras de submatrices si las tiene
        if tipo.es_tda and tipo.es_escalar:
            self._cargar_base_simbolo(sim, "R3", decl.nombre)
            self._inicializar_subcabeceras_tda(tipo, "R3")
            if decl.inicializador is not None and not isinstance(decl.inicializador, ListaInicializadores):
                self.emisor.instr("PUSH R3", f"preservar dir destino TDA '{decl.nombre}'")
                self.generar_expresion(decl.inicializador)
                self.emisor.instr("POP R3", "R3 = dir destino")
                self.emisor.instr("ADD R4, R5, R0", "R4 = dir origen")
                self._copiar_bloque_memoria("R3", "R4", sim.tamano_bytes, f"TDA '{decl.nombre}'")
            return

        # 3. Vector 1D
        if tipo.es_arreglo:
            dim0 = int(tipo.dimensiones[0] or 0)
            tam_elem = self._tamano_elemento_tipo(tipo)
            if tipo.es_tda:
                self._cargar_base_simbolo(sim, "R3", decl.nombre)
                elem_tda = TipoResuelto(base=tipo.base, clase_tda=tipo.clase_tda)
                for idx in range(dim0):
                    self._inicializar_subcabeceras_tda(elem_tda, "R3", idx * tam_elem)
            if decl.inicializador is None:
                return
            if tipo.base == "char" and isinstance(decl.inicializador, LiteralCadena):
                self._cargar_base_simbolo(sim, "R3", decl.nombre)
                codigos = [ord(ch) for ch in decl.inicializador.valor] + [0]
                for idx in range(dim0):
                    val = codigos[idx] if idx < len(codigos) else 0
                    self.cargar_constante("R5", val, f"'{decl.nombre}[{idx}]' = {val}")
                    self._almacenar_en_base_mas_offset(
                        "R5", "R3", idx * TAMANO_PALABRA,
                        f"{decl.nombre}[{idx}] (Base + {idx * TAMANO_PALABRA})",
                    )
                return
            if isinstance(decl.inicializador, ListaInicializadores):
                elems = decl.inicializador.elementos
                for idx in range(dim0):
                    off = idx * tam_elem
                    if idx < len(elems):
                        self.generar_expresion(elems[idx])
                        self._cargar_base_simbolo(sim, "R3", decl.nombre)
                        if tipo.es_tda:
                            self.emisor.instr("ADD R4, R5, R0", "R4 = dir origen TDA")
                            self._sumar_constante_a_reg("R3", "R3", off, f"R3 = {decl.nombre}[{idx}]")
                            self._copiar_bloque_memoria("R3", "R4", tam_elem, f"{decl.nombre}[{idx}]")
                        else:
                            self._almacenar_en_base_mas_offset(
                                "R5", "R3", off,
                                f"{decl.nombre}[{idx}] (Base + {off})",
                            )
                    elif not tipo.es_tda:
                        self._cargar_base_simbolo(sim, "R3", decl.nombre)
                        self._almacenar_en_base_mas_offset(
                            "R0", "R3", off,
                            f"{decl.nombre}[{idx}] = 0 (relleno)",
                        )
            return

        # 4. Matriz 2D Row-Major (cabecera [Base - 16]=F, [Base - 8]=C)
        if tipo.es_matriz:
            filas = int(tipo.dimensiones[0] or 1)
            cols = int(tipo.dimensiones[1] or 1)
            tam_elem = self._tamano_elemento_tipo(tipo)
            self._cargar_base_simbolo(sim, "R3", decl.nombre)
            self.cargar_constante("R4", filas, f"cabecera {decl.nombre}: F = {filas}")
            self.emisor.instr("STORE R4, [R3 - 16]", f"[Base({decl.nombre}) - 16] = {filas} (filas F)")
            self.cargar_constante("R4", cols, f"cabecera {decl.nombre}: C = {cols}")
            self.emisor.instr("STORE R4, [R3 - 8]", f"[Base({decl.nombre}) - 8] = {cols} (columnas C)")

            if tipo.es_tda:
                elem_tda = TipoResuelto(base=tipo.base, clase_tda=tipo.clase_tda)
                for idx in range(filas * cols):
                    self._inicializar_subcabeceras_tda(elem_tda, "R3", idx * tam_elem)

            if not isinstance(decl.inicializador, ListaInicializadores):
                return
            filas_init = decl.inicializador.elementos
            for i in range(filas):
                fila_nodo = filas_init[i] if i < len(filas_init) else None
                elems_fila = fila_nodo.elementos if isinstance(fila_nodo, ListaInicializadores) else []
                for j in range(cols):
                    off = (i * cols + j) * tam_elem
                    if j < len(elems_fila):
                        self.generar_expresion(elems_fila[j])
                        self._cargar_base_simbolo(sim, "R3", decl.nombre)
                        if tipo.es_tda:
                            self.emisor.instr("ADD R4, R5, R0", "R4 = dir origen TDA")
                            self._sumar_constante_a_reg("R3", "R3", off, f"R3 = {decl.nombre}[{i}][{j}]")
                            self._copiar_bloque_memoria("R3", "R4", tam_elem, f"{decl.nombre}[{i}][{j}]")
                        else:
                            self._almacenar_en_base_mas_offset(
                                "R5", "R3", off,
                                f"{decl.nombre}[{i}][{j}] (Base + {off})",
                            )
                    elif not tipo.es_tda:
                        self._cargar_base_simbolo(sim, "R3", decl.nombre)
                        self._almacenar_en_base_mas_offset(
                            "R0", "R3", off,
                            f"{decl.nombre}[{i}][{j}] = 0 (relleno)",
                        )

    def visitar_ProgramaAST(self, nodo: ProgramaAST) -> None:
        if self.modo_biblioteca:
            self._emitir_biblioteca(nodo)
            return
        self.usa_heap = self.forzar_heap or _programa_usa_heap(nodo)
        self.emisor.comentario("Programa SPL compilado por GeneradorCodigoSPL (Enigma-64)")
        self.emisor.comentario(
            f"Modulo reubicable: globales y cadenas en {SIMBOLO_DATOS} (.bss) | "
            f"Pila SP: 0x{DIRECCION_PILA_INICIAL:08X}"
        )
        self.emisor.etiqueta("SPL_INICIO", "punto de entrada")
        self.cargar_constante(
            "SP", DIRECCION_PILA_INICIAL, f"SP = 0x{DIRECCION_PILA_INICIAL:08X} (tope de pila)"
        )
        self.emisor.instr("ADD BP, SP, R0", "BP = SP")

        if self.usa_heap:
            self._emitir_inicializacion_heap()

        for decl_var in nodo.variables_globales():
            for decl in decl_var.declaradores:
                self._emitir_inicializacion_variable(decl, es_global=True)

        self.emisor.instr("CALL SPL_INIT_CADENAS", "inicializar literales de cadena en .data")
        self._apilar_enlace(1, None, "main")
        self.emisor.instr("CALL FN_main", "invocar funcion principal main()")
        self._sumar_constante_a_reg("SP", "SP", TAMANO_PALABRA, f"liberar [BP + 16] (+{TAMANO_PALABRA} B)")
        self.emisor.instr("HLT", "fin de ejecucion, resultado en R5 (RV)")

        for fn in nodo.funciones():
            self.visitar_DefinicionFuncion(fn)

        self.emisor.etiqueta("SPL_INIT_CADENAS", "inicializacion de cadenas literales en .data")
        self._emitir_cadenas_literales()
        self.emisor.instr("RET")
        self.emitir_zona_datos()

    def _emitir_biblioteca(self, nodo: ProgramaAST) -> None:
        """
        Módulo de biblioteca: solo sus funciones, exportadas como FN_<nombre>.

        Como no tiene punto de entrada, sus globales y cadenas se inicializan la
        primera vez que se llama a cualquiera de sus funciones de primer nivel
        (SPL_INIT_MODULO, guardada por la bandera SPL_MODULO_INICIADO).
        """
        self.usa_heap = False   # el montículo lo reserva e inicializa el programa principal
        self.emisor.comentario("Modulo de biblioteca SPL compilado por GeneradorCodigoSPL (Enigma-64)")
        self.emisor.comentario(
            f"Sin punto de entrada: exporta {', '.join(funciones_exportadas(nodo)) or 'ninguna funcion'}"
        )
        for fn in nodo.funciones():
            self.visitar_DefinicionFuncion(fn)

        self.emisor.etiqueta(RUTINA_INIT_MODULO, "inicializacion diferida de globales y cadenas del modulo")
        self.emisor.instr(f"LA R5, {SIMBOLO_MODULO_INICIADO}", "R5 = &bandera del modulo")
        self.emisor.instr("ADDI R4, R0, 1", "R4 = 1")
        self.emisor.instr("STORE R4, [R5 + 0]", "marcar el modulo como inicializado")
        for decl_var in nodo.variables_globales():
            for decl in decl_var.declaradores:
                self._emitir_inicializacion_variable(decl, es_global=True)
        self._emitir_cadenas_literales()
        self.emisor.instr("RET")
        self.emitir_zona_datos()

    def _emitir_cadenas_literales(self) -> None:
        """Copia a DATOS los bytes de cada literal de cadena usado por el módulo."""
        for off_cad, raw_bytes in self._cadenas_literales:
            self._cargar_direccion_datos("R3", off_cad, f"R3 = cadena @ {SIMBOLO_DATOS} + {off_cad}")
            for idx, b in enumerate(raw_bytes):
                self.emisor.instr(f"ADDI R4, R0, {b}", f"byte '{chr(b) if 32 <= b < 127 else b}'")
                if idx <= IMM16_MAX:
                    self.emisor.instr(f"STB R4, [R3 + {idx}]", f"cadena[+{idx}]")
                else:
                    self.cargar_constante("R2", idx, f"offset {idx}")
                    self.emisor.instr("ADD R2, R3, R2", "dir byte")
                    self.emisor.instr("STB R4, [R2 + 0]", f"cadena[+{idx}]")

    def _emitir_inicializacion_diferida(self) -> None:
        """Al entrar a una función de biblioteca: si el módulo no se inicializó, hacerlo ahora."""
        listo = self.emisor.nueva_etiqueta("MODULO_LISTO")
        self.emisor.instr(f"LA R5, {SIMBOLO_MODULO_INICIADO}", "R5 = &bandera del modulo")
        self.emisor.instr("LOAD R5, [R5 + 0]", "R5 = 1 si globales y cadenas ya se inicializaron")
        self.emisor.instr("CMP R5, R0")
        self.emisor.instr(f"JNZ {listo}", "ya inicializado")
        self.emisor.instr(f"CALL {RUTINA_INIT_MODULO}", "primera llamada al modulo: inicializar")
        self.emisor.etiqueta(listo)

    @property
    def tamano_datos(self) -> int:
        """Bytes de la zona DATOS: globales del semántico seguidas de las cadenas literales."""
        if self._offset_cadenas_actual is not None:
            return self._offset_cadenas_actual
        return self.tabla_semantica.tamano_datos_globales if self.tabla_semantica is not None else 0

    def emitir_zona_datos(self) -> None:
        """Declara la zona de globales y cadenas; el enlazador la ubica tras el código."""
        self.emisor.instr(
            f".bss {SIMBOLO_DATOS}, {self.tamano_datos}",
            "globales y cadenas, en cero hasta que el programa las inicializa",
        )
        if self.modo_acceso == "display":
            self.emisor.instr(
                f".bss {SIMBOLO_DISPLAY}, {TAMANO_PALABRA * (self._profundidad_maxima() + 1)}",
                "display: DISPLAY[d] = BP del marco activo de profundidad d",
            )
        if self.modo_biblioteca:
            self.emisor.instr(
                f".bss {SIMBOLO_MODULO_INICIADO}, {TAMANO_PALABRA}",
                "bandera: 1 cuando el modulo ya inicializo globales y cadenas",
            )
        if self.usa_heap and not self.modo_biblioteca:
            self.emisor.instr(
                f".bss {SIMBOLO_HEAP}, {self.tam_heap}",
                f"monticulo dinamico ({self.tam_heap} B, politica={self.politica_heap}, alineado a 8 B)",
            )

    def visitar_DefinicionTDA(self, nodo: DefinicionTDA) -> None:
        return None

    def visitar_DefinicionTypedef(self, nodo: DefinicionTypedef) -> None:
        return None

    def visitar_DeclaracionVariable(self, nodo: DeclaracionVariable) -> None:
        for decl in nodo.declaradores:
            self._emitir_inicializacion_variable(decl, es_global=False)

    def visitar_DefinicionFuncion(self, nodo: DefinicionFuncion) -> None:
        if nodo.es_prototipo or nodo.cuerpo is None:
            return None
        if self._funcion_actual is not None:
            # Anidada: se emite después del epílogo del padre, fuera de su cuerpo
            self._anidadas_pendientes.append(nodo)
            return None
        self._emitir_funcion(nodo)
        while self._anidadas_pendientes:
            self._emitir_funcion(self._anidadas_pendientes.pop(0))

    def _emitir_funcion(self, nodo: DefinicionFuncion) -> None:
        firma = nodo.simbolo if isinstance(nodo.simbolo, FirmaFuncion) else None
        if firma is None and self.tabla_semantica is not None:
            firma = self.tabla_semantica.funciones.get(nodo.nombre)
        if firma is None:
            raise ErrorGeneracion(f"funcion '{nodo.nombre}' sin firma semantica", nodo)

        params_reg = [s for s in firma.simbolos_parametros if s.base_relativa == "R1..R4"]
        max_idx_reg = max((s.desplazamiento + 1 for s in params_reg), default=0)
        tam_respaldo = TAMANO_PALABRA * max_idx_reg
        tam_marco = firma.tam_locales + tam_respaldo
        if tam_marco > IMM16_MAX:
            raise ErrorGeneracion(
                f"el marco de pila de '{nodo.nombre}' ({tam_marco} B) excede el limite de ENTER (32767 B)",
                nodo,
            )

        self.emisor.etiqueta(f"FN_{firma.etiqueta}", f"funcion {firma.retorno} {firma.nombre_calificado}()")
        self.emisor.instr(
            f"ENTER {tam_marco}",
            f"prologo: locales={firma.tam_locales} B + respaldo params={tam_respaldo} B (rel. a R7/BP)",
        )

        prev_fn = self._funcion_actual
        prev_etq = self._etiqueta_retorno
        prev_tam = self._tam_locales_actual
        prev_offsets = self._offsets_params_reg

        self._funcion_actual = firma
        self._tam_locales_actual = firma.tam_locales
        self._etiqueta_retorno = self.emisor.nueva_etiqueta(f"RET_{firma.etiqueta.upper()}")
        self._offsets_params_reg = {
            s.desplazamiento: -(firma.tam_locales + TAMANO_PALABRA * (s.desplazamiento + 1))
            for s in params_reg
        }

        try:
            for s in params_reg:
                off = self._offsets_params_reg[s.desplazamiento]
                reg_arg = f"R{s.desplazamiento + 1}"
                self.emisor.instr(
                    f"STORE {reg_arg}, [BP - {abs(off)}]",
                    f"respaldar param '{s.nombre}' ({reg_arg}) en [BP - {abs(off)}] (relativo a R7/BP)",
                )
            if self.verificar_pila:
                self._emitir_verificacion_pila(nodo.linea, nodo.nombre)
            if self.modo_biblioteca and not firma.es_anidada:
                # Los parámetros ya están respaldados en el marco: la rutina puede usar R1..R5
                self._emitir_inicializacion_diferida()
            if self.modo_acceso == "display":
                self._cargar_direccion_display("R5", firma.profundidad)
                self.emisor.instr("STORE BP, [R5 + 0]", f"DISPLAY[{firma.profundidad}] = BP de {nodo.nombre}")
            for elem in nodo.cuerpo.elementos:
                self.visitar(elem)
        finally:
            self.emisor.etiqueta(self._etiqueta_retorno, f"epilogo de {nodo.nombre}")
            if self.modo_acceso == "display":
                self.emisor.instr(f"LOAD R4, [BP + {OFFSET_ENLACE_ACCESO}]",
                                  f"R4 = DISPLAY[{firma.profundidad}] del llamador")
                self._cargar_direccion_display("R3", firma.profundidad)
                self.emisor.instr("STORE R4, [R3 + 0]", f"restaurar DISPLAY[{firma.profundidad}] (R5 intacto)")
            self.emisor.instr("LEAVE", "restaurar SP y BP previos")
            self.emisor.instr("RET", "retornar al llamador (valor en R5)")
            self._funcion_actual = prev_fn
            self._etiqueta_retorno = prev_etq
            self._tam_locales_actual = prev_tam
            self._offsets_params_reg = prev_offsets

    def visitar_Bloque(self, nodo: Bloque) -> None:
        for elem in nodo.elementos:
            self.visitar(elem)

    def visitar_SentenciaVacia(self, nodo: SentenciaVacia) -> None:
        return None

    def visitar_SentenciaExpresion(self, nodo: SentenciaExpresion) -> None:
        self.generar_expresion(nodo.expresion)

    def visitar_SentenciaReturn(self, nodo: SentenciaReturn) -> None:
        if nodo.valor is not None:
            self.generar_expresion(nodo.valor)
        if self._etiqueta_retorno is not None:
            self.emisor.instr(f"JMP {self._etiqueta_retorno}", "retornar de la funcion")
        else:
            self.emisor.instr("LEAVE", "restaurar marco")
            self.emisor.instr("RET", "retornar")

    def visitar_Asignacion(self, nodo: Asignacion) -> None:
        tipo_dest = self._tipo_resuelto_de_nodo(nodo.destino)
        es_escalar_simple = (
            isinstance(nodo.destino, Identificador)
            and isinstance(nodo.destino.simbolo, SimboloVariable)
            and nodo.destino.simbolo.tipo.es_escalar
            and not nodo.destino.simbolo.tipo.es_tda
        )

        if nodo.operador == "=":
            if tipo_dest.es_tda:
                tam_tda = tipo_dest.tamano_bytes(self._tipos_tda())
                self._emitir_direccion(nodo.destino, "R5")
                self.emisor.instr("PUSH R5", "preservar dir destino TDA")
                self.generar_expresion(nodo.valor)
                self.emisor.instr("POP R3", "R3 = dir destino TDA")
                self.emisor.instr("ADD R4, R5, R0", "R4 = dir origen TDA")
                self._copiar_bloque_memoria("R3", "R4", tam_tda, f"TDA '{tipo_dest.base}'")
                self.emisor.instr("ADD R5, R3, R0", "R5 = dir destino")
                return

            if es_escalar_simple:
                assert isinstance(nodo.destino, Identificador)
                self.generar_expresion(nodo.valor)
                op_mem, com = self._operando_variable(nodo.destino, "R3")
                self.emisor.instr(f"STORE R5, {op_mem}", f"{com} = R5")
                return

            self._emitir_direccion(nodo.destino, "R5")
            self.emisor.instr("PUSH R5", "preservar dir destino lvalue (relativo a R6/SP)")
            self.generar_expresion(nodo.valor)
            self.emisor.instr("POP R3", "R3 = dir destino lvalue")
            self.emisor.instr("STORE R5, [R3 + 0]", f"{texto_expresion(nodo.destino)} = R5")
            return

        # Asignación compuesta (+=, -=, *=, /=, %=, &=, |=, ^=, <<=, >>=)
        op_base = MAPA_ASIGNACION_COMPUESTA[nodo.operador]
        es_float = tipo_dest.es_flotante

        if es_escalar_simple:
            assert isinstance(nodo.destino, Identificador)
            op_mem, com = self._operando_variable(nodo.destino, "R3")
            self.emisor.instr(f"LOAD R1, {op_mem}", f"R1 = {com}")
            self.emisor.instr("PUSH R1", "preservar valor actual del destino")
            self.generar_expresion(nodo.valor)
            self.emisor.instr("ADD R2, R5, R0", "R2 = operando derecho")
            self.emisor.instr("POP R1", "R1 = valor actual del destino")
            self._ejecutar_operacion_binaria_r1_r2(op_base, es_float, nodo)
            op_mem, com = self._operando_variable(nodo.destino, "R3")
            self.emisor.instr(f"STORE R5, {op_mem}", f"{com} {nodo.operador} ...")
            return

        self._emitir_direccion(nodo.destino, "R5")
        self.emisor.instr("PUSH R5", "preservar dir destino")
        self.emisor.instr("LOAD R1, [R5 + 0]", "R1 = valor actual en destino")
        self.emisor.instr("PUSH R1", "preservar valor actual en pila")
        self.generar_expresion(nodo.valor)
        self.emisor.instr("ADD R2, R5, R0", "R2 = operando derecho")
        self.emisor.instr("POP R1", "R1 = valor actual")
        self._ejecutar_operacion_binaria_r1_r2(op_base, es_float, nodo)
        self.emisor.instr("POP R3", "R3 = dir destino")
        self.emisor.instr("STORE R5, [R3 + 0]", f"{texto_expresion(nodo.destino)} {nodo.operador} ...")

    def visitar_IncrementoDecremento(self, nodo: IncrementoDecremento) -> None:
        tipo_dest = self._tipo_resuelto_de_nodo(nodo.destino)
        es_inc = nodo.operador == "++"
        es_escalar_simple = (
            isinstance(nodo.destino, Identificador)
            and isinstance(nodo.destino.simbolo, SimboloVariable)
            and nodo.destino.simbolo.tipo.es_escalar
            and not nodo.destino.simbolo.tipo.es_tda
        )

        if es_escalar_simple and not tipo_dest.es_flotante:
            assert isinstance(nodo.destino, Identificador)
            op_mem, com = self._operando_variable(nodo.destino, "R3")
            self.emisor.instr(f"LOAD R5, {op_mem}", f"R5 = {com}")
            mnem = "ADDI" if es_inc else "SUBI"
            self.emisor.instr(f"{mnem} R5, R5, 1", f"R5 {nodo.operador}")
            self.emisor.instr(f"STORE R5, {op_mem}", f"{com} = R5")
            return

        if es_escalar_simple and tipo_dest.es_flotante:
            assert isinstance(nodo.destino, Identificador)
            op_mem, com = self._operando_variable(nodo.destino, "R3")
            self.emisor.instr(f"LOAD R1, {op_mem}", f"R1 = {com}")
            self.cargar_constante("R2", VALOR_FLOAT_UNO_BITS, "R2 = 1.0 IEEE 754")
            rutina = "FADD" if es_inc else "FSUB"
            self._llamar_fpu(rutina, comentario=f"R5 = R1 {nodo.operador[0]} 1.0")
            op_mem, com = self._operando_variable(nodo.destino, "R3")
            self.emisor.instr(f"STORE R5, {op_mem}", f"{com} = R5")
            return

        self._emitir_direccion(nodo.destino, "R5")
        self.emisor.instr("PUSH R5", "preservar dir destino")
        self.emisor.instr("LOAD R1, [R5 + 0]", "R1 = valor actual")
        if tipo_dest.es_flotante:
            self.cargar_constante("R2", VALOR_FLOAT_UNO_BITS, "R2 = 1.0 IEEE 754")
            rutina = "FADD" if es_inc else "FSUB"
            self._llamar_fpu(rutina, comentario=f"R5 = R1 {nodo.operador[0]} 1.0")
        else:
            mnem = "ADDI" if es_inc else "SUBI"
            self.emisor.instr(f"{mnem} R5, R1, 1", f"R5 = R1 {nodo.operador[0]} 1")
        self.emisor.instr("POP R3", "R3 = dir destino")
        self.emisor.instr("STORE R5, [R3 + 0]", f"{texto_expresion(nodo.destino)}{nodo.operador}")

    def visitar_SentenciaIf(self, nodo: SentenciaIf) -> None:
        etq_else = self.emisor.nueva_etiqueta("IF_ELSE")
        etq_fin = self.emisor.nueva_etiqueta("IF_FIN")
        if nodo.sino is None:
            self.generar_condicion(nodo.condicion, etq_fin)
            self.visitar(nodo.entonces)
            self.emisor.etiqueta(etq_fin)
        else:
            self.generar_condicion(nodo.condicion, etq_else)
            self.visitar(nodo.entonces)
            self.emisor.instr(f"JMP {etq_fin}", "fin rama then")
            self.emisor.etiqueta(etq_else)
            self.visitar(nodo.sino)
            self.emisor.etiqueta(etq_fin)

    def visitar_SentenciaSwitch(self, nodo: SentenciaSwitch) -> None:
        etq_fin = self.emisor.nueva_etiqueta("SWITCH_FIN")
        etq_default = self.emisor.nueva_etiqueta("SWITCH_DEFAULT") if nodo.defecto is not None else None
        etiquetas_casos = [self.emisor.nueva_etiqueta("SWITCH_CASE") for _ in nodo.casos]

        self.generar_expresion(nodo.expresion)
        self.emisor.instr("ADD R1, R5, R0", "R1 = selector de switch")
        for caso, etq in zip(nodo.casos, etiquetas_casos):
            val_caso = caso.simbolo
            if not isinstance(val_caso, int):
                raise ErrorGeneracion("etiqueta case sin valor resuelto por el semantico", caso)
            self.cargar_constante("R2", val_caso, f"case {val_caso}")
            self.emisor.instr("CMP R1, R2", f"selector == {val_caso} ?")
            self.emisor.instr(f"JZ {etq}", f"ir a case {val_caso}")

        self.emisor.instr(
            f"JMP {etq_default if etq_default is not None else etq_fin}",
            "ningun case coincide",
        )

        self._pila_bucles.append((None, etq_fin))
        try:
            for caso, etq in zip(nodo.casos, etiquetas_casos):
                self.emisor.etiqueta(etq)
                for elem in caso.cuerpo:
                    self.visitar(elem)
            if nodo.defecto is not None and etq_default is not None:
                self.emisor.etiqueta(etq_default)
                for elem in nodo.defecto.cuerpo:
                    self.visitar(elem)
        finally:
            self._pila_bucles.pop()

        self.emisor.etiqueta(etq_fin)

    def visitar_SentenciaWhile(self, nodo: SentenciaWhile) -> None:
        etq_cond = self.emisor.nueva_etiqueta("WHILE_COND")
        etq_fin = self.emisor.nueva_etiqueta("WHILE_FIN")
        self.emisor.etiqueta(etq_cond)
        self.generar_condicion(nodo.condicion, etq_fin)
        self._pila_bucles.append((etq_cond, etq_fin))
        try:
            self.visitar(nodo.cuerpo)
        finally:
            self._pila_bucles.pop()
        self.emisor.instr(f"JMP {etq_cond}", "siguiente iteracion while")
        self.emisor.etiqueta(etq_fin)

    def visitar_SentenciaDoWhile(self, nodo: SentenciaDoWhile) -> None:
        etq_ini = self.emisor.nueva_etiqueta("DOWHILE_INI")
        etq_cond = self.emisor.nueva_etiqueta("DOWHILE_COND")
        etq_fin = self.emisor.nueva_etiqueta("DOWHILE_FIN")
        self.emisor.etiqueta(etq_ini)
        self._pila_bucles.append((etq_cond, etq_fin))
        try:
            self.visitar(nodo.cuerpo)
        finally:
            self._pila_bucles.pop()
        self.emisor.etiqueta(etq_cond)
        self.generar_condicion(nodo.condicion, etq_fin)
        self.emisor.instr(f"JMP {etq_ini}", "repetir do-while")
        self.emisor.etiqueta(etq_fin)

    def visitar_SentenciaFor(self, nodo: SentenciaFor) -> None:
        if nodo.inicial is not None:
            self.visitar(nodo.inicial)
        etq_cond = self.emisor.nueva_etiqueta("FOR_COND")
        etq_paso = self.emisor.nueva_etiqueta("FOR_PASO")
        etq_fin = self.emisor.nueva_etiqueta("FOR_FIN")
        self.emisor.etiqueta(etq_cond)
        if nodo.condicion is not None:
            self.generar_condicion(nodo.condicion, etq_fin)
        self._pila_bucles.append((etq_paso, etq_fin))
        try:
            self.visitar(nodo.cuerpo)
        finally:
            self._pila_bucles.pop()
        self.emisor.etiqueta(etq_paso)
        if nodo.paso is not None:
            self.visitar(nodo.paso)
        self.emisor.instr(f"JMP {etq_cond}", "siguiente iteracion for")
        self.emisor.etiqueta(etq_fin)

    def visitar_SentenciaBreak(self, nodo: SentenciaBreak) -> None:
        if not self._pila_bucles:
            raise ErrorGeneracion("'break' fuera de un bucle o switch", nodo)
        self.emisor.instr(f"JMP {self._pila_bucles[-1][1]}", "break")

    def visitar_SentenciaContinue(self, nodo: SentenciaContinue) -> None:
        for etq_cont, _etq_brk in reversed(self._pila_bucles):
            if etq_cont is not None:
                self.emisor.instr(f"JMP {etq_cont}", "continue")
                return
        raise ErrorGeneracion("'continue' fuera de un bucle", nodo)

    def visitar_AccesoIndice(self, nodo: AccesoIndice) -> None:
        tipo_res = self._emitir_direccion(nodo, "R5")
        if tipo_res.es_escalar and not tipo_res.es_tda:
            self.emisor.instr("LOAD R5, [R5 + 0]", f"R5 = {texto_expresion(nodo)} ({tipo_res})")

    def visitar_AccesoCampo(self, nodo: AccesoCampo) -> None:
        tipo_res = self._emitir_direccion(nodo, "R5")
        if tipo_res.es_escalar and not tipo_res.es_tda:
            self.emisor.instr("LOAD R5, [R5 + 0]", f"R5 = {texto_expresion(nodo)} ({tipo_res})")

    def visitar_LlamadaFuncion(self, nodo: LlamadaFuncion) -> None:
        nombre = nodo.nombre
        if nombre is None:
            raise ErrorGeneracion("llamada indirecta no soportada", nodo)
        firma = nodo.simbolo if isinstance(nodo.simbolo, FirmaFuncion) else None
        if firma is None and self.tabla_semantica is not None:
            firma = self.tabla_semantica.funciones.get(nombre)
        if firma is not None and not firma.definida and not firma.es_intrinseca and not firma.es_externa:
            raise ErrorGeneracion(
                f"la funcion '{nombre}' solo tiene prototipo y no esta definida",
                nodo,
            )
        args = nodo.argumentos
        n = len(args)

        if firma is not None and firma.es_intrinseca and nombre in ("print", "string_log", "print_int"):
            self.generar_expresion(args[0])
            self.emisor.instr("ADD R1, R5, R0", f"R1 = valor para {nombre}()")
            tipo_arg = getattr(args[0], "tipo_inferido", "string")
            if nombre == "print_int" or (nombre == "print" and tipo_arg in ("int", "bool")):
                self._marcar_runtime(RUTINA_PRINT_INT)
                self.emisor.instr(f"CALL {RUTINA_PRINT_INT}", "imprimir entero por salida estandar MMIO")
            elif nombre == "print" and tipo_arg == "char":
                self._marcar_runtime(RUTINA_PRINT_CHAR)
                self.emisor.instr(f"CALL {RUTINA_PRINT_CHAR}", "imprimir caracter por salida estandar MMIO")
            else:
                self._marcar_runtime(RUTINA_PRINT_STR)
                self.emisor.instr(f"CALL {RUTINA_PRINT_STR}", "imprimir cadena por salida estandar MMIO")
            return

        if n == 1:
            self.generar_expresion(args[0])
            self.emisor.instr("ADD R1, R5, R0", f"R1 = arg #1 de {nombre}")
        elif n >= 2:
            for idx in range(n - 1, -1, -1):
                self.generar_expresion(args[idx])
                self.emisor.instr("PUSH R5", f"apilar arg #{idx + 1} de {nombre} (relativo a R6/SP)")
            for reg_idx in range(1, min(4, n) + 1):
                self.emisor.instr(f"POP R{reg_idx}", f"R{reg_idx} = arg #{reg_idx}")

        self._apilar_enlace(firma.profundidad if firma else 1, getattr(nodo, "saltos_enlace", None), nombre)
        self.emisor.instr(f"CALL FN_{firma.etiqueta if firma else nombre}", f"llamar {nombre}(), retorno en R5 (RV)")
        extra = TAMANO_PALABRA * (1 + max(0, n - 4))
        en_pila = f"[BP + 16] y {n - 4} args" if n > 4 else "[BP + 16]"
        self._sumar_constante_a_reg("SP", "SP", extra, f"liberar {en_pila} (+{extra} B)")

    def visitar_LiteralCadena(self, nodo: LiteralCadena) -> None:
        if nodo.valor in self._mapa_cadenas:
            off_cad = self._mapa_cadenas[nodo.valor]
        else:
            if self._offset_cadenas_actual is None:
                base_off = self.tabla_semantica.tamano_datos_globales if self.tabla_semantica else 0
                self._offset_cadenas_actual = (base_off + 7) & ~7
            off_cad = self._offset_cadenas_actual
            raw_bytes = nodo.valor.encode("utf-8") + b"\x00"
            self._cadenas_literales.append((off_cad, raw_bytes))
            self._mapa_cadenas[nodo.valor] = off_cad
            self._offset_cadenas_actual += (len(raw_bytes) + 7) & ~7

        self._cargar_direccion_datos("R5", off_cad, f"R5 = dir cadena @ {SIMBOLO_DATOS} + {off_cad}")

    # ------------------------------------------------------------------
    # 5.2b Memoria dinámica, punteros y runtime (SPL v3 - Integrante 4)
    # ------------------------------------------------------------------

    def _marcar_runtime(self, *rutinas: str) -> None:
        for r in rutinas:
            self.rutinas_runtime_usadas.add(r)

    def _emitir_inicializacion_heap(self) -> None:
        """Emite RT_HEAP_INIT(R1=HEAP, R2=tam_heap, R3=politica, R4=DATOS)."""
        self._marcar_runtime(RUTINA_HEAP_INIT, RUTINA_ERROR)
        cod_politica = POLITICAS_HEAP[self.politica_heap]
        self.emisor.instr(f"LA R1, {SIMBOLO_HEAP}", f"R1 = base del monticulo ({SIMBOLO_HEAP}, reubicable)")
        self.cargar_constante("R2", self.tam_heap, f"R2 = tam_heap ({self.tam_heap} B)")
        self.emisor.instr(
            f"ADDI R3, R0, {cod_politica}",
            f"R3 = politica heap ({cod_politica} = {self.politica_heap})",
        )
        self.emisor.instr("LA R4, DATOS", "R4 = inicio de raíces estáticas para el recolector")
        self.emisor.instr(f"CALL {RUTINA_HEAP_INIT}", "inicializar administrador de memoria dinamica")

    def visitar_ExprNull(self, nodo: ExprNull) -> None:
        self.emisor.instr("ADDI R5, R0, 0", "R5 = null (0x0)")

    def visitar_ExprNew(self, nodo: ExprNew) -> None:
        tam = nodo.simbolo
        if not isinstance(tam, int) or tam <= 0:
            raise ErrorGeneracion("expresion 'new' sin tamano en bytes resuelto por el semantico", nodo)
        self.usa_heap = True
        self._marcar_runtime(RUTINA_ALLOC, RUTINA_HEAP_INIT, RUTINA_ERROR)
        self.cargar_constante("R1", tam, f"R1 = sizeof({nodo.tipo}) = {tam} B")
        self.cargar_constante("R2", nodo.linea, f"R2 = linea {nodo.linea} (new)")
        self.emisor.instr(f"CALL {RUTINA_ALLOC}", f"R5 = new {nodo.tipo} ({tam} B en monticulo)")

    def visitar_SentenciaDelete(self, nodo: SentenciaDelete) -> None:
        self.usa_heap = True
        self._marcar_runtime(RUTINA_FREE, RUTINA_HEAP_INIT, RUTINA_ERROR)
        self.generar_expresion(nodo.expresion)
        self.emisor.instr("ADD R1, R5, R0", f"R1 = ptr a liberar ({texto_expresion(nodo.expresion)})")
        self.cargar_constante("R2", nodo.linea, f"R2 = linea {nodo.linea} (delete)")
        self.emisor.instr(f"CALL {RUTINA_FREE}", "liberar bloque en monticulo (fusion / deteccion errores)")

    def visitar_SentenciaGC(self, nodo: SentenciaGC) -> None:
        self.usa_heap = True
        self._marcar_runtime(RUTINA_GC_COLLECT, RUTINA_HEAP_INIT, RUTINA_ERROR)
        self.emisor.instr("ADD R1, SP, R0", "R1 = SP actual (inicio escaneo conservador de pila)")
        self.emisor.instr("ADD R2, BP, R0", "R2 = BP actual")
        self.emisor.instr(f"CALL {RUTINA_GC_COLLECT}", f"gc() @L{nodo.linea}: marcar-y-barrer conservador")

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
        """API pública: (valor de 64 bits, descripción) si nodo es un literal o un sizeof."""
        return self._valor_constante(nodo)

    def _valor_constante(self, nodo: NodoAST) -> Optional[Tuple[int, str]]:
        """
        Valor de 64 bits de una hoja literal (para float, el patrón IEEE 754) o de
        un sizeof que el semántico ya resolvió. Sin optimizaciones: no se pliegan
        coerciones ni signos y una constante con nombre se lee de memoria.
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
            return nodo.simbolo, f"sizeof = {nodo.simbolo} B (resuelto por el semantico)"
        if isinstance(nodo, ExprNull):
            return 0, "null"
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
            self._cargar_direccion_datos(reg_dir, sim.desplazamiento, f"{reg_dir} = dir de {nodo.nombre} (reubicable)")
            return f"[{reg_dir} + 0]", f"{nodo.nombre} @ {SIMBOLO_DATOS} + {sim.desplazamiento}"
        base = self._marco_de(sim, nodo, reg_dir)
        if sim.ubicacion == "local":
            k = sim.desplazamiento
            signo = "-" if k < 0 else "+"
            return f"[{base} {signo} {abs(k)}]", f"{nodo.nombre} @ [{base} {signo} {abs(k)}] ({self._relativo_a(sim, base)})"
        return self.operando_parametro(sim, nodo, base)

    def _es_hoja(self, nodo: NodoAST) -> bool:
        """Hoja = se puede cargar en un registro sin usar R1..R5 como temporales."""
        if self._valor_constante(nodo) is not None:
            return True
        if isinstance(nodo, Identificador) and isinstance(nodo.simbolo, SimboloVariable):
            sim = nodo.simbolo
            if sim.tipo.es_escalar and not sim.tipo.es_tda and not sim.por_referencia:
                if sim.ubicacion in ("global", "local"):
                    return True
                if sim.ubicacion == "parametro" and (
                    self._funcion_actual is not None or sim.base_relativa == "R7/BP"
                ):
                    return True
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
        sim = nodo.simbolo
        if isinstance(sim, SimboloVariable) and (
            sim.por_referencia or not sim.tipo.es_escalar or sim.tipo.es_tda
        ):
            if sim.ubicacion == "parametro" and self._funcion_actual is None and sim.base_relativa == "R1..R4":
                self.operando_parametro(sim, nodo)
            self._emitir_direccion(nodo, "R5")
            return
        self._cargar_hoja(nodo, "R5")

    # ------------------------------------------------------------------
    # 5.6 Coerción de tipos (IEEE 754)
    # ------------------------------------------------------------------

    def visitar_CoercionTipo(self, nodo: CoercionTipo) -> None:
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

    def _ejecutar_operacion_binaria_r1_r2(self, op: str, es_float: bool, nodo: NodoAST) -> None:
        """Ejecuta R5 = R1 <op> R2 (usado por ExpresionBinaria y Asignacion compuesta)."""
        if es_float:
            if op not in RUTINAS_FPU_ARITMETICAS:
                raise ErrorGeneracion(f"operador '{op}' no definido para float", nodo)
            rutina = RUTINAS_FPU_ARITMETICAS[op]
            self._llamar_fpu(rutina, comentario=f"R5 = R1 {op} R2 (IEEE 754, enigma64/fpu {rutina})")
            return
        if op in OPERADORES_DESPLAZAMIENTO:
            self._desplazar_r1_por_r2(op)
            return
        if op in OPERACIONES_ALU_RR:
            self.emisor.instr(f"{OPERACIONES_ALU_RR[op]} R5, R1, R2", f"R5 = R1 {op} R2 (ALU 64 b)")
            return
        if op == "%":
            self.emisor.instr("DIV R3, R1, R2", "R3 = R1 / R2 (truncado hacia cero)")
            self.emisor.instr("MUL R3, R3, R2", "R3 = (R1 / R2) * R2")
            self.emisor.instr("SUB R5, R1, R3", "R5 = R1 % R2 = R1 - (R1 / R2) * R2")
            return
        raise ErrorGeneracion(f"operador binario no soportado: '{op}'", nodo)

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
        if op in OPERADORES_DESPLAZAMIENTO and not self._es_float(nodo):
            self._desplazamiento(nodo)
            return
        self._evaluar_operandos(nodo.izquierda, nodo.derecha)
        self._ejecutar_operacion_binaria_r1_r2(op, self._es_float(nodo), nodo)

    def _desplazar_r1_por_r2(self, op: str) -> None:
        """Emite el bucle de desplazamiento R1 = R1 (<< o >>) (R2 & 63) -> R5."""
        mnem = "SHL" if op == "<<" else "ASR"
        bucle = self.emisor.nueva_etiqueta("SHIFT_BUCLE")
        fin = self.emisor.nueva_etiqueta("SHIFT_FIN")
        self.emisor.instr("ADDI R3, R0, 63", "R3 = 63")
        self.emisor.instr("AND R2, R2, R3", "R2 = cantidad & 63")
        self.emisor.etiqueta(bucle, f"desplazamiento variable R1 {op} R2")
        self.emisor.instr("CMP R2, R0", "quedan bits por desplazar?")
        self.emisor.instr(f"JZ {fin}", "R2 == 0 -> terminar")
        self.emisor.instr(f"{mnem} R1, R1, 1", f"R1 = R1 {op} 1")
        self.emisor.instr("SUBI R2, R2, 1", "R2 -= 1")
        self.emisor.instr(f"JMP {bucle}", "siguiente bit (absoluto)")
        self.emisor.etiqueta(fin)
        self.emisor.instr("ADD R5, R1, R0", "R5 = resultado")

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
        self._desplazar_r1_por_r2(nodo.operador)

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

    Inicializa SP = BP = DIRECCION_PILA_INICIAL; si tam_marco > 0 abre un marco
    con ENTER tam_marco, de modo que las locales [BP - k] quedan relativas a
    BP = DIRECCION_PILA_INICIAL - 8. Si la expresión usa la FPU, se enlaza al final el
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
    gen.emitir_zona_datos()
    asm = gen.codigo_asm()
    if gen.rutinas_fpu_usadas:
        from enigma64.fpu import CODIGO_FPU_ASM

        usadas = ", ".join(sorted(gen.rutinas_fpu_usadas))
        asm += f"\n; ===== Biblioteca FPU IEEE 754 (enigma64/fpu/) - rutinas usadas: {usadas} =====\n"
        asm += CODIGO_FPU_ASM
    return asm


@dataclass
class ResultadoEnsambladoPrograma:
    """Programa SPL ensamblado como módulo reubicable y enlazado (usuario + FPU + runtime)."""

    asm_usuario: str
    asm_completo: str
    binario_usuario: bytes          # .text enlazado: código de usuario, FPU y runtime
    direccion_base: int
    direccion_datos: int            # dirección final del símbolo DATOS (globales y cadenas)
    mapa_pc: Dict[int, int]
    rutinas_fpu: Tuple[str, ...] = ()
    enlace: Optional[ResultadoEnlace] = None   # mapa, ESTAB, reubicaciones e imagen (BinarioEnigma)
    modulos: Tuple[ModuloObjeto, ...] = ()   # lo que entrego el ensamblador al enlazador
    rutinas_runtime: Tuple[str, ...] = ()    # rutinas RTE usadas (RT_ALLOC, RT_CHECK_NULL, ...)
    direccion_heap: Optional[int] = None     # dirección final del símbolo HEAP (si usa montículo)


def generar_programa_completo(
    programa: ProgramaAST,
    resultado_semantico: Optional[ResultadoSemantico] = None,
    tablas_lexicas: Optional[GestorTablasSimbolos] = None,
    tabla_semantica: Optional[TablaSimbolosSemantica] = None,
    modo_acceso: str = "enlaces",
    verificar_pila: bool = False,
    politica_heap: str = "first-fit",
    tam_heap: int = TAMANO_HEAP_DEFECTO,
    forzar_heap: bool = False,
    modo_biblioteca: bool = False,
) -> Tuple[str, Tuple[str, ...]]:
    """
    Genera el código ensamblador completo para un ProgramaAST anotado.
    Devuelve (asm_usuario, rutinas_fpu_usadas_ordenadas).
    """
    tabla_sem = tabla_semantica or (resultado_semantico.tabla if resultado_semantico is not None else None)
    gen = GeneradorCodigoSPL(
        tablas_lexicas=tablas_lexicas,
        tabla_semantica=tabla_sem,
        modo_acceso=modo_acceso,
        verificar_pila=verificar_pila,
        politica_heap=politica_heap,
        tam_heap=tam_heap,
        forzar_heap=forzar_heap,
        modo_biblioteca=modo_biblioteca,
    )
    asm = gen.generar_programa(programa, tabla_sem)
    return asm, tuple(sorted(gen.rutinas_fpu_usadas))


def ensamblar_programa_completo(
    asm_usuario: str,
    rutinas_fpu_usadas: Sequence[str] = (),
    direccion_base: int = DIRECCION_BASE_CODIGO,
    rutinas_runtime_usadas: Sequence[str] = (),
    modulos_runtime_extra: Sequence[ModuloObjeto] = (),
    modulos_usuario: Sequence[ModuloObjeto] = (),
) -> ResultadoEnsambladoPrograma:
    """
    Ensamblador -> módulos reubicables -> enlazador -> imagen absoluta en `direccion_base`.

    El programa es el primer módulo (su .text y las zonas .bss DATOS, DISPLAY y HEAP).
    Si usa FPU entra `modulo_fpu()`. Si usa rutinas del runtime (RT_HEAP_INIT, RT_ALLOC,
    RT_FREE, RT_GC_COLLECT, RT_CHECK_NULL, RT_CHECK_STACK, RT_ERROR), se enlazan
    automáticamente `modulo_rt_errores()` y los módulos disponibles en `enigma64/runtime/`
    (o los inyectados en `modulos_runtime_extra`).

    `modulos_usuario` son bibliotecas precompiladas (.tobj) que definen las
    funciones 'extern' del programa: se enlazan al final, y si ellas usan la
    FPU o el runtime también se enlazan esos módulos.
    """
    rutinas = tuple(sorted(set(rutinas_fpu_usadas)))
    mod_programa = ensamblar_modulo(asm_usuario, "programa")
    modulos: List[ModuloObjeto] = [mod_programa]
    asm_completo = asm_usuario
    if rutinas:
        from enigma64.fpu import CODIGO_FPU_ASM, modulo_fpu

        modulos.append(modulo_fpu())
        asm_completo = (
            f"{asm_completo.rstrip()}\n\n"
            f"; ===== Modulo FPU IEEE 754 (enigma64/fpu/), enlazado a continuacion - "
            f"rutinas usadas: {', '.join(rutinas)} =====\n"
            f"{CODIGO_FPU_ASM}"
        )

    # Detectar rutinas del runtime importadas por el programa o declaradas explícitamente
    simbolos_rt_conocidos = {
        RUTINA_HEAP_INIT,
        RUTINA_ALLOC,
        RUTINA_FREE,
        RUTINA_GC_COLLECT,
        RUTINA_CHECK_STACK,
        RUTINA_CHECK_NULL,
        RUTINA_ERROR,
        RUTINA_PRINT_STR,
        RUTINA_PRINT_INT,
        RUTINA_PRINT_CHAR,
    }
    usuario = list(modulos_usuario)
    exportados_usuario = {s.nombre for m in usuario for s in m.exportaciones}
    importados_prog = {s.nombre for s in mod_programa.importaciones}
    importados_usuario = {s.nombre for m in usuario for s in m.importaciones}
    if not rutinas and usuario:
        # Una biblioteca que opera en punto flotante importa rutinas de la FPU
        from enigma64.fpu import CODIGO_FPU_ASM, modulo_fpu

        mod_fpu = modulo_fpu()
        rutinas_lib = sorted((importados_usuario - exportados_usuario) & {s.nombre for s in mod_fpu.exportaciones})
        if rutinas_lib:
            rutinas = tuple(rutinas_lib)
            modulos.append(mod_fpu)
            asm_completo = (
                f"{asm_completo.rstrip()}\n\n"
                f"; ===== Modulo FPU IEEE 754 (enigma64/fpu/), enlazado a continuacion - "
                f"rutinas usadas por bibliotecas: {', '.join(rutinas)} =====\n"
                f"{CODIGO_FPU_ASM}"
            )
    importados_prog |= importados_usuario - exportados_usuario
    rutinas_rt = tuple(sorted((set(rutinas_runtime_usadas) | importados_prog) & simbolos_rt_conocidos))

    extras = list(modulos_runtime_extra)
    necesita_heap_o_gc = bool(
        (set(rutinas_rt) & {RUTINA_HEAP_INIT, RUTINA_ALLOC, RUTINA_FREE, RUTINA_GC_COLLECT, RUTINA_CHECK_STACK})
    )
    if extras:
        modulos.extend(extras)
    elif necesita_heap_o_gc:
        mods_rt, fuentes_rt = cargar_modulos_runtime_disponibles()
        for mod_rt, (nom_rt, txt_rt) in zip(mods_rt, fuentes_rt):
            modulos.append(mod_rt)
            if txt_rt:
                asm_completo = (
                    f"{asm_completo.rstrip()}\n\n"
                    f"; ===== Modulo Runtime {nom_rt} (enigma64/runtime/), enlazado a continuacion =====\n"
                    f"{txt_rt}"
                )

    # Si el programa o algún módulo del runtime requiere RT_ERROR / RT_CHECK_NULL y nadie lo exporta aún
    todos_importados = {s.nombre for m in modulos for s in m.importaciones} | set(rutinas_rt)
    necesita_errores = bool(
        todos_importados & {RUTINA_ERROR, RUTINA_CHECK_NULL, RUTINA_PRINT_STR, RUTINA_PRINT_INT, RUTINA_PRINT_CHAR}
    )
    ya_exporta_errores = (
        simbolo_exportado_por(modulos, RUTINA_ERROR)
        and (RUTINA_CHECK_NULL not in todos_importados or simbolo_exportado_por(modulos, RUTINA_CHECK_NULL))
    )
    if necesita_errores and not ya_exporta_errores:
        modulos.append(modulo_rt_errores())
        asm_completo = (
            f"{asm_completo.rstrip()}\n\n"
            f"; ===== Modulo Runtime Errores (spl/compilador/rt_errores.py), enlazado a continuacion =====\n"
            f"{CODIGO_RT_ERRORES_ASM}"
        )

    for mod_usr in usuario:
        modulos.append(mod_usr)
        asm_completo = (
            f"{asm_completo.rstrip()}\n\n"
            f"; ===== Modulo precompilado {mod_usr.nombre} (.tobj), enlazado a continuacion - "
            f"exporta: {', '.join(s.nombre for s in mod_usr.exportaciones)} =====\n"
        )

    enlace = EnlazadorEnigma(modulos).enlazar(direccion_base)

    fin_imagen = direccion_base + enlace.tamano_total
    if direccion_base < DIRECCION_PILA_INICIAL < fin_imagen:
        raise ErrorGeneracion(
            f"la imagen enlazada 0x{direccion_base:08X}..0x{fin_imagen:08X} invade la pila "
            f"(SP inicial 0x{DIRECCION_PILA_INICIAL:08X})"
        )
    fin_codigo = max(
        (u.direccion + u.tamano for u in enlace.mapa if u.seccion == ".text"), default=direccion_base
    )
    imagen = enlace.binario.bytes_completos()
    return ResultadoEnsambladoPrograma(
        asm_usuario=asm_usuario,
        asm_completo=asm_completo,
        binario_usuario=bytes(imagen[: fin_codigo - direccion_base]),
        direccion_base=direccion_base,
        direccion_datos=enlace.simbolos.get(SIMBOLO_DATOS, fin_codigo),
        mapa_pc=mapa_pc_a_linea(asm_completo, direccion_base),
        rutinas_fpu=rutinas,
        enlace=enlace,
        modulos=tuple(modulos),
        rutinas_runtime=rutinas_rt,
        direccion_heap=enlace.simbolos.get(SIMBOLO_HEAP),
    )


def ensamblar_modulo_biblioteca(
    asm_biblioteca: str, nombre: str, exportar: Sequence[str]
) -> ModuloObjeto:
    """Módulo objeto reubicable de una biblioteca SPL: sin entrada, sus .bss locales."""
    return ensamblar_modulo(asm_biblioteca, nombre, exportar=exportar, entrada=None, bss_globales=False)


def ensamblar_programa(asm: str, direccion_base: int = DIRECCION_BASE_CODIGO) -> bytes:
    """Ensambla y enlaza un .asm autocontenido en `direccion_base`; devuelve su .text."""
    return ensamblar_programa_completo(asm, (), direccion_base).binario_usuario


# ---------------------------------------------------------------------------
# 7. Compilación de una expresión SPL con sus declaraciones globales
# ---------------------------------------------------------------------------

#: Función envoltorio: la expresión se analiza como sentencia-expresión, así el
#: semántico infiere su tipo sin imponer un tipo de retorno.
_ENVOLTORIO = "spl_expresion_evaluada"


@dataclass
class VariableGlobal:
    """Global escalar del programa; direccion = DATOS + desplazamiento, fijada al enlazar."""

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
    direccion_datos: int = 0                             # dirección final de DATOS tras enlazar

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
        mnemonico = linea.split(None, 1)[0].upper()
        if mnemonico.startswith("."):
            continue  # directiva (.bss): no ocupa bytes en .text
        mapa[pc] = numero
        if mnemonico == "LA":
            # Pseudoinstrucción: ADDI, SHL y ADDI de 4 bytes, las tres de esta línea
            mapa[pc + 4] = mapa[pc + 8] = numero
        pc += _calcular_longitud(mnemonico, [], numero)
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


def _valor_inicial(gen: GeneradorCodigoSPL, nodo: NodoAST) -> Optional[int]:
    """
    Patrón de 64 bits con que se precarga una global al evaluar una expresión,
    como un dato inicializado: un literal, una constante con nombre, el literal
    con signo o un entero convertido a float. Con cualquier otro inicializador
    la global empieza en cero. El código generado no usa este valor.
    """
    if isinstance(nodo, CoercionTipo) and nodo.destino == "float":
        interno = _valor_inicial(gen, nodo.expresion)
        return None if interno is None else float_a_bits(float(a_con_signo_64(interno)))
    if isinstance(nodo, ExpresionUnaria) and nodo.operador in ("+", "-"):
        interno = _valor_inicial(gen, nodo.operando)
        if interno is None or nodo.operador == "+":
            return interno
        return interno ^ BIT_SIGNO_64 if gen._es_float(nodo) else (-a_con_signo_64(interno)) & MASK64
    sim = getattr(nodo, "simbolo", None)
    if isinstance(nodo, Identificador) and isinstance(sim, SimboloVariable) and sim.es_const:
        if sim.valor_constante is None or not sim.tipo.es_escalar:
            return None
        if sim.tipo.base == "float":
            return float_a_bits(float(sim.valor_constante))
        v = sim.valor_constante
        return (ord(v) if isinstance(v, str) else int(v)) & MASK64
    constante = gen.valor_constante(nodo)
    return None if constante is None else constante[0]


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

    fn_env = next(fn for fn in ast.funciones() if fn.nombre == _ENVOLTORIO)
    sentencia = next(n for n in fn_env.cuerpo.elementos if isinstance(n, SentenciaExpresion))
    expr = sentencia.expresion
    resultado.tipo = expr.tipo_inferido or ""

    # Globales escalares con su valor inicial constante (si lo tienen)
    auxiliar = GeneradorCodigoSPL(tablas_lexicas=parser.tablas, tabla_semantica=semantico.tabla)
    for decl in (n for n in ast.recorrer() if isinstance(n, Declarador)):
        sim = decl.simbolo
        if not (isinstance(sim, SimboloVariable) and sim.ubicacion == "global"):
            continue
        if not sim.tipo.es_escalar or sim.tipo.es_tda or not sim.tipo.es_primitivo:
            continue
        inicial = None
        if decl.inicializador is not None:
            inicial = _valor_inicial(auxiliar, decl.inicializador)
            if inicial is not None and sim.tipo.base == "float" and decl.inicializador.tipo_inferido != "float":
                inicial = float_a_bits(float(a_con_signo_64(inicial)))
        resultado.globales.append(VariableGlobal(   # direccion final: se fija tras enlazar
            nombre=sim.nombre, tipo=str(sim.tipo), direccion=0,
            desplazamiento=sim.desplazamiento, valor_inicial=inicial, es_const=sim.es_const,
        ))

    funciones_aux = [fn for fn in ast.funciones() if fn.nombre != _ENVOLTORIO and fn.cuerpo is not None]
    try:
        gen = GeneradorCodigoSPL(tablas_lexicas=parser.tablas, tabla_semantica=semantico.tabla)
        e = gen.emisor
        e.comentario("Programa SPL generado por GeneradorCodigoSPL (Integrante 5)")
        e.comentario(f"Codigo de usuario desde 0x{DIRECCION_BASE_CODIGO:08X}")
        e.etiqueta("SPL_INICIO")
        gen.cargar_constante("SP", DIRECCION_PILA_INICIAL, f"SP = 0x{DIRECCION_PILA_INICIAL:08X} (tope de pila)")
        e.instr("ADD BP, SP, R0", "BP = SP")
        gen.generar_expresion(expr)
        e.instr("HLT", "resultado en R5 (RV)")
        for fn in funciones_aux:
            gen.visitar_DefinicionFuncion(fn)
        gen.emitir_zona_datos()
        asm = gen.codigo_asm()
        if gen.rutinas_fpu_usadas:
            from enigma64.fpu import CODIGO_FPU_ASM

            usadas = ", ".join(sorted(gen.rutinas_fpu_usadas))
            asm += f"\n; ===== Biblioteca FPU IEEE 754 (enigma64/fpu/) - rutinas usadas: {usadas} =====\n"
            asm += CODIGO_FPU_ASM
        ens = ensamblar_programa_completo(asm, (), direccion_base)
    except ErrorGeneracion as exc:
        resultado.errores.append(("generador", exc.linea, exc.mensaje))
        return resultado
    except Exception as exc:  # error del ensamblador
        resultado.errores.append(("ensamblador", 0, f"{type(exc).__name__}: {exc}"))
        return resultado

    resultado.asm = asm
    resultado.binario = ens.binario_usuario
    resultado.mapa_pc = ens.mapa_pc
    resultado.direccion_datos = ens.direccion_datos
    for g in resultado.globales:
        g.direccion = ens.direccion_datos + g.desplazamiento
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
              f"({SIMBOLO_DATOS} 0x{comp.direccion_datos:08X} + {g.desplazamiento})")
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
    "MODOS_ACCESO",
    "OFFSET_ENLACE_ACCESO",
    "RUTINA_CHECK_STACK",
    "SIMBOLO_DISPLAY",
    "SIMBOLO_HEAP",
    "POLITICAS_HEAP",
    "TAMANO_HEAP_MIN",
    "TAMANO_HEAP_MAX",
    "TAMANO_HEAP_DEFECTO",
    "RUTINA_HEAP_INIT",
    "RUTINA_ALLOC",
    "RUTINA_FREE",
    "RUTINA_GC_COLLECT",
    "RUTINA_CHECK_NULL",
    "RUTINA_ERROR",
    "RUTINAS_FPU_ARITMETICAS",
    "RUTINA_FCMP",
    "RUTINA_INT_A_FLOAT",
    "RUTINA_FLOAT_A_INT",
    "ErrorGeneracion",
    "GeneracionPendiente",
    "LineaASM",
    "EmisorASM",
    "GeneradorCodigoSPL",
    "ResultadoEnsambladoPrograma",
    "MASK64",
    "a_con_signo_64",
    "descomponer_constante_64",
    "float_a_bits",
    "bits_a_float",
    "texto_expresion",
    "generar_programa_expresion",
    "generar_programa_completo",
    "ensamblar_programa",
    "ensamblar_programa_completo",
]


if __name__ == "__main__":
    raise SystemExit(main())
