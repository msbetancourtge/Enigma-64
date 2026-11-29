"""
Pruebas de la pestana del Compilador SPL -> Enigma-64 (Taller 02, Integrante 5).

La primera mitad prueba el servicio sin pantalla sobre la maquina compartida:
compilar, cargar en RAM con CargadorEnigma, avanzar paso a paso (por
instruccion y atravesando la FPU) y ejecutar hasta HLT contrastando R5 con el
resultado esperado de cada ejemplo. La segunda mitad monta el panel con
widgets reales y se omite si no hay servidor grafico.

Autor: Integrante 5 Maicol Sebastian Olarte Ramirez - Generador de codigo e interfaz
"""

from __future__ import annotations

import tkinter as tk

import pytest

from enigma64.ui.core.bus import BusEventos, Evento
from enigma64.ui.core.tema import aplicar_tema
from enigma64.ui.servicios import AdaptadorCompiladorSPL, construir_maquina
from enigma64.ui.servicios.puertos import ServicioNoDisponible
from enigma64.ui.servicios.traduccion import EJEMPLOS_SPL

CLAVES = tuple(e["clave"] for e in EJEMPLOS_SPL)


@pytest.fixture
def maquina():
    return construir_maquina()


@pytest.fixture
def servicio(maquina):
    assert maquina.compilador_spl.disponible, maquina.compilador_spl.motivo
    return maquina.compilador_spl


def _compilar(servicio, clave):
    e = servicio.ejemplo(clave)
    c = servicio.compilar(e["expresion"], e["declaraciones"])
    assert c.ok, c.errores
    return c


# ===========================================================================
# Servicio
# ===========================================================================


def test_la_fabrica_entrega_el_servicio_del_compilador(maquina):
    assert isinstance(maquina.compilador_spl, AdaptadorCompiladorSPL)
    assert maquina.compilador_spl.memoria is maquina.memoria
    assert maquina.compilador_spl.cargador is maquina.cargador
    assert maquina.compilador_spl.registros is maquina.registros


@pytest.mark.parametrize("clave", CLAVES)
def test_cada_ejemplo_compila_ejecuta_y_verifica(servicio, clave):
    if not servicio.puede_ejecutar:
        pytest.skip("falta la Unidad de Control")
    c = _compilar(servicio, clave)
    servicio.enviar_a_ram(c)
    estado = servicio.ejecutar()
    assert estado["detenido"]
    veredicto = servicio.verificar(clave, servicio.resultado()["valor"])
    assert veredicto["ok"], veredicto


def test_la_carga_usa_la_ram_compartida_y_siembra_las_globales(servicio, maquina):
    c = _compilar(servicio, "flotante_mixto")
    informe = servicio.enviar_a_ram(c, {"k": "5"})
    assert informe["direccion_base"] == 0x00200000
    assert informe["globales_sembradas"] == 2
    assert maquina.registros.banco.pc == 0x00200000
    globales = {nombre: valor for nombre, _t, _d, valor in servicio.leer_globales()}
    assert globales == {"g": 4.0, "k": 5}


def test_valor_para_una_global_inexistente_es_error(servicio):
    c = _compilar(servicio, "flotante_mixto")
    with pytest.raises(Exception, match="no es una variable global"):
        servicio.enviar_a_ram(c, {"zz": 1})


def test_paso_a_paso_por_instruccion_recorre_la_fpu(servicio):
    if not servicio.puede_ejecutar:
        pytest.skip("falta la Unidad de Control")
    c = _compilar(servicio, "flotante_mixto")
    servicio.enviar_a_ram(c)
    pasos = []
    while not servicio.detenido:
        pasos.append(servicio.paso())
    assert pasos[0].pc == 0x00200000 and pasos[0].instruccion.startswith("ADDI SP")
    assert any(p.en_fpu for p in pasos)
    assert pasos[-1].instruccion == "HLT" and pasos[-1].detenido
    assert servicio.resultado()["valor"] == 13.0


def test_paso_fuente_atraviesa_cada_call_de_la_fpu(servicio):
    if not servicio.puede_ejecutar:
        pytest.skip("falta la Unidad de Control")
    c = _compilar(servicio, "flotante_mixto")
    servicio.enviar_a_ram(c)
    vistos, ocultas = [], 0
    while not servicio.detenido:
        paso, n = servicio.paso_fuente()
        vistos.append(paso)
        ocultas += n
    instrucciones_usuario = sum(1 for d in c.mapa_pc if d < c.fin_usuario)
    assert len(vistos) == instrucciones_usuario       # recta: cada instruccion una vez
    assert not any(p.en_fpu for p in vistos)
    assert ocultas > 100                                 # FMUL, FPU_INT_TO_FLOAT y FADD
    assert servicio.resultado() == {"tipo": "float", "bits": 0x402A000000000000,
                                    "hex": "0x402A000000000000", "valor": 13.0}


def test_la_linea_asm_corresponde_al_pc(servicio):
    c = _compilar(servicio, "aritmetica_entera")
    servicio.enviar_a_ram(c)
    linea = servicio.linea_asm(servicio.pc_actual())
    assert c.lineas_asm[linea - 1].strip().startswith("ADDI SP, R0")


def test_el_volcado_binario_es_de_ceros_y_unos(servicio):
    c = _compilar(servicio, "aritmetica_entera")
    texto = servicio.binario_en_bits(c)
    fila = next(l for l in texto.splitlines() if l.startswith("[Dir 0x00200000"))
    bits = fila.split("] ", 1)[1].split("->")[0].split()
    assert bits and all(set(b) <= {"0", "1"} and len(b) == 8 for b in bits)


