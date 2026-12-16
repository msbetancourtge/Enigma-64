"""
Escritura de bibliotecas SPL precompiladas en texto (.tobj) - Enigma-64.

El enlazador (spl.enlazador) solo lee módulos objeto; quien produce una
biblioteca precompilada es el compilador: compila un archivo sin main en modo
biblioteca y guarda su ModuloObjeto con escribir_objeto_texto en el mismo
formato que lee spl.enlazador.texto. leer_objeto_texto sobre el resultado
devuelve un módulo igual al original.

Formato (ver spl/enlazador/texto.py):

    [MODULO]  nombre
    [ENTRADA] seccion [+ offset]
    [SECCION] nombre BITS  permisos ALIN n { byte* }
    [SECCION] nombre VACIA permisos ALIN n TAM n
    [SIMBOLOS]        nombre (LOCAL | GLOBAL) tipo (seccion | *ABS*) valor
                      nombre IMPORTADO tipo
    [REUBICACIONES]   seccion offset tipo simbolo [(+ | -) sumando]
"""

from __future__ import annotations

import os
import re
from typing import List, Sequence, Union

from spl.enlazador.lexer import NOMBRE as _RE_NOMBRE
from spl.enlazador.lexer import PALABRAS_RESERVADAS as _RESERVADAS_TOBJ
from spl.enlazador.objeto import (
    EXTENSION_OBJETO_TEXTO,
    NOMBRE_LIGADURA,
    NOMBRE_REUBICACION,
    NOMBRE_TIPO_SIMBOLO,
    SECCION_VACIA,
    ModuloObjeto,
    ObjetoInvalido,
    texto_permisos,
)

_BYTES_POR_FILA = 16
_ESCAPES_SALIDA = {"\\": "\\\\", '"': '\\"', "\n": "\\n", "\t": "\\t"}


def _nombre_tobj(nombre: str) -> str:
    """El nombre tal cual si es un identificador del formato; si no, entre comillas."""
    if re.fullmatch(_RE_NOMBRE, nombre) and nombre not in _RESERVADAS_TOBJ:
        return nombre
    return '"' + "".join(_ESCAPES_SALIDA.get(c, c) for c in nombre) + '"'


def escribir_objeto_texto(modulo: ModuloObjeto, encabezado: Sequence[str] = ()) -> str:
    """
    Serializa un ModuloObjeto al formato de texto .tobj. `encabezado` son líneas
    de comentario para el inicio del archivo.
    """
    modulo.validar()
    lineas: List[str] = [f"; {linea}".rstrip() for linea in encabezado]
    if lineas:
        lineas.append("")
    lineas.append(f"[MODULO] {_nombre_tobj(modulo.nombre)}")
    if modulo.entrada is not None:
        indice, offset = modulo.entrada
        lineas.append(f"[ENTRADA] {_nombre_tobj(modulo.secciones[indice].nombre)} + 0x{offset:04X}")
    lineas.append("")

    for seccion in modulo.secciones:
        nombre = _nombre_tobj(seccion.nombre)
        permisos = texto_permisos(seccion.permisos)
        if seccion.tipo == SECCION_VACIA:
            lineas.append(f"[SECCION] {nombre} VACIA {permisos} ALIN {seccion.alineacion} TAM {seccion.tamano}")
        else:
            lineas.append(f"[SECCION] {nombre} BITS {permisos} ALIN {seccion.alineacion} {{")
            datos = seccion.contenido
            for inicio in range(0, len(datos), _BYTES_POR_FILA):
                fila = " ".join(f"{b:02X}" for b in datos[inicio:inicio + _BYTES_POR_FILA])
                lineas.append(f"    {fila:<{3 * _BYTES_POR_FILA}}; +0x{inicio:04X}")
            lineas.append("}")
        lineas.append("")

    lineas.append("[SIMBOLOS]")
    lineas.append("; nombre  ligadura  tipo  seccion  valor")
    for simbolo in modulo.simbolos:
        nombre = _nombre_tobj(simbolo.nombre)
        tipo = NOMBRE_TIPO_SIMBOLO[simbolo.tipo]
        if simbolo.es_importacion:
            lineas.append(f"{nombre}  IMPORTADO  {tipo}")
            continue
        seccion = "*ABS*" if simbolo.es_absoluto else _nombre_tobj(modulo.secciones[simbolo.seccion].nombre)
        lineas.append(f"{nombre}  {NOMBRE_LIGADURA[simbolo.ligadura]}  {tipo}  {seccion}  0x{simbolo.valor:04X}")

    if modulo.reubicaciones:
        lineas.append("")
        lineas.append("[REUBICACIONES]")
        lineas.append("; seccion  offset  tipo  simbolo  sumando")
        for marca in modulo.reubicaciones:
            sumando = f"+{marca.sumando}" if marca.sumando >= 0 else f"-{-marca.sumando}"
            lineas.append(
                f"{_nombre_tobj(modulo.secciones[marca.seccion].nombre)}  0x{marca.offset:04X}  "
                f"{NOMBRE_REUBICACION[marca.tipo]}  {_nombre_tobj(modulo.simbolos[marca.simbolo].nombre)}  {sumando}"
            )
    return "\n".join(lineas) + "\n"


def guardar_modulo_tobj(
    modulo: ModuloObjeto, ruta: Union[str, os.PathLike], encabezado: Sequence[str] = ()
) -> str:
    """
    Guarda el módulo como .tobj y devuelve la ruta escrita.

    :raises ObjetoInvalido: Si la ruta no termina en .tobj.
    """
    destino = os.fspath(ruta)
    if not destino.lower().endswith(EXTENSION_OBJETO_TEXTO):
        raise ObjetoInvalido(f"'{destino}': un modulo objeto se guarda en texto ({EXTENSION_OBJETO_TEXTO})")
    os.makedirs(os.path.dirname(os.path.abspath(destino)), exist_ok=True)
    with open(destino, "w", encoding="utf-8") as f:
        f.write(escribir_objeto_texto(modulo, encabezado))
    return destino


__all__ = ["escribir_objeto_texto", "guardar_modulo_tobj"]
