"""
Pruebas de la interfaz del SPL de Enigma-64.

1. servicio.py (sin tkinter): lo que muestra cada pestana para los cinco
   programas del Taller 02, los errores por etapa y la direccion de carga.
2. La ventana: seis pestañas, ejecución con el mismo binario e historial de pila.
"""

from __future__ import annotations

from pathlib import Path

import inspect

import pytest

from enigma64.ui import servicio
from enigma64.ui.servicio import EJEMPLOS, ETAPAS, cargar, compilar, ejecutar

PROGRAMAS = [ruta for _, ruta in EJEMPLOS]


def _compilar(ruta, base=0x00200000):
    return compilar(ruta.read_text(encoding="utf-8"), base, ruta)


# ---------------------------------------------------------------------------
# 1. Servicio
# ---------------------------------------------------------------------------

def test_hay_cinco_ejemplos():
    assert [nombre for nombre, _ in EJEMPLOS] == [
        "prog1_euclides.spl", "prog2_newton_ieee754.spl", "prog3_vectores_busqueda.spl",
        "prog4_matrices_2d.spl", "prog5_tda_registros.spl",
        "prog6_include_macros.spl", "prog7_hola_mundo.spl",
    ]


@pytest.mark.parametrize("ruta", PROGRAMAS, ids=lambda r: r.stem)
def test_cada_pestana_recibe_su_etapa(ruta):
    r = _compilar(ruta)
    assert r.ok and r.errores == []
    assert all(r.estado_de(clave) == "ok" for clave, _ in ETAPAS)

    # Preprocesador: una fila por linea del .pre, con su origen en el fuente (o en su .h incluido)
    texto_pre = r.compilacion.preprocesamiento.texto.splitlines()
    assert [t for _, _, t in r.lineas_pre] == texto_pre
    origenes_validos = {ruta.name, *[Path(inc).name for inc in r.incluidos]}
    assert all(origen.split(":", 1)[0] in origenes_validos for _, origen, _ in r.lineas_pre)

    # Lexico: cada token con la expresion regular de la regla que lo produjo
    assert r.tokens and all(t.patron for t in r.tokens)
    assert "tablaID" in r.tablas_simbolos or "ID" in r.tablas_simbolos

    # Sintactico: el arbol del parser, sin las anotaciones del semantico
    assert r.arbol.startswith("ProgramaAST")
    assert "  : " not in r.arbol
    # Semantico: el informe y el arbol con el tipo de cada nodo
    assert "TABLA DE SIMBOLOS SEMANTICA" in r.informe_semantico
    assert "ProgramaAST  : void" in r.arbol_anotado

    # Generador: el .asm reubicable
    assert ".bss DATOS" in r.asm and "0x00201000" not in r.asm


@pytest.mark.parametrize("ruta", PROGRAMAS, ids=lambda r: r.stem)
def test_el_listado_del_ensamblador_cubre_todo_el_codigo_reubicable(ruta):
    r = _compilar(ruta)
    for listado in r.listados:
        texto = listado.modulo.seccion(".text").contenido
        instrucciones = [f for f in listado.filas if f.crudo]
        # Las instrucciones son contiguas y sus bytes son los del modulo objeto
        assert sum(len(f.crudo) for f in instrucciones) == len(texto)
        for fila in instrucciones:
            assert texto[fila.offset:fila.offset + len(fila.crudo)] == fila.crudo
            assert fila.bits.replace(" ", "") == "".join(f"{b:08b}" for b in fila.crudo)
        # Cada marca de reubicacion de .text aparece junto a su instruccion
        assert sum(len(f.marcas) for f in listado.filas) == len(listado.modulo.reubicaciones)
    assert [l.nombre for l in r.listados][0] == "programa"


def test_el_listado_muestra_los_campos_en_cero_que_resuelve_el_enlazador():
    r = _compilar(PROGRAMAS[1])   # Newton: usa la FPU y globales
    programa, fpu = r.listados[:2]   # despues van los listados del runtime RTE
    assert fpu.nombre == "fpu"
    la = next(f for f in programa.filas if f.fuente.startswith("LA R3, DATOS"))
    assert len(la.crudo) == 12 and la.campos.count("Opcode") == 3
    assert any(m.startswith("HI16 DATOS") for m in la.marcas)
    llamada = next(f for f in programa.filas if f.fuente.startswith("CALL FADD"))
    assert llamada.crudo[1:] == bytes(4) and llamada.marcas == [f"ABS32 FADD en .text+0x{llamada.offset + 1:04X}"]


