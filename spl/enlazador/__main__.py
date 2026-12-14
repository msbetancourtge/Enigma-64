"""
Linea de comandos del Enlazador de Enigma-64.

    python -m spl.enlazador modulo.tobj [otro.tobj ...] [--tokens] [--binario]
        Analiza cada modulo objeto en texto (.tobj): secciones, tablas de
        exportacion e importacion, simbolos locales y marcas de reubicacion. Con
        --tokens imprime ademas la secuencia de tokens que el lexer de lex.py
        reconoce en cada .tobj, y con --binario el contenido de cada modulo en
        0 y 1 (offsets relativos al inicio de cada seccion).

    python -m spl.enlazador a.tobj b.tobj --mapa [--base 0x00200000]
                                 [--entrada main] [--sin-informe]
        Ademas los enlaza en la direccion de carga e imprime el mapa de enlace.
        Con --binario imprime tambien la imagen absoluta en 0 y 1 (direccion
        absoluta y offset relativo a la base de su seccion). No se escribe
        ningun archivo: el codigo binario se muestra en texto.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from typing import List, Optional

from enigma64.cargador import EXTENSION_OBJETO_TEXTO, USER_MEM_START, ErrorCargador
from .enlace import EnlazadorEnigma
from .lexer import ObjetoLexer
from .objeto import analizar_objeto


def _direccion(texto: str) -> int:
    try:
        return int(texto, 0)
    except ValueError:
        raise argparse.ArgumentTypeError(f"direccion invalida: {texto!r}") from None


def _imprimir_tokens(ruta: str) -> None:
    """Secuencia <linea, categoria, lexema> de un .tobj y resumen por categoria."""
    with open(ruta, encoding="utf-8", errors="replace") as f:
        texto = f.read()
    lexer = ObjetoLexer(al_error=print)
    lexer.input(texto)
    print(f"Tokens de '{ruta}'")
    conteo: Counter = Counter()
    for tok in lexer:
        conteo[tok.type] += 1
        lexema = tok.value.replace("\n", "\\n")
        print(f"<{tok.lineno}, {tok.type}, {lexema}>")
    print(f"\nResumen del analisis lexico de '{ruta}'")
    for categoria in ObjetoLexer.tokens:
        print(f"  {categoria:<24}{conteo[categoria]:>6}")
    print("  " + "-" * 30)
    print(f"  {'Total de tokens':<24}{sum(conteo.values()):>6}")
    print(f"  {'Comentarios ignorados':<24}{lexer.comentarios:>6}")
    print(f"  {'Errores lexicos':<24}{len(lexer.errores):>6}\n")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m spl.enlazador",
        description=(
            "Analiza modulos objeto reubicables de Enigma-64 (.tobj en texto) y, "
            "con --mapa, los enlaza en una imagen absoluta que se muestra en texto."
        ),
    )
    parser.add_argument("objetos", nargs="+", help="modulos objeto .tobj")
    parser.add_argument(
        "--base", type=_direccion, default=USER_MEM_START,
        help="direccion de carga del enlace (por defecto 0x%(default)08X)",
    )
    parser.add_argument("--entrada", help="simbolo exportado que sera el punto de entrada")
    parser.add_argument("--mapa", action="store_true", help="imprime el mapa de enlace")
    parser.add_argument(
        "--sin-informe", action="store_true", help="no imprime el analisis de cada modulo"
    )
    parser.add_argument(
        "--tokens", action="store_true",
        help="imprime los tokens que reconoce el lexer en cada modulo .tobj",
    )
    parser.add_argument(
        "--binario", action="store_true",
        help="imprime el volcado en 0 y 1 de cada modulo y, si se enlaza, de la imagen",
    )
    args = parser.parse_args(argv)

    try:
        if args.tokens:
            for ruta in args.objetos:
                if ruta.lower().endswith(EXTENSION_OBJETO_TEXTO):
                    _imprimir_tokens(ruta)
        modulos = [analizar_objeto(ruta) for ruta in args.objetos]
        if not args.sin_informe:
            print("\n\n".join(modulo.informe() for modulo in modulos))
        if args.binario:
            print("\n\n".join(modulo.formatear_binario_bits() for modulo in modulos))

        if args.mapa:
            resultado = EnlazadorEnigma(modulos).enlazar(args.base, args.entrada)
            print("\n" + resultado.informe())
            if args.binario:
                print("\n" + resultado.formatear_binario_bits())
    except (OSError, ErrorCargador) as exc:
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
