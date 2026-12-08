"""
Enlazador del modulo Enlazador-Cargador de Enigma-64 (Noctua Systems).

  * objeto: modulos objeto reubicables: secciones, tablas de exportacion e
    importacion y marcas de reubicacion, con su validacion.
  * enlace: asignacion de direcciones, tabla global de simbolos, resolucion de
    importaciones y aplicacion de las marcas sobre la imagen de memoria.
  * lexer y texto: el mismo modulo objeto en formato de texto (.tobj), que se
    tokeniza con lex.py (PLY).
  * binario: volcado en 0 y 1 por instruccion y por palabra, con cada direccion
    relativa a la base de su seccion (o al PC siguiente en los saltos REL16).

Los modulos llegan en memoria (enigma64.ensamblador.ensamblar_modulo) o como
texto .tobj. No hay formatos binarios ni se escriben archivos: la imagen enlazada
se carga en memoria y el codigo binario se muestra en texto (0 y 1).

    from spl.enlazador import EnlazadorEnigma, analizar_objeto

    modulo = analizar_objeto("principal.tobj")      # o un ModuloObjeto en memoria
    print(modulo.informe())
    print(modulo.formatear_binario_bits())

    resultado = EnlazadorEnigma(["principal.tobj", "libmat.tobj"]).enlazar(0x00200000)
    print(resultado.informe())                  # mapa + direcciones reubicadas
    print(resultado.formatear_binario_bits())
    cargador.cargar_binario(resultado.binario)

Linea de comandos:  python -m spl.enlazador modulo.tobj [...] [--base 0x...] [--mapa] [--tokens] [--binario]
"""

from .binario import (
    FORMULA_REUBICACION,
    InstruccionDecodificada,
    bits,
    decodificar,
    formatear_enlace_bits,
    formatear_modulo_bits,
)
from .enlace import (
    LIMITE_HI16,
    DesbordamientoReubicacion,
    EnlazadorEnigma,
    ReubicacionAplicada,
    ResultadoEnlace,
    SimboloDuplicado,
    SimboloNoDefinido,
    UbicacionSeccion,
    calcular_parche,
)
from .objeto import (
    ALINEACION_MAXIMA,
    ANCHO_REUBICACION,
    CLASE_CODIGO,
    CLASE_DATOS,
    CLASE_RESERVA,
    LIGADURA_GLOBAL,
    LIGADURA_LOCAL,
    NOMBRE_REUBICACION,
    PERM_EJECUCION,
    PERM_ESCRITURA,
    PERM_LECTURA,
    REUB_ABS32,
    REUB_ABS64,
    REUB_HI16,
    REUB_LO16,
    REUB_REL16,
    SECCION_ABSOLUTA,
    SECCION_BITS,
    SECCION_INDEFINIDA,
    SECCION_VACIA,
    SIMBOLO_DATO,
    SIMBOLO_FUNCION,
    SIMBOLO_SIN_TIPO,
    ErrorEnlazador,
    MarcaReubicacion,
    ModuloObjeto,
    ObjetoInvalido,
    SeccionObjeto,
    SimboloObjeto,
    analizar_objeto,
    texto_permisos,
)

__all__ = [
    # Modulos objeto
    "ModuloObjeto",
    "SeccionObjeto",
    "SimboloObjeto",
    "MarcaReubicacion",
    "analizar_objeto",
    "texto_permisos",
    # Enlace
    "EnlazadorEnigma",
    "ResultadoEnlace",
    "ReubicacionAplicada",
    "UbicacionSeccion",
    "calcular_parche",
    "LIMITE_HI16",
    # Vista binaria (0 y 1)
    "InstruccionDecodificada",
    "decodificar",
    "bits",
    "formatear_modulo_bits",
    "formatear_enlace_bits",
    "FORMULA_REUBICACION",
    # Excepciones
    "ErrorEnlazador",
    "ObjetoInvalido",
    "SimboloNoDefinido",
    "SimboloDuplicado",
    "DesbordamientoReubicacion",
    # Constantes de los modulos objeto
    "SECCION_BITS",
    "SECCION_VACIA",
    "SECCION_ABSOLUTA",
    "SECCION_INDEFINIDA",
    "CLASE_CODIGO",
    "CLASE_DATOS",
    "CLASE_RESERVA",
    "PERM_LECTURA",
    "PERM_ESCRITURA",
    "PERM_EJECUCION",
    "ALINEACION_MAXIMA",
    "LIGADURA_LOCAL",
    "LIGADURA_GLOBAL",
    "SIMBOLO_SIN_TIPO",
    "SIMBOLO_FUNCION",
    "SIMBOLO_DATO",
    "REUB_ABS64",
    "REUB_ABS32",
    "REUB_REL16",
    "REUB_HI16",
    "REUB_LO16",
    "ANCHO_REUBICACION",
    "NOMBRE_REUBICACION",
]
