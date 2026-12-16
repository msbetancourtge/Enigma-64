"""
Ventana principal del SPL de Enigma-64.

Una pestana por etapa de la cadena, en el orden en que la recorre un programa:

    1. Codigo fuente        se escribe o se abre el programa .spl
    2. Preprocesador        el .pre: macros, #include y origen de cada linea
    3. Compilador           a. lexico  b. sintactico  c. semantico  d. ensamblador generado
    4. Ensamblador          codigo binario reubicable, mapeado al .asm
    5. Enlazador-Cargador   codigo binario absoluto, su lugar en memoria y la ejecucion

La ventana solo coordina: compila con servicio.py y entrega el resultado a cada
vista. El codigo binario se muestra en texto; no se escribe ningun archivo binario.
"""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import List, Optional

from . import servicio
from .tema import COMPUTADOR, EMPRESA, MARGEN, PALETA, aplicar_tema, mono, sans
from .vistas import (
    VistaCompilador,
    VistaEnlazador,
    VistaEnsamblador,
    VistaFuente,
    VistaPreprocesador,
    VistaRTE,
)

#: Pestanas en orden: (atributo de la vista, texto de la pestana).
PESTANAS = (
    ("fuente", "1 · Codigo fuente"),
    ("preprocesador", "2 · Preprocesador"),
    ("compilador", "3 · Compilador"),
    ("ensamblador", "4 · Ensamblador"),
    ("enlazador", "5 · Enlazador-Cargador"),
    ("rte", "6 · Entorno de Ejecucion"),
)

_COLOR_ESTADO = {"ok": PALETA["ok"], "error": PALETA["fallo"], "pendiente": PALETA["texto_debil"]}
_MARCA_ESTADO = {"ok": "✓", "error": "✗", "pendiente": "·"}


