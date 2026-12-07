"""
Panel del Compilador SPL -> Enigma-64 (Taller 02, generador de expresiones).

Se escriben las declaraciones globales y una expresion SPL; el compilador del
grupo (lexer, parser LALR(1), analizador semantico y generador de codigo) la
traduce a ensamblador comentado de Enigma-64. Desde aqui el programa:

  * se ve como .asm comentado o como volcado binario estricto de 0s y 1s;
  * se envia al Cargador/RAM (codigo enlazado en 0x00200000, globales en DATOS, tras el codigo);
  * se ejecuta paso a paso: por instruccion, o por instruccion fuente
    (cada CALL a la FPU IEEE 754 se atraviesa en un solo paso), resaltando la
    instruccion actual y anotando R1..R5, SP, BP y ZNCV en la traza;
  * o se ejecuta hasta HLT para leer R5 (RV) interpretado segun su tipo.

El panel solo habla con su servicio (`servicios/traduccion.py`,
AdaptadorCompiladorSPL); no importa ni el compilador ni el hardware.

Arranque suelto:  python -m enigma64.ui.paneles.panel_compilador_spl

Autor: Integrante 5 Maicol Sebastian Olarte Ramirez - Generador de codigo e interfaz
"""

from __future__ import annotations

import pathlib
import tkinter as tk
from tkinter import filedialog, ttk
from typing import Dict, Optional

from ..core.bus import Evento
from ..core.formato import hex32
from ..core.tema import MARGEN, PALETA, mono, sans
from ..core.widgets import TextoMono, envolver_al_ancho
from .base import PanelBase

#: Cabecera de la traza paso a paso.
CABECERA_TRAZA = f"{'paso':>6}  {'PC':<10}  {'instruccion':<28} ZNCV  registros despues del paso\n"


