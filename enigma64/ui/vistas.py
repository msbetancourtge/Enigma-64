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
    EJEMPLOS,
    ResultadoCarga,
    ResultadoPipeline,
    filas_mapa,
    filas_reubicaciones,
    filas_simbolos,
)
from spl.compilador.generador import a_con_signo_64

from .tema import COLORES_TEXTO, mono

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
        self.ejemplo = ttk.Combobox(barra, values=[n for n, _ in EJEMPLOS], state="readonly", width=30)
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
    def __init__(self, maestro, direccion: tk.StringVar, al_enlazar: Callable[[], None],
                 al_ejecutar: Callable[[], None]) -> None:
        super().__init__(maestro, padding=8)
        _titulo(self, "Enlazador-Cargador: codigo binario absoluto",
                "El enlazador ubica los modulos en la direccion de carga elegida, resuelve los simbolos y "
                "aplica las reubicaciones; el cargador deposita la imagen absoluta en la RAM. Cambie la "
                "direccion y pulse 'Enlazar y cargar' para ver el mismo programa en otra posicion.")
        barra = ttk.Frame(self, padding=(0, 6))
        barra.pack(fill="x")
        ttk.Label(barra, text="Direccion de carga:", style="TenueNoche.TLabel").pack(side="left")
        ttk.Entry(barra, textvariable=direccion, width=14).pack(side="left", padx=6)
        ttk.Button(barra, text="Enlazar y cargar", command=al_enlazar).pack(side="left")
        ttk.Button(barra, text="Ejecutar (traza paso a paso)", style="Primario.TButton",
                   command=al_ejecutar).pack(side="left", padx=6)
        self.con_fpu = tk.BooleanVar(value=False)
        ttk.Checkbutton(barra, text="Mostrar los pasos dentro de la FPU", variable=self.con_fpu,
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

    def mostrar(self, resultado: ResultadoPipeline, carga: Optional[ResultadoCarga]) -> None:
        enlace = resultado.enlace
        self.globales.fijar([])
        self.traza.fijar([])
        self.resumen_ejecucion.configure(text="Pulse 'Ejecutar' para correr el programa cargado.")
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

    def mostrar_ejecucion(self, ejecucion) -> None:
        pasos = ejecucion.traza if self.con_fpu.get() else ejecucion.resumir_traza()
        ocultos = len(ejecucion.traza) - len(pasos)
        recortados = max(0, len(pasos) - MAX_FILAS_TRAZA)
        notas = []
        if ocultos:
            notas.append(f"{ocultos} pasos dentro de la FPU ocultos")
        if recortados:
            notas.append(f"se muestran los primeros {MAX_FILAS_TRAZA} pasos")
        self.resumen_ejecucion.configure(text=(
            f"R5 (RV) = 0x{ejecucion.r5_bits:016X} = {ejecucion.valor_retorno}   ·   "
            f"{ejecucion.instrucciones_ejecutadas} instrucciones, {ejecucion.ciclos} ciclos   ·   "
            f"{'detenida en HLT' if ejecucion.detenido else 'sin HLT'}"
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
        self.cuaderno.select(4)


__all__ = [
    "Tabla",
    "TextoMono",
    "VistaCompilador",
    "VistaEnlazador",
    "VistaEnsamblador",
    "VistaFuente",
    "VistaPreprocesador",
]
