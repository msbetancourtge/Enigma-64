"""
Rutinas base de errores en tiempo de ejecución y descubrimiento del runtime
para Enigma-64 RTE (SPL v3 — Proyecto Final, Integrante 4).

Implementa el contrato ABI común de errores (Sección 5 del plan):
  - RT_ERROR(R1=codigo_err, R2=linea_fuente):
        Imprime por pantalla MMIO (0xFF001010) el diagnóstico exacto con el
        número de línea fuente ("ERROR[L<linea>]: <descripcion>\\n") y detiene
        la CPU con HLT.
  - RT_CHECK_NULL(R1=ptr, R2=linea_fuente):
        Si R1 == 0 invoca RT_ERROR(ERR_NULL, linea_fuente); en caso contrario
        retorna inmediatamente preservando R1.

Además centraliza el descubrimiento automático de los módulos ensamblador del
runtime en enigma64/runtime/ (rt_heap.asm del Integrante 5 y rt_gc.asm del
Integrante 6), siguiendo el mismo patrón reubicable de enigma64/fpu/
(ensamblar_modulo + EnlazadorEnigma).
"""

from __future__ import annotations

import importlib
import re
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from enigma64.ensamblador import ensamblar_modulo
from enigma64.perifericos import BASE_PANTALLA, OFFSET_DATA
from spl.enlazador.objeto import ModuloObjeto

# ---------------------------------------------------------------------------
# 1. Constantes públicas del ABI de errores y configuración del montículo
# ---------------------------------------------------------------------------

PUERTO_PANTALLA_MMIO: int = BASE_PANTALLA + OFFSET_DATA  # 0xFF001010

ERR_RECURSION: int = 1
ERR_CHOQUE: int = 2
ERR_NULL: int = 3
ERR_DOUBLE_FREE: int = 4
ERR_OOM: int = 5
ERR_PTR_INVALIDO: int = 6   # RT_FREE: puntero fuera del montículo o en medio de un bloque (Integrante 5)

MENSAJES_ERROR_RUNTIME: Dict[int, str] = {
    ERR_RECURSION: "recursion infinita",
    ERR_CHOQUE: "choque pila-monticulo",
    ERR_NULL: "puntero nulo",
    ERR_DOUBLE_FREE: "doble liberacion",
    ERR_OOM: "memoria agotada",
    ERR_PTR_INVALIDO: "puntero invalido",
}
MENSAJE_ERROR_DESCONOCIDO: str = "error runtime"
CODIGOS_ERROR_RUNTIME: Tuple[int, ...] = tuple(MENSAJES_ERROR_RUNTIME)

SIMBOLO_HEAP: str = "HEAP"
POLITICAS_HEAP: Dict[str, int] = {
    "first-fit": 0,
    "best-fit": 1,
}
TAMANO_HEAP_MIN: int = 16384    # 16 KiB
TAMANO_HEAP_MAX: int = 65536    # 64 KiB
TAMANO_HEAP_DEFECTO: int = 16384

RUTINA_HEAP_INIT: str = "RT_HEAP_INIT"
RUTINA_ALLOC: str = "RT_ALLOC"
RUTINA_FREE: str = "RT_FREE"
RUTINA_GC_COLLECT: str = "RT_GC_COLLECT"
RUTINA_CHECK_NULL: str = "RT_CHECK_NULL"
RUTINA_ERROR: str = "RT_ERROR"
RUTINA_PRINT_STR: str = "RT_PRINT_STR"
RUTINA_PRINT_INT: str = "RT_PRINT_INT"
RUTINA_PRINT_CHAR: str = "RT_PRINT_CHAR"

RUTINAS_RT_ERRORES_EXPORTADAS: Tuple[str, ...] = (
    RUTINA_ERROR,
    RUTINA_CHECK_NULL,
    RUTINA_PRINT_STR,
    RUTINA_PRINT_INT,
    RUTINA_PRINT_CHAR,
)

