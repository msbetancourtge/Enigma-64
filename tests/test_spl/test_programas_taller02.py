"""
Suite de Pruebas E2E de los 5 Programas Complejos del Taller # 02 — Enigma-64.

Responsabilidad: Integrante 7 (Literal f, Pipeline E2E y Traza Paso a Paso)
Valida para cada uno de los 5 programas en spl/compilador/programas_taller02/:
  1. Emisión de código precompilado (.pre) vía Preprocesador SPL.
  2. Compilación completa sin errores (Lexer -> Parser LALR(1) -> Semántico -> Generador ASM -> .e64).
  3. Volcado binario estricto en bits (0s y 1s) desde CargadorEnigma / RAMMemory.
  4. Ejecución paso a paso en la CPU Enigma-64 hasta HLT con traza de registros/banderas.
  5. Verificación exacta del registro de retorno R5 (RV), patrones IEEE 754 y celdas en RAMMemory.
  6. Integración en OrquestadorSPL (spl/pipeline.py) y CLI (python -m spl --taller02).
"""

from __future__ import annotations

import io
import math
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from spl import (
    DIR_PROGRAMAS_TALLER02,
    PROGRAMAS_TALLER02,
    OrquestadorSPL,
    ResultadoCompilacionPipeline,
)
from spl.__main__ import main as cli_spl
from spl.compilador.generador import a_con_signo_64, bits_a_float


def _buscar_global(resultado: ResultadoCompilacionPipeline, nombre: str):
    for g in resultado.compilacion.globales:
        if g.nombre == nombre:
            return g
    raise AssertionError(f"Símbolo global '{nombre}' no encontrado en la tabla semántica")


def _leer_int64_ram(resultado: ResultadoCompilacionPipeline, direccion: int) -> int:
    assert resultado.ejecucion is not None
    dato, _ = resultado.ejecucion.ram.mem_read(direccion, 8)
    assert dato is not None
    return a_con_signo_64(dato)


def _leer_bits64_ram(resultado: ResultadoCompilacionPipeline, direccion: int) -> int:
    assert resultado.ejecucion is not None
    dato, _ = resultado.ejecucion.ram.mem_read(direccion, 8)
    assert dato is not None
    return dato


