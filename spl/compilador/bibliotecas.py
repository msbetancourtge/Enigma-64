"""
Bibliotecas nombradas en el código: ``extern "libreria" int f(int x);``.

El nombre entre comillas indica qué módulo precompilado (.tobj) define la
función. El compilador lo busca solo, sin que el programador tenga que pasarlo
con --enlazar ni elegirlo en la GUI, en este orden:

  1. la carpeta del archivo .spl que se compila,
  2. las carpetas extra indicadas (dirs_bibliotecas, -L en la línea de comandos),
  3. la carpeta de bibliotecas del proyecto (DIR_BIBLIOTECAS_DEFECTO).

El nombre puede escribirse con o sin la extensión ('libreria' o 'libreria.tobj')
y puede llevar subcarpetas relativas ('mate/vectores'); no se admiten rutas
absolutas ni '..', para que el programa no dependa de dónde está el disco.

(Integrante 5)
"""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import Iterable, List, Optional, Sequence, Union

EXTENSION_TOBJ = ".tobj"

# Carpeta de bibliotecas que trae el proyecto (ejemplo: libreria.tobj).
DIR_BIBLIOTECAS_DEFECTO: Path = Path(__file__).resolve().parent / "ejemplos" / "bibliotecas"


def normalizar_nombre_biblioteca(nombre: str) -> str:
    """
    Devuelve el nombre canónico de la biblioteca (sin '.tobj', con '/' como separador).

    Lanza ValueError con un mensaje legible si el nombre no es válido.
    """
    crudo = nombre.strip()
    if not crudo:
        raise ValueError("el nombre de la biblioteca no puede estar vacio")
    if "\\" in crudo:
        raise ValueError(f"nombre de biblioteca '{nombre}' invalido: use '/' para separar carpetas")
    ruta = PurePosixPath(crudo)
    if ruta.is_absolute() or (len(crudo) > 1 and crudo[1] == ":"):
        raise ValueError(f"nombre de biblioteca '{nombre}' invalido: no se admiten rutas absolutas")
    if any(p in ("..", ".") for p in crudo.split("/")):
        raise ValueError(f"nombre de biblioteca '{nombre}' invalido: no se admiten '.' ni '..'")
    if crudo.endswith("/"):
        raise ValueError(f"nombre de biblioteca '{nombre}' invalido: falta el nombre del archivo")
    texto = str(ruta)
    if texto.lower().endswith(EXTENSION_TOBJ):
        texto = texto[: -len(EXTENSION_TOBJ)]
    if not texto or texto.endswith("/"):
        raise ValueError(f"nombre de biblioteca '{nombre}' invalido: falta el nombre del archivo")
    return texto


def carpetas_busqueda(
    ruta_fuente: Optional[Union[str, Path]] = None,
    dirs_extra: Optional[Iterable[Union[str, Path]]] = None,
    incluir_defecto: bool = True,
) -> List[Path]:
    """Carpetas donde se busca cada biblioteca nombrada, en orden y sin repetir."""
    candidatas: List[Path] = []
    if ruta_fuente is not None:
        candidatas.append(Path(ruta_fuente).resolve().parent)
    for d in dirs_extra or ():
        candidatas.append(Path(d).resolve())
    if incluir_defecto:
        candidatas.append(DIR_BIBLIOTECAS_DEFECTO)
    unicas: List[Path] = []
    for c in candidatas:
        if c not in unicas:
            unicas.append(c)
    return unicas


def buscar_biblioteca(nombre: str, carpetas: Sequence[Path]) -> Optional[Path]:
    """Primer '<carpeta>/<nombre>.tobj' que exista, o None. `nombre` ya normalizado."""
    relativa = Path(*PurePosixPath(nombre).parts).with_name(PurePosixPath(nombre).name + EXTENSION_TOBJ)
    for carpeta in carpetas:
        candidato = carpeta / relativa
        if candidato.is_file():
            return candidato.resolve()
    return None