# Etiquetas ABI candidatas al ensamblar rt_heap.asm / rt_gc.asm desde archivo
_ABI_CANDIDATAS_RUNTIME: Tuple[str, ...] = (
    RUTINA_HEAP_INIT,
    RUTINA_ALLOC,
    RUTINA_FREE,
    RUTINA_GC_COLLECT,
    "RT_CHECK_STACK",
    RUTINA_CHECK_NULL,
    RUTINA_ERROR,
)

_RE_ETIQUETA_ASM = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*:")


def validar_opciones_heap(politica_heap: str, tam_heap: int) -> Tuple[str, int]:
    """Valida --politica-heap y --tam-heap según el contrato del proyecto RTE."""
    if politica_heap not in POLITICAS_HEAP:
        validas = " o ".join(POLITICAS_HEAP)
        raise ValueError(f"politica de heap '{politica_heap}' invalida: use {validas}")
    if not isinstance(tam_heap, int) or isinstance(tam_heap, bool):
        raise ValueError(f"tamano de heap invalido: {tam_heap!r}")
    if not (TAMANO_HEAP_MIN <= tam_heap <= TAMANO_HEAP_MAX):
        raise ValueError(
            f"tamano de heap fuera de rango ({tam_heap}): debe estar entre "
            f"{TAMANO_HEAP_MIN} y {TAMANO_HEAP_MAX} bytes"
        )
    if tam_heap % 8 != 0:
        raise ValueError(f"tamano de heap ({tam_heap}) debe ser multiplo de 8 bytes")
    return politica_heap, tam_heap


# ---------------------------------------------------------------------------
# 2. Construcción del ensamblador reubicable para RT_ERROR y RT_CHECK_NULL
# ---------------------------------------------------------------------------

def _emitir_cadena_mmio(texto: str, reg_puerto: str = "R3", reg_tmp: str = "R4") -> List[str]:
    """Emite instrucciones Enigma-64 para enviar una cadena ASCII al registro DATA MMIO."""
    lineas: List[str] = []
    for ch in texto:
        codigo = ord(ch)
        etq_ch = repr(ch) if ch == "\n" else f"'{ch}'"
        lineas.append(f"    ADDI {reg_tmp}, R0, {codigo}    ; {etq_ch}")
        lineas.append(f"    STORE {reg_tmp}, [{reg_puerto} + 0]")
    return lineas