def test_la_direccion_de_carga_mueve_la_imagen_absoluta():
    a, b = _compilar(PROGRAMAS[0]), _compilar(PROGRAMAS[0], 0x00340000)
    assert servicio.filas_mapa(a.enlace)[0][0] == "0x00200000"
    assert servicio.filas_mapa(b.enlace)[0][0] == "0x00340000"
    carga_a, carga_b = cargar(a), cargar(b)
    assert carga_a.verificada and carga_b.verificada
    assert carga_b.base - carga_a.base == carga_b.direccion_datos - carga_a.direccion_datos == 0x00140000
    assert "Base .text: 0x00340000" in carga_b.volcado_ram
    # Las reubicaciones escriben otros bits en otra base; el reubicable es el mismo
    assert servicio.filas_reubicaciones(a.enlace) != servicio.filas_reubicaciones(b.enlace)
    assert [f.crudo for f in a.listados[0].filas] == [f.crudo for f in b.listados[0].filas]


def test_ejecucion_con_traza():
    r = _compilar(PROGRAMAS[0])
    ej = ejecutar(r)
    assert ej.valor_retorno == 21 and ej.detenido
    assert len(ej.traza) == ej.instrucciones_ejecutadas
    assert ("resultado_mcd", "int", r.compilacion.direccion_datos, 21) in ej.globales_en_ram


@pytest.mark.parametrize("fuente, etapa", [
    ('#include "no_existe_jamas.h"\nint main() { return 0; }', "preprocesador"),
    ("int main() { int x = @; return 0; }", "lexico"),
    ("int main() { int x = ; return 0; }", "sintactico"),
    ("int main() { return falta; }", "semantico"),
])
def test_los_errores_detienen_la_cadena_en_su_etapa(fuente, etapa):
    r = compilar(fuente)
    assert not r.ok and r.etapa_fallida == etapa
    orden = [clave for clave, _ in ETAPAS]
    for clave in orden:
        esperado = "ok" if orden.index(clave) < orden.index(etapa) else (
            "error" if clave == etapa else "pendiente")
        assert r.estado_de(clave) == esperado
    assert r.listados == [] and r.enlace is None
    if etapa != "preprocesador":
        assert r.errores[0].origen == "fuente.spl:1"


def test_patron_de_palabras_reservadas_y_literales():
    r = compilar("int main() { int x = 0x10; return x; }")
    por_lexema = {t.lexema: t for t in r.tokens}
    assert por_lexema["0x10"].token == "ENTERO_HEX" and por_lexema["0x10"].patron
    assert por_lexema["int"].patron.startswith("palabra reservada 'int'")
    assert por_lexema["x"].categoria == "IDENTIFICADOR"


def test_el_servicio_no_serializa():
    codigo = inspect.getsource(servicio)
    for prohibido in ("serializar", "write_bytes", '"wb"', ".e64"):
        assert prohibido not in codigo


# ---------------------------------------------------------------------------
# 2. Ventana
# ---------------------------------------------------------------------------

@pytest.fixture
def ventana():
    tk = pytest.importorskip("tkinter")
    from enigma64.ui.ventana import VentanaEnigma

    try:
        v = VentanaEnigma()
    except tk.TclError as exc:  # sin pantalla
        pytest.skip(f"Tk no disponible: {exc}")
    v.withdraw()
    yield v
    v.destroy()


def test_la_ventana_tiene_solo_las_pestanas_de_la_cadena(ventana):
    pestanas = [ventana.cuaderno.tab(i, "text") for i in range(ventana.cuaderno.index("end"))]
    assert pestanas == ["1 · Codigo fuente", "2 · Preprocesador", "3 · Compilador",
                        "4 · Ensamblador", "5 · Enlazador-Cargador", "6 · Entorno de Ejecucion"]
    internas = ventana.compilador.cuaderno
    assert [internas.tab(i, "text") for i in range(internas.index("end"))] == [
        "a. Lexico", "b. Sintactico", "c. Semantico", "d. Ensamblador generado"]


def test_compilar_llena_todas_las_pestanas(ventana):
    for nombre, _ in EJEMPLOS:
        ventana.elegir_ejemplo(nombre)
        r = ventana.compilar()
        assert r.ok
        assert len(ventana.preprocesador.lineas.filas()) == len(r.lineas_pre)
        assert len(ventana.compilador.tokens.filas()) == len(r.tokens)
        assert ventana.compilador.arbol.obtener() == r.arbol
        assert ventana.compilador.asm.obtener().endswith(r.asm.splitlines()[-1])
        assert len(ventana.ensamblador.listado.filas()) == len(r.listados[0].filas)
        assert ventana.enlazador.imagen.obtener().startswith("Volcado binario del ejecutable enlazado")
        assert "verificada byte a byte" in ventana.enlazador.carga.cget("text")
        assert all(e.cget("text").startswith("✓") for e, _ in ventana.etapas.values())


