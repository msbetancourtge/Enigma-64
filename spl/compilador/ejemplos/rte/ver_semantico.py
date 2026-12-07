"""
Muestra lo que anota el Analizador Semántico SPL v3 (Proyecto Final, Integrante 2):
errores, tabla de símbolos con funciones anidadas, delta_nivel de las variables
no locales, saltos de enlace de cada llamada y tamaño de cada 'new'.

Uso (desde la raíz del repositorio):
    python spl/compilador/ejemplos/rte/ver_semantico.py spl/compilador/ejemplos/rte/quicksort_anidado.spl
"""

from __future__ import annotations

import sys
from dataclasses import fields, is_dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from spl.compilador import AnalizadorSemantico, CompiladorParser  # noqa: E402
from spl.compilador.ast_nodos import (  # noqa: E402
    DefinicionFuncion,
    ExprNew,
    Identificador,
    LlamadaFuncion,
    NodoAST,
)


def recorrer(nodo, funcion: str, salida: list) -> None:
    if isinstance(nodo, list):
        for n in nodo:
            recorrer(n, funcion, salida)
        return
    if not isinstance(nodo, NodoAST):
        return
    if isinstance(nodo, DefinicionFuncion) and nodo.simbolo is not None and hasattr(nodo.simbolo, "nombre_calificado"):
        funcion = nodo.simbolo.nombre_calificado
    if isinstance(nodo, Identificador) and getattr(nodo, "delta_nivel", 0) > 0:
        salida.append(
            f"  linea {nodo.linea:>3}  en {funcion:<26} variable '{nodo.nombre}' "
            f"-> delta_nivel = {nodo.delta_nivel}"
        )
    if isinstance(nodo, LlamadaFuncion) and hasattr(nodo, "saltos_enlace"):
        destino = nodo.simbolo.nombre_calificado if nodo.simbolo is not None else nodo.nombre
        salida.append(
            f"  linea {nodo.linea:>3}  en {funcion:<26} llamada a {destino:<26} "
            f"np={nodo.profundidad_llamador} delta={nodo.delta_nivel:>2} saltos_enlace={nodo.saltos_enlace}"
        )
    if isinstance(nodo, ExprNew):
        salida.append(
            f"  linea {nodo.linea:>3}  en {funcion:<26} new -> {nodo.tipo_inferido} ({nodo.simbolo} B)"
        )
    if is_dataclass(nodo):
        for f in fields(nodo):
            if f.name not in ("simbolo", "tipo_inferido"):
                recorrer(getattr(nodo, f.name), funcion, salida)


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    codigo = Path(sys.argv[1]).read_text(encoding="utf-8")
    parser = CompiladorParser()
    ast, errores_sintacticos = parser.analizar(codigo)
    if parser.errores_lexicos or errores_sintacticos:
        for e in list(parser.errores_lexicos) + list(errores_sintacticos):
            print(e)
        return 1

    res = AnalizadorSemantico(tablas_lexicas=parser.tablas, exigir_main=False).analizar(ast)

    print("=" * 30, "ERRORES SEMANTICOS", "=" * 30)
    if res.exito:
        print("  (ninguno)")
    for e in res.errores:
        print(f"  {e}")

    print()
    print(res.tabla.generar_informe())

    print()
    print("=" * 22, "ANOTACIONES PARA EL GENERADOR (RTE)", "=" * 22)
    lineas: list[str] = []
    recorrer(ast, "(global)", lineas)
    print("\n".join(lineas) if lineas else "  (ninguna)")
    return 0 if res.exito else 1


if __name__ == "__main__":
    raise SystemExit(main())