def _construir_codigo_rt_errores_asm() -> str:
    """
    Genera el código fuente ensamblador reubicable de RT_CHECK_NULL y RT_ERROR.

    Convención de registros en RT_ERROR(R1=codigo_err, R2=linea_fuente):
      - Guarda R1 y R2 en la pila para restaurarlos antes de HLT.
      - Carga 0xFF001010 en R3 (sin extensión de signo negativa).
      - Emite 'ERROR[L', luego RT_PRINT_UINT(linea_fuente), luego ']: ',
        despacha el mensaje correspondiente al código en R1 y cierra con '\\n'.
      - Restaura R1 = codigo_err, R2 = linea_fuente, R5 = codigo_err y ejecuta HLT.
    """
    lineas: List[str] = [
        "; ==========================================================================",
        "; Modulo reubicable de errores en tiempo de ejecucion (Enigma-64 RTE)",
        "; Exporta: RT_ERROR(R1=codigo, R2=linea), RT_CHECK_NULL(R1=ptr, R2=linea)",
        "; ==========================================================================",
        "",
        "; RT_CHECK_NULL(R1=ptr, R2=linea_fuente): preserva R1 si ptr != 0",
        "RT_CHECK_NULL:",
        "    CMP R1, R0",
        "    JZ RT_CHECK_NULL_FALLO",
        "    RET",
        "RT_CHECK_NULL_FALLO:",
        f"    ADDI R1, R0, {ERR_NULL}    ; codigo ERR_NULL",
        "    JMP RT_ERROR",
        "",
        "; RT_ERROR(R1=codigo_err, R2=linea_fuente): imprime en MMIO 0xFF001010 y HLT",
        "RT_ERROR:",
        "    PUSH R1                    ; preservar codigo_err",
        "    PUSH R2                    ; preservar linea_fuente",
        "    ; Cargar direccion MMIO de pantalla DATA = 0x00000000FF001010 en R3",
        "    ADDI R3, R0, 0x00FF",
        "    SHL R3, R3, 16             ; R3 = 0x00FF0000",
        "    ADDI R3, R3, 0x0010        ; R3 = 0x00FF0010",
        "    SHL R3, R3, 8              ; R3 = 0xFF001000",
        "    ADDI R3, R3, 0x0010        ; R3 = 0xFF001010",
        "    ; Emitir prefijo 'ERROR[L'",
    ]
    lineas.extend(_emitir_cadena_mmio("ERROR[L"))
    lineas.extend([
        "    ; Emitir numero de linea en decimal (estaba en R2)",
        "    LOAD R1, [SP + 0]          ; R1 = linea_fuente",
        "    CALL RT_PRINT_UINT",
        "    ; Emitir separador ']: '",
    ])
    lineas.extend(_emitir_cadena_mmio("]: "))
    lineas.extend([
        "    ; Despachar mensaje segun codigo_err (en [SP + 8])",
        "    LOAD R1, [SP + 8]",
    ])

    for codigo in CODIGOS_ERROR_RUNTIME:
        lineas.append(f"    ADDI R4, R0, {codigo}")
        lineas.append("    CMP R1, R4")
        lineas.append(f"    JZ RT_ERR_MSG_{codigo}")
    lineas.append("    JMP RT_ERR_MSG_DEF")

    for codigo in CODIGOS_ERROR_RUNTIME:
        msg = MENSAJES_ERROR_RUNTIME[codigo]
        lineas.append(f"RT_ERR_MSG_{codigo}:")
        lineas.extend(_emitir_cadena_mmio(msg + "\n"))
        lineas.append("    JMP RT_ERR_FIN")

    lineas.append("RT_ERR_MSG_DEF:")
    lineas.extend(_emitir_cadena_mmio(MENSAJE_ERROR_DESCONOCIDO + "\n"))

    lineas.extend([
        "RT_ERR_FIN:",
        "    POP R2                     ; restaurar R2 = linea_fuente",
        "    POP R1                     ; restaurar R1 = codigo_err",
        "    ADD R5, R1, R0             ; R5 = codigo_err para inspeccion tras HLT",
        "    HLT",
        "",
        "; RT_PRINT_UINT(R1=valor >= 0, R3=0xFF001010): imprime entero decimal sin signo",
        "; No modifica R3 ni BP; usa R1, R2, R4, R5 y pila temporal con centinela 0.",
        "RT_PRINT_UINT:",
        "    CMP R1, R0",
        "    JZ RT_PRINT_UINT_CERO",
        "    PUSH R0                    ; centinela fin de digitos (0 no es digito ASCII)",
        "    ADDI R2, R0, 10            ; divisor base 10",
        "RT_PRINT_UINT_DIV:",
        "    CMP R1, R0",
        "    JZ RT_PRINT_UINT_EMIT",
        "    DIV R4, R1, R2             ; R4 = cociente",
        "    MUL R5, R4, R2             ; R5 = cociente * 10",
        "    SUB R5, R1, R5             ; R5 = digito (0..9)",
        "    ADDI R5, R5, 48            ; ASCII '0'..'9'",
        "    PUSH R5",
        "    ADD R1, R4, R0             ; R1 = cociente",
        "    JMP RT_PRINT_UINT_DIV",
        "RT_PRINT_UINT_EMIT:",
        "    POP R4",
        "    CMP R4, R0",
        "    JZ RT_PRINT_UINT_FIN",
        "    STORE R4, [R3 + 0]",
        "    JMP RT_PRINT_UINT_EMIT",
        "RT_PRINT_UINT_CERO:",
        "    ADDI R4, R0, 48            ; '0'",
        "    STORE R4, [R3 + 0]",
        "RT_PRINT_UINT_FIN:",
        "    RET",
        "",
        "; RT_PRINT_STR(R1=dir_cadena): imprime cadena terminada en 0 por MMIO 0xFF001010",
        "RT_PRINT_STR:",
        "    PUSH R1",
        "    PUSH R3",
        "    PUSH R4",
        "    ADDI R3, R0, 0x00FF",
        "    SHL R3, R3, 16",
        "    ADDI R3, R3, 0x0010",
        "    SHL R3, R3, 8",
        "    ADDI R3, R3, 0x0010",
        "RT_PRINT_STR_LOOP:",
        "    LDB R4, [R1 + 0]",
        "    CMP R4, R0",
        "    JZ RT_PRINT_STR_FIN",
        "    STORE R4, [R3 + 0]",
        "    ADDI R1, R1, 1",
        "    JMP RT_PRINT_STR_LOOP",
        "RT_PRINT_STR_FIN:",
        "    POP R4",
        "    POP R3",
        "    POP R1",
        "    RET",
        "",
        "; RT_PRINT_INT(R1=entero_con_signo): imprime entero decimal en MMIO 0xFF001010",
        "RT_PRINT_INT:",
        "    PUSH R1",
        "    PUSH R2",
        "    PUSH R3",
        "    PUSH R4",
        "    PUSH R5",
        "    ADDI R3, R0, 0x00FF",
        "    SHL R3, R3, 16",
        "    ADDI R3, R3, 0x0010",
        "    SHL R3, R3, 8",
        "    ADDI R3, R3, 0x0010",
        "    CMP R1, R0",
        "    JN RT_PRINT_INT_NEG",
        "    JMP RT_PRINT_INT_POS",
        "RT_PRINT_INT_NEG:",
        "    ADDI R4, R0, 45            ; '-'",
        "    STORE R4, [R3 + 0]",
        "    SUB R1, R0, R1",
        "RT_PRINT_INT_POS:",
        "    CALL RT_PRINT_UINT",
        "    POP R5",
        "    POP R4",
        "    POP R3",
        "    POP R2",
        "    POP R1",
        "    RET",
        "",
        "; RT_PRINT_CHAR(R1=codigo_ascii): imprime un caracter en MMIO 0xFF001010",
        "RT_PRINT_CHAR:",
        "    PUSH R3",
        "    ADDI R3, R0, 0x00FF",
        "    SHL R3, R3, 16",
        "    ADDI R3, R3, 0x0010",
        "    SHL R3, R3, 8",
        "    ADDI R3, R3, 0x0010",
        "    STORE R1, [R3 + 0]",
        "    POP R3",
        "    RET",
    ])
    return "\n".join(lineas) + "\n"


