"""
Punto de entrada CLI del Compilador SPL de Enigma-64 (Noctua Systems).

Uso Fase 2 (compilación completa, volcado binario 0/1 y ejecución paso a paso):
    python -m spl.compilador archivo.spl [-o salida.asm] [--emitir-pre] [--binario] [--ejecutar] [--paso-a-paso]
                                         [--modo-acceso {enlaces,display}]
                                         [--politica-heap {first-fit,best-fit}] [--tam-heap N]
                                         [--enlazar biblioteca.tobj ...]

Bibliotecas precompiladas ('extern'):
    python -m spl.compilador libreria.spl --compilar-modulo [-o libreria.tobj]
    python -m spl.compilador actual.spl --enlazar libreria.tobj --ejecutar

Compatibilidad Fase 1 (solo análisis léxico y tablas de símbolos):
    python -m spl.compilador archivo.spl [--sin-tablas] [--solo-lex]
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path
from typing import Optional, Sequence

from spl.compilador.compilador import CompiladorSPL
from spl.compilador.lexer import CompiladorLexer
from spl.compilador.rt_errores import (
    POLITICAS_HEAP,
    SIMBOLO_HEAP,
    TAMANO_HEAP_DEFECTO,
    TAMANO_HEAP_MAX,
    TAMANO_HEAP_MIN,
)
from spl.compilador.semantico import SIMBOLO_DATOS


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m spl.compilador",
        description="Compilador SPL de Enigma-64 (Preprocesador -> Lexer -> Parser -> Semántico -> ASM -> Ensamblador -> Enlazador -> CPU)",
    )
    parser.add_argument(
        "entrada",
        nargs="?",
        help="Archivo .spl/.prog a procesar (opcional, por defecto stdin)",
    )
    parser.add_argument(
        "-o",
        "--salida",
        help=(
            "Guarda el código ensamblador Enigma-64 (.asm) en este archivo; con --compilar-modulo, "
            "la ruta del módulo precompilado (.tobj)"
        ),
    )
    parser.add_argument(
        "--compilar-modulo",
        action="store_true",
        help=(
            "Compila una biblioteca (sin main) a un módulo objeto reubicable .tobj que exporta sus "
            "funciones; por defecto <entrada>.tobj"
        ),
    )
    parser.add_argument(
        "--enlazar",
        action="append",
        default=[],
        metavar="BIBLIOTECA.tobj",
        help="Enlaza una biblioteca precompilada que define funciones 'extern' (se puede repetir)",
    )
    parser.add_argument(
        "-L",
        "--dir-bibliotecas",
        action="append",
        default=[],
        metavar="CARPETA",
        help=("Carpeta extra donde buscar las bibliotecas de 'extern \"nombre\"' (se puede repetir); "
              "siempre se buscan tambien la carpeta del .spl y la de bibliotecas del proyecto"),
    )
    parser.add_argument(
        "--emitir-pre",
        action="store_true",
        help="Guarda explícitamente el archivo intermedio precompilado (<programa>.pre)",
    )
    parser.add_argument(
        "--binario",
        action="store_true",
        help="Muestra el volcado binario estricto en 0s y 1s (CargadorEnigma)",
    )
    parser.add_argument(
        "--ejecutar",
        action="store_true",
        help="Carga la imagen enlazada en RAM y la ejecuta en la CPU Enigma-64",
    )
    parser.add_argument(
        "--paso-a-paso",
        action="store_true",
        help="Ejecuta en la CPU mostrando la traza paso a paso (PC, R1..R5, SP, BP, ZNCV)",
    )
    parser.add_argument(
        "--con-fpu",
        action="store_true",
        help="Incluye instrucciones internas de la FPU en --binario y --paso-a-paso",
    )
    parser.add_argument(
        "--compilar",
        action="store_true",
        help="Fuerza la compilación completa aunque no se indiquen otros flags de Fase 2",
    )
    parser.add_argument(
        "--sin-asm",
        action="store_true",
        help="No imprime el listado .asm completo por salida estándar",
    )
    parser.add_argument(
        "--modo-acceso",
        choices=["enlaces", "display"],
        default="enlaces",
        help="Acceso a variables de funciones contenedoras: enlaces de acceso (por defecto) o display",
    )
    parser.add_argument(
        "--politica-heap",
        choices=list(POLITICAS_HEAP),
        default="first-fit",
        help="Política de asignación del montículo dinámico: first-fit (por defecto) o best-fit",
    )
    parser.add_argument(
        "--tam-heap",
        type=int,
        default=TAMANO_HEAP_DEFECTO,
        help=(
            f"Tamaño del montículo dinámico en bytes ({TAMANO_HEAP_MIN}..{TAMANO_HEAP_MAX}, "
            f"múltiplo de 8; por defecto {TAMANO_HEAP_DEFECTO})"
        ),
    )
    parser.add_argument(
        "--solo-lex",
        action="store_true",
        help="Ejecuta únicamente el analizador léxico de la Fase 1",
    )
    parser.add_argument(
        "--sin-tablas",
        action="store_true",
        help="(Modo léxico) Oculta el volcado estructurado de las tablas de símbolos",
    )
    return parser.parse_args(argv)


def imprimir_resumen(conteo, total_lineas, comentarios, errores, salida) -> None:
    salida.write("\n" + "=" * 18 + " RESUMEN DEL ANALISIS LEXICO DEL COMPILADOR " + "=" * 18 + "\n")
    for categoria in sorted(conteo.keys()):
        salida.write(f"  {categoria:<28}{conteo[categoria]:>6}\n")
    salida.write("  " + "-" * 34 + "\n")
    salida.write(f"  {'Total de tokens':<28}{sum(conteo.values()):>6}\n")
    salida.write(f"  {'Comentarios ignorados':<28}{comentarios:>6}\n")
    salida.write(f"  {'Lineas analizadas':<28}{total_lineas:>6}\n")
    salida.write(f"  {'Errores lexicos':<28}{errores:>6}\n")
    salida.write("=" * 76 + "\n")


def _ejecutar_modo_lexico(args: argparse.Namespace, texto: str, salida) -> int:
    lexer = CompiladorLexer(al_error=lambda err: salida.write(f"{err}\n"))
    lexer.input(texto)

    conteo = Counter()
    salida.write("\n" + "=" * 25 + " SECUENCIA DE TOKENS SPL " + "=" * 25 + "\n")
    salida.write(f"{'Línea':<8}{'Col':<6}{'Categoría Token':<20}{'Código':<8}{'Atributo / Lexema':<28}\n")
    salida.write("-" * 76 + "\n")

    for tok in lexer:
        conteo[tok.type] += 1
        idx_info = f"[sym={tok.simbolo_idx}] " if getattr(tok, "simbolo_idx", None) else ""
        lexema_repr = repr(tok.value) if "\n" in str(tok.value) else str(tok.value)
        salida.write(
            f"{tok.lineno:<8}{tok.columna:<6}{tok.type:<20}{tok.categoria_codigo:<8}{idx_info + lexema_repr:<28}\n"
        )

    if not args.sin_tablas and lexer.tablas is not None:
        salida.write("\n" + lexer.tablas.generar_volcado_texto() + "\n")

    total_lineas = texto.count("\n") + (0 if texto.endswith("\n") or not texto else 1)
    imprimir_resumen(conteo, total_lineas, lexer.comentarios, len(lexer.errores), salida)
    return 1 if lexer.errores else 0


def _quiere_compilacion_completa(args: argparse.Namespace) -> bool:
    if args.solo_lex or args.sin_tablas:
        return False
    return any([
        args.compilar,
        args.compilar_modulo,
        bool(args.enlazar),
        args.modo_acceso != "enlaces",
        args.politica_heap != "first-fit",
        args.tam_heap != TAMANO_HEAP_DEFECTO,
        args.salida is not None,
        args.emitir_pre,
        args.binario,
        args.ejecutar,
        args.paso_a_paso,
        args.con_fpu,
        args.sin_asm,
    ])


def _ruta_tobj(args: argparse.Namespace) -> Path:
    if args.salida:
        destino = Path(args.salida)
        return destino if destino.suffix.lower() == ".tobj" else destino.with_suffix(".tobj")
    if args.entrada:
        return Path(args.entrada).with_suffix(".tobj")
    return Path("biblioteca.tobj")


def _ejecutar_modo_biblioteca(args: argparse.Namespace, texto: str, salida, err_salida) -> int:
    """--compilar-modulo: .spl sin main -> módulo objeto reubicable .tobj."""
    if args.ejecutar or args.paso_a_paso or args.enlazar:
        err_salida.write("[COMPILADOR] --compilar-modulo no se combina con --ejecutar, --paso-a-paso ni --enlazar: "
                         "una biblioteca no tiene punto de entrada\n")
        return 1
    destino = _ruta_tobj(args)
    try:
        compilador = CompiladorSPL(modo_acceso=args.modo_acceso, modo_biblioteca=True,
                                   nombre_biblioteca=destino.stem)
    except ValueError as exc:
        err_salida.write(f"[COMPILADOR] {exc}\n")
        return 1
    if args.entrada:
        comp = compilador.compilar_archivo(args.entrada, emitir_pre=args.emitir_pre)
    else:
        comp = compilador.compilar_texto(texto, emitir_pre=args.emitir_pre,
                                         ruta_salida_pre=Path("stdin.pre") if args.emitir_pre else None)
    if comp.ruta_pre:
        err_salida.write(f"[PREPROCESADOR] codigo precompilado emitido: {comp.ruta_pre}\n")
    if not comp.ok:
        for err in comp.errores:
            err_salida.write(f"{err}\n")
        return 1

    ruta = CompiladorSPL.guardar_biblioteca(comp, destino)
    err_salida.write(f"[ENSAMBLADOR] biblioteca precompilada guardada en {ruta}\n")
    if not args.sin_asm:
        salida.write(comp.asm_usuario if comp.asm_usuario.endswith("\n") else comp.asm_usuario + "\n")
    modulo = comp.modulo_biblioteca
    exporta = ", ".join(s.nombre for s in modulo.exportaciones) or "nada"
    importa = ", ".join(s.nombre for s in modulo.importaciones) or "nada"
    salida.write(f"; modulo {modulo.nombre}: {len(modulo.seccion('.text').contenido)} B de codigo | "
                 f"exporta: {exporta} | importa: {importa}\n")
    if args.binario:
        salida.write("\n" + comp.volcado_binario + "\n")
    return 0


def _ejecutar_modo_compilador(args: argparse.Namespace, texto: str, salida, err_salida) -> int:
    if args.compilar_modulo:
        return _ejecutar_modo_biblioteca(args, texto, salida, err_salida)
    try:
        compilador = CompiladorSPL(
            modo_acceso=args.modo_acceso,
            politica_heap=args.politica_heap,
            tam_heap=args.tam_heap,
            bibliotecas=args.enlazar,
            dirs_bibliotecas=args.dir_bibliotecas,
        )
    except ValueError as exc:
        err_salida.write(f"[COMPILADOR] {exc}\n")
        return 1
    ruta_pre = None
    if args.emitir_pre and not args.entrada:
        ruta_pre = Path("stdin.pre")

    if args.entrada:
        comp = compilador.compilar_archivo(
            args.entrada,
            emitir_pre=args.emitir_pre,
            ruta_salida_asm=args.salida,
            incluir_fpu_en_binario=args.con_fpu,
        )
    else:
        comp = compilador.compilar_texto(
            texto,
            emitir_pre=args.emitir_pre,
            ruta_salida_pre=ruta_pre,
            ruta_salida_asm=args.salida,
            incluir_fpu_en_binario=args.con_fpu,
        )

    if comp.ruta_pre:
        err_salida.write(f"[PREPROCESADOR] codigo precompilado emitido: {comp.ruta_pre}\n")

    if not comp.ok:
        for err in comp.errores:
            err_salida.write(f"{err}\n")
        return 1

    if args.salida:
        err_salida.write(f"[GENERADOR] ensamblador guardado en {args.salida}\n")

    if not args.sin_asm:
        salida.write(comp.asm_completo if args.con_fpu else comp.asm_usuario)
        if not (comp.asm_completo if args.con_fpu else comp.asm_usuario).endswith("\n"):
            salida.write("\n")

    fpu_info = ", ".join(comp.rutinas_fpu) or "ninguna"
    extras_resumen = ""
    if comp.direccion_heap is not None:
        extras_resumen += f" | {SIMBOLO_HEAP} en 0x{comp.direccion_heap:08X} ({compilador.tam_heap} B, {compilador.politica_heap})"
    if comp.rutinas_runtime:
        extras_resumen += f" | runtime: {', '.join(comp.rutinas_runtime)}"
    if comp.bibliotecas:
        extras_resumen += f" | bibliotecas: {', '.join(m.nombre for m in comp.bibliotecas)}"
    salida.write(
        f"; retorno main: {comp.tipo_retorno} | codigo enlazado: {len(comp.binario_usuario)} B "
        f"en 0x{comp.direccion_base:08X} | {SIMBOLO_DATOS} en 0x{comp.direccion_datos:08X} | FPU: {fpu_info}"
        f"{extras_resumen}\n"
    )
    for g in comp.globales:
        salida.write(
            f";   global {g.tipo} {g.nombre} @ {g.referencia_relativa()} ({g.tamano_bytes} B)\n"
        )

    if not (args.ejecutar or args.paso_a_paso):
        if args.binario:
            salida.write("\n" + comp.volcado_binario + "\n")
        return 0

    try:
        res_ej = compilador.ejecutar(
            comp,
            paso_a_paso=args.paso_a_paso,
            incluir_fpu=args.con_fpu,
        )
    except Exception as exc:
        err_salida.write(f"[CPU] {type(exc).__name__}: {exc}\n")
        return 2

    if args.binario:
        salida.write("\n" + res_ej.volcado_binario_ram + "\n")

    if args.paso_a_paso:
        salida.write(
            f"\n{'paso':>6}  {'PC':<10}  {'instruccion':<30} ZNCV  registros despues del paso\n"
        )
        visibles = res_ej.resumir_traza(incluir_fpu=args.con_fpu)
        for paso in visibles:
            salida.write(paso.texto() + "\n")
        ocultos = len(res_ej.traza) - len(visibles)
        if ocultos:
            salida.write(
                f";   ({ocultos} instrucciones internas de la FPU ocultas; use --con-fpu)\n"
            )

    salida.write(
        f"; R5 (RV) = 0x{res_ej.r5_bits:016X} = {res_ej.valor_retorno}  ({comp.tipo_retorno})\n"
    )
    if res_ej.salida_mmio:
        salida.write(f"; MMIO (0xFF001010):\n{res_ej.salida_mmio}\n")
    for nombre, tipo_g, dir_abs, val_g in res_ej.globales_en_ram:
        salida.write(
            f";   RAM[0x{dir_abs:08X}] ({SIMBOLO_DATOS} 0x{comp.direccion_datos:08X} + {dir_abs - comp.direccion_datos}) "
            f"{tipo_g} {nombre} = {val_g}\n"
        )
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)

    if args.entrada and _quiere_compilacion_completa(args):
        return _ejecutar_modo_compilador(args, "", sys.stdout, sys.stderr)

    try:
        if args.entrada:
            with open(args.entrada, encoding="utf-8", errors="replace") as f:
                texto = f.read()
        else:
            texto = sys.stdin.read()
    except OSError as exc:
        sys.stderr.write(f"Error al leer '{args.entrada}': {exc.strerror}\n")
        return 2

    if _quiere_compilacion_completa(args):
        return _ejecutar_modo_compilador(args, texto, sys.stdout, sys.stderr)
    return _ejecutar_modo_lexico(args, texto, sys.stdout)


if __name__ == "__main__":
    sys.exit(main())
