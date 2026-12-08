"""
Suite de Integración del Orquestador SPL (spl/pipeline.py) — Enigma-64.

Un programa recorre las 4 etapas y la salida de cada una es la entrada de la siguiente:
  1. Preprocesador        .spl -> .pre
  2. Compilador           .pre -> .asm
  3. Ensamblador          .asm -> módulos objeto reubicables
  4. Enlazador-Cargador   módulos -> imagen absoluta en RAM, ejecutada en la CPU hasta HLT
Incluye la CLI (python -m spl) y la verificación del módulo C de tablas.
"""

from __future__ import annotations

import io
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

from enigma64.ensamblador import ensamblar_modulo
from spl import OrquestadorSPL, verificar_modulo_c_tablas
from spl.__main__ import main as cli_spl
from spl.pipeline import DIR_COMPILADOR_C, DIR_INCLUDE_DEFAULT, DIR_PROGRAMAS_TALLER02, DIR_SPL

PROGRAMA_CON_MACROS = (
    '#include "enigma64.h"\n'
    "#define FACTOR 2\n"
    "int total;\n"
    "// comentario que el preprocesador elimina\n"
    "int main() {\n"
    "    total = TAM_PALABRA * FACTOR + 2;\n"
    "    return total;\n"
    "}\n"
)


class TestCuatroEtapasEncadenadas:
    """Cada etapa recibe la salida de la anterior y el programa corre en la CPU."""

    def setup_method(self) -> None:
        self.res = OrquestadorSPL().compilar_y_ejecutar_spl(PROGRAMA_CON_MACROS, es_archivo=False)
        self.comp = self.res.compilacion

    def test_etapa_1_preprocesador_expande_include_y_define(self) -> None:
        assert self.res.exito and self.comp.errores == []
        pre = self.comp.codigo_pre
        assert "total = 64 * 2 + 2;" in pre
        assert "#define" not in pre and "comentario" not in pre
        assert self.comp.preprocesamiento.macros["TAM_PALABRA"] == "64"

    def test_etapa_2_compila_el_pre_hasta_el_asm(self) -> None:
        asm = self.comp.asm_usuario
        assert "FN_main:" in asm and ".bss DATOS" in asm
        assert "LA R3, DATOS+0" in asm    # global 'total', direccionada en la zona reubicable
        assert self.comp.tablas_lexicas.tabla_num.total >= 2   # 64 y 2 vienen del .pre

    def test_etapa_3_ensambla_el_asm_en_un_modulo_reubicable(self) -> None:
        programa, *runtime = self.comp.ensamblado.modulos
        # Detras del programa van los modulos del runtime RTE (RT_CHECK_STACK en cada prologo)
        assert [m.nombre for m in runtime] == ["rt_heap", "rt_gc", "rt_errores"]
        assert programa.nombre == "programa"
        mismo = ensamblar_modulo(self.comp.asm_usuario)
        assert programa.seccion(".text").contenido == mismo.seccion(".text").contenido
        assert {m.nombre_tipo for m in programa.reubicaciones} >= {"ABS32", "HI16", "LO16"}

    def test_etapa_4_enlaza_carga_en_ram_y_ejecuta(self) -> None:
        enlace = self.comp.enlace
        imagen = enlace.binario
        base = enlace.direccion_base
        ej = self.res.ejecucion
        en_ram = bytes(ej.ram.mem_read(base + i, 1, check_alignment=False)[0] for i in range(len(imagen.codigo)))
        assert en_ram == imagen.codigo
        assert ej.detenido and ej.valor_retorno == 130
        assert ("total", "int", self.comp.direccion_datos, 130) in ej.globales_en_ram

    def test_informe_muestra_las_cuatro_etapas(self) -> None:
        informe = self.res.generar_informe(max_pasos_traza=5)
        for cabecera in ("[ETAPA 1/4] PREPROCESADOR (.spl -> .pre)",
                         "[ETAPA 2/4] COMPILADOR (.pre -> .asm)",
                         "[ETAPA 3/4] ENSAMBLADOR (.asm -> módulos objeto reubicables)",
                         "[ETAPA 4/4] ENLAZADOR-CARGADOR (módulos -> imagen absoluta en RAM) Y CPU ENIGMA-64"):
            assert cabecera in informe
        assert "Módulo 'programa'" in informe
        assert "Retorno R5 (RV)          : 130" in informe
        assert "ESTADO GLOBAL: EXITOSO" in informe


class TestErroresDetienenLaCadena:
    def test_error_sintactico_no_llega_al_ensamblador(self) -> None:
        res = OrquestadorSPL().compilar_y_ejecutar_spl("int main() { int x = ; return 0; }", es_archivo=False)
        assert not res.exito and res.ejecucion is None and res.compilacion.ensamblado is None
        assert res.compilacion.errores[0].etapa == "sintactico"
        informe = res.generar_informe()
        assert "[SINTACTICO]" in informe and "[ETAPA 3/4]" not in informe
        assert "ESTADO GLOBAL: CON ERRORES" in informe

    def test_archivo_inexistente_es_error_del_preprocesador(self) -> None:
        res = OrquestadorSPL().compilar_y_ejecutar_spl(DIR_SPL / "no_existe.spl")
        assert not res.exito and res.compilacion.errores[0].etapa == "preprocesador"


class TestCLIOrquestadorYCompilacionCruzada:
    """Interfaz de línea de comandos (python -m spl) y Makefiles."""

    def test_cli_corre_un_archivo_con_macros_de_linea_de_comandos(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ruta = Path(tmp) / "programa.spl"
            ruta.write_text("int main() { return VALOR * 2; }\n", encoding="utf-8")
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = cli_spl(["--spl", str(ruta), "-D", "VALOR=21"])
        salida = buf.getvalue()
        assert code == 0
        assert "[ETAPA 4/4] ENLAZADOR-CARGADOR" in salida
        assert "Retorno R5 (RV)          : 42 (0x000000000000002A)" in salida

    def test_cli_con_un_programa_con_errores_devuelve_1(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ruta = Path(tmp) / "malo.spl"
            ruta.write_text("int main() { return falta; }\n", encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                assert cli_spl(["--spl", str(ruta)]) == 1

    def test_cli_verificar_c_solo_verifica(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli_spl(["--verificar-c"])
        assert code == 0
        assert buf.getvalue().startswith("[VERIFICACIÓN C/MAKEFILE]")
        assert "PIPELINE" not in buf.getvalue()

    def test_verificacion_modulo_c_y_makefiles_existen(self) -> None:
        ok, mensaje = verificar_modulo_c_tablas()
        assert ok is True
        assert "tablas_simbolos" in mensaje or "GCC" in mensaje
        assert (DIR_COMPILADOR_C / "Makefile").is_file()
        assert (DIR_INCLUDE_DEFAULT / "enigma64.h").is_file()
        assert (DIR_SPL.parent / "Makefile").is_file()
        assert len(list(DIR_PROGRAMAS_TALLER02.glob("*.spl"))) == 5