CODIGO_RT_ERRORES_ASM: str = _construir_codigo_rt_errores_asm()


def modulo_rt_errores() -> ModuloObjeto:
    """Construye el ModuloObjeto reubicable de RT_ERROR y RT_CHECK_NULL."""
    return ensamblar_modulo(
        CODIGO_RT_ERRORES_ASM,
        "rt_errores",
        exportar=RUTINAS_RT_ERRORES_EXPORTADAS,
        entrada=None,
    )


# ---------------------------------------------------------------------------
# 3. Descubrimiento automático de enigma64/runtime/ (Integrantes 5 y 6)
# ---------------------------------------------------------------------------

def _directorio_runtime() -> Path:
    """Ruta esperada de enigma64/runtime/ relativa a la raíz del repositorio."""
    return Path(__file__).resolve().parents[2] / "enigma64" / "runtime"


def _etiquetas_definidas(codigo_asm: str) -> set[str]:
    etiquetas: set[str] = set()
    for linea in codigo_asm.splitlines():
        sin_com = linea.split(";", 1)[0].split("#", 1)[0]
        m = _RE_ETIQUETA_ASM.match(sin_com)
        if m:
            etiquetas.add(m.group(1))
    return etiquetas


def _ensamblar_archivo_runtime(ruta: Path, nombre: str) -> Tuple[ModuloObjeto, str]:
    texto = ruta.read_text(encoding="utf-8")
    definidas = _etiquetas_definidas(texto)
    exportar = tuple(sym for sym in _ABI_CANDIDATAS_RUNTIME if sym in definidas)
    modulo = ensamblar_modulo(texto, nombre, exportar=exportar, entrada=None)
    return modulo, texto


