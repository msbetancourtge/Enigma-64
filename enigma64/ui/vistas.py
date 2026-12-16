"""
Pestanas de la interfaz del SPL de Enigma-64.

Cada vista recibe el ResultadoPipeline que prepara servicio.py y lo muestra;
ninguna compila nada por su cuenta. El codigo binario siempre se muestra como
texto (0 y 1).
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, Optional, Sequence, Tuple

from .servicio import (
    EJEMPLOS_FUENTE,
    FotoPila,
    MarcoPila,
    ResultadoCarga,
    ResultadoPipeline,
    ResumenRTE,
    filas_mapa,
    filas_reubicaciones,
    filas_simbolos,
)
from spl.compilador.generador import a_con_signo_64

from .tema import COLORES_TEXTO, PALETA, mono, sans

#: Filas de traza que se muestran como maximo (la traza completa puede ser muy larga).
MAX_FILAS_TRAZA = 30_000

Columna = Tuple[str, int, str]   # (titulo, ancho en pixeles, ancla: "w", "e" o "center")


# ---------------------------------------------------------------------------
# Componentes
# ---------------------------------------------------------------------------

class TextoMono(ttk.Frame):
    """Texto monoespaciado con barras de desplazamiento; de solo lectura salvo que se pida."""

    def __init__(self, maestro, editable: bool = False, alto: int = 12, ajustar: bool = False) -> None:
        super().__init__(maestro)
        self.editable = editable
        self.texto = tk.Text(self, height=alto, wrap="word" if ajustar else "none", font=mono(10),
                             borderwidth=0, highlightthickness=0, undo=editable, padx=6, pady=4,
                             **COLORES_TEXTO)
        barra_y = ttk.Scrollbar(self, orient="vertical", command=self.texto.yview)
        barra_x = ttk.Scrollbar(self, orient="horizontal", command=self.texto.xview)
        self.texto.configure(yscrollcommand=barra_y.set, xscrollcommand=barra_x.set)
        self.texto.grid(row=0, column=0, sticky="nsew")
        barra_y.grid(row=0, column=1, sticky="ns")
        if not ajustar:
            barra_x.grid(row=1, column=0, sticky="ew")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        if not editable:
            self.texto.configure(state="disabled")

    def fijar(self, contenido: str) -> None:
        self.texto.configure(state="normal")
        self.texto.delete("1.0", "end")
        self.texto.insert("1.0", contenido)
        if not self.editable:
            self.texto.configure(state="disabled")

    def obtener(self) -> str:
        return self.texto.get("1.0", "end-1c")


class Tabla(ttk.Frame):
    """Treeview de solo lectura con encabezados y barras de desplazamiento."""

    def __init__(self, maestro, columnas: Sequence[Columna], alto: int = 10) -> None:
        super().__init__(maestro)
        ids = [f"c{i}" for i in range(len(columnas))]
        self.arbol = ttk.Treeview(self, columns=ids, show="headings", height=alto, selectmode="browse")
        for ident, (titulo, ancho, ancla) in zip(ids, columnas):
            self.arbol.heading(ident, text=titulo, anchor=ancla)
            self.arbol.column(ident, width=ancho, minwidth=40, anchor=ancla, stretch=True)
        barra_y = ttk.Scrollbar(self, orient="vertical", command=self.arbol.yview)
        barra_x = ttk.Scrollbar(self, orient="horizontal", command=self.arbol.xview)
        self.arbol.configure(yscrollcommand=barra_y.set, xscrollcommand=barra_x.set)
        self.arbol.grid(row=0, column=0, sticky="nsew")
        barra_y.grid(row=0, column=1, sticky="ns")
        barra_x.grid(row=1, column=0, sticky="ew")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)

    def fijar(self, filas: Sequence[Sequence[object]]) -> None:
        self.arbol.delete(*self.arbol.get_children())
        for fila in filas:
            self.arbol.insert("", "end", values=[str(celda) for celda in fila])

    def agregar(self, fila: Sequence[object]) -> None:
        item = self.arbol.insert("", "end", values=[str(celda) for celda in fila])
        self.arbol.see(item)
        self.arbol.selection_set(item)

    def filas(self) -> list:
        return [self.arbol.item(i, "values") for i in self.arbol.get_children()]


def _titulo(maestro, texto: str, ayuda: str = "") -> None:
    marco = ttk.Frame(maestro, style="Tarjeta.TFrame", padding=(10, 6))
    marco.pack(fill="x")
    ttk.Label(marco, text=texto, style="Titulo.TLabel").pack(anchor="w")
    if ayuda:
        ttk.Label(marco, text=ayuda, style="Tenue.TLabel", wraplength=1100, justify="left").pack(anchor="w")


def _seccion(maestro, texto: str) -> ttk.Frame:
    marco = ttk.Frame(maestro, padding=(0, 6, 0, 0))
    ttk.Label(marco, text=texto, style="TenueNoche.TLabel").pack(anchor="w")
    return marco


def _numerar(lineas: Sequence[str]) -> str:
    ancho = len(str(len(lineas)))
    return "\n".join(f"{i:>{ancho}}  {linea}" for i, linea in enumerate(lineas, 1))


def _no_disponible(resultado: ResultadoPipeline, etapa: str) -> str:
    """Mensaje de una vista cuya etapa no se ejecuto por un error anterior."""
    errores = "\n".join(e.texto() for e in resultado.errores)
    return f"No disponible: la compilacion se detuvo antes de la etapa {etapa}.\n\n{errores}"


# ---------------------------------------------------------------------------
# 1. Codigo fuente
# ---------------------------------------------------------------------------

class VistaFuente(ttk.Frame):
    """Editor del programa: se escribe aqui o se abre un .spl."""

    def __init__(self, maestro, al_compilar: Callable[[], None], al_abrir: Callable[[], None],
                 al_guardar: Callable[[], None], al_elegir_ejemplo: Callable[[str], None]) -> None:
        super().__init__(maestro, padding=8)
        _titulo(self, "Codigo fuente SPL",
                "Escriba el programa o abra un archivo .spl. 'Compilar' ejecuta toda la cadena: "
                "preprocesador, compilador (lexico, sintactico, semantico, generador), ensamblador "
                "y enlazador-cargador.")
        barra = ttk.Frame(self, padding=(0, 8))
        barra.pack(fill="x")
        ttk.Button(barra, text="Abrir .spl...", command=al_abrir).pack(side="left")
        ttk.Button(barra, text="Guardar como...", command=al_guardar).pack(side="left", padx=6)
        ttk.Label(barra, text="Ejemplo:", style="TenueNoche.TLabel").pack(side="left", padx=(12, 4))
        self.ejemplo = ttk.Combobox(barra, values=[n for n, _ in EJEMPLOS_FUENTE], state="readonly", width=32)
        self.ejemplo.pack(side="left")
        self.ejemplo.bind("<<ComboboxSelected>>", lambda _e: al_elegir_ejemplo(self.ejemplo.get()))
        ttk.Button(barra, text="Compilar  (Ctrl+Enter)", style="Primario.TButton",
                   command=al_compilar).pack(side="right")
        self.archivo = ttk.Label(barra, text="(sin archivo)", style="TenueNoche.TLabel")
        self.archivo.pack(side="right", padx=12)

        panel = ttk.PanedWindow(self, orient="vertical")
        panel.pack(fill="both", expand=True)
        self.editor = TextoMono(panel, editable=True, alto=24)
        panel.add(self.editor, weight=4)
        marco_errores = _seccion(panel, "Errores por etapa (linea del .pre y su origen en el fuente)")
        self.errores = TextoMono(marco_errores, alto=5, ajustar=True)
        self.errores.pack(fill="both", expand=True)
        panel.add(marco_errores, weight=1)

    def mostrar(self, resultado: ResultadoPipeline) -> None:
        if resultado.errores:
            self.errores.fijar("\n".join(e.texto() for e in resultado.errores))
        else:
            self.errores.fijar("Sin errores: el programa paso por todas las etapas.")


# ---------------------------------------------------------------------------
# 2. Preprocesador
# ---------------------------------------------------------------------------

class VistaPreprocesador(ttk.Frame):
    def __init__(self, maestro) -> None:
        super().__init__(maestro, padding=8)
        _titulo(self, "Salida del preprocesador (.pre)",
                "Texto que recibe el compilador: macros expandidas, #include insertados y comentarios "
                "retirados. Cada linea dice de que archivo y linea del fuente proviene.")
        panel = ttk.PanedWindow(self, orient="vertical")
        panel.pack(fill="both", expand=True, pady=(6, 0))
        self.lineas = Tabla(panel, [("Linea .pre", 80, "e"), ("Origen", 220, "w"), ("Texto", 760, "w")], alto=18)
        panel.add(self.lineas, weight=3)
        abajo = ttk.Frame(panel)
        izquierda = _seccion(abajo, "Macros definidas")
        izquierda.pack(side="left", fill="both", expand=True)
        self.macros = Tabla(izquierda, [("Nombre", 160, "w"), ("Parametros", 140, "w"), ("Cuerpo", 380, "w")], alto=5)
        self.macros.pack(fill="both", expand=True)
        derecha = _seccion(abajo, "Archivos incluidos")
        derecha.pack(side="left", fill="both", padx=(10, 0))
        self.incluidos = TextoMono(derecha, alto=5)
        self.incluidos.pack(fill="both", expand=True)
        panel.add(abajo, weight=1)

    def mostrar(self, resultado: ResultadoPipeline) -> None:
        self.lineas.fijar(resultado.lineas_pre)
        self.macros.fijar(resultado.macros)
        if resultado.compilacion.preprocesamiento is None:
            self.incluidos.fijar(_no_disponible(resultado, "preprocesador"))
        else:
            self.incluidos.fijar("\n".join(resultado.incluidos) or "(ninguno)")


# ---------------------------------------------------------------------------
# 3. Compilador: a. lexico  b. sintactico  c. semantico  d. ensamblador generado
# ---------------------------------------------------------------------------

class VistaCompilador(ttk.Frame):
    def __init__(self, maestro) -> None:
        super().__init__(maestro, padding=8)
        self.cuaderno = ttk.Notebook(self, style="Interno.TNotebook")
        self.cuaderno.pack(fill="both", expand=True)

        # a. Analizador lexico
        lexico = ttk.Frame(self.cuaderno, padding=6)
        _titulo(lexico, "a. Analizador lexico (ply.lex)",
                "Tokens que el lexer reconoce en el .pre: lexema, token, categoria y la expresion regular "
                "(patron) de la regla que lo produjo. Debajo, las tablas de simbolos que llena el lexer.")
        panel = ttk.PanedWindow(lexico, orient="vertical")
        panel.pack(fill="both", expand=True, pady=(6, 0))
        self.tokens = Tabla(panel, [("Linea", 50, "e"), ("Col", 40, "e"), ("Lexema", 130, "w"),
                                    ("Token", 150, "w"), ("Categoria", 170, "w"),
                                    ("Patron (regla)", 420, "w"), ("Origen", 170, "w")], alto=14)
        panel.add(self.tokens, weight=3)
        abajo = ttk.Frame(panel)
        self.tablas = TextoMono(abajo, alto=8)
        self.tablas.pack(side="left", fill="both", expand=True)
        self.errores_lexicos = TextoMono(abajo, alto=8, ajustar=True)
        self.errores_lexicos.pack(side="left", fill="both", padx=(8, 0))
        panel.add(abajo, weight=2)
        self.cuaderno.add(lexico, text="a. Lexico")

        # b. Analizador sintactico
        sintactico = ttk.Frame(self.cuaderno, padding=6)
        _titulo(sintactico, "b. Analizador sintactico (ply.yacc, LALR(1))",
                "Arbol de sintaxis abstracta que construye el parser, con la linea y la columna de cada "
                "nodo en el .pre.")
        self.arbol = TextoMono(sintactico, alto=24)
        self.arbol.pack(fill="both", expand=True, pady=(6, 0))
        self.errores_sintacticos = TextoMono(sintactico, alto=3, ajustar=True)
        self.errores_sintacticos.pack(fill="x", pady=(6, 0))
        self.cuaderno.add(sintactico, text="b. Sintactico")

        # c. Analizador semantico
        semantico = ttk.Frame(self.cuaderno, padding=6)
        _titulo(semantico, "c. Analizador semantico",
                "Tabla de simbolos por ambitos, layouts de TDA y direcciones relativas (globales relativas "
                "a DATOS, locales a BP). A la derecha, el arbol con el tipo que el semantico infirio en "
                "cada nodo, incluidas las coerciones int -> float que inserta.")
        panel = ttk.PanedWindow(semantico, orient="horizontal")
        panel.pack(fill="both", expand=True, pady=(6, 0))
        self.informe = TextoMono(panel, alto=24)
        panel.add(self.informe, weight=1)
        self.anotado = TextoMono(panel, alto=24)
        panel.add(self.anotado, weight=1)
        self.errores_semanticos = TextoMono(semantico, alto=3, ajustar=True)
        self.errores_semanticos.pack(fill="x", pady=(6, 0))
        self.cuaderno.add(semantico, text="c. Semantico")

        # d. Codigo ensamblador generado
        generado = ttk.Frame(self.cuaderno, padding=6)
        _titulo(generado, "d. Codigo ensamblador generado",
                "Salida del generador: el .asm de Enigma-64 que recibe el ensamblador. Las globales se "
                "direccionan con LA Rk, DATOS+n y la zona de datos se declara con .bss DATOS, n.")
        self.asm = TextoMono(generado, alto=26)
        self.asm.pack(fill="both", expand=True, pady=(6, 0))
        self.cuaderno.add(generado, text="d. Ensamblador generado")

    def mostrar(self, resultado: ResultadoPipeline) -> None:
        self.tokens.fijar([(t.linea, t.columna, t.lexema, t.token, t.categoria, t.patron, t.origen)
                           for t in resultado.tokens])
        self.tablas.fijar(resultado.tablas_simbolos or _no_disponible(resultado, "lexico"))
        self.errores_lexicos.fijar("\n".join(resultado.errores_lexicos) or "Sin errores lexicos.")

        def errores_de(etapa: str, vacio: str) -> str:
            return "\n".join(e.texto() for e in resultado.errores if e.etapa == etapa) or vacio

        self.arbol.fijar(resultado.arbol or _no_disponible(resultado, "sintactico"))
        self.errores_sintacticos.fijar(errores_de("sintactico", "Sin errores sintacticos."))
        self.informe.fijar(resultado.informe_semantico or _no_disponible(resultado, "semantico"))
        self.anotado.fijar(resultado.arbol_anotado)
        self.errores_semanticos.fijar(errores_de("semantico", "Sin errores semanticos."))
        if resultado.asm:
            self.asm.fijar(_numerar(resultado.asm.splitlines()))
        else:
            self.asm.fijar(_no_disponible(resultado, "generador"))


# ---------------------------------------------------------------------------
# 4. Ensamblador: codigo reubicable
# ---------------------------------------------------------------------------

class VistaEnsamblador(ttk.Frame):
    def __init__(self, maestro) -> None:
        super().__init__(maestro, padding=8)
        self.resultado: Optional[ResultadoPipeline] = None
        _titulo(self, "Ensamblador: codigo binario reubicable",
                "Cada linea del .asm junto al codigo que produjo, con su offset relativo al inicio de "
                ".text. Los campos que dependen de la direccion de carga quedan en cero y llevan una "
                "marca de reubicacion (ABS32, HI16, LO16) que el enlazador resuelve.")
        barra = ttk.Frame(self, padding=(0, 6))
        barra.pack(fill="x")
        ttk.Label(barra, text="Modulo objeto:", style="TenueNoche.TLabel").pack(side="left")
        self.modulo = ttk.Combobox(barra, state="readonly", width=16)
        self.modulo.pack(side="left", padx=6)
        self.modulo.bind("<<ComboboxSelected>>", lambda _e: self._mostrar_modulo())
        self.resumen = ttk.Label(barra, text="", style="TenueNoche.TLabel")
        self.resumen.pack(side="left", padx=12)

        panel = ttk.PanedWindow(self, orient="vertical")
        panel.pack(fill="both", expand=True)
        self.listado = Tabla(panel, [("Linea", 50, "e"), ("Fuente (.asm)", 230, "w"), ("Offset", 70, "e"),
                                     ("Codigo reubicable (bits)", 420, "w"), ("Campos", 420, "w"),
                                     ("Reubicacion", 320, "w")], alto=16)
        panel.add(self.listado, weight=3)
        marco = _seccion(panel, "Tablas del modulo objeto: secciones, simbolos (exportados, importados, "
                                "locales) y marcas de reubicacion")
        self.tablas = TextoMono(marco, alto=10)
        self.tablas.pack(fill="both", expand=True)
        panel.add(marco, weight=2)

    def mostrar(self, resultado: ResultadoPipeline) -> None:
        self.resultado = resultado
        nombres = [listado.nombre for listado in resultado.listados]
        self.modulo.configure(values=nombres)
        if nombres:
            self.modulo.set(nombres[0])
            self._mostrar_modulo()
        else:
            self.modulo.set("")
            self.resumen.configure(text="")
            self.listado.fijar([])
            self.tablas.fijar(_no_disponible(resultado, "ensamblador"))

    def _mostrar_modulo(self) -> None:
        listado = next(l for l in self.resultado.listados if l.nombre == self.modulo.get())
        modulo = listado.modulo
        self.resumen.configure(text=(
            f"{len(modulo.seccion('.text').contenido)} B de .text  ·  {len(modulo.reubicaciones)} marcas de "
            f"reubicacion  ·  importa: {', '.join(s.nombre for s in modulo.importaciones) or 'nada'}"
        ))
        self.listado.fijar([
            (f.numero_linea, f.fuente, "" if f.offset is None else f"0x{f.offset:04X}", f.bits, f.campos,
             "  |  ".join(f.marcas))
            for f in listado.filas
        ])
        self.tablas.fijar(listado.informe)


# ---------------------------------------------------------------------------
# 5. Enlazador-Cargador
# ---------------------------------------------------------------------------

class VistaEnlazador(ttk.Frame):
    def __init__(
        self,
        maestro,
        direccion: tk.StringVar,
        al_enlazar: Callable[[], None],
        al_ejecutar: Callable[[], None],
        al_paso: Optional[Callable[[], None]] = None,
        al_reiniciar: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(maestro, padding=8)
        _titulo(self, "Enlazador-Cargador: codigo binario absoluto",
                "El enlazador ubica los modulos en la direccion de carga elegida, resuelve los simbolos y "
                "aplica las reubicaciones; el cargador deposita la imagen absoluta en la RAM. Puede correr "
                "el programa completo o avanzar instruccion por instruccion (1 en 1).")
        barra = ttk.Frame(self, padding=(0, 6))
        barra.pack(fill="x")
        ttk.Label(barra, text="Direccion de carga:", style="TenueNoche.TLabel").pack(side="left")
        ttk.Entry(barra, textvariable=direccion, width=14).pack(side="left", padx=6)
        ttk.Button(barra, text="Enlazar y cargar", command=al_enlazar).pack(side="left")
        ttk.Button(barra, text="Ejecutar todo", style="Primario.TButton",
                   command=al_ejecutar).pack(side="left", padx=(6, 4))
        if al_paso is not None:
            ttk.Button(barra, text="Paso (1 instr.)", command=al_paso).pack(side="left", padx=4)
        if al_reiniciar is not None:
            ttk.Button(barra, text="Reiniciar CPU", command=al_reiniciar).pack(side="left", padx=4)
        self.con_fpu = tk.BooleanVar(value=False)
        ttk.Checkbutton(barra, text="Mostrar pasos internos (FPU/RT)", variable=self.con_fpu,
                        style="TCheckbutton").pack(side="left", padx=10)
        self.carga = ttk.Label(self, text="", style="TenueNoche.TLabel", font=mono(10))
        self.carga.pack(fill="x", pady=(0, 6))

        self.cuaderno = ttk.Notebook(self, style="Interno.TNotebook")
        self.cuaderno.pack(fill="both", expand=True)

        mapa = ttk.Frame(self.cuaderno, padding=6)
        panel = ttk.PanedWindow(mapa, orient="horizontal")
        panel.pack(fill="both", expand=True)
        izquierda = _seccion(panel, "Mapa de memoria: donde quedo cada seccion de cada modulo")
        self.mapa = Tabla(izquierda, [("Desde", 100, "w"), ("Hasta", 100, "w"), ("Bytes", 60, "e"),
                                      ("Perm", 50, "center"), ("Seccion", 70, "w"), ("Modulo", 90, "w")])
        self.mapa.pack(fill="both", expand=True)
        panel.add(izquierda, weight=3)
        derecha = _seccion(panel, "Tabla global de simbolos (ESTAB)")
        self.simbolos = Tabla(derecha, [("Simbolo", 150, "w"), ("Direccion", 100, "w"), ("Modulo", 90, "w")])
        self.simbolos.pack(fill="both", expand=True)
        panel.add(derecha, weight=2)
        self.cuaderno.add(mapa, text="Mapa y simbolos")

        reubicaciones = ttk.Frame(self.cuaderno, padding=6)
        self.reubicaciones = Tabla(reubicaciones, [
            ("Campo (P)", 100, "w"), ("Relativo a su seccion", 230, "w"), ("Tipo", 60, "center"),
            ("Simbolo", 140, "w"), ("Direccion (S)", 100, "w"), ("A", 50, "e"), ("Bits escritos", 330, "w")])
        self.reubicaciones.pack(fill="both", expand=True)
        self.cuaderno.add(reubicaciones, text="Reubicaciones aplicadas")

        imagen = ttk.Frame(self.cuaderno, padding=6)
        self.imagen = TextoMono(imagen, alto=24)
        self.imagen.pack(fill="both", expand=True)
        self.cuaderno.add(imagen, text="Imagen absoluta (bits)")

        memoria = ttk.Frame(self.cuaderno, padding=6)
        self.memoria = TextoMono(memoria, alto=24)
        self.memoria.pack(fill="both", expand=True)
        self.cuaderno.add(memoria, text="Memoria cargada (RAM)")

        ejecucion = ttk.Frame(self.cuaderno, padding=6)
        self.resumen_ejecucion = ttk.Label(ejecucion, text="Pulse 'Ejecutar' para correr el programa cargado.",
                                           style="TenueNoche.TLabel", font=mono(10))
        self.resumen_ejecucion.pack(fill="x")
        panel = ttk.PanedWindow(ejecucion, orient="vertical")
        panel.pack(fill="both", expand=True, pady=(6, 0))
        marco_globales = _seccion(panel, "Globales al terminar (leidas de la RAM)")
        self.globales = Tabla(marco_globales, [("Nombre", 160, "w"), ("Tipo", 80, "w"),
                                               ("Direccion", 110, "w"), ("Valor", 260, "w")], alto=4)
        self.globales.pack(fill="both", expand=True)
        panel.add(marco_globales, weight=1)
        marco_traza = _seccion(panel, "Traza paso a paso (registros despues de cada instruccion)")
        columnas = [("Paso", 60, "e"), ("PC", 100, "w"), ("Instruccion", 260, "w"), ("ZNCV", 50, "center")]
        columnas += [(r, 120 if r not in ("SP", "BP") else 100, "e") for r in ("R1", "R2", "R3", "R4", "R5", "SP", "BP")]
        self.traza = Tabla(marco_traza, columnas, alto=14)
        self.traza.pack(fill="both", expand=True)
        panel.add(marco_traza, weight=3)
        self.cuaderno.add(ejecucion, text="Ejecucion")

        terminal_tab = ttk.Frame(self.cuaderno, padding=6)
        ttk.Label(
            terminal_tab,
            text="Salida estandar del programa (sin registros ni banderas):",
            style="TenueNoche.TLabel",
        ).pack(anchor="w", pady=(0, 6))
        self.terminal = TextoMono(terminal_tab, alto=18, ajustar=True)
        self.terminal.pack(fill="both", expand=True)
        self.cuaderno.add(terminal_tab, text="Terminal (salida estandar)")

    def mostrar(self, resultado: ResultadoPipeline, carga: Optional[ResultadoCarga]) -> None:
        enlace = resultado.enlace
        self.globales.fijar([])
        self.traza.fijar([])
        self.terminal.fijar("")
        self.resumen_ejecucion.configure(text="Pulse 'Ejecutar todo' o 'Paso (1 instr.)' para correr el programa cargado.")
        if enlace is None:
            mensaje = _no_disponible(resultado, "enlazador")
            self.carga.configure(text="Sin imagen enlazada.")
            for tabla in (self.mapa, self.simbolos, self.reubicaciones):
                tabla.fijar([])
            self.imagen.fijar(mensaje)
            self.memoria.fijar(mensaje)
            return
        self.mapa.fijar(filas_mapa(enlace))
        self.simbolos.fijar(filas_simbolos(enlace))
        self.reubicaciones.fijar(filas_reubicaciones(enlace))
        self.imagen.fijar(enlace.formatear_binario_bits())
        if carga is not None:
            estado = "verificada byte a byte" if carga.verificada else "NO COINCIDE con la imagen"
            self.carga.configure(text=(
                f"Imagen en RAM: 0x{carga.base:08X} - 0x{carga.fin - 1:08X} ({carga.tamano} B), "
                f"entrada 0x{carga.entrada:08X}, DATOS en 0x{carga.direccion_datos:08X}; {estado}."
            ))
            self.memoria.fijar(carga.volcado_ram)

    def mostrar_ejecucion(self, ejecucion, *, seleccionar_pestana: bool = True) -> None:
        pasos = ejecucion.traza if self.con_fpu.get() else ejecucion.resumir_traza()
        ocultos = len(ejecucion.traza) - len(pasos)
        recortados = max(0, len(pasos) - MAX_FILAS_TRAZA)
        notas = []
        if ocultos:
            notas.append(f"{ocultos} pasos internos (FPU/RT) ocultos")
        if recortados:
            notas.append(f"se muestran los primeros {MAX_FILAS_TRAZA} pasos")
        self.resumen_ejecucion.configure(text=(
            f"R5 (RV) = 0x{ejecucion.r5_bits:016X} = {ejecucion.valor_retorno}   ·   "
            f"{ejecucion.instrucciones_ejecutadas} instrucciones, {ejecucion.ciclos} ciclos   ·   "
            f"{'detenida en HLT' if ejecucion.detenido else 'en ejecucion (paso a paso)'}"
            + (f"   ·   {'; '.join(notas)}" if notas else "")
        ))
        self.globales.fijar([(n, t, f"0x{d:08X}", v) for n, t, d, v in ejecucion.globales_en_ram])
        filas = []
        for paso in pasos[:MAX_FILAS_TRAZA]:
            banderas = "".join(b if paso.banderas.get(b) else "-" for b in ("Z", "N", "C", "V"))
            registros = [str(a_con_signo_64(paso.registros[r])) if r not in ("SP", "BP")
                         else f"0x{paso.registros[r]:08X}" for r in ("R1", "R2", "R3", "R4", "R5", "SP", "BP")]
            filas.append((paso.numero, f"0x{paso.pc:08X}", paso.instruccion, banderas, *registros))
        self.traza.fijar(filas)
        if filas:
            ultimo = self.traza.arbol.get_children()[-1]
            self.traza.arbol.see(ultimo)
            self.traza.arbol.selection_set(ultimo)
        self.terminal.fijar(ejecucion.salida_mmio)
        if seleccionar_pestana:
            self.cuaderno.select(4)

    def limpiar_ejecucion(self) -> None:
        self.globales.fijar([])
        self.traza.fijar([])
        self.terminal.fijar("")
        self.resumen_ejecucion.configure(
            text="CPU reiniciada. Pulse 'Paso (1 instr.)' o 'Ejecutar todo'."
        )


# ---------------------------------------------------------------------------
# 6 · Entorno de Ejecucion (RTE): Pila, Monticulo, GC tricolor y MMIO
# ---------------------------------------------------------------------------

_COLORES_GC_CANVAS = {
    "libre": "#2B3242",
    "blanco": "#E6E9F0",
    "gris": "#8B95A8",
    "negro": "#141824",
}


class GraficoPila(tk.Canvas):
    """Pila descendente y destinos reales de los enlaces, en un solo lienzo."""

    def __init__(self, maestro, elegir_bp: Callable[[int], None]) -> None:
        super().__init__(maestro, bg=PALETA["abismo"], highlightthickness=0, height=180, width=300)
        self.foto: Optional[FotoPila] = None
        self.seleccion: Optional[int] = None
        self.elegir_bp = elegir_bp
        self.compacta = tk.BooleanVar(master=self, value=False)
        self.compacta.trace_add("write", lambda *_: self._dibujar())
        self.bind("<Configure>", self._dibujar)
        self.bind("<MouseWheel>", lambda e: self.yview_scroll(-1 if e.delta > 0 else 1, "units"))
        self.bind("<Button-1>", self._clic)

    def _clic(self, _evento) -> None:
        for tag in self.gettags("current"):
            if tag.startswith("bp_"):
                self.elegir_bp(int(tag[3:]))
                break

    def mostrar(self, foto: Optional[FotoPila], seleccion: Optional[int]) -> None:
        self.foto, self.seleccion = foto, seleccion
        self._dibujar()

    def _texto(self, x, y, texto, color="texto", ancla="w", fuente=None, tag="") -> None:
        self.create_text(x, y, text=texto, fill=PALETA[color], anchor=ancla,
                         font=fuente or mono(9), tags=tag)

    def _flecha(self, color, *puntos) -> None:
        self.create_line(*puntos, fill=PALETA[color], width=2, arrow=tk.LAST,
                         arrowshape=(8, 10, 4), joinstyle=tk.ROUND, tags=color)

    def _detalle(self, m: MarcoPila, x: int, y: int, borde: int, alto: int) -> int:
        """Desplazamientos del contrato SPL. Cada fila representa un campo o una región."""
        filas = [
            ("BP + 24", "Argumentos extra", f"{m.adicionales} B", "texto"),
            ("BP + 16", "Display previo" if self.foto.display else "Enlace de acceso",
             f"0x{m.enlace_acceso:08X}", "ok"),
            ("BP + 8", "Retorno", f"0x{m.dir_retorno:08X}", "texto"),
            ("BP + 0", "Enlace de control", f"0x{m.enlace_control:08X}", "cian"),
            ("BP − 8" if m.locales + m.respaldo else "—", "Locales y respaldo", f"{m.locales} + {m.respaldo} B", "texto"),
        ]
        if m is self.foto.cima:
            extra = m.bp - m.locales - m.respaldo - self.foto.sp
            filas.append(("SP", "Temporales y llamadas", f"{extra} B", "ambar"))
        for offset, campo, valor, color in filas:
            centro = y + alto // 2
            self.create_rectangle(x, y, borde, y + alto, fill=PALETA["noche"], outline=PALETA["borde"])
            self._texto(x + 12, centro, offset, color)
            self._texto(x + 100, centro, campo, color, fuente=sans(9))
            self._texto(borde - 12, centro, valor, color, "e")
            if m is self.foto.cima and offset in ("BP + 0", "SP"):
                self._puntero(offset[:2], x, centro, color)
            y += alto
        return y

    def _puntero(self, texto, x, y, color) -> None:
        self._texto(10, y, texto, color, fuente=mono(10, True))
        self._flecha(color, 36, y, x - 4, y)

    def _dibujar(self, _evento=None) -> None:
        self.delete("all")
        ancho, alto = self.winfo_width(), self.winfo_height()
        if ancho < 2:
            return
        if not self.foto or not self.foto.cima:
            self.configure(scrollregion=(0, 0, ancho, alto))
            mensaje = "Sin marcos activos en este paso." if self.foto else "Aquí aparecerán los marcos de cada llamada."
            self._texto(ancho // 2, alto // 2, mensaje, "texto_tenue", "center", sans(11))
            return

        marcos = list(self.foto.marcos())
        indices = {m.bp: i for i, m in enumerate(marcos)}
        niveles = {bp: nivel for nivel, bp in self.foto.display if bp}
        x, borde, derecha = 78, int(ancho * .52), int(ancho * .65)
        fila = max(20, round(self.winfo_fpixels("13p")))
        compacta = self.compacta.get()
        cabecera = 28 if compacta else 42
        detalle = 0 if compacta else 6 * fila
        espacio = (alto - cabecera - detalle - 20) // len(marcos)
        paso = max(fila + (5 if compacta else 10), min(51, espacio))
        self._texto(x, cabecera // 2, "PILA DE CONTROL  ↓", "texto", fuente=sans(10, True))
        self._texto(borde, cabecera // 2, "BP y control", "cian", "e", sans(9, True))
        titulo = "DISPLAY  ·  Nivel y marco" if self.foto.display else "Acceso  ·  Display inactivo"
        self._texto(derecha, cabecera // 2, titulo, "ok", fuente=sans(10, True))
        y = cabecera
        posiciones = {}
        foco = 0
        for m in reversed(marcos):
            activo, elegido = m is self.foto.cima, m.bp == self.seleccion
            tag = f"bp_{m.bp}"
            centro = y + (paso - 6) // 2
            posiciones[m.bp] = centro
            color = "ambar" if activo else "cian" if elegido else "texto"
            self.create_rectangle(x, y, borde, y + paso - 6,
                                  fill=PALETA["seleccion" if elegido else "elevado"],
                                  outline=PALETA[color if activo or elegido else "borde"], tags=tag)
            self._texto(x + 12, centro, f"#{indices[m.bp]}", color, tag=tag)
            nombre = m.funcion if len(m.funcion) <= 19 else m.funcion[:18] + "…"
            self._texto(x + 64, centro, nombre, color, fuente=mono(10, True), tag=tag)
            self._texto(borde - 12, centro, f"0x{m.bp:08X}", color, "e", tag=tag)
            if activo and (compacta or not elegido):
                self._puntero("BP", x, centro, "cian")
                self._puntero("SP", x, y + paso + 6, "ambar")
            if m.enlace_control in posiciones:
                self._flecha("cian", x - 2, centro - 7, x - 16, centro - 7,
                             x - 16, posiciones[m.enlace_control] + 6, x - 2, posiciones[m.enlace_control] + 6)
            y += paso
            if elegido:
                foco = y - paso
                if not compacta:
                    y = self._detalle(m, x, y - 6, borde, fila) + 6

        for m in marcos:
            centro = posiciones[m.bp]
            tag = f"bp_{m.bp}"
            if self.foto.display:
                if m.bp not in niveles:
                    continue
                etiqueta = f"D[{niveles[m.bp]}]"
                self._flecha("ok", derecha - 3, centro, borde + 3, centro)
            else:
                if m.enlace_acceso not in posiciones:
                    continue
                destino = posiciones[m.enlace_acceso]
                canal = borde + 16 + min(7, m.nivel) * 10
                self._flecha("ok", borde + 3, centro + 5, canal, centro + 5,
                             canal, destino - 5, borde + 3, destino - 5)
                etiqueta = f"#{indices[m.bp]} →"
            objetivo = m if self.foto.display else marcos[indices[m.enlace_acceso]]
            radio = min(13, (paso - 4) // 2)
            self.create_rectangle(derecha, centro - radio, ancho - 14, centro + radio,
                                  fill=PALETA["elevado"], outline=PALETA["ok" if self.seleccion == m.bp else "borde"],
                                  tags=tag)
            self._texto(derecha + 9, centro, etiqueta, "ok", tag=tag)
            nombre = objetivo.funcion
            limite = max(6, (ancho - derecha - 207) // 9)
            self._texto(derecha + 71, centro, nombre if len(nombre) <= limite else nombre[:limite-1]+"…",
                        fuente=mono(9, True), tag=tag)
            self._texto(ancho - 26, centro, f"0x{objetivo.bp:08X}", "ok", "e", tag=tag)
        total = max(alto, y + (18 if compacta or self.foto.cima.bp != self.seleccion else 8))
        self.configure(scrollregion=(0, 0, ancho, total), yscrollincrement=4)
        self.yview_moveto(max(0, foco - max(0, alto - detalle - paso - 18)) / total)


class VistaRTE(ttk.Frame):
    """Panel del Entorno de Ejecucion: pila con enlaces, monticulo tricolor y MMIO."""

    def __init__(
        self,
        maestro,
        modo_acceso: tk.StringVar,
        politica_heap: tk.StringVar,
        al_ejecutar_rte: Callable[[], None],
    ) -> None:
        super().__init__(maestro, padding=10)
        self.modo_acceso = modo_acceso
        self.politica_heap = politica_heap
        self._ultimo_resumen: Optional[ResumenRTE] = None
        self._compilado = None
        self._historial: Tuple[FotoPila, ...] = ()
        self._indice = self._maximo = 0
        self._marcos = []
        self._seleccion = None

        barra = ttk.Frame(self)
        barra.pack(fill="x", pady=(0, 6))
        for titulo, variable, opciones in (
            ("Acceso", modo_acceso, ("enlaces", "display")),
            ("Montículo", politica_heap, ("first-fit", "best-fit")),
        ):
            ttk.Label(barra, text=titulo).pack(side="left", padx=(0, 6))
            ttk.Combobox(barra, textvariable=variable, values=opciones,
                         state="readonly", width=10).pack(side="left", padx=(0, 16))
            variable.trace_add("write", self._avisar_configuracion)
        self.ejecutar = ttk.Button(barra, text="Ejecutar el ambiente", style="Primario.TButton",
                                   command=al_ejecutar_rte)
        self.ejecutar.pack(side="right")
        self.programa = ttk.Label(barra, text="", style="TenueNoche.TLabel")
        self.programa.pack(side="left", fill="x", expand=True)

        self.resumen = ttk.Label(self, style="TenueNoche.TLabel")
        self.resumen.pack(fill="x", pady=(0, 6))
        self.cuaderno = ttk.Notebook(self)
        self.cuaderno.pack(fill="both", expand=True)

        tab_pila = ttk.Frame(self.cuaderno, padding=6)
        self.cuaderno.add(tab_pila, text="Pila y enlaces")
        navegacion = ttk.Frame(tab_pila)
        navegacion.pack(fill="x")
        self.botones = []
        for texto, accion in (
            ("Inicio", lambda: self.ir_a(0)),
            ("◀ Anterior", lambda: self.ir_a(self._indice - 1)),
            ("Siguiente ▶", lambda: self.ir_a(self._indice + 1)),
            ("Máxima profundidad", lambda: self.ir_a(self._maximo)),
            ("Final", lambda: self.ir_a(len(self._historial) - 1)),
        ):
            boton = ttk.Button(navegacion, text=texto, command=accion, state="disabled", width=-1)
            boton.pack(side="left", padx=(0, 5))
            self.botones.append(boton)
        self.evento = ttk.Label(navegacion, style="Dato.TLabel", anchor="e")
        self.evento.pack(side="right", fill="x", expand=True)
        indicadores = ttk.Frame(tab_pila)
        indicadores.pack(fill="x", pady=4)
        self.resumen_pila = ttk.Label(indicadores, style="TenueNoche.TLabel")
        self.resumen_pila.pack(side="left")

        tablas = ttk.Frame(tab_pila)
        tablas.pack(fill="x", pady=(0, 6))
        tablas.columnconfigure(0, weight=2, uniform="tablas")
        tablas.columnconfigure(1, weight=1, uniform="tablas")
        self.tabla_pila = Tabla(tablas, (
            ("#", 40, "center"), ("Función", 90, "w"), ("BP", 90, "center"),
            ("Control [BP+0]", 106, "center"), ("Retorno [BP+8]", 110, "center"),
            ("Acceso [BP+16]", 136, "center"),
        ), alto=4)
        self.tabla_pila.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self.tabla_display = Tabla(tablas, (
            ("Nivel", 60, "center"), ("Función", 102, "w"), ("DISPLAY[nivel] (BP)", 142, "center"),
        ), alto=4)
        self.tabla_display.grid(row=0, column=1, sticky="ew")
        self.tabla_pila.arbol.bind("<<TreeviewSelect>>", self._seleccionar_marco)
        self.tabla_display.arbol.bind("<<TreeviewSelect>>", self._seleccionar_display)

        dibujo = ttk.Frame(tab_pila)
        dibujo.pack(fill="both", expand=True)
        self.canvas_pila = GraficoPila(dibujo, self._elegir_bp)
        ttk.Checkbutton(indicadores, text="Vista compacta",
                        variable=self.canvas_pila.compacta).pack(side="right")
        barra_y = ttk.Scrollbar(dibujo, orient="vertical", command=self.canvas_pila.yview)
        self.canvas_pila.configure(yscrollcommand=barra_y.set)
        barra_y.pack(side="right", fill="y")
        self.canvas_pila.pack(fill="both", expand=True)

        # Subpestana 2: Monticulo y GC tricolor
        tab_heap = ttk.Frame(self.cuaderno, padding=6)
        self.resumen_heap = ttk.Label(tab_heap, text="Monticulo inactivo o sin ejecucion.", style="Tenue.TLabel")
        self.resumen_heap.pack(fill="x", pady=(0, 6))
        self.canvas_heap = tk.Canvas(
            tab_heap, height=44, bg=PALETA["noche"], highlightthickness=1,
            highlightbackground=PALETA["borde"],
        )
        self.canvas_heap.pack(fill="x", pady=(0, 6))
        self.canvas_heap.bind("<Configure>", lambda _e: self._dibujar_heap())
        self.leyenda_heap = ttk.Label(
            tab_heap,
            text="Leyenda GC tricolor:  [Libre] gris oscuro  ·  [Blanco] claro  ·  [Gris] intermedio  ·  [Negro] oscuro con borde ambar",
            style="Tenue.TLabel",
        )
        self.leyenda_heap.pack(fill="x", pady=(0, 6))
        self.tabla_heap = Tabla(
            tab_heap,
            (
                ("Cabecera", 110, "e"),
                ("Payload", 110, "e"),
                ("Tamano (B)", 96, "e"),
                ("Estado", 90, "center"),
                ("Color GC", 90, "center"),
                ("Liberado", 84, "center"),
                ("Pie", 80, "center"),
            ),
            alto=12,
        )
        self.tabla_heap.pack(fill="both", expand=True)
        self.cuaderno.add(tab_heap, text="Monticulo y GC tricolor")

        # Subpestana 3: Pantalla MMIO (0xFF001010)
        tab_mmio = ttk.Frame(self.cuaderno, padding=6)
        ttk.Label(
            tab_mmio,
            text="Salida capturada del puerto de pantalla MMIO (0xFF001010) y diagnosticos RT_ERROR:",
            style="Tenue.TLabel",
        ).pack(fill="x", pady=(0, 6))
        self.consola_mmio = TextoMono(tab_mmio, alto=12, ajustar=True)
        self.consola_mmio.pack(fill="both", expand=True)
        self.cuaderno.add(tab_mmio, text="Consola MMIO (0xFF001010)")

    def limpiar(self, mensaje: str) -> None:
        self._ultimo_resumen = self._compilado = self._seleccion = None
        self._historial = ()
        self._marcos = []
        self._indice = self._maximo = 0
        self.programa.configure(text="")
        self.resumen.configure(text=mensaje)
        self.resumen_pila.configure(text="Sin ejecución.")
        self.evento.configure(text="")
        for boton in self.botones:
            boton.state(["disabled"])
        for tabla in (self.tabla_pila, self.tabla_display, self.tabla_heap):
            tabla.fijar([])
        self.canvas_pila.mostrar(None, None)
        self.resumen_heap.configure(text="Montículo sin ejecución.")
        self.consola_mmio.fijar("(sin ejecución)")
        self._dibujar_heap()

    def _avisar_configuracion(self, *_args) -> None:
        if self._compilado is not None:
            nombre, acceso, politica = self._compilado
            pendiente = (acceso, politica) != (self.modo_acceso.get(), self.politica_heap.get())
            self.programa.configure(text="Cambio pendiente · Recompile con Ctrl+Enter" if pendiente else nombre,
                                    foreground=PALETA["ambar" if pendiente else "texto_tenue"])

    def mostrar_compilacion(self, resultado: ResultadoPipeline) -> None:
        if not resultado.ok:
            self.limpiar("Corrija los errores en Código fuente antes de ejecutar.")
            return
        self.limpiar("Programa cargado. Pulse «Ejecutar el ambiente» o use F10 para avanzar una instrucción.")
        self._compilado = (resultado.nombre, resultado.modo_acceso, resultado.politica_heap)
        self._avisar_configuracion()

    def _seleccionar_marco(self, _evento) -> None:
        arbol = self.tabla_pila.arbol
        if arbol.selection():
            marco = self._marcos[arbol.index(arbol.selection()[0])]
            if self._seleccion != marco.bp:
                self._seleccion = marco.bp
                self.canvas_pila.mostrar(self._historial[self._indice], marco.bp)

    def _seleccionar_display(self, _evento) -> None:
        arbol = self.tabla_display.arbol
        if arbol.selection() and self._historial:
            entradas = self._historial[self._indice].display
            if entradas:
                self._elegir_bp(entradas[arbol.index(arbol.selection()[0])][1])

    def _elegir_bp(self, bp: int) -> None:
        arbol = self.tabla_pila.arbol
        for item, marco in zip(arbol.get_children(), self._marcos):
            if marco.bp == bp:
                arbol.selection_set(item)
                arbol.see(item)
                break

    def ir_a(self, indice: int) -> None:
        """Navega por eventos guardados sin volver a ejecutar la CPU."""
        if not 0 <= indice < len(self._historial):
            return
        self._indice = indice
        foto = self._historial[indice]
        fin = len(self._historial) - 1
        for boton, destino in zip(self.botones, (0, 0, fin, self._maximo, fin)):
            boton.state(["disabled" if indice == destino else "!disabled"])
        self.evento.configure(text=f"Instrucción {foto.paso} / {self._ultimo_resumen.instrucciones}  ·  {foto.evento}")
        self.resumen_pila.configure(text=(
            f"Evento {indice + 1} de {fin + 1}     ·     SP  0x{foto.sp:08X}     ·     BP  0x{foto.bp:08X}"
            f"     ·     {foto.profundidad} marcos     ·     SP mínimo observado  0x{self._ultimo_resumen.sp_minimo:08X}"
        ))
        self._marcos = list(foto.marcos())
        nombres = {m.bp: m.funcion for m in self._marcos}
        self.tabla_pila.arbol.heading("c5", text="D previo [BP+16]" if foto.display else "Acceso [BP+16]")
        self.tabla_pila.fijar([
            (i, m.funcion, f"0x{m.bp:08X}", f"0x{m.enlace_control:08X}",
             f"0x{m.dir_retorno:08X}", f"0x{m.enlace_acceso:08X}")
            for i, m in enumerate(self._marcos)
        ])
        self.tabla_display.fijar([
            (nivel, nombres.get(bp, "—"), f"0x{bp:08X}" if bp else "—")
            for nivel, bp in foto.display
        ] or [("—", "Inactivo", "Modo enlaces")])
        self._seleccion = foto.cima.bp if foto.cima else None
        if self._seleccion:
            self._elegir_bp(self._seleccion)
        self.canvas_pila.mostrar(foto, self._seleccion)

    def mostrar_rte(self, resumen: ResumenRTE, *, paso_a_paso: bool = False) -> None:
        self._ultimo_resumen = resumen
        colores = resumen.conteo_colores
        inv_txt = "OK" if not resumen.invariantes_heap else f"{len(resumen.invariantes_heap)} anomalías"
        self.resumen.configure(text=(
            f"CPU · {resumen.instrucciones} instrucciones / {resumen.ciclos} ciclos     ·     "
            f"Acceso {resumen.modo_acceso}     ·     Montículo {resumen.politica_heap}     ·     "
            f"GC[B:{colores['blanco']} G:{colores['gris']} N:{colores['negro']} L:{colores['libre']}]"
        ))
        self._historial = resumen.historial
        if self._historial:
            # A igual profundidad, preferir el prólogo que ya publicó su BP en DISPLAY.
            def prioridad(i):
                foto = self._historial[i]
                publicado = foto.cima is not None and (foto.cima.nivel, foto.bp) in foto.display
                return foto.profundidad, publicado

            self._maximo = max(range(len(self._historial)), key=prioridad)
            self.ir_a(len(self._historial) - 1 if paso_a_paso else self._maximo)

        if resumen.heap_activo:
            est = resumen.estado_heap
            self.resumen_heap.configure(text=(
                f"Rango 0x{est['base']:08X} - 0x{est['fin']:08X} ({est['fin'] - est['base']} B)  ·  "
                f"Bloques: {len(resumen.bloques_heap)}  ·  "
                f"Colecciones GC: {est.get('n_gc', 0)}  ·  Invariantes: {inv_txt}"
            ))
        else:
            self.resumen_heap.configure(text="Este programa no inicializo el monticulo dinamico (sin new/delete).")

        self.tabla_heap.fijar([
            (
                f"0x{b.hdr:08X}",
                f"0x{b.ptr:08X}",
                b.tamano,
                "ocupado" if b.ocupado else "libre",
                b.nombre_color if b.ocupado else "-",
                "si" if b.liberado else "no",
                "ok" if b.pie_consistente else "corrupto",
            )
            for b in resumen.bloques_heap
        ])
        self._dibujar_heap()

        if resumen.salida_mmio:
            self.consola_mmio.fijar(resumen.salida_mmio)
        else:
            self.consola_mmio.fijar("(sin mensajes emitidos por el puerto MMIO 0xFF001010)")

    def _dibujar_heap(self) -> None:
        self.canvas_heap.delete("all")
        ancho = max(self.canvas_heap.winfo_width(), 320)
        alto = max(self.canvas_heap.winfo_height(), 44)
        resumen = self._ultimo_resumen
        if resumen is None or not resumen.heap_activo or not resumen.bloques_heap:
            self.canvas_heap.create_text(
                ancho // 2, alto // 2, text="Sin bloques en el monticulo",
                fill=PALETA["texto_debil"], font=mono(9),
            )
            return
        total = max(1, sum(b.tamano for b in resumen.bloques_heap))
        x = 2.0
        usable = max(1.0, float(ancho - 4))
        for b in resumen.bloques_heap:
            w = max(2.0, usable * (b.tamano / total))
            clave = b.nombre_color if b.ocupado else "libre"
            relleno = _COLORES_GC_CANVAS.get(clave, PALETA["noche"])
            borde = PALETA["ambar"] if clave == "negro" else PALETA["borde"]
            self.canvas_heap.create_rectangle(x, 4, min(ancho - 2, x + w), alto - 4,
                                              fill=relleno, outline=borde, width=1)
            x += w


__all__ = [
    "Tabla",
    "TextoMono",
    "VistaCompilador",
    "VistaEnlazador",
    "VistaEnsamblador",
    "VistaFuente",
    "VistaPreprocesador",
    "VistaRTE",
]