def test_los_errores_vuelven_en_el_resultado(servicio):
    c = servicio.compilar("x +* 1", "int x;")
    assert not c.ok and c.errores[0][0] == "sintactico"
    with pytest.raises(ValueError):
        servicio.enviar_a_ram(c)


def test_avanzar_sin_programa_cargado_es_error(servicio):
    if not servicio.puede_ejecutar:
        pytest.skip("falta la Unidad de Control")
    with pytest.raises(ValueError, match="cargue"):
        servicio.paso()


def test_sin_cpu_el_servicio_explica_que_falta(maquina):
    sin_cpu = AdaptadorCompiladorSPL(memoria=maquina.memoria, cargador=maquina.cargador,
                                     cpu=None, registros=maquina.registros)
    assert sin_cpu.disponible and not sin_cpu.puede_ejecutar
    sin_cpu.enviar_a_ram(_compilar(sin_cpu, "aritmetica_entera"))
    with pytest.raises(ServicioNoDisponible, match="Unidad de Control"):
        sin_cpu.ejecutar()


# ===========================================================================
# Panel (necesita servidor grafico)
# ===========================================================================


def _raiz():
    try:
        ventana = tk.Tk()
    except Exception:
        return None
    ventana.withdraw()
    aplicar_tema(ventana)
    return ventana


@pytest.fixture(scope="module")
def raiz():
    ventana = _raiz()
    if ventana is None:
        pytest.skip("se necesita un servidor grafico para crear widgets")
    yield ventana
    ventana.destroy()


@pytest.fixture
def panel(raiz, maquina):
    from enigma64.ui.paneles.panel_compilador_spl import PanelCompiladorSPL

    panel = PanelCompiladorSPL(raiz, servicio=maquina.compilador_spl, bus=BusEventos())
    panel.pack(fill="both", expand=True)
    panel.preparar_demo()
    raiz.update_idletasks()
    yield panel
    panel.destroy()


def _nombre(panel, clave):
    return next(n for n, e in panel._ejemplos.items() if e["clave"] == clave)


def test_el_panel_arranca_con_un_ejemplo_compilado(panel):
    assert panel.compilacion.ok
    assert "CALL FMUL" in panel.salida.obtener()
    assert panel.titulo_resultado.cget("text") == "COMPILACION CORRECTA"
    assert "disabled" not in panel.boton_enviar.state()
    assert "disabled" in panel.boton_paso.state()          # aun no esta en RAM
    assert not panel.bus.errores, panel.bus.errores


def test_el_panel_carga_y_publica_en_el_bus(panel):
    recibidos = []
    panel.bus.suscribir(Evento.PROGRAMA_CARGADO, recibidos.append)
    panel.enviar()
    assert recibidos and recibidos[0].get("direccion_base") == 0x00200000
    assert panel.titulo_resultado.cget("text").startswith("PROGRAMA EN RAM")
    linea = panel.linea_resaltada()
    assert linea and "ADDI SP, R0" in panel.salida.texto.get(f"{linea}.0", f"{linea}.end")


def test_el_panel_avanza_paso_a_paso_y_resalta_el_pc(panel):
    if not panel.servicio.puede_ejecutar:
        pytest.skip("falta la Unidad de Control")
    avances = []
    panel.bus.suscribir(Evento.CPU_AVANZO, avances.append)
    panel.enviar()
    inicial = panel.linea_resaltada()
    panel.paso()
    assert panel.linea_resaltada() > inicial
    assert "0x00200000  ADDI SP, R0" in panel.traza.obtener()
    while not panel.servicio.detenido:
        panel.paso_fuente()
    assert avances
    assert panel.titulo_resultado.cget("text").startswith("VERIFICADO")
    assert "instrucciones dentro de la FPU" in panel.traza.obtener()


@pytest.mark.parametrize("clave", ("aritmetica_entera", "newton_raiz", "cortocircuito"))
def test_el_panel_ejecuta_y_verifica(panel, clave):
    if not panel.servicio.puede_ejecutar:
        pytest.skip("falta la Unidad de Control")
    panel.abrir_ejemplo(_nombre(panel, clave))
    panel.enviar()
    panel.ejecutar()
    assert panel.titulo_resultado.cget("text").startswith("VERIFICADO")


def test_el_panel_usa_los_valores_del_usuario(panel):
    if not panel.servicio.puede_ejecutar:
        pytest.skip("falta la Unidad de Control")
    panel.valores.set("g = 1.0, k = 10")
    panel.compilar()
    panel.enviar()
    panel.ejecutar()
    assert "= 12.5" in panel.detalle_resultado.cget("text")
    assert panel.titulo_resultado.cget("text").startswith("NO COINCIDE")


def test_el_panel_alterna_la_vista_binaria(panel):
    panel.alternar_vista()
    texto = panel.salida.obtener()
    assert texto.startswith("; Volcado binario") and "-> CALL FMUL" in texto
    panel.alternar_vista()
    assert "CALL FMUL" in panel.salida.obtener() and "[Dir" not in panel.salida.obtener()


def test_el_panel_marca_los_errores_y_bloquea_la_carga(panel):
    panel.expresion.fijar("g +* 1")
    panel.compilar()
    assert not panel.compilacion.ok
    assert "disabled" in panel.boton_enviar.state()
    assert panel.expresion.texto.tag_ranges("error")
    assert panel.titulo_resultado.cget("text") == "EL PROGRAMA TIENE ERRORES"