def cargar_modulos_runtime_disponibles() -> Tuple[Tuple[ModuloObjeto, ...], Tuple[Tuple[str, str], ...]]:
    """
    Descubre y ensambla los módulos del runtime (rt_heap.asm / rt_gc.asm) si
    existen en enigma64/runtime/ (ramas de los Integrantes 5 y 6).

    Devuelve (tupla_modulos, tupla_de_(nombre, asm_texto)).
    Si enigma64/runtime/ aún no existe, devuelve ((), ()).
    """
    modulos: List[ModuloObjeto] = []
    fuentes: List[Tuple[str, str]] = []
    dir_rt = _directorio_runtime()

    # 1) Intentar fábricas explícitas en enigma64.runtime si el paquete existe
    paquete_rt = None
    try:
        paquete_rt = importlib.import_module("enigma64.runtime")
    except ModuleNotFoundError:
        paquete_rt = None

    cargados: set[str] = set()
    if paquete_rt is not None:
        for nombre_mod, candidatos_fn, candidatos_asm in (
            ("rt_heap", ("modulo_rt_heap", "modulo_heap"), ("CODIGO_RT_HEAP_ASM", "CODIGO_HEAP_ASM")),
            ("rt_gc", ("modulo_rt_gc", "modulo_gc"), ("CODIGO_RT_GC_ASM", "CODIGO_GC_ASM")),
        ):
            fn = next((getattr(paquete_rt, c, None) for c in candidatos_fn if callable(getattr(paquete_rt, c, None))), None)
            if fn is not None:
                mod = fn()
                modulos.append(mod)
                asm_txt = next((getattr(paquete_rt, a, "") for a in candidatos_asm if isinstance(getattr(paquete_rt, a, None), str)), "")
                fuentes.append((nombre_mod, asm_txt))
                cargados.add(nombre_mod)

    # 2) Fallback por archivo directo enigma64/runtime/rt_heap.asm y rt_gc.asm
    for nombre_mod, archivo in (("rt_heap", "rt_heap.asm"), ("rt_gc", "rt_gc.asm")):
        if nombre_mod in cargados:
            continue
        ruta = dir_rt / archivo
        if ruta.is_file():
            mod, txt = _ensamblar_archivo_runtime(ruta, nombre_mod)
            modulos.append(mod)
            fuentes.append((nombre_mod, txt))

    return tuple(modulos), tuple(fuentes)


def simbolo_exportado_por(modulos: Sequence[ModuloObjeto], nombre: str) -> bool:
    """True si algún ModuloObjeto en `modulos` exporta el símbolo `nombre`."""
    return any(s.nombre == nombre for m in modulos for s in m.exportaciones)


def runtime_disponible_define(nombre: str, modulos_extra: Sequence[ModuloObjeto] = ()) -> bool:
    """Indica si el runtime disponible (+ modulos_extra) exporta un símbolo ABI."""
    if simbolo_exportado_por(modulos_extra, nombre):
        return True
    modulos_rt, _ = cargar_modulos_runtime_disponibles()
    return simbolo_exportado_por(modulos_rt, nombre)
