"""
SPL — Sistema de Procesamiento del Lenguaje para el computador Enigma-64 (Noctua Systems).

Cadena de 4 etapas que termina en la máquina de Enigma-64:
  1. Preprocesador (spl.preprocesador)              .spl -> .pre
  2. Compilador (spl.compilador)                    .pre -> .asm
  3. Ensamblador (enigma64.ensamblador)             .asm -> módulos objeto reubicables
  4. Enlazador-Cargador (spl.enlazador + cargador)  módulos -> imagen absoluta en RAM -> CPU
El orquestador (spl.pipeline) las encadena para un programa y arma el informe.
"""

from spl.pipeline import (
    DIR_PROGRAMAS_TALLER02,
    PROGRAMAS_TALLER02,
    OrquestadorSPL,
    ResultadoCompilacionPipeline,
    verificar_modulo_c_tablas,
)

__all__ = [
    "DIR_PROGRAMAS_TALLER02",
    "PROGRAMAS_TALLER02",
    "OrquestadorSPL",
    "ResultadoCompilacionPipeline",
    "verificar_modulo_c_tablas",
]
