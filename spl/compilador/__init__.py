"""
Módulo del Compilador SPL (Simple Programming Language) para Enigma-64.

Exporta:
- Analizador léxico base, vocabulario y categorías del compilador (Integrante 4).
- Tablas de símbolos, literales y des-escape determinista (Integrante 6).
- Operadores aritméticos, lógicos y relacionales, y literales numéricos y
  de cadena (Integrante 5).
- Taller 02: nodos del AST y analizador sintáctico LALR(1) (Integrantes 2 y 3).
- Taller 02: ajuste léxico (Literal b) y analizador semántico con ámbitos,
  TDA y coerción IEEE 754 (Integrante 4).
- Taller 02: generador de código Parte 1 - expresiones, ALU de 64 bits y
  FPU IEEE 754 (Integrante 5).
"""

from spl.compilador.tablas import (
    TipoNumero,
    EntradaID,
    EntradaNum,
    EntradaString,
    TablaID,
    TablaNum,
    TablaString,
    GestorTablasSimbolos,
    desescapar_cadena,
)

from spl.compilador.lexer import (
    CompiladorLexer,
    ErrorLexico,
    PALABRAS_RESERVADAS,
    PALABRAS_RESERVADAS_CONTROL,
    PALABRAS_RESERVADAS_TIPOS,
    PALABRAS_RESERVADAS_TDA,
    PALABRAS_RESERVADAS_BOOLEANAS,
    PALABRAS_RESERVADAS_MEMORIA,
    SUBCODIGOS_CONTROL,
    SUBCODIGOS_TIPOS,
    SUBCODIGOS_TDA,
    SUBCODIGOS_BOOLEANOS,
    SUBCODIGOS_MEMORIA,
    CAT_PALABRA_RESERVADA,
    CAT_TIPO_PRIMITIVO,
    CAT_TIPO_ABSTRACTO,
    CAT_MEMORIA_DINAMICA,
    CAT_IDENTIFICADOR,
    CAT_CONSTANTE_NUMERICA,
    CAT_CONSTANTE_BOOLEANA,
    CAT_CADENA_LITERAL,
    CAT_OPERADOR_RELACIONAL,
    CAT_OPERADOR_ARITMETICO,
    CAT_OPERADOR_LOGICO,
    CAT_OPERADOR_BIT,
    CAT_OPERADOR_ASIGNACION,
    CAT_OPERADOR_INC_DEC,
    CAT_DELIMITADOR,
    obtener_categoria_y_subcodigo,
    OPERADORES,
    OPERADORES_EXTENDIDOS,
    OPERADORES_RELACIONALES,
    OPERADORES_ARITMETICOS,
    OPERADORES_LOGICOS,
    OPERADORES_BIT,
    OPERADORES_INC_DEC,
    OPERADORES_ASIGNACION_COMPUESTA,
    SUBCODIGOS_RELACIONALES,
    SUBCODIGOS_ARITMETICOS,
    SUBCODIGOS_LOGICOS,
    SUBCODIGOS_BIT,
    SUBCODIGOS_INC_DEC,
    SUBCODIGOS_ASIGNACION_COMPUESTA,
    SUB_NUM_ENTERO_DEC,
    SUB_NUM_ENTERO_HEX,
    SUB_NUM_ENTERO_BIN,
    SUB_NUM_REAL_DECIMAL,
    SUB_NUM_REAL_CIENTIFICO,
    SUB_CADENA,
    SUB_CARACTER,
    ENTERO_DEC_MAXIMO,
    ENTERO_PATRON_MAXIMO,
    ESCAPES_VALIDOS,
)

