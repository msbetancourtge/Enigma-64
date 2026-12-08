"""
Interfaz grafica del SPL de Enigma-64 - Noctua Systems.

Una ventana con una pestana por etapa de la cadena: codigo fuente,
preprocesador, compilador (lexico, sintactico, semantico y ensamblador
generado), ensamblador (codigo reubicable) y enlazador-cargador (codigo
absoluto, memoria y ejecucion paso a paso).

    servicio.py   corre la cadena y prepara los datos de cada pestana (sin tkinter)
    vistas.py     las pestanas
    ventana.py    la ventana que las compone
    tema.py       paleta, tipografias y estilos ttk

Arranque:  python -m enigma64.ui   (o python main.py)
"""

__version__ = "2.0.0"
__all__ = ["__version__"]