class VentanaEnigma(tk.Tk):
    """Ventana del SPL: cinco pestanas, una por etapa."""

    def __init__(self) -> None:
        super().__init__()
        aplicar_tema(self)
        self.title(f"{COMPUTADOR}  ·  SPL  ·  {EMPRESA}")
        self.configure(bg=PALETA["abismo"])
        self._ajustar_a_la_pantalla()

        self.ruta: Optional[Path] = None
        self.resultado: Optional[servicio.ResultadoPipeline] = None
        self.sesion_cpu: Optional[servicio.SesionCPU] = None
        self.direccion = tk.StringVar(value=f"0x{servicio.DIRECCION_BASE_CODIGO:08X}")
        self.modo_acceso = tk.StringVar(value="enlaces")
        self.politica_heap = tk.StringVar(value="first-fit")
        self.tam_heap = tk.StringVar(value="16384")
        self.bibliotecas: List[Path] = []   # .tobj que definen las funciones 'extern'

        self._construir_cabecera()
        self.cuaderno = ttk.Notebook(self)
        self.cuaderno.pack(fill="both", expand=True, padx=MARGEN, pady=(0, MARGEN // 2))
        self.fuente = VistaFuente(self.cuaderno, self.compilar, self.abrir, self.guardar, self.elegir_ejemplo,
                                  al_compilar_modulo=self.compilar_modulo,
                                  al_elegir_bibliotecas=self.elegir_bibliotecas)
        self.preprocesador = VistaPreprocesador(self.cuaderno)
        self.compilador = VistaCompilador(self.cuaderno)
        self.ensamblador = VistaEnsamblador(self.cuaderno)
        self.enlazador = VistaEnlazador(
            self.cuaderno,
            self.direccion,
            self.enlazar_y_cargar,
            self.ejecutar,
            al_paso=self.ejecutar_paso,
            al_reiniciar=self.reiniciar_cpu,
        )
        self.rte = VistaRTE(
            self.cuaderno,
            self.modo_acceso,
            self.politica_heap,
            self.tam_heap,
            self.compilar_y_ejecutar_rte,
            self.elegir_escenario_rte,
        )
        for atributo, texto in PESTANAS:
            self.cuaderno.add(getattr(self, atributo), text=texto)
        self.cuaderno.hide(self.rte)
        self._construir_barra_estado()

        self.bind_all("<Control-Return>", lambda _e: self.compilar())
        self.bind_all("<Command-Return>", lambda _e: self.compilar())
        self.bind_all("<F10>", lambda _e: self.ejecutar_paso())
        if servicio.EJEMPLOS:
            self.elegir_ejemplo(servicio.EJEMPLOS[0][0])

    # -- construccion -------------------------------------------------------

    def _ajustar_a_la_pantalla(self) -> None:
        ancho_pantalla, alto_pantalla = self.winfo_screenwidth(), self.winfo_screenheight()
        ancho = min(1500, ancho_pantalla - 40)
        alto = min(940, alto_pantalla - 80)
        self.geometry(f"{ancho}x{alto}+{max(0, (ancho_pantalla - ancho) // 2)}+{max(0, (alto_pantalla - alto) // 3)}")
        self.minsize(min(1024, ancho), min(640, alto))

    def _construir_cabecera(self) -> None:
        barra = tk.Frame(self, bg=PALETA["abismo"])
        barra.pack(fill="x", padx=MARGEN + 2, pady=(8, 6))
        tk.Label(barra, text=f"{COMPUTADOR}  ·  SPL", bg=PALETA["abismo"], fg=PALETA["texto"],
                 font=sans(16, True)).pack(side="left")
        tk.Label(barra, text="Preprocesador → Compilador → Ensamblador → Enlazador-Cargador → CPU",
                 bg=PALETA["abismo"], fg=PALETA["ambar"], font=sans(9)).pack(side="left", padx=16)

    def _construir_barra_estado(self) -> None:
        tk.Frame(self, bg=PALETA["borde"], height=1).pack(fill="x")
        barra = tk.Frame(self, bg=PALETA["abismo"])
        barra.pack(fill="x", padx=MARGEN + 2, pady=5)
        self.etapas = {}
        for clave, nombre in servicio.ETAPAS:
            etiqueta = tk.Label(barra, text=f"· {nombre}", bg=PALETA["abismo"], fg=PALETA["texto_debil"],
                                font=mono(9))
            etiqueta.pack(side="left", padx=(0, 12))
            self.etapas[clave] = (etiqueta, nombre)
        self.estado = tk.Label(barra, text="Listo.", bg=PALETA["abismo"], fg=PALETA["texto_tenue"],
                               font=mono(9), anchor="e")
        self.estado.pack(side="right", fill="x", expand=True)

    # -- acciones -----------------------------------------------------------

    def elegir_ejemplo(self, nombre: str) -> None:
        ruta = dict(servicio.EJEMPLOS)[nombre]
        self._cargar_archivo(ruta)
        self.fuente.ejemplo.set(nombre)

    def elegir_escenario_rte(self, nombre: str) -> None:
        escenarios = dict(servicio.ejemplos_rte())
        if nombre in escenarios:
            self._cargar_archivo(escenarios[nombre])
            self.fuente.ejemplo.set("")
            self.rte.escenario.set(nombre)

    def abrir(self) -> None:
        ruta = filedialog.askopenfilename(
            title="Abrir programa SPL", filetypes=[("Programas SPL", "*.spl"), ("Todos", "*.*")])
        if ruta:
            self._cargar_archivo(Path(ruta))
            self.fuente.ejemplo.set("")

    def guardar(self) -> None:
        ruta = filedialog.asksaveasfilename(
            title="Guardar programa SPL", defaultextension=".spl", filetypes=[("Programas SPL", "*.spl")])
        if ruta:
            Path(ruta).write_text(self.fuente.editor.obtener(), encoding="utf-8")
            self.ruta = Path(ruta)
            self.fuente.archivo.configure(text=str(self.ruta.name))
            self._estado(f"Guardado {self.ruta}.")

    def _cargar_archivo(self, ruta: Path) -> None:
        self.ruta = ruta
        self.fuente.editor.fijar(ruta.read_text(encoding="utf-8", errors="replace"))
        self.fuente.archivo.configure(text=ruta.name)
        self._estado(f"Abierto {ruta.name}. Pulse Compilar.")

    def _direccion_de_carga(self) -> Optional[int]:
        try:
            return int(self.direccion.get().strip(), 0)
        except ValueError:
            messagebox.showerror("Direccion de carga", f"'{self.direccion.get()}' no es una direccion valida.")
            return None

    def compilar(self) -> Optional[servicio.ResultadoPipeline]:
        base = self._direccion_de_carga()
        if base is None:
            return None
        self.config(cursor="watch")
        self.update_idletasks()
        try:
            tam_h = int(self.tam_heap.get().strip(), 0)
        except ValueError:
            tam_h = 16384
        try:
            resultado = servicio.compilar(
                self.fuente.editor.obtener(),
                base,
                self.ruta,
                modo_acceso=self.modo_acceso.get() or "enlaces",
                politica_heap=self.politica_heap.get() or "first-fit",
                tam_heap=tam_h,
                bibliotecas=self.bibliotecas,
            )
            carga = None
            if resultado.ok:
                try:
                    carga = servicio.cargar(resultado)
                except Exception as exc:  # p. ej. la imagen no cabe en el espacio de usuario
                    messagebox.showerror("Cargador", f"{type(exc).__name__}: {exc}")
        finally:
            self.config(cursor="")
        self.resultado = resultado
        self.sesion_cpu = None
        self.fuente.mostrar(resultado)
        self.preprocesador.mostrar(resultado)
        self.compilador.mostrar(resultado)
        self.ensamblador.mostrar(resultado)
        self.enlazador.mostrar(resultado, carga)
        self.rte.mostrar_compilacion(resultado)
        self._mostrar_etapas(resultado)
        if resultado.ok:
            self._estado(f"Compilado y enlazado en 0x{base:08X}.")
        else:
            self._estado(f"Error en la etapa {resultado.etapa_fallida}: vea la pestana Codigo fuente.")
        return resultado

    def elegir_bibliotecas(self) -> None:
        """Elige los .tobj precompilados que se enlazan con el programa ('extern')."""
        rutas = filedialog.askopenfilenames(
            title="Bibliotecas precompiladas a enlazar",
            filetypes=[("Modulos objeto SPL", "*.tobj"), ("Todos", "*.*")])
        if rutas:
            self.bibliotecas = [Path(r) for r in rutas]
        elif self.bibliotecas and messagebox.askyesno(
                "Bibliotecas", "¿Quitar las bibliotecas elegidas? El programa se enlazara sin ellas."):
            self.bibliotecas = []
        self.fuente.mostrar_bibliotecas(self.bibliotecas)
        nombres = ", ".join(r.name for r in self.bibliotecas) or "ninguna"
        self._estado(f"Bibliotecas a enlazar: {nombres}. Pulse Compilar.")

    def compilar_modulo(self) -> None:
        """Compila el editor como biblioteca (sin main) y la guarda como .tobj."""
        sugerido = (self.ruta.stem if self.ruta is not None else "libreria") + ".tobj"
        destino = filedialog.asksaveasfilename(
            title="Guardar biblioteca precompilada", defaultextension=".tobj", initialfile=sugerido,
            initialdir=str(self.ruta.parent) if self.ruta is not None else None,
            filetypes=[("Modulos objeto SPL", "*.tobj")])
        if not destino:
            return
        self.config(cursor="watch")
        self.update_idletasks()
        try:
            comp = servicio.compilar_biblioteca(
                self.fuente.editor.obtener(), Path(destino), self.ruta,
                modo_acceso=self.modo_acceso.get() or "enlaces")
        finally:
            self.config(cursor="")
        if not comp.ok:
            self.fuente.errores.fijar("\n".join(str(e) for e in comp.errores))
            self._estado("La biblioteca tiene errores: vea el panel de errores.")
            return
        exporta = ", ".join(s.nombre[3:] if s.nombre.startswith("FN_") else s.nombre
                            for s in comp.modulo_biblioteca.exportaciones)
        self.fuente.errores.fijar(
            f"Biblioteca guardada en {comp.ruta_tobj}\nExporta: {exporta}\n"
            "Usela desde otro programa con 'extern function ...;' y el boton 'Bibliotecas .tobj...'.")
        self._estado(f"Biblioteca precompilada guardada: {Path(destino).name}.")

    def enlazar_y_cargar(self) -> None:
        if self.compilar() is not None:
            self.cuaderno.select(self.enlazador)

    def ejecutar(self) -> None:
        if self.resultado is None or not self.resultado.ok:
            messagebox.showinfo("Ejecutar", "Compile primero un programa sin errores.")
            return
        self.config(cursor="watch")
        self._estado("Ejecutando en la CPU de Enigma-64...")
        self.update_idletasks()
        try:
            ejecucion = servicio.ejecutar(self.resultado)
        except Exception as exc:
            messagebox.showerror("CPU", f"{type(exc).__name__}: {exc}")
            return
        finally:
            self.config(cursor="")
        self.sesion_cpu = None
        self.enlazador.mostrar_ejecucion(ejecucion)
        self.rte.mostrar_rte(servicio.inspeccionar_rte(ejecucion))
        self.cuaderno.select(self.enlazador)
        self._estado(f"Ejecucion terminada: R5 = {ejecucion.valor_retorno}.")

    def ejecutar_paso(self) -> Optional[servicio.PasoEjecucionCPU]:
        """Ejecuta exactamente una instruccion en la CPU Enigma-64."""
        if self.resultado is None or not self.resultado.ok:
            messagebox.showinfo("Paso a paso", "Compile primero un programa sin errores.")
            return None
        if self.sesion_cpu is None:
            self.sesion_cpu = servicio.iniciar_sesion(self.resultado)
            self.enlazador.limpiar_ejecucion()
        if self.sesion_cpu.detenido:
            self._estado("La CPU ya llego a HLT. Pulse 'Reiniciar CPU' para correr de nuevo.")
            return None
        paso = self.sesion_cpu.paso()
        estado = self.sesion_cpu.estado_actual()
        pestana_actual = self.enlazador.cuaderno.index("current")
        seleccionar = pestana_actual not in (4, 5)
        self.enlazador.mostrar_ejecucion(estado, seleccionar_pestana=seleccionar)
        self.rte.mostrar_rte(servicio.inspeccionar_rte(estado))
        if paso is not None:
            if estado.detenido:
                self._estado(f"Paso {paso.numero}: {paso.instruccion}  ·  CPU detenida en HLT (R5 = {estado.valor_retorno}).")
            else:
                self._estado(f"Paso {paso.numero}: PC=0x{paso.pc:08X}  {paso.instruccion}")
        return paso

    def reiniciar_cpu(self) -> None:
        """Reinicia la sesion paso a paso de la CPU al inicio del programa."""
        self.sesion_cpu = None
        self.enlazador.limpiar_ejecucion()
        if self.resultado is not None and self.resultado.ok:
            self.rte.mostrar_compilacion(self.resultado)
        self._estado("CPU reiniciada. Pulse 'Paso (1 instr.)' o 'Ejecutar todo'.")

    def compilar_y_ejecutar_rte(self) -> None:
        resultado = self.compilar()
        if resultado is None or not resultado.ok:
            return
        self.config(cursor="watch")
        self._estado("Ejecutando escenario RTE en la CPU de Enigma-64...")
        self.update_idletasks()
        try:
            ejecucion = servicio.ejecutar(resultado)
        except Exception as exc:
            messagebox.showerror("CPU", f"{type(exc).__name__}: {exc}")
            return
        finally:
            self.config(cursor="")
        self.enlazador.mostrar_ejecucion(ejecucion)
        self.rte.mostrar_rte(servicio.inspeccionar_rte(ejecucion))
        self.cuaderno.select(self.rte)
        self._estado(f"RTE ejecutado: R5 = {ejecucion.valor_retorno}.")

    # -- estado -------------------------------------------------------------

    def _mostrar_etapas(self, resultado: servicio.ResultadoPipeline) -> None:
        for clave, (etiqueta, nombre) in self.etapas.items():
            estado = resultado.estado_de(clave)
            etiqueta.configure(text=f"{_MARCA_ESTADO[estado]} {nombre}", fg=_COLOR_ESTADO[estado])

    def _estado(self, texto: str) -> None:
        self.estado.configure(text=texto)


def main() -> None:
    """Punto de entrada de la interfaz."""
    VentanaEnigma().mainloop()


if __name__ == "__main__":
    main()
