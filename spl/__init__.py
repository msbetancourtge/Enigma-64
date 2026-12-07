"""
SPL — Sistema de Procesamiento del Lenguaje para el computador Enigma-64 (Noctua Systems).

Integra los 4 subsistemas del Taller #01:
  1. Preprocesador (spl.preprocesador)
  2. Analizador Léxico del Compilador & Tablas de Símbolos (spl.compilador)
  3. Analizador Léxico del Ensamblador (spl.ensamblador)
  4. Orquestador del Pipeline & Enlazador-Cargador (spl.pipeline / spl.enlazador)
"""

from spl.pipeline import (
    DIR_PROGRAMAS_TALLER02,
    PROGRAMAS_TALLER02,
    EtapaCompiladorResult,
    EtapaEnlazadorCargadorResult,
    EtapaEnsambladorResult,
    EtapaPreprocesadorResult,
    OrquestadorSPL,
    ResultadoCompilacionPipeline,
    ResultadoPipelineSPL,
    verificar_modulo_c_tablas,
)

__all__ = [
    "DIR_PROGRAMAS_TALLER02",
    "PROGRAMAS_TALLER02",
    "OrquestadorSPL",
    "ResultadoCompilacionPipeline",
    "ResultadoPipelineSPL",
    "EtapaPreprocesadorResult",
    "EtapaCompiladorResult",
    "EtapaEnsambladorResult",
    "EtapaEnlazadorCargadorResult",
    "verificar_modulo_c_tablas",
]