def test_enlazar_en_otra_direccion_y_ejecutar(ventana):
    ventana.elegir_ejemplo("prog1_euclides.spl")
    ventana.direccion.set("0x00340000")
    ventana.enlazar_y_cargar()
    assert ventana.enlazador.mapa.filas()[0][0] == "0x00340000"
    assert "Imagen en RAM: 0x00340000" in ventana.enlazador.carga.cget("text")
    ventana.ejecutar()
    assert "= 21" in ventana.enlazador.resumen_ejecucion.cget("text")
    assert ventana.enlazador.globales.filas()[0][:2] == ("resultado_mcd", "int")
    assert ventana.enlazador.traza.filas()[0][1] == "0x00340000"


def test_un_error_se_muestra_en_la_pestana_de_codigo(ventana):
    ventana.ruta = None
    ventana.fuente.editor.fijar("int main() { int x = ; return 0; }")
    r = ventana.compilar()
    assert not r.ok
    assert "[SINTACTICO]" in ventana.fuente.errores.obtener()
    assert ventana.etapas["sintactico"][0].cget("text").startswith("✗")
    assert ventana.etapas["enlazador"][0].cget("text").startswith("·")
    assert ventana.enlazador.imagen.obtener().startswith("No disponible")


def test_ejecucion_paso_a_paso_uno_en_uno_y_terminal_estandar(ventana):
    ventana.elegir_ejemplo("prog7_hola_mundo.spl")
    r = ventana.compilar()
    assert r.ok

    # Avanzar de 1 en 1 instruccion
    p1 = ventana.ejecutar_paso()
    assert p1 is not None and p1.numero == 1
    assert len(ventana.enlazador.traza.filas()) == 1

    p2 = ventana.ejecutar_paso()
    assert p2 is not None and p2.numero == 2
    assert len(ventana.enlazador.traza.filas()) == 2

    # Reiniciar limpia traza y terminal
    ventana.reiniciar_cpu()
    assert ventana.enlazador.traza.filas() == []
    assert ventana.enlazador.terminal.obtener() == ""

    # Ejecutar completo imprime 'Hola mundo' limpio en la terminal estandar
    ventana.ejecutar()
    assert ventana.enlazador.terminal.obtener().strip() == "Hola mundo"


def test_programa_include_macros_externas_y_salida(ventana):
    ventana.elegir_ejemplo("prog6_include_macros.spl")
    r = ventana.compilar()
    assert r.ok
    assert any("constantes_demo.h" in inc for inc in r.incluidos)
    ventana.ejecutar()
    assert ventana.enlazador.terminal.obtener().strip() == "Resultado con #include: 34"


@pytest.mark.parametrize("modo", ["enlaces", "display"])
def test_quicksort_marcos_y_display_son_del_mismo_instante(modo):
    ruta = servicio.ejemplos_rte()[0][1]
    programa = compilar(ruta.read_text(encoding="utf-8"), 0x00340000, ruta, modo_acceso=modo)
    ej = ejecutar(programa)
    resumen = servicio.inspeccionar_rte(ej)
    assert ej.valor_retorno == 119
    assert 0xC0000000 <= resumen.sp_minimo < 0xF0000000
    assert not resumen.marcos_pila and resumen.historial[-1].paso == len(ej.traza)
    for foto in resumen.historial:
        regs = ej.traza[foto.paso - 1].registros
        assert (foto.sp, foto.bp) == (regs["SP"], regs["BP"])
        marcos = list(foto.marcos())
        assert foto.profundidad == len(marcos)
        if marcos:
            assert marcos[0].bp == foto.bp
        assert all(m.enlace_control == sig.bp for m, sig in zip(marcos, marcos[1:]))
    entrada = next(f for f in resumen.historial if f.cima and f.cima.funcion == "exchange"
                   and (modo == "enlaces" or dict(f.display)[2] == f.bp))
    exchange, partition, quicksort, sort, main = entrada.marcos()
    assert [m.funcion for m in entrada.marcos()] == ["exchange", "partition", "quicksort", "sort", "main"]
    assert exchange.enlace_control == partition.bp
    assert exchange.locales == 8 and exchange.respaldo == 16
    assert exchange.bp - entrada.sp == 24
    if modo == "display":
        assert dict(entrada.display) == {1: sort.bp, 2: exchange.bp, 3: partition.bp}
        assert exchange.enlace_acceso == quicksort.bp
        restaurada = next(f for f in resumen.historial if f.paso > entrada.paso)
        assert dict(restaurada.display)[2] == quicksort.bp
        assert resumen.display == [(1, 0), (2, 0), (3, 0)]
    else:
        assert not entrada.display and exchange.enlace_acceso == sort.bp