from spl.compilador.ast_nodos import NodoAST, ProgramaAST, VisitanteAST, formatear_ast
from spl.compilador.parser import CompiladorParser, ErrorSintactico
from spl.compilador.rt_errores import (
    ERR_CHOQUE,
    ERR_DOUBLE_FREE,
    ERR_NULL,
    ERR_OOM,
    ERR_PTR_INVALIDO,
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
from spl.compilador.semantico import (
    SIMBOLO_DATOS,
    TAMANO_CABECERA_MATRIZ,
    TAMANO_PALABRA,
    AnalizadorSemantico,
    DescriptorAlias,
    DescriptorCampo,
    DescriptorTipoTDA,
    ErrorSemantico,
    FirmaFuncion,
    ResultadoSemantico,
    SimboloVariable,
    TablaAmbitos,
    TablaSimbolosSemantica,
    TipoResuelto,
)

# Generador de código y Fachada (Taller 02 - Integrantes 5 y 6): importación diferida para que
# `python -m spl.compilador.generador` no cargue el módulo dos veces.
_NOMBRES_GENERADOR = frozenset({
    "EmisorASM", "ErrorGeneracion", "GeneracionPendiente", "GeneradorCodigoSPL",
    "ResultadoEnsambladoPrograma", "generar_programa_expresion", "generar_programa_completo",
    "ensamblar_programa", "ensamblar_programa_completo",
    "compilar_expresion_spl", "CompilacionExpresion",
})

_NOMBRES_FACHADA = frozenset({
    "CompiladorSPL",
    "ErrorCompilacion",
    "PasoEjecucionCPU",
    "ResultadoCompilacion",
    "ResultadoEjecucion",
})


def __getattr__(nombre):
    if nombre in _NOMBRES_GENERADOR:
        from spl.compilador import generador

        return getattr(generador, nombre)
    if nombre in _NOMBRES_FACHADA:
        from spl.compilador import compilador

        return getattr(compilador, nombre)
    raise AttributeError(f"module 'spl.compilador' has no attribute {nombre!r}")

__all__ = [
    # Tablas de Símbolos & Literales (Integrante 6)
    "TipoNumero",
    "EntradaID",
    "EntradaNum",
    "EntradaString",
    "TablaID",
    "TablaNum",
    "TablaString",
    "GestorTablasSimbolos",
    "desescapar_cadena",
    # Analizador Léxico & Vocabulario (Integrante 4)
    "CompiladorLexer",
    "ErrorLexico",
    "PALABRAS_RESERVADAS",
    "PALABRAS_RESERVADAS_CONTROL",
    "PALABRAS_RESERVADAS_TIPOS",
    "PALABRAS_RESERVADAS_TDA",
    "PALABRAS_RESERVADAS_BOOLEANAS",
    "PALABRAS_RESERVADAS_MEMORIA",
    "SUBCODIGOS_CONTROL",
    "SUBCODIGOS_TIPOS",
    "SUBCODIGOS_TDA",
    "SUBCODIGOS_BOOLEANOS",
    "SUBCODIGOS_MEMORIA",
    "CAT_PALABRA_RESERVADA",
    "CAT_TIPO_PRIMITIVO",
    "CAT_TIPO_ABSTRACTO",
    "CAT_MEMORIA_DINAMICA",
    "CAT_IDENTIFICADOR",
    "CAT_CONSTANTE_NUMERICA",
    "CAT_CONSTANTE_BOOLEANA",
    "CAT_CADENA_LITERAL",
    "CAT_OPERADOR_RELACIONAL",
    "CAT_OPERADOR_ARITMETICO",
    "CAT_OPERADOR_LOGICO",
    "CAT_OPERADOR_BIT",
    "CAT_OPERADOR_ASIGNACION",
    "CAT_OPERADOR_INC_DEC",
    "CAT_DELIMITADOR",
    "obtener_categoria_y_subcodigo",
    # Operadores & Literales (Integrante 5 + extensión Taller 02 Literal b)
    "OPERADORES",
    "OPERADORES_EXTENDIDOS",
    "OPERADORES_RELACIONALES",
    "OPERADORES_ARITMETICOS",
    "OPERADORES_LOGICOS",
    "OPERADORES_BIT",
    "OPERADORES_INC_DEC",
    "OPERADORES_ASIGNACION_COMPUESTA",
    "SUBCODIGOS_RELACIONALES",
    "SUBCODIGOS_ARITMETICOS",
    "SUBCODIGOS_LOGICOS",
    "SUBCODIGOS_BIT",
    "SUBCODIGOS_INC_DEC",
    "SUBCODIGOS_ASIGNACION_COMPUESTA",
    "SUB_NUM_ENTERO_DEC",
    "SUB_NUM_ENTERO_HEX",
    "SUB_NUM_ENTERO_BIN",
    "SUB_NUM_REAL_DECIMAL",
    "SUB_NUM_REAL_CIENTIFICO",
    "SUB_CADENA",
    "SUB_CARACTER",
    "ENTERO_DEC_MAXIMO",
    "ENTERO_PATRON_MAXIMO",
    "ESCAPES_VALIDOS",
    # AST y Analizador Sintáctico (Taller 02 - Integrantes 2 y 3)
    "NodoAST",
    "ProgramaAST",
    "VisitanteAST",
    "formatear_ast",
    "CompiladorParser",
    "ErrorSintactico",
    # Analizador Semántico (Taller 02 - Integrante 4)
    "SIMBOLO_DATOS",
    "TAMANO_PALABRA",
    "TAMANO_CABECERA_MATRIZ",
    "AnalizadorSemantico",
    "ErrorSemantico",
    "ResultadoSemantico",
    "TipoResuelto",
    "DescriptorCampo",
    "DescriptorTipoTDA",
    "DescriptorAlias",
    "SimboloVariable",
    "FirmaFuncion",
    "TablaAmbitos",
    "TablaSimbolosSemantica",
    # Generador de Código Parte 1 y 2 (Taller 02 - Integrantes 5 y 6)
    "EmisorASM",
    "ErrorGeneracion",
    "GeneracionPendiente",
    "GeneradorCodigoSPL",
    "ResultadoEnsambladoPrograma",
    "generar_programa_expresion",
    "generar_programa_completo",
    "ensamblar_programa",
    "ensamblar_programa_completo",
    "compilar_expresion_spl",
    "CompilacionExpresion",
    # Runtime de errores y configuración de montículo (Proyecto Final RTE - Integrante 4)
    "ERR_RECURSION",
    "ERR_CHOQUE",
    "ERR_NULL",
    "ERR_DOUBLE_FREE",
    "ERR_OOM",
    "ERR_PTR_INVALIDO",
    "MENSAJES_ERROR_RUNTIME",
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
    "modulo_rt_errores",
    "validar_opciones_heap",
    # Fachada CompiladorSPL (Taller 02 - Integrante 6)
    "CompiladorSPL",
    "ErrorCompilacion",
    "PasoEjecucionCPU",
    "ResultadoCompilacion",
    "ResultadoEjecucion",
]