class TestProgramasTaller02E2E:
    """Ejecuta y verifica los 5 programas complejos obligatorios del Literal f."""

    def setup_method(self) -> None:
        self.orquestador = OrquestadorSPL()

    def test_existen_los_cinco_archivos_spl(self) -> None:
        assert len(PROGRAMAS_TALLER02) == 5
        for _, nombre_archivo, _ in PROGRAMAS_TALLER02:
            ruta = DIR_PROGRAMAS_TALLER02 / nombre_archivo
            assert ruta.is_file(), f"Falta archivo fuente SPL: {ruta}"

    def test_prog1_euclides_mcd_y_traza_paso_a_paso(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ruta_pre = Path(tmp) / "prog1_euclides.pre"
            res = self.orquestador.ejecutar_programa_taller02(
                1, emitir_pre=True, ruta_salida_pre=ruta_pre, paso_a_paso=True
            )
            assert res.exito is True
            assert res.compilacion.errores == []
            assert ruta_pre.is_file()
            pre_txt = ruta_pre.read_text(encoding="utf-8")
            assert "1071" in pre_txt and "462" in pre_txt
            assert "#define" not in pre_txt

        ej = res.ejecucion
        assert ej is not None
        assert ej.detenido is True
        assert ej.valor_retorno == 21
        assert ej.r5_bits == 0x0000000000000015
        assert len(ej.traza) == ej.instrucciones_ejecutadas
        assert ej.traza[-1].detenido is True

        # Volcado binario puro en 0s y 1s
        assert "[Dir 0x00200000" in res.volcado_binario
        assert "0000" in res.volcado_binario or "0001" in res.volcado_binario

        # Verificación en RAM de ambas globales
        g1 = _buscar_global(res, "resultado_mcd")
        g2 = _buscar_global(res, "resultado_mcd2")
        assert _leer_int64_ram(res, res.compilacion.direccion_datos + g1.desplazamiento) == 21
        assert _leer_int64_ram(res, res.compilacion.direccion_datos + g2.desplazamiento) == 6

    def test_prog2_newton_raphson_ieee754_y_fpu(self) -> None:
        res = self.orquestador.ejecutar_programa_taller02(2, paso_a_paso=True)
        assert res.exito is True
        assert res.compilacion.errores == []

        # Verificar enlace de subrutinas reales de la FPU IEEE 754
        rutinas = set(res.compilacion.rutinas_fpu)
        assert {"FADD", "FSUB", "FMUL", "FDIV", "FCMP", "FPU_INT_TO_FLOAT"}.issubset(rutinas)

        ej = res.ejecucion
        assert ej is not None
        assert ej.detenido is True
        assert ej.valor_retorno == pytest.approx(5.0, abs=1e-12)
        assert ej.r5_bits == 0x4014000000000000

        # Verificar ambas raíces en RAM global contra el oráculo IEEE 754
        g25 = _buscar_global(res, "raiz_25")
        g2 = _buscar_global(res, "raiz_2")
        bits_25 = _leer_bits64_ram(res, res.compilacion.direccion_datos + g25.desplazamiento)
        bits_2 = _leer_bits64_ram(res, res.compilacion.direccion_datos + g2.desplazamiento)
        assert bits_25 == 0x4014000000000000
        assert bits_a_float(bits_2) == pytest.approx(math.sqrt(2.0), rel=1e-12)

        # La traza incluye instrucciones de usuario y de la FPU
        assert len(ej.resumir_traza(incluir_fpu=False)) > 0
        assert len(ej.traza) > len(ej.resumir_traza(incluir_fpu=False))

    def test_prog3_vectores_1d_ordenamiento_y_busqueda_binaria(self) -> None:
        res = self.orquestador.ejecutar_programa_taller02(3, paso_a_paso=True)
        assert res.exito is True
        assert res.compilacion.errores == []

        ej = res.ejecucion
        assert ej is not None
        assert ej.detenido is True
        assert ej.valor_retorno == 4

        # Verificar el arreglo 1D ordenado en RAM contigua (8 celdas de 8 bytes)
        g_datos = _buscar_global(res, "datos")
        base_datos = res.compilacion.direccion_datos + g_datos.desplazamiento
        arreglo_ram = [_leer_int64_ram(res, base_datos + 8 * i) for i in range(8)]
        assert arreglo_ram == [4, 8, 15, 16, 23, 42, 50, 99]

        g_idx = _buscar_global(res, "indice_encontrado")
        assert _leer_int64_ram(res, res.compilacion.direccion_datos + g_idx.desplazamiento) == 4

    def test_prog4_matrices_2d_row_major_y_traza(self) -> None:
        res = self.orquestador.ejecutar_programa_taller02(4, paso_a_paso=True)
        assert res.exito is True
        assert res.compilacion.errores == []

        ej = res.ejecucion
        assert ej is not None
        assert ej.detenido is True
        assert ej.valor_retorno == 41

        # Verificar cabecera [Base-16]=F=2, [Base-8]=C=2 y celdas Row-Major de C[2][2]
        g_c = _buscar_global(res, "C")
        base_c = res.compilacion.direccion_datos + g_c.desplazamiento
        assert _leer_int64_ram(res, base_c - 16) == 2
        assert _leer_int64_ram(res, base_c - 8) == 2
        celdas_c = [_leer_int64_ram(res, base_c + 8 * k) for k in range(4)]
        assert celdas_c == [16, 20, 13, 25]

        g_traza = _buscar_global(res, "traza_c")
        assert _leer_int64_ram(res, res.compilacion.direccion_datos + g_traza.desplazamiento) == 41

    def test_prog5_tda_registros_switch_y_punto_flotante(self) -> None:
        res = self.orquestador.ejecutar_programa_taller02(5, paso_a_paso=True)
        assert res.exito is True
        assert res.compilacion.errores == []

        ej = res.ejecucion
        assert ej is not None
        assert ej.detenido is True
        assert ej.valor_retorno == pytest.approx(40.5, abs=1e-12)
        assert ej.r5_bits == 0x4044400000000000

        # Verificar campos alineados a 8 bytes de s1 y s2 en RAM
        g_s1 = _buscar_global(res, "s1")
        base_s1 = res.compilacion.direccion_datos + g_s1.desplazamiento
        assert _leer_int64_ram(res, base_s1 + 0) == 1
        assert _leer_int64_ram(res, base_s1 + 8) == 1
        assert bits_a_float(_leer_bits64_ram(res, base_s1 + 16)) == pytest.approx(12.5)
        assert bits_a_float(_leer_bits64_ram(res, base_s1 + 24)) == pytest.approx(2.0)
        assert bits_a_float(_leer_bits64_ram(res, base_s1 + 32)) == pytest.approx(25.0)

        g_s2 = _buscar_global(res, "s2")
        base_s2 = res.compilacion.direccion_datos + g_s2.desplazamiento
        assert _leer_int64_ram(res, base_s2 + 0) == 2
        assert _leer_int64_ram(res, base_s2 + 8) == 2
        assert bits_a_float(_leer_bits64_ram(res, base_s2 + 16)) == pytest.approx(10.0)
        assert bits_a_float(_leer_bits64_ram(res, base_s2 + 24)) == pytest.approx(5.5)
        assert bits_a_float(_leer_bits64_ram(res, base_s2 + 32)) == pytest.approx(15.5)


class TestOrquestadorSPLTaller02YCLI:
    """Verifica el pipeline consolidado del Taller # 02 y la CLI python -m spl --taller02."""

    def test_ejecutar_todos_programas_taller02_y_generar_informes(self) -> None:
        orq = OrquestadorSPL()
        resultados = orq.ejecutar_todos_programas_taller02(paso_a_paso=True)
        assert len(resultados) == 5
        esperados = [21, 5.0, 4, 41, 40.5]
        for res, esperado in zip(resultados, esperados):
            assert res.exito is True
            assert res.ejecucion is not None
            assert res.ejecucion.valor_retorno == pytest.approx(esperado, abs=1e-12)
            informe = res.generar_informe(incluir_pre=True, incluir_binario=True, max_pasos_traza=10)
            assert "[ETAPA 1/4] PREPROCESADOR (.spl -> .pre)" in informe
            assert "[ETAPA 2/4] COMPILADOR (.pre -> .asm)" in informe
            assert "[ETAPA 3/4] ENSAMBLADOR (.asm -> módulos objeto reubicables)" in informe
            assert "[ETAPA 4/4] ENLAZADOR-CARGADOR" in informe and "Volcado binario (0s y 1s)" in informe
            assert "ESTADO GLOBAL: EXITOSO" in informe

    def test_cli_taller02_programa_individual(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli_spl(["--taller02", "1"])
        salida = buf.getvalue()
        assert code == 0
        assert "ALGORITMO DE EUCLIDES" in salida
        assert "Retorno R5 (RV)          : 21 (0x0000000000000015)" in salida
        assert "ESTADO GLOBAL: EXITOSO" in salida

    def test_programa_taller02_numero_invalido_lanza_error(self) -> None:
        orq = OrquestadorSPL()
        with pytest.raises(ValueError):
            orq.ejecutar_programa_taller02(99)