class PanelCompiladorSPL(PanelBase):
    """Compilacion de expresiones SPL, carga en RAM y ejecucion paso a paso."""

    NOMBRE = "compilador_spl"
    TITULO = "Compilador SPL → Enigma-64"
    SUBTITULO = "Taller 02  ·  expresiones, ALU 64 b y FPU IEEE 754 paso a paso"
    ACENTO = PALETA["ambar"]
    CLAVE_SERVICIO = "compilador_spl"
    TAMANO_SUELTO = (1240, 860)
    DESPLAZABLE_SUELTO = True

    def construir(self) -> None:
        self.compilacion = None
        self.clave: Optional[str] = None
        self.vista_binaria = False
        self._ejemplos = {e["nombre"]: e for e in self.servicio.ejemplos()}

        self._construir_fuente()
        self._construir_editores()
        self._construir_datos()
        self._construir_acciones()
        self._construir_traza()
        self._construir_resultado()

    def preparar_demo(self) -> None:
        if not getattr(self.servicio, "disponible", False) or not self._ejemplos:
            return
        nombre = next(n for n, e in self._ejemplos.items() if e["clave"] == "flotante_mixto")
        self.selector.set(nombre)
        self.abrir_ejemplo(nombre)

    # -- construccion -------------------------------------------------------

    def _construir_fuente(self) -> None:
        fila = self.fila()
        fila.pack(fill="x")
        self.rotulo(fila, "Ejemplo").pack(side="left", padx=(0, 8))
        self.selector = ttk.Combobox(fila, values=list(self._ejemplos), state="readonly", width=30)
        self.selector.pack(side="left")
        self.selector.bind("<<ComboboxSelected>>",
                           lambda _e: self.abrir_ejemplo(self.selector.get()))
        ttk.Button(fila, text="Abrir .spl...",
                   command=self.examinar).pack(side="left", padx=6)
        self.origen = tk.Label(fila, text="", bg=PALETA["elevado"],
                               fg=PALETA["texto_debil"], font=mono(8), anchor="w")
        self.origen.pack(side="left", fill="x", expand=True, padx=(6, 0))

    def _construir_editores(self) -> None:
        marco = self.fila()
        marco.pack(fill="both", expand=True, pady=(MARGEN, 0))
        marco.columnconfigure(0, weight=2, uniform="lados")
        marco.columnconfigure(1, weight=3, uniform="lados")
        marco.rowconfigure(1, weight=1)

        izquierda = tk.Frame(marco, bg=PALETA["elevado"])
        izquierda.grid(row=0, column=0, rowspan=2, sticky="nsew")
        self.rotulo(izquierda, "Declaraciones globales SPL").pack(anchor="w", pady=(0, 4))
        self.declaraciones = TextoMono(izquierda, alto=10, ancho=28, editable=True, tam=9)
        self.declaraciones.pack(fill="both", expand=True)
        self.rotulo(izquierda, "Expresion SPL (resultado en R5)").pack(anchor="w", pady=(8, 4))
        self.expresion = TextoMono(izquierda, alto=3, ancho=28, editable=True, tam=10)
        self.expresion.pack(fill="x")
        self.rotulo(izquierda, "Valores iniciales (nombre = valor, ...)").pack(anchor="w", pady=(8, 4))
        self.valores = tk.StringVar()
        ttk.Entry(izquierda, textvariable=self.valores, font=mono(9)).pack(fill="x")
        for editor in (self.declaraciones, self.expresion):
            editor.configurar_etiqueta("error", foreground=PALETA["fallo"])

        cabecera = tk.Frame(marco, bg=PALETA["elevado"])
        cabecera.grid(row=0, column=1, sticky="ew", padx=(8, 0), pady=(0, 4))
        self.titulo_salida = self.rotulo(cabecera, "Enigma-64 generado (.asm comentado)")
        self.titulo_salida.pack(side="left")
        self.boton_vista = ttk.Button(cabecera, text="Ver binario 0/1", command=self.alternar_vista)
        self.boton_vista.pack(side="right")
        self.salida = TextoMono(marco, alto=26, ancho=44, tam=9, horizontal=True)
        self.salida.grid(row=1, column=1, sticky="nsew", padx=(8, 0))
        self.salida.configurar_etiqueta("comentario", foreground=PALETA["texto_debil"])
        self.salida.configurar_etiqueta("etiqueta", foreground=PALETA["ambar"])
        self.salida.configurar_etiqueta("pc", background=PALETA["seleccion"])

    def _construir_datos(self) -> None:
        datos = self.fila()
        datos.pack(fill="x", pady=(MARGEN, 0))
        self._datos: Dict[str, tk.Label] = {}
        for clave, etiqueta in (("tipo", "Tipo de la expresion"),
                                ("bytes", "Codigo de usuario"),
                                ("fpu", "Rutinas FPU"),
                                ("globales", "Globales"),
                                ("pasos", "Instrucciones ejecutadas")):
            # 3 por fila: en una sola linea no caben en ~1000 px.
            indice = len(self._datos)
            columna = tk.Frame(datos, bg=PALETA["elevado"])
            columna.grid(row=indice // 3, column=indice % 3, sticky="nw",
                         padx=(0, 22), pady=(0, 6))
            self.rotulo(columna, etiqueta).pack(anchor="w")
            valor = self.texto_dato(columna, "—", tam=10, negrita=True)
            valor.pack(anchor="w")
            self._datos[clave] = valor

    def _construir_acciones(self) -> None:
        fila = self.fila()
        fila.pack(fill="x", pady=(MARGEN, 0))
        # Dos filas: en una sola, los botones de la derecha quedaban fuera de la vista.
        ejecucion = self.fila()
        ejecucion.pack(fill="x", pady=(6, 0))
        ttk.Button(fila, text="Compilar", style="Primario.TButton",
                   command=self.compilar).pack(side="left")
        self.boton_enviar = ttk.Button(fila, text="Enviar al Cargador / RAM", command=self.enviar)
        self.boton_enviar.pack(side="left", padx=6)
        ttk.Button(fila, text="Guardar .asm...", command=self.guardar).pack(side="left")
        self.boton_paso = ttk.Button(ejecucion, text="Paso (instruccion)", command=self.paso)
        self.boton_paso.pack(side="left")
        self.boton_paso_fuente = ttk.Button(ejecucion, text="Paso (atraviesa FPU)",
                                            command=self.paso_fuente)
        self.boton_paso_fuente.pack(side="left", padx=6)
        self.boton_ejecutar = ttk.Button(ejecucion, text="Ejecutar hasta HLT", command=self.ejecutar)
        self.boton_ejecutar.pack(side="left")
        for boton in (self.boton_enviar, self.boton_paso, self.boton_paso_fuente, self.boton_ejecutar):
            boton.state(["disabled"])
        if not self.servicio.puede_ejecutar:
            tk.Label(ejecucion, text="Ejecutar necesita la Unidad de Control (Integrante 3)",
                     bg=PALETA["elevado"], fg=PALETA["texto_debil"],
                     font=sans(8)).pack(side="left", padx=(10, 0))

    def _construir_traza(self) -> None:
        self.rotulo(self.cuerpo, "Traza paso a paso (estado tras cada instruccion)").pack(
            anchor="w", pady=(MARGEN, 4))
        self.traza = TextoMono(self.cuerpo, alto=9, ancho=60, tam=8, horizontal=True)
        self.traza.pack(fill="x")
        self.traza.configurar_etiqueta("fpu", foreground=PALETA["texto_debil"])
        self.traza.fijar(CABECERA_TRAZA)

    def _construir_resultado(self) -> None:
        marco = tk.Frame(self.cuerpo, bg=PALETA["borde"])
        marco.pack(fill="x", pady=(MARGEN, 0))
        self.caja = tk.Frame(marco, bg=PALETA["abismo"])
        self.caja.pack(fill="x", padx=1, pady=1)
        self.titulo_resultado = tk.Label(self.caja, text="SIN COMPILAR", bg=PALETA["abismo"],
                                         fg=PALETA["texto_debil"], font=sans(9, True), anchor="w")
        self.titulo_resultado.pack(fill="x", padx=12, pady=(10, 4))
        self.detalle_resultado = tk.Label(
            self.caja, text="Elige un ejemplo o escribe una expresion y pulsa Compilar.",
            bg=PALETA["abismo"], fg=PALETA["texto_tenue"], font=mono(9),
            anchor="w", justify="left")
        envolver_al_ancho(self.detalle_resultado)
        self.detalle_resultado.pack(fill="x", padx=12, pady=(0, 10))

    # -- fuente -------------------------------------------------------------

    def abrir_ejemplo(self, nombre: str) -> None:
        ejemplo = self._ejemplos.get(nombre)
        if ejemplo is None:
            return
        self.clave = ejemplo["clave"]
        self.origen.configure(text=f"esperado: {ejemplo['esperado']}")
        self.declaraciones.fijar(ejemplo["declaraciones"])
        self.expresion.fijar(ejemplo["expresion"])
        self.valores.set("")
        self.compilar()

    def examinar(self) -> None:
        ruta = filedialog.askopenfilename(
            title="Selecciona un archivo SPL con declaraciones globales",
            filetypes=[("Programa SPL", "*.spl *.pre"), ("Todos los archivos", "*.*")])
        if ruta:
            self.abrir_ruta(ruta)

    def abrir_ruta(self, ruta: str) -> None:
        try:
            texto = pathlib.Path(ruta).read_text(encoding="utf-8")
        except Exception as exc:
            self._fallo(f"NO SE PUDO LEER · {type(exc).__name__}", str(exc))
            return
        self.clave = None
        self.origen.configure(text=pathlib.Path(ruta).name)
        self.declaraciones.fijar(texto)

    # -- acciones -----------------------------------------------------------

    def compilar(self) -> None:
        try:
            c = self.servicio.compilar(self.expresion.obtener().strip(),
                                       self.declaraciones.obtener())
        except Exception as exc:
            self.compilacion = None
            self._habilitar(False)
            self._fallo(f"COMPILACION FALLIDA · {type(exc).__name__}", str(exc))
            return
        self.compilacion = c
        self._marcar_errores(c.errores)
        self._pintar_salida()
        self._pintar_datos()
        self._habilitar(c.ok, cargado=False)
        self.traza.fijar(CABECERA_TRAZA)

        if c.ok:
            usuario = c.fin_usuario - c.direccion_base
            self._exito("COMPILACION CORRECTA", "\n".join([
                f"{c.tipo}  ·  {usuario} B de codigo de usuario en {hex32(c.direccion_base)}"
                f"  ·  {len(c.binario)} B con la biblioteca FPU",
                "globales: " + ("  ".join(f"{g.nombre} @ {hex32(g.direccion)}" for g in c.globales)
                                or "ninguna"),
            ]))
        else:
            self._fallo("EL PROGRAMA TIENE ERRORES", "\n".join(
                f"[{etapa}] " + (f"linea {linea}: " if linea else "") + mensaje
                for etapa, linea, mensaje in c.errores[:6]))
        self.publicar(Evento.TRADUCCION_REALIZADA, ok=c.ok, clave=self.clave or "spl",
                      errores=len(c.errores), avisos=0)

    def _valores_usuario(self) -> Dict[str, str]:
        valores: Dict[str, str] = {}
        for parte in self.valores.get().replace(";", ",").split(","):
            if parte.strip():
                if "=" not in parte:
                    raise ValueError(f"'{parte.strip()}' no tiene la forma nombre = valor")
                nombre, valor = parte.split("=", 1)
                valores[nombre.strip()] = valor.strip()
        return valores

    def enviar(self) -> None:
        if not self.compilacion or not self.compilacion.ok:
            self._fallo("NADA QUE CARGAR", "Compila primero una expresion sin errores.")
            return
        try:
            informe = self.servicio.enviar_a_ram(self.compilacion, self._valores_usuario())
        except Exception as exc:
            self._fallo(f"CARGA RECHAZADA · {type(exc).__name__}", str(exc))
            self.publicar(Evento.CARGA_RECHAZADA, motivo=str(exc))
            return
        self.traza.fijar(CABECERA_TRAZA)
        self._habilitar(True, cargado=True)
        self._resaltar_pc()
        self._datos["pasos"].configure(text="0")
        self._exito("PROGRAMA EN RAM · LISTO PARA EJECUTAR", "\n".join([
            f"{informe['tamano_total']} bytes  ·  {hex32(informe['direccion_base'])} → "
            f"{hex32(informe['direccion_final'])}  ·  entry point {informe['entry_point_hex']}",
            self._texto_globales(),
        ]))
        self.publicar(Evento.PROGRAMA_CARGADO, **informe)
        self.publicar(Evento.IR_A_DIRECCION, direccion=informe["direccion_base"])

    def paso(self) -> None:
        self._avanzar(fuente=False)

    def paso_fuente(self) -> None:
        self._avanzar(fuente=True)

    def _avanzar(self, fuente: bool) -> None:
        try:
            if fuente:
                registro, ocultas = self.servicio.paso_fuente()
            else:
                registro, ocultas = self.servicio.paso(), 0
        except Exception as exc:
            self._fallo(f"NO SE PUDO AVANZAR · {type(exc).__name__}", str(exc))
            return
        etiqueta = "fpu" if registro.en_fpu else None
        self.traza.anexar(registro.texto() + "\n", etiqueta)
        if ocultas:
            self.traza.anexar(f"{'':>6}  ({ocultas} instrucciones dentro de la FPU)\n", "fpu")
        self._resaltar_pc()
        self._datos["pasos"].configure(text=str(self.servicio.pasos))
        self._publicar_avance()
        if registro.detenido:
            self._al_terminar()

    def ejecutar(self) -> None:
        try:
            self.servicio.ejecutar()
        except Exception as exc:
            self._fallo(f"NO SE PUDO EJECUTAR · {type(exc).__name__}", str(exc))
            return
        self.traza.anexar("        ... ejecucion continua hasta HLT ...\n", "fpu")
        self._publicar_avance()
        self._al_terminar()

    def _al_terminar(self) -> None:
        r = self.servicio.resultado()
        estado = self.servicio.cpu.estado()
        self._datos["pasos"].configure(text=str(estado["instrucciones"]))
        self._habilitar(True, cargado=False)
        lineas = [
            f"R5 (RV) = {r['hex']} = {r['valor']}  ({r['tipo']})",
            f"{estado['ciclos']} ciclos  ·  {estado['instrucciones']} instrucciones  ·  detenido en HLT",
            self._texto_globales(),
        ]
        veredicto = self.servicio.verificar(self.clave, r["valor"])
        self.publicar(Evento.IR_A_DIRECCION, direccion=self.compilacion.direccion_datos)
        if veredicto is None:
            self._exito("EJECUCION TERMINADA", "\n".join(lineas))
        elif veredicto["ok"]:
            self._exito(f"VERIFICADO · {veredicto['nombre']}", "\n".join(lineas))
        else:
            self._fallo(f"NO COINCIDE · esperado {veredicto['esperado']}", "\n".join(lineas))

    def guardar(self) -> None:
        if not self.compilacion or not self.compilacion.ok:
            self._fallo("NADA QUE GUARDAR", "Compila primero una expresion sin errores.")
            return
        ruta = filedialog.asksaveasfilename(
            title="Guardar el ensamblador de Enigma-64",
            initialfile=f"{self.clave or 'expresion'}.asm", defaultextension=".asm",
            filetypes=[("Ensamblador Enigma-64", "*.asm"), ("Todos los archivos", "*.*")])
        if not ruta:
            return
        try:
            pathlib.Path(ruta).write_text(self.compilacion.asm, encoding="utf-8")
        except Exception as exc:
            self._fallo(f"NO SE PUDO GUARDAR · {type(exc).__name__}", str(exc))
            return
        self.trazar(f"ensamblador guardado en {ruta}", "exito")

    def alternar_vista(self) -> None:
        self.vista_binaria = not self.vista_binaria
        self.boton_vista.configure(text="Ver .asm" if self.vista_binaria else "Ver binario 0/1")
        self.titulo_salida.configure(
            text=("VOLCADO BINARIO ESTRICTO (0s y 1s)" if self.vista_binaria
                  else "ENIGMA-64 GENERADO (.ASM COMENTADO)"))
        self._pintar_salida()
        self._resaltar_pc()

    # -- pintado ------------------------------------------------------------

    def _pintar_salida(self) -> None:
        self.salida.limpiar()
        c = self.compilacion
        if c is None or not c.ok:
            return
        if self.vista_binaria:
            self.salida.anexar(self.servicio.binario_en_bits(c, incluir_fpu=True), autodesplazar=False)
            return
        for linea in c.asm.splitlines():
            instruccion, separador, comentario = linea.partition(";")
            if not instruccion.strip():
                self.salida.anexar(linea + "\n", "comentario", autodesplazar=False)
                continue
            etiqueta = "etiqueta" if instruccion.rstrip().endswith(":") else None
            self.salida.anexar(instruccion, etiqueta, autodesplazar=False)
            if separador:
                self.salida.anexar(separador + comentario, "comentario", autodesplazar=False)
            self.salida.anexar("\n", autodesplazar=False)

    def linea_resaltada(self) -> Optional[int]:
        rangos = self.salida.texto.tag_ranges("pc")
        return int(str(rangos[0]).split(".")[0]) if rangos else None

    def _resaltar_pc(self) -> None:
        self.salida.texto.tag_remove("pc", "1.0", "end")
        if self.compilacion is None or not self.compilacion.ok:
            return
        pc = self.servicio.pc_actual()
        if self.vista_binaria:
            direcciones = sorted(self.compilacion.mapa_pc)
            if pc not in self.compilacion.mapa_pc:
                return
            linea = direcciones.index(pc) + 2       # +1 por la cabecera, base 1
        else:
            linea = self.servicio.linea_asm(pc)
            if linea is None:
                return
        self.salida.texto.tag_add("pc", f"{linea}.0", f"{linea}.end+1c")
        self.salida.texto.see(f"{linea}.0")

    def _marcar_errores(self, errores) -> None:
        for editor in (self.declaraciones, self.expresion):
            editor.texto.tag_remove("error", "1.0", "end")
        for _etapa, linea, _mensaje in errores:
            if linea > 0:
                self.declaraciones.texto.tag_add("error", f"{linea}.0", f"{linea}.end")
            else:
                self.expresion.texto.tag_add("error", "1.0", "end")

    def _pintar_datos(self) -> None:
        c = self.compilacion
        if c is None or not c.ok:
            for clave in ("tipo", "bytes", "fpu", "globales"):
                self._datos[clave].configure(text="—")
            return
        self._datos["tipo"].configure(text=c.tipo)
        self._datos["bytes"].configure(text=f"{c.fin_usuario - c.direccion_base} B")
        self._datos["fpu"].configure(text=", ".join(c.rutinas_fpu) or "ninguna")
        self._datos["globales"].configure(text=str(len(c.globales)))
        self._datos["pasos"].configure(text="—")

    def _texto_globales(self) -> str:
        filas = self.servicio.leer_globales()
        if not filas:
            return "sin globales"
        return "  ".join(f"{nombre} = {valor}" for nombre, _t, _d, valor in filas)

    def _publicar_avance(self) -> None:
        estado = self.servicio.cpu.estado()
        self.publicar(Evento.CPU_AVANZO, fase=estado["fase"], ciclos=estado["ciclos"],
                      instrucciones=estado["instrucciones"], detenido=estado["detenido"])

    def _habilitar(self, ok: bool, cargado: bool = False) -> None:
        self.boton_enviar.state(["!disabled"] if ok else ["disabled"])
        puede = ok and cargado and self.servicio.puede_ejecutar
        for boton in (self.boton_paso, self.boton_paso_fuente, self.boton_ejecutar):
            boton.state(["!disabled"] if puede else ["disabled"])

    def _exito(self, titulo: str, detalle: str) -> None:
        self.caja.master.configure(bg=PALETA["ok"])
        self.titulo_resultado.configure(text=titulo, fg=PALETA["ok"])
        self.detalle_resultado.configure(text=detalle, fg=PALETA["texto_tenue"])
        self.trazar(titulo.lower(), "exito")

    def _fallo(self, titulo: str, detalle: str) -> None:
        self.caja.master.configure(bg=PALETA["fallo"])
        self.titulo_resultado.configure(text=titulo, fg=PALETA["fallo"])
        self.detalle_resultado.configure(text=detalle, fg=PALETA["texto_tenue"])
        self.trazar(f"{titulo}: {detalle}", "error")


if __name__ == "__main__":
    PanelCompiladorSPL.ejecutar_suelto()
