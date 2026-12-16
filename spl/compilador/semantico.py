"""
Analizador Semántico y Tabla de Símbolos Jerárquica del Compilador SPL (Enigma-64).
Fase 2: Análisis Semántico (Taller 02, Literales d y e).

Responsabilidad: Integrante 4 (Juan Luis Vergara Novoa)
Contrato de entrada y salida (Matriz de Modularidad, etapa 4):
- Entrada: ProgramaAST (spl/compilador/ast_nodos.py) + GestorTablasSimbolos (opcional).
- Transformación:
    1. Construcción de la pila de ámbitos (global -> función -> bloque / for).
    2. Resolución de tipos primitivos, alias (typedef) y Tipos de Datos Abstractos
       (struct / tda) con cálculo de layouts y offsets alineados a 8 bytes.
    3. Asignación de memoria lógica relativa:
       - Globales: desplazamiento positivo relativo al simbolo DATOS, la zona .bss
         que el enlazador ubica tras el codigo (direccion final conocida al enlazar).
       - Locales: desplazamiento negativo [BP - k] relativo a R7/BP (para ENTER).
       - Parámetros: argumentos 1..4 en R1..R4; 5.º en adelante en [BP + 24 + 8*(i-4)]
         ([BP + 16] es el enlace de acceso que apila el llamador).
       - Campos de TDA: offset positivo relativo a Base(instancia).
       - Matrices 2D: cabecera [Base - 16] = F y [Base - 8] = C (formato mat.asm).
    4. Verificación estricta de tipos, lvalues, const, aridad, prototipos, return,
       case duplicados y contextos de break/continue.
    5. Coerción automática int -> float IEEE 754 binary64 mediante inserción explícita
       de nodos CoercionTipo('int', 'float', expr) en el AST (rechazo de float -> int).
- Salida: ResultadoSemantico(ast anotado, TablaSimbolosSemantica, List[ErrorSemantico]).

Extensión SPL v3 / Enigma-64 RTE (Proyecto Final, Integrante 2):
    6. Profundidad léxica de anidamiento: global = 0, función de primer nivel = 1,
       hija = 2, nieta = 3... Se guarda en FirmaFuncion.profundidad y en
       SimboloVariable.profundidad (globales = 0; locales y parámetros = la
       profundidad de la función que los declara).
    7. Procedimientos anidados: las funciones hijas se registran antes de recorrer
       el cuerpo del padre (se pueden llamar antes de su definición), quedan
       visibles solo dentro de él y se enlazan en FirmaFuncion.padre / .hijas.
       Su nombre calificado ('sort.quicksort') las distingue en
       TablaSimbolosSemantica.funciones_anidadas.
    8. Anotaciones para el generador (atributos agregados a los nodos del AST):
       - Identificador.delta_nivel = prof_uso - prof_def: 0 para una variable
         local; > 0 para una variable de una función contenedora (cuántos enlaces
         de acceso seguir). Las globales siempre llevan 0: se direccionan por DATOS.
       - LlamadaFuncion.delta_nivel = prof_llamador - prof_llamada.
       - LlamadaFuncion.saltos_enlace = delta_nivel + 1: enlaces de acceso que el
         llamador sigue para obtener el enlace de la llamada (Aho, Fig. 7.11):
         0 = la llamada es hija directa (caso 1), 1 = misma profundidad, se copia
         el enlace del llamador (caso 2), > 1 = se sube por la cadena (caso 3).
       - LlamadaFuncion.profundidad_llamador = profundidad de la función que llama.
    9. Referencias al montículo: 'ref T' (8 B, compatible con 'null'), 'new T'
       (tipo 'ref T'; nodo.simbolo = tamaño en bytes de T, como en sizeof),
       'delete p' (exige 'ref T'), 'gc()' y la distinción entre 'p->campo' (exige
       una referencia a TDA) y 's.campo' (exige un valor TDA).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from spl.compilador.ast_nodos import (
    CATEGORIA_ALIAS,
    CATEGORIA_PRIMITIVO,
    CATEGORIA_STRUCT,
    CATEGORIA_TDA,
    AccesoCampo,
    AccesoIndice,
    Asignacion,
    Bloque,
    CampoTDA,
    ClausulaCase,
    ClausulaDefault,
    CoercionTipo,
    DeclaracionVariable,
    Declarador,
    DefinicionFuncion,
    DefinicionTDA,
    DefinicionTypedef,
    EspecificadorTipo,
    ExprNew,
    ExprNull,
    Expresion,
    ExpresionBinaria,
    ExpresionUnaria,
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
    Parametro,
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
    TipoDeclaracion,
    TipoRef,
    VisitanteAST,
)
from spl.compilador.bibliotecas import normalizar_nombre_biblioteca
from spl.compilador.tablas import GestorTablasSimbolos

# ---------------------------------------------------------------------------
# Constantes arquitectónicas de memoria para Enigma-64
# ---------------------------------------------------------------------------

SIMBOLO_DATOS: str = "DATOS"  # inicio de la zona de globales (.bss), lo ubica el enlazador
TAMANO_PALABRA: int = 8
TAMANO_CABECERA_MATRIZ: int = 16  # [Base - 16] = F, [Base - 8] = C

# Profundidad léxica (SPL v3): global = 0, funciones de primer nivel = 1, hijas = 2...
PROFUNDIDAD_GLOBAL: int = 0
PROFUNDIDAD_PRIMER_NIVEL: int = 1

# Desplazamiento respecto a R7/BP del 5.º argumento (los siguientes, +8 cada uno).
# Contrato 2 del proyecto RTE: el generador apila el enlace de acceso en [BP + 16]
# antes del CALL (Integrante 3), así que el 5.º argumento queda en [BP + 24].
DESPLAZAMIENTO_ARGS_PILA: int = 24

TIPOS_ENTEROS = frozenset({"int", "char", "bool"})
TIPOS_NUMERICOS = frozenset({"int", "float", "char", "bool"})

OPERADORES_ARITMETICOS_BIN = frozenset({"+", "-", "*", "/"})
OPERADORES_ENTEROS_ESTRICTOS = frozenset({"%", "&", "|", "^", "<<", ">>"})
OPERADORES_RELACIONALES_BIN = frozenset({"<", "<=", ">", ">="})
OPERADORES_IGUALDAD_BIN = frozenset({"==", "!="})
OPERADORES_LOGICOS_BIN = frozenset({"&&", "||"})

MAPA_ASIGNACION_COMPUESTA: Dict[str, str] = {
    "+=": "+",
    "-=": "-",
    "*=": "*",
    "/=": "/",
    "%=": "%",
    "&=": "&",
    "|=": "|",
    "^=": "^",
    "<<=": "<<",
    ">>=": ">>",
}


# ---------------------------------------------------------------------------
# 1. Errores semánticos
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ErrorSemantico:
    """Representa un error detectado durante el análisis semántico."""

    linea: int
    columna: int
    mensaje: str
    simbolo: str = ""

    def __str__(self) -> str:
        sufijo = f" ('{self.simbolo}')" if self.simbolo and self.simbolo not in self.mensaje else ""
        return f"ERROR SEMANTICO (linea {self.linea}, columna {self.columna}): {self.mensaje}{sufijo}"


# ---------------------------------------------------------------------------
# 2. Modelo de tipos, descriptores de TDA, símbolos y ámbitos
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TipoResuelto:
    """
    Representación canónica de un tipo ya resuelto (sin alias typedef pendientes).

    :ivar base: 'int', 'float', 'bool', 'char', 'void', 'string', el nombre del TDA,
                'ref' (referencia al montículo) o 'null' (tipo del literal null).
    :ivar dimensiones: tupla de dimensiones (vacía = escalar, 1 elem = vector 1D,
                       2 elems = matriz 2D; None indica dimensión abierta en parámetros).
    :ivar es_const: True si el símbolo o tipo tiene calificador const.
    :ivar clase_tda: 'struct' o 'tda' si base es un TDA; None para primitivos/string.
    :ivar referido: tipo apuntado cuando base == 'ref' ('ref Nodo' -> struct Nodo).
    """

    base: str
    dimensiones: Tuple[Optional[int], ...] = ()
    es_const: bool = False
    clase_tda: Optional[str] = None
    referido: Optional["TipoResuelto"] = None

    @property
    def es_tda(self) -> bool:
        return self.clase_tda is not None

    @property
    def es_ref(self) -> bool:
        """True para 'ref T' (escalar o elemento de un arreglo de referencias)."""
        return self.base == "ref" and self.referido is not None

    @property
    def es_ref_a_tda(self) -> bool:
        """True si es una referencia escalar a una instancia de TDA (admite '->')."""
        return (
            self.es_ref
            and self.es_escalar
            and self.referido is not None
            and self.referido.es_tda
            and self.referido.es_escalar
        )

    @property
    def es_null(self) -> bool:
        return self.base == "null" and self.referido is None

    @property
    def es_primitivo(self) -> bool:
        return not self.es_tda and self.base not in ("string", "ref", "null")

    @property
    def es_escalar(self) -> bool:
        return len(self.dimensiones) == 0

    @property
    def es_arreglo(self) -> bool:
        return len(self.dimensiones) == 1

    @property
    def es_matriz(self) -> bool:
        return len(self.dimensiones) == 2

    @property
    def es_void(self) -> bool:
        return self.base == "void" and self.es_escalar and not self.es_tda

    @property
    def es_entero(self) -> bool:
        return not self.es_tda and self.es_escalar and self.base in TIPOS_ENTEROS

    @property
    def es_flotante(self) -> bool:
        return not self.es_tda and self.es_escalar and self.base == "float"

    @property
    def es_numerico(self) -> bool:
        return not self.es_tda and self.es_escalar and self.base in TIPOS_NUMERICOS

    @property
    def es_string(self) -> bool:
        return not self.es_tda and self.base == "string" and self.es_escalar

    def sin_const(self) -> "TipoResuelto":
        if not self.es_const:
            return self
        return replace(self, es_const=False)

    def con_const(self, es_const: bool = True) -> "TipoResuelto":
        return replace(self, es_const=es_const)

    def con_dimensiones(self, dimensiones: Tuple[Optional[int], ...]) -> "TipoResuelto":
        """Mismo tipo (incluido el referido de una 'ref') con otras dimensiones."""
        return replace(self, dimensiones=tuple(dimensiones))

    def tamano_elemento(self, tipos_tda: Dict[str, "DescriptorTipoTDA"]) -> int:
        if self.es_tda:
            desc = tipos_tda.get(self.base)
            return desc.tamano_bytes if desc is not None else TAMANO_PALABRA
        if self.base == "void":
            return 0
        return TAMANO_PALABRA

    def tamano_bytes(self, tipos_tda: Dict[str, "DescriptorTipoTDA"]) -> int:
        """
        Tamaño en bytes alineado a 8 bytes según el layout oficial de Enigma-64:
        - Escalar primitivo: 8 B
        - TDA escalar: tam(TDA)
        - Vector T[N]: N * tam(T)
        - Matriz T[F][C]: 16 + F * C * tam(T)  (incluye cabecera [B-16]=F, [B-8]=C)
        - Parámetro con dimensión abierta (None): 8 B (puntero/referencia)
        """
        tam_elem = self.tamano_elemento(tipos_tda)
        if not self.dimensiones:
            return tam_elem
        if any(d is None for d in self.dimensiones):
            return TAMANO_PALABRA
        if len(self.dimensiones) == 1:
            return int(self.dimensiones[0]) * tam_elem
        filas, cols = int(self.dimensiones[0]), int(self.dimensiones[1])
        return TAMANO_CABECERA_MATRIZ + (filas * cols * tam_elem)

    def mismo_tipo(self, otro: "TipoResuelto", ignorar_const: bool = True) -> bool:
        """Compara igualdad estructural (struct X y tda X son sinónimos; 'ref' compara el referido)."""
        if not ignorar_const and self.es_const != otro.es_const:
            return False
        if (self.referido is None) != (otro.referido is None):
            return False
        if self.referido is not None and otro.referido is not None:
            if not self.referido.mismo_tipo(otro.referido, ignorar_const=True):
                return False
        return (
            self.base == otro.base
            and self.es_tda == otro.es_tda
            and self.dimensiones == otro.dimensiones
        )

    def __str__(self) -> str:
        if self.es_ref:
            nombre_base = f"ref {self.referido}"
        elif self.es_tda:
            nombre_base = f"{self.clase_tda} {self.base}"
        else:
            nombre_base = self.base
        dims = "".join(f"[{'' if d is None else d}]" for d in self.dimensiones)
        return f"{nombre_base}{dims}"


TIPO_INT = TipoResuelto("int")
TIPO_FLOAT = TipoResuelto("float")
TIPO_BOOL = TipoResuelto("bool")
TIPO_CHAR = TipoResuelto("char")
TIPO_VOID = TipoResuelto("void")
TIPO_STRING = TipoResuelto("string")
TIPO_NULL = TipoResuelto("null")
TIPO_ERROR = TipoResuelto("<error>")


def tipo_ref(referido: TipoResuelto, es_const: bool = False) -> TipoResuelto:
    """Construye el tipo 'ref T' (8 B en Enigma-64) que apunta a 'referido'."""
    return TipoResuelto(base="ref", es_const=es_const, referido=referido)


@dataclass
class DescriptorCampo:
    """Describe un campo de un Tipo de Dato Abstracto y su offset relativo a la instancia."""

    nombre: str
    tipo: TipoResuelto
    offset: int
    tamano_bytes: int
    offset_cabecera: Optional[int] = None


@dataclass
class DescriptorTipoTDA:
    """Layout completo en memoria de una estructura struct/tda (alineado a 8 bytes)."""

    nombre: str
    clase: str = CATEGORIA_STRUCT
    campos: List[DescriptorCampo] = field(default_factory=list)
    tamano_bytes: int = 0
    completo: bool = False
    _mapa_campos: Dict[str, DescriptorCampo] = field(default_factory=dict, repr=False)

    def agregar_campo(self, campo: DescriptorCampo) -> None:
        self.campos.append(campo)
        self._mapa_campos[campo.nombre] = campo

    def obtener_campo(self, nombre: str) -> Optional[DescriptorCampo]:
        return self._mapa_campos.get(nombre)

    def offset(self, nombre: str) -> int:
        campo = self._mapa_campos.get(nombre)
        if campo is None:
            raise KeyError(f"El TDA '{self.nombre}' no posee el campo '{nombre}'")
        return campo.offset


@dataclass
class DescriptorAlias:
    """Alias definido mediante typedef."""

    nombre: str
    tipo: TipoResuelto


@dataclass
class SimboloVariable:
    """
    Entrada semántica de una variable (global, local o parámetro) con trazabilidad
    explícita de ubicación y base de direccionamiento relativo.
    """

    nombre: str
    tipo: TipoResuelto
    es_const: bool
    ubicacion: str          # 'global' | 'local' | 'parametro'
    desplazamiento: int     # offset respecto a base_relativa (o índice 0..3 en R1..R4)
    base_relativa: str      # 'DATOS' | 'R7/BP' | 'R1..R4'
    tamano_bytes: int
    offset_cabecera: Optional[int] = None
    por_referencia: bool = False
    valor_constante: Optional[Any] = None
    linea: int = 0
    columna: int = 0
    # SPL v3 (RTE): profundidad léxica del ámbito que define el símbolo
    # (0 = global, 1 = función de primer nivel, 2 = hija, ...) y nombre
    # calificado de la función dueña (None para globales).
    profundidad: int = PROFUNDIDAD_GLOBAL
    funcion: Optional[str] = None
    # True si alguna función anidada lo usa (delta_nivel > 0): el generador no
    # debe dejarlo solo en R1..R4, porque la hija lo leerá por el enlace de acceso.
    accedido_desde_anidada: bool = False

    def referencia_relativa(self) -> str:
        if self.ubicacion == "global":
            return f"[{SIMBOLO_DATOS} + {self.desplazamiento}] (relativo a la zona de datos)"
        if self.ubicacion == "local":
            signo = "-" if self.desplazamiento < 0 else "+"
            return f"[BP {signo} {abs(self.desplazamiento)}] (relativo a R7/BP)"
        if self.base_relativa == "R1..R4":
            return f"R{self.desplazamiento + 1} (parametro #{self.desplazamiento + 1})"
        return f"[BP + {self.desplazamiento}] (relativo a R7/BP)"


@dataclass
class FirmaFuncion:
    """Firma y metadatos de marco de activación de una función SPL."""

    nombre: str
    retorno: TipoResuelto
    parametros: List[Tuple[Optional[str], TipoResuelto]] = field(default_factory=list)
    definida: bool = False
    es_intrinseca: bool = False
    # 'extern': el código está en otro módulo objeto (.tobj); el enlazador
    # resuelve FN_<nombre>. Si el archivo la define después, deja de ser externa.
    es_externa: bool = False
    # extern "libreria" ...: nombre canónico de la biblioteca que la define (o None)
    biblioteca: Optional[str] = None
    tam_locales: int = 0
    simbolos_parametros: List[SimboloVariable] = field(default_factory=list)
    simbolos_locales: List[SimboloVariable] = field(default_factory=list)
    linea: int = 0
    columna: int = 0
    # --- SPL v3 (RTE): funciones anidadas -----------------------------------
    # profundidad léxica: 1 = primer nivel (hija del programa), 2 = hija de una
    # función de primer nivel, etc. Las intrínsecas también quedan en 1.
    profundidad: int = PROFUNDIDAD_PRIMER_NIVEL
    # Ruta léxica única, p. ej. 'sort.quicksort.partition'.
    nombre_calificado: str = ""
    padre: Optional["FirmaFuncion"] = field(default=None, repr=False, compare=False)
    hijas: List["FirmaFuncion"] = field(default_factory=list, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not self.nombre_calificado:
            self.nombre_calificado = self.nombre

    @property
    def aridad(self) -> int:
        return len(self.parametros)

    @property
    def es_anidada(self) -> bool:
        return self.padre is not None

    @property
    def etiqueta(self) -> str:
        """Nombre apto para etiqueta ensamblador ('sort.quicksort' -> 'sort__quicksort')."""
        return self.nombre_calificado.replace(".", "__")


class TablaAmbitos:
    """Pila de ámbitos léxicos (global -> función -> bloques anidados)."""

    def __init__(self) -> None:
        self.pila: List[Dict[str, SimboloVariable]] = [{}]

    @property
    def profundidad(self) -> int:
        return len(self.pila)

    @property
    def es_global(self) -> bool:
        return len(self.pila) == 1

    def abrir(self) -> None:
        self.pila.append({})

    def cerrar(self) -> Dict[str, SimboloVariable]:
        if len(self.pila) <= 1:
            raise RuntimeError("No se puede cerrar el ambito global")
        return self.pila.pop()

    def insertar(self, simbolo: SimboloVariable) -> None:
        self.pila[-1][simbolo.nombre] = simbolo

    def buscar_local(self, nombre: str) -> Optional[SimboloVariable]:
        return self.pila[-1].get(nombre)

    def buscar(self, nombre: str) -> Optional[SimboloVariable]:
        for ambito in reversed(self.pila):
            if nombre in ambito:
                return ambito[nombre]
        return None


@dataclass
class TablaSimbolosSemantica:
    """Contenedor unificado de tipos TDA, alias, funciones y ámbitos del programa."""

    tipos: Dict[str, DescriptorTipoTDA] = field(default_factory=dict)
    alias: Dict[str, DescriptorAlias] = field(default_factory=dict)
    funciones: Dict[str, FirmaFuncion] = field(default_factory=dict)
    ambitos: TablaAmbitos = field(default_factory=TablaAmbitos)
    globales_ordenados: List[SimboloVariable] = field(default_factory=list)
    tamano_datos_globales: int = 0
    # SPL v3 (RTE): funciones anidadas indexadas por nombre calificado
    # ('sort.quicksort'). 'funciones' sigue conteniendo solo las de primer nivel
    # y las intrínsecas, para no alterar a los consumidores existentes.
    funciones_anidadas: Dict[str, FirmaFuncion] = field(default_factory=dict)

    def buscar_funcion(self, nombre_calificado: str) -> Optional[FirmaFuncion]:
        """Busca una función por nombre calificado (primer nivel o anidada)."""
        if nombre_calificado in self.funciones:
            return self.funciones[nombre_calificado]
        return self.funciones_anidadas.get(nombre_calificado)

    def todas_las_funciones(self) -> List[FirmaFuncion]:
        """Funciones de usuario en preorden léxico (padre antes que sus hijas)."""
        resultado: List[FirmaFuncion] = []

        def recorrer(fn: FirmaFuncion) -> None:
            resultado.append(fn)
            for hija in fn.hijas:
                recorrer(hija)

        for fn in self.funciones.values():
            if not fn.es_intrinseca:
                recorrer(fn)
        return resultado

    def generar_informe(self) -> str:
        """Genera un volcado legible de TDAs, globales y funciones con offsets relativos."""
        lineas = [
            "========================================================================================",
            "                  TABLA DE SIMBOLOS SEMANTICA Y LAYOUTS (ENIGMA-64)                     ",
            "========================================================================================",
        ]
        lineas.append("\n* Tipos de Datos Abstractos (TDA / struct):")
        if not self.tipos:
            lineas.append("  (ninguno)")
        else:
            for tda in self.tipos.values():
                lineas.append(f"  - {tda.clase} {tda.nombre} (tamano = {tda.tamano_bytes} bytes):")
                for c in tda.campos:
                    cab = f", cabecera=+{c.offset_cabecera}" if c.offset_cabecera is not None else ""
                    lineas.append(
                        f"      +{c.offset:<4} {c.nombre:<22} : {str(c.tipo):<20} ({c.tamano_bytes} B{cab})"
                    )

        lineas.append(
            f"\n* Variables Globales (.bss relativo al simbolo {SIMBOLO_DATOS}, "
            f"total = {self.tamano_datos_globales} bytes):"
        )
        if not self.globales_ordenados:
            lineas.append("  (ninguna)")
        else:
            for g in self.globales_ordenados:
                const_txt = "const " if g.es_const else ""
                lineas.append(
                    f"  - {g.nombre:<22} : {const_txt}{str(g.tipo):<18} -> {g.referencia_relativa()} ({g.tamano_bytes} B)"
                )

        lineas.append("\n* Funciones definidas:")
        funcs_usuario = [f for f in self.funciones.values() if not f.es_intrinseca]
        if not funcs_usuario:
            lineas.append("  (ninguna)")
        else:
            for fn in funcs_usuario:
                params = ", ".join(f"{t} {n or '_'}" for n, t in fn.parametros)
                if fn.es_externa and not fn.definida:
                    origen = f"{fn.biblioteca}.tobj" if fn.biblioteca else "modulo precompilado .tobj"
                    lineas.append(f"  - {fn.retorno} {fn.nombre}({params}) [extern: {origen}]")
                    continue
                estado = "definida" if fn.definida else "solo prototipo"
                lineas.append(
                    f"  - {fn.retorno} {fn.nombre}({params}) [{estado}, ENTER {fn.tam_locales}]"
                )
                for loc in fn.simbolos_locales:
                    lineas.append(
                        f"      local {loc.nombre:<18} : {str(loc.tipo):<16} -> {loc.referencia_relativa()}"
                    )
                self._informe_hijas(fn, lineas, nivel=1)
        lineas.append("========================================================================================")
        return "\n".join(lineas)

    def _informe_hijas(self, fn: FirmaFuncion, lineas: List[str], nivel: int) -> None:
        """Agrega al informe las funciones anidadas de 'fn' (solo si existen)."""
        sangria = "    " * nivel
        for hija in fn.hijas:
            params = ", ".join(f"{t} {n or '_'}" for n, t in hija.parametros)
            estado = "definida" if hija.definida else "solo prototipo"
            lineas.append(
                f"  {sangria}- anidada {hija.retorno} {hija.nombre_calificado}({params}) "
                f"[{estado}, profundidad {hija.profundidad}, ENTER {hija.tam_locales}]"
            )
            for loc in hija.simbolos_locales:
                lineas.append(
                    f"  {sangria}    local {loc.nombre:<14} : {str(loc.tipo):<16} -> "
                    f"{loc.referencia_relativa()} (prof {loc.profundidad})"
                )
            self._informe_hijas(hija, lineas, nivel + 1)


@dataclass
class ResultadoSemantico:
    """Salida formal del módulo Analizador Semántico (etapa 4 de la Matriz de Modularidad)."""

    ast: ProgramaAST
    tabla: TablaSimbolosSemantica
    errores: List[ErrorSemantico] = field(default_factory=list)

    @property
    def exito(self) -> bool:
        return len(self.errores) == 0


# ---------------------------------------------------------------------------
# 3. Analizador Semántico (VisitanteAST)
# ---------------------------------------------------------------------------

class AnalizadorSemantico(VisitanteAST):
    """
    Recorre el AST construido por CompiladorParser, valida reglas de ámbitos,
    tipos, TDA, arreglos/matrices, control de flujo y funciones, inserta nodos
    CoercionTipo('int', 'float') para aritmética IEEE 754 y anota cada nodo con
    tipo_inferido y simbolo.
    """

    def __init__(
        self,
        tablas_lexicas: Optional[GestorTablasSimbolos] = None,
        exigir_main: bool = True,
    ) -> None:
        self.tablas_lexicas = tablas_lexicas
        self.exigir_main = exigir_main
        self.tabla = TablaSimbolosSemantica()
        self.errores: List[ErrorSemantico] = []

        # Estado contextual durante el recorrido
        self._funcion_actual: Optional[FirmaFuncion] = None
        self._offset_local_actual: int = 0
        self._tiene_return_en_funcion: bool = False
        self._profundidad_bucle: int = 0
        self._profundidad_switch: int = 0

        # SPL v3 (RTE): anidamiento léxico de funciones
        self._profundidad_actual: int = PROFUNDIDAD_GLOBAL
        # Pila de espacios de nombres de funciones visibles: [globales, hijas de f, hijas de g, ...]
        self._pila_funciones: List[Dict[str, FirmaFuncion]] = [self.tabla.funciones]
        # id(DefinicionFuncion) -> (firma, parámetros) pre-registrados de una función
        # anidada; None si el pre-registro ya reportó un error para ese nodo.
        self._cuerpos_anidados: Dict[
            int, Optional[Tuple[FirmaFuncion, List[Tuple[Optional[str], TipoResuelto]]]]
        ] = {}

    def analizar(self, programa: ProgramaAST) -> ResultadoSemantico:
        """Ejecuta el análisis semántico completo sobre un ProgramaAST."""
        self.tabla = TablaSimbolosSemantica()
        self.errores = []
        self._funcion_actual = None
        self._offset_local_actual = 0
        self._tiene_return_en_funcion = False
        self._profundidad_bucle = 0
        self._profundidad_switch = 0
        self._profundidad_actual = PROFUNDIDAD_GLOBAL
        self._pila_funciones = [self.tabla.funciones]
        self._cuerpos_anidados = {}

        self._registrar_intrinsecas()
        self.visitar(programa)
        return ResultadoSemantico(
            ast=programa,
            tabla=self.tabla,
            errores=list(self.errores),
        )

    # --- Helpers de reporte y entorno ----------------------------------------

    def _registrar_intrinsecas(self) -> None:
        """Registra funciones intrínsecas estándar de E/S MMIO y FPU del entorno SPL."""
        intrinsecas = [
            FirmaFuncion("print", TIPO_VOID, [("valor", TIPO_STRING)], definida=True, es_intrinseca=True),
            FirmaFuncion("string_log", TIPO_VOID, [("mensaje", TIPO_STRING)], definida=True, es_intrinseca=True),
            FirmaFuncion("print_int", TIPO_VOID, [("valor", TIPO_INT)], definida=True, es_intrinseca=True),
            FirmaFuncion("print_float", TIPO_VOID, [("valor", TIPO_FLOAT)], definida=True, es_intrinseca=True),
            FirmaFuncion("sqrt_f", TIPO_FLOAT, [("x", TIPO_FLOAT)], definida=True, es_intrinseca=True),
        ]
        for firma in intrinsecas:
            self.tabla.funciones[firma.nombre] = firma

    def _biblioteca_extern(self, nodo: DefinicionFuncion) -> Optional[str]:
        """Nombre canónico de ``extern "libreria"`` (None si no nombra o si es inválido, que se reporta)."""
        if nodo.biblioteca is None:
            return None
        try:
            return normalizar_nombre_biblioteca(nodo.biblioteca)
        except ValueError as exc:
            self._reportar(nodo, str(exc), simbolo=nodo.nombre)
            return None

    def _reportar(self, nodo: NodoAST, mensaje: str, simbolo: str = "") -> None:
        self.errores.append(
            ErrorSemantico(
                linea=getattr(nodo, "linea", 0),
                columna=getattr(nodo, "columna", 0),
                mensaje=mensaje,
                simbolo=simbolo,
            )
        )

    @staticmethod
    def _anotar(nodo: NodoAST, tipo: TipoResuelto, simbolo: Any = None) -> TipoResuelto:
        nodo.tipo_inferido = str(tipo)
        if simbolo is not None:
            nodo.simbolo = simbolo
        return tipo

    @staticmethod
    def _coercer_a_float(expr: Expresion) -> CoercionTipo:
        return CoercionTipo(
            origen="int",
            destino="float",
            expresion=expr,
            linea=expr.linea,
            columna=expr.columna,
            tipo_inferido="float",
        )

    def _compatibilidad_asignacion(
        self,
        origen: TipoResuelto,
        destino: TipoResuelto,
        expr: Expresion,
        nodo_error: NodoAST,
        contexto: str = "asignacion",
    ) -> Tuple[Expresion, bool]:
        """
        Verifica si 'origen' puede asignarse a 'destino'.
        Si origen es entero y destino es float, devuelve (CoercionTipo, True).
        Si origen es float y destino es entero, reporta error (sin truncamiento silencioso).
        """
        if origen == TIPO_ERROR or destino == TIPO_ERROR:
            return expr, False

        if origen.es_void or destino.es_void:
            self._reportar(
                nodo_error,
                f"tipo 'void' no es valido en {contexto} (se encontro '{origen}' para '{destino}')",
            )
            return expr, False

        # SPL v3: 'null' solo es asignable a una referencia escalar 'ref T'
        if origen.es_null:
            if destino.es_ref and destino.es_escalar:
                return expr, True
            self._reportar(
                nodo_error,
                f"'null' solo puede asignarse a una referencia 'ref T' en {contexto} (destino '{destino}')",
            )
            return expr, False

        # Cadenas hacia string o char[]
        if destino.es_string and (origen.es_string or (origen.base == "char" and origen.es_arreglo)):
            return expr, True

        # Exactamente el mismo tipo (escalares, TDA por copia o arreglos compatibles)
        if origen.mismo_tipo(destino, ignorar_const=True):
            return expr, True

        # Escalares enteros compatibles (int, char, bool comparten palabra de 64 bits)
        if origen.es_entero and destino.es_entero:
            return expr, True

        # Coerción automática int/char/bool -> float IEEE 754
        if origen.es_entero and destino.es_flotante:
            return self._coercer_a_float(expr), True

        # Prohibición explícita de truncamiento implícito float -> int
        if origen.es_flotante and destino.es_entero:
            self._reportar(
                nodo_error,
                f"no se puede convertir implicitamente 'float' a '{destino}' en {contexto}",
            )
            return expr, False

        self._reportar(
            nodo_error,
            f"tipos incompatibles en {contexto}: no se puede asignar '{origen}' a '{destino}'",
        )
        return expr, False

    def _compatibilidad_parametro(
        self,
        arg_tipo: TipoResuelto,
        param_tipo: TipoResuelto,
        arg_expr: Expresion,
        nodo_error: NodoAST,
        indice_param: int,
        nombre_fn: str,
    ) -> Expresion:
        """Verifica compatibilidad de un argumento frente al tipo del parámetro."""
        if arg_tipo == TIPO_ERROR or param_tipo == TIPO_ERROR:
            return arg_expr

        # Arreglos y matrices (pasados por referencia: la 1.ª dim puede ser abierta)
        if param_tipo.dimensiones:
            if not arg_tipo.dimensiones:
                self._reportar(
                    nodo_error,
                    f"argumento #{indice_param} de '{nombre_fn}': se esperaba '{param_tipo}' y se recibio '{arg_tipo}'",
                )
                return arg_expr
            if (
                arg_tipo.base != param_tipo.base
                or arg_tipo.es_tda != param_tipo.es_tda
                or not arg_tipo.con_dimensiones(()).mismo_tipo(param_tipo.con_dimensiones(()))
            ):
                self._reportar(
                    nodo_error,
                    f"argumento #{indice_param} de '{nombre_fn}': tipo base incompatible '{arg_tipo}' para '{param_tipo}'",
                )
                return arg_expr
            if len(arg_tipo.dimensiones) != len(param_tipo.dimensiones):
                self._reportar(
                    nodo_error,
                    f"argumento #{indice_param} de '{nombre_fn}': numero de dimensiones incompatible '{arg_tipo}' para '{param_tipo}'",
                )
                return arg_expr
            for dim_arg, dim_par in zip(arg_tipo.dimensiones, param_tipo.dimensiones):
                if dim_par is not None and dim_arg is not None and dim_arg != dim_par:
                    self._reportar(
                        nodo_error,
                        f"argumento #{indice_param} de '{nombre_fn}': dimension incompatible '{arg_tipo}' para '{param_tipo}'",
                    )
                    return arg_expr
            return arg_expr

        expr_res, _ = self._compatibilidad_asignacion(
            arg_tipo,
            param_tipo,
            arg_expr,
            nodo_error,
            contexto=f"argumento #{indice_param} de '{nombre_fn}'",
        )
        return expr_res

    def _resolver_especificador_tipo(
        self,
        esp: EspecificadorTipo,
        dimensiones_extra: Sequence[Optional[int]] = (),
        permitir_void: bool = False,
    ) -> TipoResuelto:
        """Resuelve un EspecificadorTipo (primitivo, struct/tda o alias typedef) y compone dimensiones."""
        es_const = esp.es_const

        if esp.categoria == CATEGORIA_PRIMITIVO:
            if esp.nombre == "void" and not permitir_void:
                self._reportar(esp, "el tipo 'void' solo es valido como retorno de funcion")
                return TIPO_ERROR
            base_tipo = TipoResuelto(base=esp.nombre, dimensiones=(), es_const=es_const)
        elif esp.categoria in (CATEGORIA_STRUCT, CATEGORIA_TDA):
            desc = self.tabla.tipos.get(esp.nombre)
            if desc is None:
                self._reportar(esp, f"TDA no declarado: '{esp.nombre}'", simbolo=esp.nombre)
                return TIPO_ERROR
            base_tipo = TipoResuelto(
                base=desc.nombre,
                dimensiones=(),
                es_const=es_const,
                clase_tda=desc.clase,
            )
            esp.simbolo = desc
        elif esp.categoria == CATEGORIA_ALIAS:
            alias = self.tabla.alias.get(esp.nombre)
            if alias is None:
                self._reportar(esp, f"alias typedef no declarado: '{esp.nombre}'", simbolo=esp.nombre)
                return TIPO_ERROR
            if alias.tipo.es_void and not permitir_void:
                self._reportar(esp, f"el alias '{esp.nombre}' resuelve a 'void' y no es valido aqui")
                return TIPO_ERROR
            base_tipo = alias.tipo.con_const(es_const or alias.tipo.es_const)
            esp.simbolo = alias
        else:
            self._reportar(esp, f"categoria de tipo desconocida: '{esp.categoria}'")
            return TIPO_ERROR

        # Regla 4.3 del diseño: las dimensiones del alias van a la DERECHA de las del declarador.
        # Ej: typedef int Vec[4]; Vec m[3]; -> int[3][4]
        dims_finales = tuple(dimensiones_extra) + base_tipo.dimensiones
        if len(dims_finales) > 2:
            self._reportar(
                esp,
                f"solo se admiten vectores 1D y matrices 2D (se obtuvieron {len(dims_finales)} dimensiones)",
            )
            dims_finales = dims_finales[:2]

        resuelto = base_tipo.con_dimensiones(dims_finales)
        esp.tipo_inferido = str(resuelto)
        return resuelto

    def _resolver_tipo(
        self,
        tipo: TipoDeclaracion,
        dimensiones_extra: Sequence[Optional[int]] = (),
        permitir_void: bool = False,
    ) -> TipoResuelto:
        """
        Resuelve cualquier TipoDeclaracion de SPL v3: un EspecificadorTipo clásico
        o una referencia 'ref T' (TipoRef), que mide 8 B y apunta al montículo.
        """
        if not isinstance(tipo, TipoRef):
            return self._resolver_especificador_tipo(
                tipo, dimensiones_extra=dimensiones_extra, permitir_void=permitir_void
            )

        # 'ref T' admite T recursivo aunque el TDA aún no esté completo
        # (struct Nodo { int dato; ref Nodo sig; };): la referencia mide 8 B.
        referido = self._resolver_tipo(tipo.tipo, permitir_void=False)
        if referido == TIPO_ERROR:
            return TIPO_ERROR
        if referido.es_arreglo:
            self._reportar(
                tipo,
                f"'ref' debe apuntar a un tipo escalar o TDA, no a un arreglo '{referido}'",
            )
            return TIPO_ERROR
        dims = tuple(dimensiones_extra)
        if len(dims) > 2:
            self._reportar(
                tipo,
                f"solo se admiten vectores 1D y matrices 2D (se obtuvieron {len(dims)} dimensiones)",
            )
            dims = dims[:2]
        resuelto = TipoResuelto(
            base="ref",
            dimensiones=dims,
            es_const=tipo.es_const,
            referido=referido.sin_const(),
        )
        tipo.tipo_inferido = str(resuelto)
        return resuelto

    def _evaluar_constante_entera(self, expr: Optional[Expresion]) -> Optional[int]:
        """Evalúa una expresión constante entera en tiempo de compilación (para dimensiones, case, const)."""
        if expr is None:
            return None
        if isinstance(expr, LiteralEntero):
            self._anotar(expr, TIPO_INT)
            return expr.valor
        if isinstance(expr, LiteralBooleano):
            self._anotar(expr, TIPO_BOOL)
            return 1 if expr.valor else 0
        if isinstance(expr, LiteralCaracter):
            self._anotar(expr, TIPO_CHAR)
            return ord(expr.valor[0]) if expr.valor else 0
        if isinstance(expr, Identificador):
            sim = self.tabla.ambitos.buscar(expr.nombre)
            if sim is not None and sim.es_const and sim.tipo.es_entero and sim.valor_constante is not None:
                self._anotar(expr, sim.tipo, sim)
                self._anotar_nivel(expr, sim)
                return int(sim.valor_constante)
            return None
        if isinstance(expr, Sizeof):
            self.visitar_Sizeof(expr)
            return expr.simbolo if isinstance(expr.simbolo, int) else None
        if isinstance(expr, ExpresionUnaria):
            val = self._evaluar_constante_entera(expr.operando)
            if val is None:
                return None
            if expr.operador == "+":
                return +val
            if expr.operador == "-":
                return -val
            if expr.operador == "~":
                return ~val
            if expr.operador == "!":
                return 0 if val else 1
            return None
        if isinstance(expr, ExpresionBinaria):
            izq = self._evaluar_constante_entera(expr.izquierda)
            der = self._evaluar_constante_entera(expr.derecha)
            if izq is None or der is None:
                return None
            op = expr.operador
            if op == "+":
                return izq + der
            if op == "-":
                return izq - der
            if op == "*":
                return izq * der
            if op == "/" and der != 0:
                return int(izq / der)
            if op == "%" and der != 0:
                return izq % der
            if op == "&":
                return izq & der
            if op == "|":
                return izq | der
            if op == "^":
                return izq ^ der
            if op == "<<" and der >= 0:
                return izq << der
            if op == ">>" and der >= 0:
                return izq >> der
        return None

    def _evaluar_dimensiones(
        self,
        dimensiones: Sequence[Optional[Expresion]],
        nodo_ref: NodoAST,
        permitir_abierta_primera: bool = False,
        permitir_abiertas_todas: bool = False,
    ) -> Tuple[Optional[int], ...]:
        """Evalúa una lista de expresiones de dimensión y exige enteros constantes > 0."""
        resultado: List[Optional[int]] = []
        for idx, dim_expr in enumerate(dimensiones):
            if dim_expr is None:
                if permitir_abiertas_todas or (permitir_abierta_primera and idx == 0):
                    resultado.append(None)
                else:
                    self._reportar(
                        nodo_ref,
                        f"dimension #{idx + 1} abierta '[]' no permitida en esta declaracion",
                    )
                    resultado.append(1)
                continue
            valor = self._evaluar_constante_entera(dim_expr)
            if valor is None:
                self._reportar(
                    dim_expr,
                    f"la dimension #{idx + 1} debe ser una expresion constante entera",
                )
                resultado.append(1)
            elif valor <= 0:
                self._reportar(
                    dim_expr,
                    f"la dimension #{idx + 1} debe ser estrictamente positiva (se obtuvo {valor})",
                )
                resultado.append(1)
            else:
                resultado.append(valor)
        return tuple(resultado)

    def _es_lvalue(self, expr: Expresion) -> bool:
        if isinstance(expr, Identificador):
            return True
        if isinstance(expr, AccesoIndice):
            return self._es_lvalue(expr.base)
        if isinstance(expr, AccesoCampo):
            # p->campo designa memoria del montículo: siempre es lvalue.
            return expr.por_puntero or self._es_lvalue(expr.base)
        return False

    def _simbolo_raiz_lvalue(self, expr: Expresion) -> Optional[SimboloVariable]:
        actual: Any = expr
        while isinstance(actual, (AccesoIndice, AccesoCampo)):
            if isinstance(actual, AccesoCampo) and actual.por_puntero:
                # El objeto apuntado no hereda el 'const' de la variable referencia.
                return None
            actual = actual.base
        if isinstance(actual, Identificador) and isinstance(actual.simbolo, SimboloVariable):
            return actual.simbolo
        return None

    # --- Visitantes: Programa y Declaraciones Externas -----------------------

    def visitar_ProgramaAST(self, nodo: ProgramaAST) -> TipoResuelto:
        for decl in nodo.declaraciones:
            self.visitar(decl)

        # Verificar que todo prototipo de usuario tenga su definición
        for nombre, firma in self.tabla.funciones.items():
            if not firma.es_intrinseca and not firma.definida and not firma.es_externa:
                self.errores.append(
                    ErrorSemantico(
                        linea=firma.linea,
                        columna=firma.columna,
                        mensaje=f"funcion declarada como prototipo y nunca definida: '{nombre}'",
                        simbolo=nombre,
                    )
                )

        # Verificar existencia de main sin parámetros (punto de entrada 0x00200000)
        if self.exigir_main:
            firma_main = self.tabla.funciones.get("main")
            if firma_main is not None and firma_main.es_externa and not firma_main.definida:
                self._reportar(
                    nodo,
                    "la funcion de entrada 'main()' no puede ser 'extern': el programa debe definirla",
                    simbolo="main",
                )
            elif firma_main is None or not firma_main.definida:
                self._reportar(
                    nodo,
                    "el programa debe definir la funcion de entrada 'main()' sin parametros",
                    simbolo="main",
                )
            elif firma_main.aridad != 0:
                self.errores.append(
                    ErrorSemantico(
                        linea=firma_main.linea,
                        columna=firma_main.columna,
                        mensaje="la funcion 'main' no debe recibir parametros",
                        simbolo="main",
                    )
                )

        return self._anotar(nodo, TIPO_VOID)

    def visitar_DefinicionTDA(self, nodo: DefinicionTDA) -> TipoResuelto:
        if nodo.nombre in self.tabla.tipos or nodo.nombre in self.tabla.alias:
            self._reportar(nodo, f"TDA redefinido: '{nodo.nombre}'", simbolo=nodo.nombre)
            return TIPO_ERROR

        # Registrar antes de analizar campos para detectar recursión por valor
        descriptor = DescriptorTipoTDA(nombre=nodo.nombre, clase=nodo.clase, completo=False)
        self.tabla.tipos[nodo.nombre] = descriptor

        offset_acum = 0
        nombres_vistos: set[str] = set()

        for campo in nodo.campos:
            if campo.nombre in nombres_vistos:
                self._reportar(
                    campo,
                    f"campo duplicado '{campo.nombre}' en TDA '{nodo.nombre}'",
                    simbolo=campo.nombre,
                )
                continue
            nombres_vistos.add(campo.nombre)

            dims = self._evaluar_dimensiones(campo.dimensiones, campo, permitir_abierta_primera=False)
            tipo_campo = self._resolver_tipo(
                campo.tipo, dimensiones_extra=dims, permitir_void=False
            )
            if tipo_campo == TIPO_ERROR:
                continue

            # Detección de recursión directa o mutua por valor
            if tipo_campo.es_tda:
                tda_ref = self.tabla.tipos.get(tipo_campo.base)
                if tda_ref is not None and not tda_ref.completo:
                    self._reportar(
                        campo,
                        f"TDA recursivo por valor no permitido: campo '{campo.nombre}' de tipo '{tipo_campo.base}'",
                        simbolo=campo.nombre,
                    )
                    continue

            tam_campo = tipo_campo.tamano_bytes(self.tabla.tipos)
            if tipo_campo.es_matriz:
                offset_cab = offset_acum
                offset_dato = offset_acum + TAMANO_CABECERA_MATRIZ
            else:
                offset_cab = None
                offset_dato = offset_acum

            desc_campo = DescriptorCampo(
                nombre=campo.nombre,
                tipo=tipo_campo,
                offset=offset_dato,
                tamano_bytes=tam_campo,
                offset_cabecera=offset_cab,
            )
            descriptor.agregar_campo(desc_campo)
            self._anotar(campo, tipo_campo, desc_campo)
            offset_acum += tam_campo

        descriptor.tamano_bytes = offset_acum
        descriptor.completo = True
        tipo_tda = TipoResuelto(base=descriptor.nombre, clase_tda=descriptor.clase)
        return self._anotar(nodo, tipo_tda, descriptor)

    def visitar_DefinicionTypedef(self, nodo: DefinicionTypedef) -> TipoResuelto:
        if nodo.nombre in self.tabla.tipos or nodo.nombre in self.tabla.alias:
            self._reportar(nodo, f"alias typedef redefinido: '{nodo.nombre}'", simbolo=nodo.nombre)
            return TIPO_ERROR

        dims = self._evaluar_dimensiones(nodo.dimensiones, nodo, permitir_abierta_primera=False)
        tipo_res = self._resolver_tipo(
            nodo.tipo, dimensiones_extra=dims, permitir_void=False
        )
        if tipo_res == TIPO_ERROR:
            return TIPO_ERROR

        alias = DescriptorAlias(nombre=nodo.nombre, tipo=tipo_res)
        self.tabla.alias[nodo.nombre] = alias
        return self._anotar(nodo, tipo_res, alias)

    def visitar_DeclaracionVariable(self, nodo: DeclaracionVariable) -> TipoResuelto:
        tipo_base_preliminar = self._resolver_tipo(
            nodo.tipo, dimensiones_extra=(), permitir_void=False
        )
        if tipo_base_preliminar == TIPO_ERROR:
            return TIPO_ERROR

        for decl in nodo.declaradores:
            self._analizar_declarador(nodo.tipo, decl)

        return self._anotar(nodo, tipo_base_preliminar)

    def _analizar_declarador(self, esp_tipo: TipoDeclaracion, decl: Declarador) -> Optional[SimboloVariable]:
        # 1. Verificar redeclaración en el ámbito actual y colisión global con funciones
        if self.tabla.ambitos.buscar_local(decl.nombre) is not None:
            self._reportar(decl, f"variable redeclarada en el mismo ambito: '{decl.nombre}'", simbolo=decl.nombre)
            return None
        if self.tabla.ambitos.es_global and decl.nombre in self.tabla.funciones:
            self._reportar(
                decl,
                f"el nombre '{decl.nombre}' ya esta en uso por una funcion global",
                simbolo=decl.nombre,
            )
            return None

        # 2. Evaluar dimensiones (la 1.ª puede ser abierta solo si trae ListaInicializadores)
        tiene_lista = isinstance(decl.inicializador, ListaInicializadores)
        dims = self._evaluar_dimensiones(
            decl.dimensiones,
            decl,
            permitir_abierta_primera=tiene_lista,
        )
        tipo_var = self._resolver_tipo(esp_tipo, dimensiones_extra=dims, permitir_void=False)
        if tipo_var == TIPO_ERROR:
            return None

        # 3. Verificar const sin inicializador
        if tipo_var.es_const and decl.inicializador is None:
            self._reportar(
                decl,
                f"la constante '{decl.nombre}' debe tener un inicializador",
                simbolo=decl.nombre,
            )

        # 4. Validar inicializador e inferir dimensión abierta si aplica
        valor_constante: Optional[Any] = None
        if decl.inicializador is not None:
            tipo_var, valor_constante = self._validar_inicializador(tipo_var, decl)

        # Si quedó alguna dimensión abierta sin resolver (error previo), normalizar a 1 para layout
        if any(d is None for d in tipo_var.dimensiones):
            dims_seguras = tuple(1 if d is None else d for d in tipo_var.dimensiones)
            tipo_var = tipo_var.con_dimensiones(dims_seguras)

        # 5. Calcular ubicación y desplazamiento alineado a 8 bytes
        tam = tipo_var.tamano_bytes(self.tabla.tipos)
        if self.tabla.ambitos.es_global:
            ubicacion = "global"
            base_relativa = SIMBOLO_DATOS
            if tipo_var.es_matriz:
                offset_cab = self.tabla.tamano_datos_globales
                desplazamiento = offset_cab + TAMANO_CABECERA_MATRIZ
            else:
                offset_cab = None
                desplazamiento = self.tabla.tamano_datos_globales
            self.tabla.tamano_datos_globales += tam
        else:
            ubicacion = "local"
            base_relativa = "R7/BP"
            bloque_inicio = -(self._offset_local_actual + tam)
            if tipo_var.es_matriz:
                offset_cab = bloque_inicio
                desplazamiento = bloque_inicio + TAMANO_CABECERA_MATRIZ
            else:
                offset_cab = None
                desplazamiento = bloque_inicio
            self._offset_local_actual += tam

        simbolo = SimboloVariable(
            nombre=decl.nombre,
            tipo=tipo_var,
            es_const=tipo_var.es_const,
            ubicacion=ubicacion,
            desplazamiento=desplazamiento,
            base_relativa=base_relativa,
            tamano_bytes=tam,
            offset_cabecera=offset_cab,
            por_referencia=False,
            valor_constante=valor_constante,
            linea=decl.linea,
            columna=decl.columna,
            profundidad=PROFUNDIDAD_GLOBAL if ubicacion == "global" else self._profundidad_actual,
            funcion=(
                self._funcion_actual.nombre_calificado
                if ubicacion != "global" and self._funcion_actual is not None
                else None
            ),
        )
        self.tabla.ambitos.insertar(simbolo)
        if ubicacion == "global":
            self.tabla.globales_ordenados.append(simbolo)
        elif self._funcion_actual is not None:
            self._funcion_actual.simbolos_locales.append(simbolo)

        self._anotar(decl, tipo_var, simbolo)
        return simbolo

    def _validar_inicializador(
        self,
        tipo_var: TipoResuelto,
        decl: Declarador,
    ) -> Tuple[TipoResuelto, Optional[Any]]:
        """Valida inicializadores escalares, 1D y 2D; infiere 1.ª dimensión abierta y coerciones."""
        init = decl.inicializador
        assert init is not None

        # Escalar
        if tipo_var.es_escalar:
            if isinstance(init, ListaInicializadores):
                self._reportar(
                    init,
                    f"no se puede usar una lista de inicializadores para la variable escalar '{decl.nombre}'",
                )
                return tipo_var, None
            tipo_expr = self._analizar_expresion(init)
            nueva_expr, ok = self._compatibilidad_asignacion(
                tipo_expr,
                tipo_var,
                init,
                decl,
                contexto=f"inicializacion de '{decl.nombre}'",
            )
            decl.inicializador = nueva_expr
            val_const = None
            if ok and tipo_var.es_const and tipo_var.es_entero:
                val_const = self._evaluar_constante_entera(init)
            return tipo_var, val_const

        # Vector 1D
        if tipo_var.es_arreglo:
            # Permite char s[N] = "hola";
            if tipo_var.base == "char" and isinstance(init, LiteralCadena):
                self._anotar(init, TIPO_STRING)
                tam_cad = len(init.valor) + 1
                dim0 = tipo_var.dimensiones[0]
                if dim0 is None:
                    tipo_var = tipo_var.con_dimensiones((tam_cad,))
                elif tam_cad > dim0:
                    self._reportar(
                        init,
                        f"la cadena literal excede el tamano del arreglo '{decl.nombre}[{dim0}]'",
                    )
                return tipo_var, None

            if not isinstance(init, ListaInicializadores):
                self._reportar(
                    init,
                    f"el arreglo '{decl.nombre}' debe inicializarse con una lista '{{...}}'",
                )
                return tipo_var, None

            n_elems = len(init.elementos)
            dim0 = tipo_var.dimensiones[0]
            if dim0 is None:
                tipo_var = tipo_var.con_dimensiones((n_elems,))
            elif n_elems > dim0:
                self._reportar(
                    init,
                    f"demasiados elementos ({n_elems}) para el arreglo '{decl.nombre}[{dim0}]'",
                )

            tipo_elem = replace(tipo_var, dimensiones=(), es_const=False)
            for idx, elem in enumerate(init.elementos):
                if isinstance(elem, ListaInicializadores):
                    self._reportar(elem, f"no se esperaba sublista en elemento #{idx} del vector '{decl.nombre}'")
                    continue
                t_e = self._analizar_expresion(elem)
                nuevo_e, _ = self._compatibilidad_asignacion(
                    t_e, tipo_elem, elem, elem, contexto=f"elemento [{idx}] de '{decl.nombre}'"
                )
                init.elementos[idx] = nuevo_e
            self._anotar(init, tipo_var)
            return tipo_var, None

        # Matriz 2D
        if not isinstance(init, ListaInicializadores):
            self._reportar(
                init,
                f"la matriz '{decl.nombre}' debe inicializarse con listas anidadas '{{{{...}}}}'",
            )
            return tipo_var, None

        filas_init = len(init.elementos)
        dim_f, dim_c = tipo_var.dimensiones
        if dim_f is None:
            tipo_var = tipo_var.con_dimensiones((filas_init, dim_c))
            dim_f = filas_init
        elif filas_init > dim_f:
            self._reportar(
                init,
                f"demasiadas filas ({filas_init}) para la matriz '{decl.nombre}[{dim_f}][{dim_c}]'",
            )

        tipo_elem = replace(tipo_var, dimensiones=(), es_const=False)
        for i, fila in enumerate(init.elementos):
            if not isinstance(fila, ListaInicializadores):
                self._reportar(fila, f"la fila {i} de la matriz '{decl.nombre}' debe ser una lista '{{...}}'")
                continue
            if dim_c is not None and len(fila.elementos) > dim_c:
                self._reportar(
                    fila,
                    f"demasiados elementos ({len(fila.elementos)}) en fila {i} de '{decl.nombre}' (max {dim_c})",
                )
            for j, elem in enumerate(fila.elementos):
                if isinstance(elem, ListaInicializadores):
                    self._reportar(elem, f"anidamiento excesivo en elemento [{i}][{j}] de '{decl.nombre}'")
                    continue
                t_e = self._analizar_expresion(elem)
                nuevo_e, _ = self._compatibilidad_asignacion(
                    t_e, tipo_elem, elem, elem, contexto=f"elemento [{i}][{j}] de '{decl.nombre}'"
                )
                fila.elementos[j] = nuevo_e
            self._anotar(fila, replace(tipo_var, dimensiones=(dim_c,), es_const=False))

        self._anotar(init, tipo_var)
        return tipo_var, None

    def _resolver_firma(
        self, nodo: DefinicionFuncion
    ) -> Tuple[TipoResuelto, List[Tuple[Optional[str], TipoResuelto]]]:
        """Resuelve tipo de retorno y parámetros de una definición o prototipo."""
        # 1. Tipo de retorno (void permitido; 'ref T' también)
        tipo_ret = self._resolver_tipo(nodo.tipo_retorno, dimensiones_extra=(), permitir_void=True)

        # 2. Tipos de parámetros
        params_resueltos: List[Tuple[Optional[str], TipoResuelto]] = []
        nombres_params: set[str] = set()
        for param in nodo.parametros:
            if not nodo.es_prototipo and param.nombre is None:
                self._reportar(param, f"todo parametro en la definicion de '{nodo.nombre}' debe tener nombre")
            if param.nombre is not None:
                if param.nombre in nombres_params:
                    self._reportar(
                        param,
                        f"parametro duplicado '{param.nombre}' en la funcion '{nodo.nombre}'",
                        simbolo=param.nombre,
                    )
                nombres_params.add(param.nombre)

            # En parámetros, la 1.ª dimensión (y en matrices incluso la 2.ª) puede ser abierta
            dims_p = self._evaluar_dimensiones(
                param.dimensiones,
                param,
                permitir_abierta_primera=True,
                permitir_abiertas_todas=True,
            )
            tipo_p = self._resolver_tipo(param.tipo, dimensiones_extra=dims_p, permitir_void=False)
            params_resueltos.append((param.nombre, tipo_p))
            self._anotar(param, tipo_p)
        return tipo_ret, params_resueltos

    @staticmethod
    def _firmas_coinciden(
        previa: FirmaFuncion,
        tipo_ret: TipoResuelto,
        params: List[Tuple[Optional[str], TipoResuelto]],
    ) -> bool:
        return (
            previa.retorno.mismo_tipo(tipo_ret, ignorar_const=True)
            and previa.aridad == len(params)
            and all(
                t_prev.mismo_tipo(t_act, ignorar_const=True)
                for (_, t_prev), (_, t_act) in zip(previa.parametros, params)
            )
        )

    def visitar_DefinicionFuncion(self, nodo: DefinicionFuncion) -> TipoResuelto:
        # SPL v3: una definición dentro del cuerpo de otra función es anidada.
        if self._funcion_actual is not None:
            return self._visitar_definicion_anidada(nodo)

        tipo_ret, params_resueltos = self._resolver_firma(nodo)

        # Verificar que no colisione con una variable global
        if self.tabla.ambitos.pila[0].get(nodo.nombre) is not None:
            self._reportar(
                nodo,
                f"el nombre de funcion '{nodo.nombre}' colisiona con una variable global",
                simbolo=nodo.nombre,
            )

        # Registrar o contrastar contra prototipo/definición previa
        previa = self.tabla.funciones.get(nodo.nombre)
        if previa is not None:
            if previa.definida and not nodo.es_prototipo:
                self._reportar(nodo, f"funcion redefinida: '{nodo.nombre}'", simbolo=nodo.nombre)
                return TIPO_ERROR
            if not self._firmas_coinciden(previa, tipo_ret, params_resueltos):
                self._reportar(
                    nodo,
                    f"declaracion de '{nodo.nombre}' incompatible con su prototipo previo",
                    simbolo=nodo.nombre,
                )
                return TIPO_ERROR
            firma = previa
            if nodo.es_externa and not firma.definida:
                firma.es_externa = True
                biblioteca = self._biblioteca_extern(nodo)
                if biblioteca is not None:
                    if firma.biblioteca is not None and firma.biblioteca != biblioteca:
                        self._reportar(
                            nodo,
                            f"la funcion extern '{nodo.nombre}' ya se declaro en la biblioteca "
                            f"'{firma.biblioteca}', no puede venir tambien de '{biblioteca}'",
                            simbolo=nodo.nombre,
                        )
                        return TIPO_ERROR
                    firma.biblioteca = biblioteca
            if not nodo.es_prototipo:
                firma.parametros = params_resueltos
                firma.definida = True
                firma.es_externa = False   # definida aquí: el módulo la exporta
                firma.biblioteca = None
                firma.linea = nodo.linea
                firma.columna = nodo.columna
        else:
            firma = FirmaFuncion(
                nombre=nodo.nombre,
                retorno=tipo_ret,
                parametros=params_resueltos,
                definida=not nodo.es_prototipo,
                es_externa=nodo.es_externa,
                biblioteca=self._biblioteca_extern(nodo) if nodo.es_externa else None,
                linea=nodo.linea,
                columna=nodo.columna,
                profundidad=PROFUNDIDAD_PRIMER_NIVEL,
            )
            self.tabla.funciones[nodo.nombre] = firma

        self._anotar(nodo, tipo_ret, firma)

        # Si es solo prototipo, termina aquí
        if nodo.es_prototipo or nodo.cuerpo is None:
            return tipo_ret

        self._analizar_cuerpo_funcion(nodo, firma, params_resueltos)
        return tipo_ret

    def _preregistrar_anidadas(
        self, nodo_padre: DefinicionFuncion, padre: FirmaFuncion
    ) -> Dict[str, FirmaFuncion]:
        """
        Registra (antes de recorrer el cuerpo) las funciones anidadas declaradas en
        el bloque principal de 'padre'. Así las hermanas se ven entre sí sin importar
        el orden (exchange puede llamarse desde partition) y la recursión funciona.
        Devuelve el espacio de nombres de funciones hijas de 'padre'.
        """
        espacio: Dict[str, FirmaFuncion] = {}
        assert nodo_padre.cuerpo is not None
        for elem in nodo_padre.cuerpo.elementos:
            if not isinstance(elem, DefinicionFuncion):
                continue
            tipo_ret, params = self._resolver_firma(elem)
            previa = espacio.get(elem.nombre)
            if previa is not None:
                if previa.definida and not elem.es_prototipo:
                    self._reportar(
                        elem,
                        f"funcion anidada redefinida: '{elem.nombre}' en '{padre.nombre_calificado}'",
                        simbolo=elem.nombre,
                    )
                    self._cuerpos_anidados[id(elem)] = None
                    continue
                if not self._firmas_coinciden(previa, tipo_ret, params):
                    self._reportar(
                        elem,
                        f"declaracion de '{elem.nombre}' incompatible con su prototipo previo",
                        simbolo=elem.nombre,
                    )
                    self._cuerpos_anidados[id(elem)] = None
                    continue
                firma = previa
                if not elem.es_prototipo:
                    firma.parametros = params
                    firma.definida = True
                    firma.linea = elem.linea
                    firma.columna = elem.columna
            else:
                firma = FirmaFuncion(
                    nombre=elem.nombre,
                    retorno=tipo_ret,
                    parametros=params,
                    definida=not elem.es_prototipo,
                    linea=elem.linea,
                    columna=elem.columna,
                    profundidad=padre.profundidad + 1,
                    nombre_calificado=f"{padre.nombre_calificado}.{elem.nombre}",
                    padre=padre,
                )
                espacio[elem.nombre] = firma
                padre.hijas.append(firma)
                self.tabla.funciones_anidadas[firma.nombre_calificado] = firma
            self._cuerpos_anidados[id(elem)] = (firma, params)

        for firma in espacio.values():
            if not firma.definida:
                self.errores.append(
                    ErrorSemantico(
                        linea=firma.linea,
                        columna=firma.columna,
                        mensaje=(
                            "funcion anidada declarada como prototipo y nunca definida: "
                            f"'{firma.nombre_calificado}'"
                        ),
                        simbolo=firma.nombre,
                    )
                )
        return espacio

    def _visitar_definicion_anidada(self, nodo: DefinicionFuncion) -> TipoResuelto:
        assert self._funcion_actual is not None
        if id(nodo) not in self._cuerpos_anidados:
            # Solo se pre-registran las del bloque principal; esta está en un bloque interno.
            self._reportar(
                nodo,
                f"la funcion anidada '{nodo.nombre}' debe declararse en el bloque principal de "
                f"'{self._funcion_actual.nombre_calificado}'",
                simbolo=nodo.nombre,
            )
            return self._anotar(nodo, TIPO_ERROR)

        entrada = self._cuerpos_anidados[id(nodo)]
        if entrada is None:  # error ya reportado en el pre-registro
            return self._anotar(nodo, TIPO_ERROR)
        firma, params = entrada

        if self.tabla.ambitos.buscar_local(nodo.nombre) is not None:
            self._reportar(
                nodo,
                f"el nombre de funcion '{nodo.nombre}' colisiona con una variable local de "
                f"'{self._funcion_actual.nombre_calificado}'",
                simbolo=nodo.nombre,
            )

        self._anotar(nodo, firma.retorno, firma)
        if nodo.es_prototipo or nodo.cuerpo is None:
            return firma.retorno

        self._analizar_cuerpo_funcion(nodo, firma, params)
        return firma.retorno

    def _analizar_cuerpo_funcion(
        self,
        nodo: DefinicionFuncion,
        firma: FirmaFuncion,
        params_resueltos: List[Tuple[Optional[str], TipoResuelto]],
    ) -> None:
        """Analiza el cuerpo de una función (de primer nivel o anidada) en su propio marco."""
        assert nodo.cuerpo is not None
        tipo_ret = firma.retorno

        funcion_previa = self._funcion_actual
        offset_previo = self._offset_local_actual
        return_previo = self._tiene_return_en_funcion
        profundidad_previa = self._profundidad_actual
        bucle_previo = self._profundidad_bucle
        switch_previo = self._profundidad_switch

        self._funcion_actual = firma
        self._offset_local_actual = 0
        self._tiene_return_en_funcion = False
        self._profundidad_actual = firma.profundidad
        self._profundidad_bucle = 0
        self._profundidad_switch = 0
        self.tabla.ambitos.abrir()
        self._pila_funciones.append({})

        try:
            for idx, (param_nodo, (p_nombre, p_tipo)) in enumerate(zip(nodo.parametros, params_resueltos)):
                if p_nombre is None:
                    continue
                es_ref = bool(p_tipo.dimensiones) or p_tipo.es_tda
                if idx < 4:
                    base_rel = "R1..R4"
                    despl = idx  # 0->R1, 1->R2, 2->R3, 3->R4
                else:
                    base_rel = "R7/BP"
                    despl = DESPLAZAMIENTO_ARGS_PILA + 8 * (idx - 4)
                sim_p = SimboloVariable(
                    nombre=p_nombre,
                    tipo=p_tipo,
                    es_const=p_tipo.es_const,
                    ubicacion="parametro",
                    desplazamiento=despl,
                    base_relativa=base_rel,
                    tamano_bytes=TAMANO_PALABRA,
                    por_referencia=es_ref,
                    linea=param_nodo.linea,
                    columna=param_nodo.columna,
                    profundidad=firma.profundidad,
                    funcion=firma.nombre_calificado,
                )
                self.tabla.ambitos.insertar(sim_p)
                firma.simbolos_parametros.append(sim_p)
                self._anotar(param_nodo, p_tipo, sim_p)

            # Hijas visibles en todo el cuerpo (y en el de sus hermanas)
            self._pila_funciones[-1] = self._preregistrar_anidadas(nodo, firma)

            # Recorrer directamente los elementos del bloque de la función (sin abrir doble ámbito)
            for elem in nodo.cuerpo.elementos:
                self.visitar(elem)
            self._anotar(nodo.cuerpo, TIPO_VOID)

            firma.tam_locales = self._offset_local_actual

            if not tipo_ret.es_void and tipo_ret != TIPO_ERROR and not self._tiene_return_en_funcion:
                self._reportar(
                    nodo,
                    f"la funcion '{nodo.nombre}' de tipo '{tipo_ret}' debe retornar un valor",
                    simbolo=nodo.nombre,
                )
        finally:
            self._pila_funciones.pop()
            self.tabla.ambitos.cerrar()
            self._funcion_actual = funcion_previa
            self._offset_local_actual = offset_previo
            self._tiene_return_en_funcion = return_previo
            self._profundidad_actual = profundidad_previa
            self._profundidad_bucle = bucle_previo
            self._profundidad_switch = switch_previo

    def _buscar_funcion(self, nombre: str) -> Optional[FirmaFuncion]:
        """Resolución léxica de funciones: de la más interna a la global."""
        for espacio in reversed(self._pila_funciones):
            firma = espacio.get(nombre)
            if firma is not None:
                return firma
        return None

    def _anotar_nivel(self, nodo: NodoAST, sim: SimboloVariable) -> None:
        """
        Anota delta_nivel = prof_uso - prof_def. Con 0 el símbolo es local de la
        función en curso (o global, direccionado por DATOS); con k > 0 el generador
        debe seguir k enlaces de acceso (o usar display[prof_def]).
        """
        if sim.ubicacion == "global":
            nodo.delta_nivel = 0
            return
        delta = self._profundidad_actual - sim.profundidad
        nodo.delta_nivel = delta
        if delta > 0:
            sim.accedido_desde_anidada = True

    # --- Visitantes: Bloques y Control de Flujo ------------------------------

    def visitar_Bloque(self, nodo: Bloque) -> TipoResuelto:
        self.tabla.ambitos.abrir()
        try:
            for elem in nodo.elementos:
                self.visitar(elem)
        finally:
            self.tabla.ambitos.cerrar()
        return self._anotar(nodo, TIPO_VOID)

    def visitar_SentenciaVacia(self, nodo: SentenciaVacia) -> TipoResuelto:
        return self._anotar(nodo, TIPO_VOID)

    def visitar_SentenciaExpresion(self, nodo: SentenciaExpresion) -> TipoResuelto:
        tipo = self._analizar_expresion(nodo.expresion)
        return self._anotar(nodo, tipo)

    def visitar_Asignacion(self, nodo: Asignacion) -> TipoResuelto:
        tipo_dest = self._analizar_expresion(nodo.destino)
        tipo_val = self._analizar_expresion(nodo.valor)

        if not self._es_lvalue(nodo.destino):
            self._reportar(nodo, "el lado izquierdo de la asignacion no es un lvalue modificable")
            return self._anotar(nodo, TIPO_ERROR)

        raiz = self._simbolo_raiz_lvalue(nodo.destino)
        if raiz is not None and raiz.es_const:
            self._reportar(
                nodo,
                f"no se puede modificar la constante '{raiz.nombre}'",
                simbolo=raiz.nombre,
            )
            return self._anotar(nodo, TIPO_ERROR)

        if tipo_dest.dimensiones:
            self._reportar(
                nodo,
                f"no se permite asignar directamente a un arreglo o matriz completo ('{tipo_dest}')",
            )
            return self._anotar(nodo, TIPO_ERROR)

        if nodo.operador == "=":
            nuevo_val, _ = self._compatibilidad_asignacion(
                tipo_val, tipo_dest, nodo.valor, nodo, contexto="asignacion"
            )
            nodo.valor = nuevo_val
            return self._anotar(nodo, tipo_dest)

        # Asignación compuesta: +=, -=, *=, /=, %=, &=, |=, ^=, <<=, >>=
        op_base = MAPA_ASIGNACION_COMPUESTA[nodo.operador]
        if tipo_dest.es_tda:
            self._reportar(
                nodo,
                f"el operador compuesto '{nodo.operador}' no aplica a TDA '{tipo_dest}'",
            )
            return self._anotar(nodo, TIPO_ERROR)

        if op_base in OPERADORES_ENTEROS_ESTRICTOS:
            if not (tipo_dest.es_entero and tipo_val.es_entero):
                self._reportar(
                    nodo,
                    f"el operador '{nodo.operador}' exige operandos enteros (se encontro '{tipo_dest}' y '{tipo_val}')",
                )
                return self._anotar(nodo, TIPO_ERROR)
            return self._anotar(nodo, tipo_dest)

        # +=, -=, *=, /=
        if not (tipo_dest.es_numerico and tipo_val.es_numerico):
            self._reportar(
                nodo,
                f"el operador '{nodo.operador}' exige operandos numericos (se encontro '{tipo_dest}' y '{tipo_val}')",
            )
            return self._anotar(nodo, TIPO_ERROR)

        if tipo_dest.es_flotante and tipo_val.es_entero:
            nodo.valor = self._coercer_a_float(nodo.valor)
        elif tipo_dest.es_entero and tipo_val.es_flotante:
            self._reportar(
                nodo,
                f"no se puede aplicar '{nodo.operador}' con 'float' sobre destino entero '{tipo_dest}'",
            )
            return self._anotar(nodo, TIPO_ERROR)

        return self._anotar(nodo, tipo_dest)

    def visitar_IncrementoDecremento(self, nodo: IncrementoDecremento) -> TipoResuelto:
        tipo_dest = self._analizar_expresion(nodo.destino)
        if not self._es_lvalue(nodo.destino):
            self._reportar(nodo, f"el operando de '{nodo.operador}' debe ser un lvalue modificable")
            return self._anotar(nodo, TIPO_ERROR)

        raiz = self._simbolo_raiz_lvalue(nodo.destino)
        if raiz is not None and raiz.es_const:
            self._reportar(
                nodo,
                f"no se puede aplicar '{nodo.operador}' a la constante '{raiz.nombre}'",
                simbolo=raiz.nombre,
            )
            return self._anotar(nodo, TIPO_ERROR)

        if not tipo_dest.es_numerico:
            self._reportar(
                nodo,
                f"el operador '{nodo.operador}' requiere un operando numerico (se encontro '{tipo_dest}')",
            )
            return self._anotar(nodo, TIPO_ERROR)

        return self._anotar(nodo, tipo_dest)

    @staticmethod
    def _es_valor_logico(tipo: TipoResuelto) -> bool:
        """Escalares numéricos/bool y, en SPL v3, referencias escalares (p != null)."""
        return tipo.es_numerico or (tipo.es_ref and tipo.es_escalar)

    def _verificar_condicion(self, expr: Expresion, nombre_estructura: str) -> None:
        tipo = self._analizar_expresion(expr)
        if tipo != TIPO_ERROR and not self._es_valor_logico(tipo):
            self._reportar(
                expr,
                f"la condicion de '{nombre_estructura}' debe ser booleana o numerica (se encontro '{tipo}')",
            )

    def visitar_SentenciaIf(self, nodo: SentenciaIf) -> TipoResuelto:
        self._verificar_condicion(nodo.condicion, "if")
        self.visitar(nodo.entonces)
        if nodo.sino is not None:
            self.visitar(nodo.sino)
        return self._anotar(nodo, TIPO_VOID)

    def visitar_SentenciaSwitch(self, nodo: SentenciaSwitch) -> TipoResuelto:
        tipo_sel = self._analizar_expresion(nodo.expresion)
        if tipo_sel != TIPO_ERROR and not tipo_sel.es_entero:
            self._reportar(
                nodo.expresion,
                f"la expresion de 'switch' debe ser entera, char o bool (se encontro '{tipo_sel}')",
            )

        self._profundidad_switch += 1
        valores_vistos: set[int] = set()
        try:
            for caso in nodo.casos:
                val = self._evaluar_constante_entera(caso.valor)
                if val is None:
                    self._reportar(caso.valor, "la etiqueta de 'case' debe ser una constante entera")
                elif val in valores_vistos:
                    self._reportar(caso, f"etiqueta 'case' duplicada con valor {val}")
                else:
                    valores_vistos.add(val)
                caso.simbolo = val
                self._anotar(caso, TIPO_INT)
                self.tabla.ambitos.abrir()
                try:
                    for elem in caso.cuerpo:
                        self.visitar(elem)
                finally:
                    self.tabla.ambitos.cerrar()

            if nodo.defecto is not None:
                self._anotar(nodo.defecto, TIPO_VOID)
                self.tabla.ambitos.abrir()
                try:
                    for elem in nodo.defecto.cuerpo:
                        self.visitar(elem)
                finally:
                    self.tabla.ambitos.cerrar()
        finally:
            self._profundidad_switch -= 1

        return self._anotar(nodo, TIPO_VOID)

    def visitar_SentenciaWhile(self, nodo: SentenciaWhile) -> TipoResuelto:
        self._verificar_condicion(nodo.condicion, "while")
        self._profundidad_bucle += 1
        try:
            self.visitar(nodo.cuerpo)
        finally:
            self._profundidad_bucle -= 1
        return self._anotar(nodo, TIPO_VOID)

    def visitar_SentenciaDoWhile(self, nodo: SentenciaDoWhile) -> TipoResuelto:
        self._profundidad_bucle += 1
        try:
            self.visitar(nodo.cuerpo)
        finally:
            self._profundidad_bucle -= 1
        self._verificar_condicion(nodo.condicion, "do-while")
        return self._anotar(nodo, TIPO_VOID)

    def visitar_SentenciaFor(self, nodo: SentenciaFor) -> TipoResuelto:
        self.tabla.ambitos.abrir()
        self._profundidad_bucle += 1
        try:
            if nodo.inicial is not None:
                self.visitar(nodo.inicial)
            if nodo.condicion is not None:
                self._verificar_condicion(nodo.condicion, "for")
            if nodo.paso is not None:
                self.visitar(nodo.paso)
            self.visitar(nodo.cuerpo)
        finally:
            self._profundidad_bucle -= 1
            self.tabla.ambitos.cerrar()
        return self._anotar(nodo, TIPO_VOID)

    def visitar_SentenciaReturn(self, nodo: SentenciaReturn) -> TipoResuelto:
        if self._funcion_actual is None:
            self._reportar(nodo, "'return' fuera de una funcion")
            return self._anotar(nodo, TIPO_ERROR)

        esperado = self._funcion_actual.retorno
        if nodo.valor is None:
            if not esperado.es_void:
                self._reportar(
                    nodo,
                    f"la funcion '{self._funcion_actual.nombre}' espera retornar '{esperado}', no vacio",
                )
            self._tiene_return_en_funcion = True
            return self._anotar(nodo, TIPO_VOID)

        tipo_val = self._analizar_expresion(nodo.valor)
        if esperado.es_void:
            self._reportar(
                nodo,
                f"la funcion void '{self._funcion_actual.nombre}' no puede retornar un valor",
            )
            return self._anotar(nodo, TIPO_ERROR)

        nuevo_val, _ = self._compatibilidad_asignacion(
            tipo_val,
            esperado,
            nodo.valor,
            nodo,
            contexto=f"return de '{self._funcion_actual.nombre}'",
        )
        nodo.valor = nuevo_val
        self._tiene_return_en_funcion = True
        return self._anotar(nodo, esperado)

    def visitar_SentenciaBreak(self, nodo: SentenciaBreak) -> TipoResuelto:
        if self._profundidad_bucle == 0 and self._profundidad_switch == 0:
            self._reportar(nodo, "'break' solo puede aparecer dentro de un bucle o 'switch'")
        return self._anotar(nodo, TIPO_VOID)

    def visitar_SentenciaContinue(self, nodo: SentenciaContinue) -> TipoResuelto:
        if self._profundidad_bucle == 0:
            self._reportar(nodo, "'continue' solo puede aparecer dentro de un bucle")
        return self._anotar(nodo, TIPO_VOID)

    # --- Visitantes: Expresiones (13 niveles) y Coerción IEEE 754 ------------

    def _analizar_expresion(self, expr: Expresion) -> TipoResuelto:
        res = self.visitar(expr)
        return res if isinstance(res, TipoResuelto) else TIPO_ERROR

    def visitar_ExpresionBinaria(self, nodo: ExpresionBinaria) -> TipoResuelto:
        t_izq = self._analizar_expresion(nodo.izquierda)
        t_der = self._analizar_expresion(nodo.derecha)
        if t_izq == TIPO_ERROR or t_der == TIPO_ERROR:
            return self._anotar(nodo, TIPO_ERROR)

        op = nodo.operador

        # 1. Aritméticos (+, -, *, /): soportan int y float IEEE 754 con coerción automática
        if op in OPERADORES_ARITMETICOS_BIN:
            if not (t_izq.es_numerico and t_der.es_numerico):
                self._reportar(
                    nodo,
                    f"el operador '{op}' requiere operandos numericos (se encontro '{t_izq}' y '{t_der}')",
                )
                return self._anotar(nodo, TIPO_ERROR)
            if t_izq.es_flotante or t_der.es_flotante:
                if t_izq.es_entero:
                    nodo.izquierda = self._coercer_a_float(nodo.izquierda)
                if t_der.es_entero:
                    nodo.derecha = self._coercer_a_float(nodo.derecha)
                return self._anotar(nodo, TIPO_FLOAT)
            return self._anotar(nodo, TIPO_INT)

        # 2. Enteros estrictos (%, &, |, ^, <<, >>)
        if op in OPERADORES_ENTEROS_ESTRICTOS:
            if not (t_izq.es_entero and t_der.es_entero):
                self._reportar(
                    nodo,
                    f"el operador '{op}' solo admite operandos enteros (se encontro '{t_izq}' y '{t_der}')",
                )
                return self._anotar(nodo, TIPO_ERROR)
            return self._anotar(nodo, TIPO_INT)

        # 3a. Igualdad entre referencias (SPL v3): ref T == ref T, ref T == null, null == null
        if op in OPERADORES_IGUALDAD_BIN and (
            t_izq.es_ref or t_izq.es_null or t_der.es_ref or t_der.es_null
        ):
            ref_izq = t_izq.es_ref and t_izq.es_escalar
            ref_der = t_der.es_ref and t_der.es_escalar
            compatibles = (
                (t_izq.es_null and (t_der.es_null or ref_der))
                or (t_der.es_null and ref_izq)
                or (ref_izq and ref_der and t_izq.mismo_tipo(t_der, ignorar_const=True))
            )
            if not compatibles:
                self._reportar(
                    nodo,
                    f"el operador '{op}' solo compara referencias del mismo tipo o con 'null' "
                    f"(se encontro '{t_izq}' y '{t_der}')",
                )
                return self._anotar(nodo, TIPO_ERROR)
            return self._anotar(nodo, TIPO_BOOL)

        # 3. Relacionales (<, <=, >, >=) e Igualdad (==, !=)
        if op in OPERADORES_RELACIONALES_BIN or op in OPERADORES_IGUALDAD_BIN:
            if not (t_izq.es_numerico and t_der.es_numerico):
                self._reportar(
                    nodo,
                    f"el operador '{op}' requiere operandos numericos/booleanos (se encontro '{t_izq}' y '{t_der}')",
                )
                return self._anotar(nodo, TIPO_ERROR)
            if t_izq.es_flotante or t_der.es_flotante:
                if t_izq.es_entero:
                    nodo.izquierda = self._coercer_a_float(nodo.izquierda)
                if t_der.es_entero:
                    nodo.derecha = self._coercer_a_float(nodo.derecha)
            return self._anotar(nodo, TIPO_BOOL)

        # 4. Lógicos (&&, ||)
        if op in OPERADORES_LOGICOS_BIN:
            if not (self._es_valor_logico(t_izq) and self._es_valor_logico(t_der)):
                self._reportar(
                    nodo,
                    f"el operador logico '{op}' requiere operandos escalares (se encontro '{t_izq}' y '{t_der}')",
                )
                return self._anotar(nodo, TIPO_ERROR)
            return self._anotar(nodo, TIPO_BOOL)

        self._reportar(nodo, f"operador binario no soportado: '{op}'")
        return self._anotar(nodo, TIPO_ERROR)

    def visitar_ExpresionUnaria(self, nodo: ExpresionUnaria) -> TipoResuelto:
        t_op = self._analizar_expresion(nodo.operando)
        if t_op == TIPO_ERROR:
            return self._anotar(nodo, TIPO_ERROR)

        op = nodo.operador
        if op in ("+", "-"):
            if not t_op.es_numerico:
                self._reportar(
                    nodo,
                    f"el operador unario '{op}' requiere un operando numerico (se encontro '{t_op}')",
                )
                return self._anotar(nodo, TIPO_ERROR)
            return self._anotar(nodo, TIPO_FLOAT if t_op.es_flotante else TIPO_INT)

        if op == "!":
            if not self._es_valor_logico(t_op):
                self._reportar(
                    nodo,
                    f"el operador '!' requiere un operando booleano o numerico (se encontro '{t_op}')",
                )
                return self._anotar(nodo, TIPO_ERROR)
            return self._anotar(nodo, TIPO_BOOL)

        if op == "~":
            if not t_op.es_entero:
                self._reportar(
                    nodo,
                    f"el operador bit a bit '~' requiere un operando entero (se encontro '{t_op}')",
                )
                return self._anotar(nodo, TIPO_ERROR)
            return self._anotar(nodo, TIPO_INT)

        self._reportar(nodo, f"operador unario no soportado: '{op}'")
        return self._anotar(nodo, TIPO_ERROR)

    def visitar_Sizeof(self, nodo: Sizeof) -> TipoResuelto:
        if isinstance(nodo.objetivo, (EspecificadorTipo, TipoRef)):
            tipo_obj = self._resolver_tipo(nodo.objetivo, permitir_void=False)
        else:
            tipo_obj = self._analizar_expresion(nodo.objetivo)

        if tipo_obj == TIPO_ERROR:
            return self._anotar(nodo, TIPO_INT, 0)

        tam = tipo_obj.tamano_bytes(self.tabla.tipos)
        return self._anotar(nodo, TIPO_INT, tam)

    def visitar_AccesoIndice(self, nodo: AccesoIndice) -> TipoResuelto:
        t_base = self._analizar_expresion(nodo.base)
        t_idx = self._analizar_expresion(nodo.indice)

        if t_idx != TIPO_ERROR and not t_idx.es_entero:
            self._reportar(
                nodo.indice,
                f"el indice de un arreglo o matriz debe ser entero (se encontro '{t_idx}')",
            )

        if t_base == TIPO_ERROR:
            return self._anotar(nodo, TIPO_ERROR)

        if not t_base.dimensiones:
            self._reportar(
                nodo,
                f"no se puede indexar un valor de tipo '{t_base}' que no es arreglo ni matriz",
            )
            return self._anotar(nodo, TIPO_ERROR)

        tipo_res = t_base.con_dimensiones(t_base.dimensiones[1:])
        return self._anotar(nodo, tipo_res, nodo.base.simbolo)

    def visitar_AccesoCampo(self, nodo: AccesoCampo) -> TipoResuelto:
        t_base = self._analizar_expresion(nodo.base)
        if t_base == TIPO_ERROR:
            return self._anotar(nodo, TIPO_ERROR)

        if nodo.por_puntero:
            # p->campo: p debe ser 'ref TDA' (escalar)
            if t_base.es_null:
                self._reportar(
                    nodo,
                    f"no se puede acceder a '->{nodo.campo}' sobre 'null'",
                    simbolo=nodo.campo,
                )
                return self._anotar(nodo, TIPO_ERROR)
            if not t_base.es_ref_a_tda:
                sugerencia = (
                    f"; para una instancia de TDA use '.{nodo.campo}'"
                    if t_base.es_tda and t_base.es_escalar
                    else ""
                )
                self._reportar(
                    nodo,
                    f"el operador '->' requiere una referencia 'ref' a un TDA (se encontro '{t_base}'){sugerencia}",
                    simbolo=nodo.campo,
                )
                return self._anotar(nodo, TIPO_ERROR)
            assert t_base.referido is not None
            t_tda = t_base.referido
            const_heredado = False  # el objeto del montículo no hereda el const de la variable
        else:
            if t_base.es_ref:
                self._reportar(
                    nodo,
                    f"'{t_base}' es una referencia: use '->{nodo.campo}' en lugar de '.{nodo.campo}'",
                    simbolo=nodo.campo,
                )
                return self._anotar(nodo, TIPO_ERROR)
            if not t_base.es_tda or not t_base.es_escalar:
                self._reportar(
                    nodo,
                    f"el acceso al campo '.{nodo.campo}' requiere una instancia de TDA (se encontro '{t_base}')",
                    simbolo=nodo.campo,
                )
                return self._anotar(nodo, TIPO_ERROR)
            t_tda = t_base
            const_heredado = t_base.es_const

        desc_tda = self.tabla.tipos.get(t_tda.base)
        if desc_tda is None:
            self._reportar(nodo, f"TDA no definido: '{t_tda.base}'", simbolo=t_tda.base)
            return self._anotar(nodo, TIPO_ERROR)

        desc_campo = desc_tda.obtener_campo(nodo.campo)
        if desc_campo is None:
            self._reportar(
                nodo,
                f"el TDA '{desc_tda.nombre}' no tiene un campo llamado '{nodo.campo}'",
                simbolo=nodo.campo,
            )
            return self._anotar(nodo, TIPO_ERROR)

        tipo_campo = desc_campo.tipo.con_const(desc_campo.tipo.es_const or const_heredado)
        return self._anotar(nodo, tipo_campo, desc_campo)

    def visitar_LlamadaFuncion(self, nodo: LlamadaFuncion) -> TipoResuelto:
        nombre_fn = nodo.nombre
        if nombre_fn is None:
            self._reportar(nodo, "la expresion invocada no es un nombre de funcion valido")
            return self._anotar(nodo, TIPO_ERROR)

        firma = self._buscar_funcion(nombre_fn)
        if firma is None:
            self._reportar(nodo, f"funcion no declarada: '{nombre_fn}'", simbolo=nombre_fn)
            for arg in nodo.argumentos:
                self._analizar_expresion(arg)
            return self._anotar(nodo, TIPO_ERROR)

        if not firma.es_intrinseca:
            # Casos de Aho (Fig. 7.11): con np = prof. del llamador y nq = prof. del
            # llamado, el enlace de acceso del llamado se obtiene siguiendo
            # np - nq + 1 enlaces desde el marco del llamador
            # (0: hija directa -> BP actual; 1: hermana/recursión -> copiar enlace).
            delta = self._profundidad_actual - firma.profundidad
            nodo.profundidad_llamador = self._profundidad_actual
            nodo.delta_nivel = delta
            nodo.saltos_enlace = delta + 1

        if len(nodo.argumentos) != firma.aridad:
            self._reportar(
                nodo,
                f"la funcion '{nombre_fn}' espera {firma.aridad} argumento(s), se recibieron {len(nodo.argumentos)}",
                simbolo=nombre_fn,
            )
            for arg in nodo.argumentos:
                self._analizar_expresion(arg)
            return self._anotar(nodo, firma.retorno, firma)

        for idx, (arg, (_, param_tipo)) in enumerate(zip(nodo.argumentos, firma.parametros), start=1):
            arg_tipo = self._analizar_expresion(arg)
            if firma.es_intrinseca and nombre_fn == "print":
                if arg_tipo not in (TIPO_STRING, TIPO_INT, TIPO_CHAR, TIPO_BOOL, TIPO_ERROR):
                    self._reportar(
                        arg,
                        f"print() solo acepta string, int, char o bool (se recibio '{arg_tipo}')",
                        simbolo=nombre_fn,
                    )
            else:
                nodo.argumentos[idx - 1] = self._compatibilidad_parametro(
                    arg_tipo, param_tipo, arg, arg, idx, nombre_fn
                )

        if isinstance(nodo.funcion, Identificador):
            self._anotar(nodo.funcion, firma.retorno, firma)

        return self._anotar(nodo, firma.retorno, firma)

    def visitar_Identificador(self, nodo: Identificador) -> TipoResuelto:
        sim = self.tabla.ambitos.buscar(nodo.nombre)
        if sim is None:
            self._reportar(nodo, f"variable no declarada: '{nodo.nombre}'", simbolo=nodo.nombre)
            return self._anotar(nodo, TIPO_ERROR)
        self._anotar_nivel(nodo, sim)
        return self._anotar(nodo, sim.tipo, sim)

    # --- Visitantes SPL v3: memoria dinámica ---------------------------------

    def visitar_ExprNull(self, nodo: ExprNull) -> TipoResuelto:
        return self._anotar(nodo, TIPO_NULL)

    def visitar_ExprNew(self, nodo: ExprNew) -> TipoResuelto:
        """'new T' reserva tam(T) bytes en el montículo y produce 'ref T'."""
        tipo_obj = self._resolver_tipo(nodo.tipo, permitir_void=False)
        if tipo_obj == TIPO_ERROR:
            return self._anotar(nodo, TIPO_ERROR)
        if tipo_obj.es_arreglo:
            self._reportar(
                nodo,
                f"'new' no admite arreglos ni matrices (se encontro '{tipo_obj}')",
            )
            return self._anotar(nodo, TIPO_ERROR)
        tam = tipo_obj.tamano_bytes(self.tabla.tipos)
        # simbolo = tamaño útil en bytes que el generador pasa a RT_ALLOC
        return self._anotar(nodo, tipo_ref(tipo_obj.sin_const()), tam)

    def visitar_SentenciaDelete(self, nodo: SentenciaDelete) -> TipoResuelto:
        tipo = self._analizar_expresion(nodo.expresion)
        if tipo == TIPO_ERROR:
            return self._anotar(nodo, TIPO_ERROR)
        if tipo.es_null:
            self._reportar(nodo, "no se puede aplicar 'delete' sobre 'null'")
            return self._anotar(nodo, TIPO_ERROR)
        if not (tipo.es_ref and tipo.es_escalar):
            self._reportar(
                nodo,
                f"'delete' requiere una referencia 'ref T' (se encontro '{tipo}')",
            )
            return self._anotar(nodo, TIPO_ERROR)
        return self._anotar(nodo, TIPO_VOID, tipo.referido)

    def visitar_SentenciaGC(self, nodo: SentenciaGC) -> TipoResuelto:
        return self._anotar(nodo, TIPO_VOID)

    def visitar_LiteralEntero(self, nodo: LiteralEntero) -> TipoResuelto:
        return self._anotar(nodo, TIPO_INT)

    def visitar_LiteralFlotante(self, nodo: LiteralFlotante) -> TipoResuelto:
        return self._anotar(nodo, TIPO_FLOAT)

    def visitar_LiteralCadena(self, nodo: LiteralCadena) -> TipoResuelto:
        return self._anotar(nodo, TIPO_STRING)

    def visitar_LiteralCaracter(self, nodo: LiteralCaracter) -> TipoResuelto:
        return self._anotar(nodo, TIPO_CHAR)

    def visitar_LiteralBooleano(self, nodo: LiteralBooleano) -> TipoResuelto:
        return self._anotar(nodo, TIPO_BOOL)

    def visitar_CoercionTipo(self, nodo: CoercionTipo) -> TipoResuelto:
        self._analizar_expresion(nodo.expresion)
        tipo_dest = TIPO_FLOAT if nodo.destino == "float" else TIPO_INT
        return self._anotar(nodo, tipo_dest)