@pytest.mark.parametrize("indice,politica,valor", [
    (1, "first-fit", 410), (1, "best-fit", 410), (2, "first-fit", 42), (3, "first-fit", None),
])
def test_ambiente_ejecuta_programas_del_proyecto(indice, politica, valor):
    ruta = servicio.ejemplos_rte()[indice][1]
    programa = compilar(ruta.read_text(encoding="utf-8"), ruta=ruta, modo_acceso="display",
                        politica_heap=politica)
    ej = ejecutar(programa)
    resumen = servicio.inspeccionar_rte(ej)
    assert resumen.politica_heap == politica
    assert resumen.tam_heap == 16384
    # Sólo hay un nivel léxico. El montículo adyacente nunca debe leerse como DISPLAY.
    assert all(len(f.display) == 1 for f in resumen.historial)
    if valor is None:
        assert "puntero nulo" in resumen.salida_mmio
    else:
        assert ej.valor_retorno == valor
        assert resumen.invariantes_heap == []


def test_ambiente_reutiliza_binario_y_navega_sin_repetir_la_cpu(ventana, monkeypatch):
    v = ventana
    rte = v.rte
    assert tuple(v.fuente.ejemplo["values"]) == tuple(n for n, _ in EJEMPLOS + servicio.ejemplos_rte())
    assert not hasattr(rte, "combo_escenario") and not hasattr(rte, "tam_heap")
    v.elegir_ejemplo("esc1_quicksort_anidado.spl")
    v.modo_acceso.set("display")
    resultado = v.compilar()
    binario = resultado.compilacion.binario_e64
    monkeypatch.setattr(servicio, "compilar", lambda *a, **kw: pytest.fail("Se recompiló el programa"))
    monkeypatch.setattr(servicio.CompiladorSPL, "compilar_texto", lambda *a, **kw: pytest.fail("Recompilación"))
    v.ejecutar_ambiente()
    assert v.resultado.compilacion.binario_e64 is binario
    assert v.cuaderno.select() == str(rte)
    assert "= 119" in v.enlazador.resumen_ejecucion.cget("text")
    monkeypatch.setattr(servicio, "ejecutar", lambda *a: pytest.fail("La navegación ejecutó la CPU"))
    maximo = rte.canvas_pila.foto
    assert maximo.profundidad == max(f.profundidad for f in rte._historial)
    assert dict(maximo.display)[maximo.cima.nivel] == maximo.bp
    assert len({m.bp for m in maximo.marcos() if m.funcion == "quicksort"}) > 1
    v.update()
    arbol = rte.tabla_pila.arbol
    arbol.selection_set(arbol.get_children()[1])
    v.update()
    assert rte.canvas_pila.seleccion == maximo.cima.enlace_control
    rte.botones[0].invoke()
    assert not rte.tabla_pila.filas()
    rte.botones[2].invoke()
    assert rte._indice == 1
    rte.botones[1].invoke()
    assert rte._indice == 0
    rte.botones[3].invoke()
    assert rte.canvas_pila.foto is maximo
    rte.botones[4].invoke()
    assert not rte.tabla_pila.filas()
    assert all(f[2] == "—" for f in rte.tabla_display.filas())
    v.reiniciar_cpu()
    assert not rte._historial and rte.canvas_pila.foto is None
    paso = v.ejecutar_paso()
    assert rte.canvas_pila.foto.paso == paso.numero == 1


def test_ambiente_exige_compilacion_vigente(ventana, monkeypatch):
    avisos = []
    monkeypatch.setattr("tkinter.messagebox.showinfo", lambda _, mensaje: avisos.append(mensaje))
    monkeypatch.setattr(servicio, "ejecutar", lambda *_: pytest.fail("Se usó un binario obsoleto"))
    ventana.ejecutar_ambiente()
    assert ventana.compilar().ok
    ventana.modo_acceso.set("display")
    ventana.ejecutar_ambiente()
    ventana.modo_acceso.set("enlaces")
    ventana.politica_heap.set("best-fit")
    ventana.ejecutar_ambiente()
    ventana.politica_heap.set("first-fit")
    ventana.fuente.editor.fijar("int main() { return 23; }")
    ventana.ejecutar_ambiente()
    ventana.fuente.editor.fijar("int main() { return 23 }")
    assert not ventana.compilar().ok
    ventana.ejecutar_ambiente()
    assert len(avisos) == 5 and all("Ctrl+Enter" in mensaje for mensaje in avisos)
