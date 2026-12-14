"""Modelo de referencia independiente para el recolector conservador de Enigma-64."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping, Sequence


@dataclass(frozen=True)
class BloqueInstantanea:
    cabecera: int
    tamano_util: int
    ocupado: bool
    palabras: tuple[int, ...] = ()

    @property
    def inicio_payload(self) -> int:
        return self.cabecera + 24

    @property
    def fin_payload(self) -> int:
        return self.inicio_payload + self.tamano_util


@dataclass(frozen=True)
class ResultadoModeloGC:
    supervivientes: frozenset[int]
    reclamables: frozenset[int]
    bytes_utiles_reclamables: int


def verificar_recoleccion(
    bloques: Sequence[BloqueInstantanea], raices: Iterable[int]
) -> ResultadoModeloGC:
    """Calcula alcance desde raíces sin consultar colores ni metadatos del runtime."""
    vivos = tuple(b for b in bloques if b.ocupado)
    dueno_por_palabra: dict[int, int] = {}
    por_cabecera = {b.cabecera: b for b in vivos}
    for bloque in vivos:
        primero = bloque.inicio_payload // 8
        fin = bloque.fin_payload // 8
        for slot in range(primero, fin):
            dueno_por_palabra[slot] = bloque.cabecera

    def resolver(valor: int) -> int | None:
        if not isinstance(valor, int) or valor < 0:
            return None
        candidato = dueno_por_palabra.get(valor // 8)
        if candidato is None:
            return None
        bloque = por_cabecera[candidato]
        return candidato if bloque.inicio_payload <= valor < bloque.fin_payload else None

    alcanzables: set[int] = set()
    pendientes: list[int] = []
    for raiz in raices:
        dueno = resolver(raiz)
        if dueno is not None and dueno not in alcanzables:
            alcanzables.add(dueno)
            pendientes.append(dueno)

    while pendientes:
        actual = por_cabecera[pendientes.pop()]
        for palabra in actual.palabras[: actual.tamano_util // 8]:
            dueno = resolver(palabra)
            if dueno is not None and dueno not in alcanzables:
                alcanzables.add(dueno)
                pendientes.append(dueno)

    reclamables = frozenset(b.cabecera for b in vivos if b.cabecera not in alcanzables)
    recuperables = sum(b.tamano_util for b in vivos if b.cabecera in reclamables)
    return ResultadoModeloGC(frozenset(alcanzables), reclamables, recuperables)


__all__ = ["BloqueInstantanea", "ResultadoModeloGC", "verificar_recoleccion"]
