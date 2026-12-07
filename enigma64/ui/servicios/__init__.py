"""Capa de servicios: contratos y adaptadores hacia los modulos del equipo."""

from .adaptadores import (
    AdaptadorALU, AdaptadorCPU, AdaptadorCargador, AdaptadorFPU,
    AdaptadorMemoria, AdaptadorMMIO, AdaptadorRegistros,
)
from .fabrica import Maquina, construir_maquina
from .puertos import (
    FASES_FSM, MICRO_REGISTROS, PuertoALU, PuertoCPU, PuertoCargador,
    PuertoFPU, PuertoMMIO, PuertoMemoria, PuertoRegistros, ServicioBase,
    ServicioNoDisponible,
)
from .estructuras import AdaptadorEstructuras
from .traduccion import AdaptadorCompiladorSPL, AdaptadorTraduccion

__all__ = [
    "AdaptadorALU", "AdaptadorCompiladorSPL", "AdaptadorCPU", "AdaptadorCargador", "AdaptadorEstructuras",
    "AdaptadorFPU", "AdaptadorMemoria", "AdaptadorMMIO", "AdaptadorRegistros", "AdaptadorTraduccion",
    "Maquina", "construir_maquina",
    "FASES_FSM", "MICRO_REGISTROS",
    "PuertoALU", "PuertoCPU", "PuertoCargador", "PuertoFPU", "PuertoMMIO",
    "PuertoMemoria", "PuertoRegistros", "ServicioBase", "ServicioNoDisponible",
]
