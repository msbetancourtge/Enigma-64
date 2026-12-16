"""
Punto de entrada CLI del SPL (Sistema de Procesamiento del Lenguaje) para el
computador Enigma-64 (Noctua Systems).

Cada programa recorre las 4 etapas y corre en la máquina de Enigma-64:
  1. Preprocesador        .spl -> .pre
  2. Compilador           .pre -> .asm (léxico -> sintáctico LALR(1) -> semántico -> generador)
  3. Ensamblador          .asm -> módulos objeto reubicables
  4. Enlazador-Cargador   módulos -> imagen absoluta en RAM, ejecutada en la CPU hasta HLT

Responsabilidad: Integrante 7 (Driver Principal, Pipeline & Pruebas)

Ejemplos de uso:
  python -m spl                       # Los 5 programas del Taller # 02
  python -m spl --taller02 1          # Uno de ellos (1..5)
  python -m spl --spl programa.spl    # Cualquier programa SPL
  python -m spl --verificar-c         # Verifica/compila el módulo C de Tablas de Símbolos
"""

from __future__ import annotations

import argparse
import sys
from typing import Dict, List, Optional

from spl.compilador.rt_errores import POLITICAS_HEAP, TAMANO_HEAP_DEFECTO
from spl.pipeline import OrquestadorSPL, verificar_modulo_c_tablas


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m spl",
        description=(
            "SPL de Enigma-64: Preprocesador -> Compilador -> Ensamblador -> Enlazador-Cargador -> CPU. "
            "Sin argumentos corre los 5 programas del Taller # 02."
        ),
    )
    parser.add_argument(
        "--taller02",
        choices=["1", "2", "3", "4", "5", "todos"],
        default=None,
        help="Programa del Taller # 02 que se corre por las 4 etapas (1..5 o todos).",
    )
    parser.add_argument(
        "--rte",
        choices=["1", "2", "3", "4", "todos"],
        default=None,
        help="Escenario del Proyecto Final RTE que se corre por las 4 etapas (1..4 o todos).",
    )
    parser.add_argument(
        "--modo-acceso",
        choices=["enlaces", "display"],
        default="enlaces",
        help="Modo de acceso a variables no locales en funciones anidadas.",
    )
    parser.add_argument(
        "--politica-heap",
        choices=list(POLITICAS_HEAP),
        default="first-fit",
        help="Política de asignación del montículo dinámico.",
    )
    parser.add_argument(
        "--tam-heap",
        type=int,
        default=TAMANO_HEAP_DEFECTO,
        help=f"Tamaño del montículo dinámico en bytes (por defecto {TAMANO_HEAP_DEFECTO}).",
    )
    parser.add_argument(
        "--spl",
        dest="ruta_spl",
        help="Programa SPL (.spl) que se corre por las 4 etapas.",
    )
    parser.add_argument(
        "--enlazar",
        action="append",
        default=[],
        metavar="BIBLIOTECA.tobj",
        help="Con --spl: enlaza una biblioteca precompilada que define funciones 'extern' (se puede repetir).",
    )
    parser.add_argument(
        "-L",
        "--dir-bibliotecas",
        action="append",
        default=[],
        metavar="CARPETA",
        help=("Con --spl: carpeta extra donde buscar las bibliotecas de 'extern \"nombre\"' (se puede repetir); "
              "siempre se buscan tambien la carpeta del .spl y la de bibliotecas del proyecto"),
    )
    parser.add_argument(
        "--emitir-pre",
        action="store_true",
        help="Escribe el archivo precompilado .pre junto al fuente.",
    )
    parser.add_argument(
        "-I", "--include",
        action="append",
        default=[],
        dest="dirs_inclusion",
        help="Directorio adicional de búsqueda para #include.",
    )
    parser.add_argument(
        "-D", "--define",
        action="append",
        default=[],
        dest="definiciones_raw",
        help="Definición de macro inicial NOMBRE=VALOR o NOMBRE.",
    )
    parser.add_argument(
        "--verificar-c",
        action="store_true",
        help="Solo verifica (y compila si GCC está en PATH) el módulo C de tablas de símbolos.",
    )
    return parser.parse_args(argv)


def _parsear_definiciones(definiciones_raw: List[str]) -> Dict[str, str]:
    defs: Dict[str, str] = {}
    for item in definiciones_raw:
        if "=" in item:
            nombre, valor = item.split("=", 1)
            defs[nombre.strip()] = valor.strip()
        else:
            defs[item.strip()] = "1"
    return defs


def main(argv: Optional[List[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    args = parse_args(argv)

    if args.verificar_c:
        ok_c, msg_c = verificar_modulo_c_tablas()
        sys.stdout.write(f"[VERIFICACIÓN C/MAKEFILE] {msg_c}\n")
        return 0 if ok_c else 1

    orquestador = OrquestadorSPL(dirs_inclusion=args.dirs_inclusion)
    defs = _parsear_definiciones(args.definiciones_raw)
    if args.ruta_spl:
        resultados = [orquestador.compilar_y_ejecutar_spl(
            args.ruta_spl,
            nombre=args.ruta_spl,
            emitir_pre=args.emitir_pre,
            definiciones=defs,
            modo_acceso=args.modo_acceso,
            politica_heap=args.politica_heap,
            tam_heap=args.tam_heap,
            bibliotecas=args.enlazar,
            dirs_bibliotecas=args.dir_bibliotecas,
        )]
    elif args.rte is not None:
        if args.rte == "todos":
            resultados = orquestador.ejecutar_todos_escenarios_rte(
                modo_acceso=args.modo_acceso,
                politica_heap=args.politica_heap,
                tam_heap=args.tam_heap,
            )
        else:
            resultados = [orquestador.ejecutar_escenario_rte(
                int(args.rte),
                modo_acceso=args.modo_acceso,
                politica_heap=args.politica_heap,
                tam_heap=args.tam_heap,
                definiciones=defs,
                emitir_pre=args.emitir_pre,
            )]
    elif args.taller02 in (None, "todos"):
        resultados = orquestador.ejecutar_todos_programas_taller02(paso_a_paso=True)
    else:
        resultados = [orquestador.ejecutar_programa_taller02(
            int(args.taller02), emitir_pre=args.emitir_pre, paso_a_paso=True)]

    sys.stdout.write("\n\n".join(r.generar_informe() for r in resultados) + "\n")
    return 0 if all(r.exito for r in resultados) else 1


if __name__ == "__main__":
    sys.exit(main())
