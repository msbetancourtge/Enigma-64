"""
Modulos objeto de prueba en texto (.tobj) para las suites del Enlazador-Cargador.

El Enlazador-Cargador recibe los modulos en memoria (del ensamblador) o en texto
(.tobj) y no escribe archivos: no hay formato binario de modulo objeto. Las
pruebas que necesitan un .tobj en disco lo arman con este escritor propio, que
sigue la gramatica que documenta spl/enlazador/texto.py.

Autor: Integrante 3 Michael Stiven Betancourt Gelves - Enlazador-Cargador
"""

from spl.enlazador.objeto import (
    NOMBRE_LIGADURA,
    NOMBRE_REUBICACION,
    NOMBRE_TIPO_SECCION,
    NOMBRE_TIPO_SIMBOLO,
    SECCION_VACIA,
    texto_permisos,
)


def texto_tobj(modulo) -> str:
    """Texto .tobj que describe el modulo (no lo valida: sirve para armar casos)."""
    lineas = []
    if modulo.nombre:
        lineas.append(f"[MODULO] {modulo.nombre}")
    if modulo.entrada is not None:
        indice, offset = modulo.entrada
        lineas.append(f"[ENTRADA] {modulo.secciones[indice].nombre} + 0x{offset:04X}")
    for seccion in modulo.secciones:
        cabecera = (
            f"[SECCION] {seccion.nombre} {NOMBRE_TIPO_SECCION[seccion.tipo]} "
            f"{texto_permisos(seccion.permisos)} ALIN {seccion.alineacion}"
        )
        if seccion.tipo == SECCION_VACIA:
            lineas.append(f"{cabecera} TAM {seccion.tamano_reservado}")
            continue
        lineas.append(cabecera + " {")
        for inicio in range(0, len(seccion.contenido), 16):
            lineas.append("    " + " ".join(f"{b:02X}" for b in seccion.contenido[inicio:inicio + 16]))
        lineas.append("}")
    if modulo.simbolos:
        lineas.append("[SIMBOLOS]")
        for simbolo in modulo.simbolos:
            tipo = NOMBRE_TIPO_SIMBOLO[simbolo.tipo]
            if simbolo.es_importacion:
                lineas.append(f"{simbolo.nombre} IMPORTADO {tipo}")
                continue
            seccion = "*ABS*" if simbolo.es_absoluto else modulo.secciones[simbolo.seccion].nombre
            lineas.append(
                f"{simbolo.nombre} {NOMBRE_LIGADURA[simbolo.ligadura]} {tipo} {seccion} 0x{simbolo.valor:04X}"
            )
    if modulo.reubicaciones:
        lineas.append("[REUBICACIONES]")
        for marca in modulo.reubicaciones:
            sumando = "" if marca.sumando == 0 else f" {'+' if marca.sumando > 0 else '-'} {abs(marca.sumando)}"
            lineas.append(
                f"{modulo.secciones[marca.seccion].nombre} 0x{marca.offset:04X} "
                f"{NOMBRE_REUBICACION[marca.tipo]} {modulo.simbolos[marca.simbolo].nombre}{sumando}"
            )
    return "\n".join(lineas) + "\n"


def guardar_tobj(modulo, ruta) -> None:
    """Escribe el .tobj del modulo en ruta."""
    with open(ruta, "w", encoding="utf-8") as archivo:
        archivo.write(texto_tobj(modulo))
