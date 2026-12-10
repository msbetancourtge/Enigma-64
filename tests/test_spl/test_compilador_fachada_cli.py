"""
Pruebas de integración de la fachada CompiladorSPL y del CLI `python -m spl.compilador`
(Taller 02 - Integrante 6).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from spl.compilador import (
    CompiladorSPL,
    ResultadoCompilacion,
    ResultadoEjecucion,
)

RAIZ = Path(__file__).resolve().parent.parent.parent


class TestFachadaCompiladorSPL:
    def test_compila_emite_pre_asm_y_ejecuta_euclides(self, tmp_path):
        fuente = tmp_path / "euclides.spl"
        fuente.write_text(
            """
            #define A_INICIAL 1071
            #define B_INICIAL 462
            int resultado_global = 0;

            function int mcd(int a, int b) {
                while (b != 0) {
                    int r = a % b;
                    a = b;
                    b = r;
                }
                return a;
            }

            int main() {
                resultado_global = mcd(A_INICIAL, B_INICIAL);
                return resultado_global;
            }
            """.strip()
            + "\n",
            encoding="utf-8",
        )

        ruta_asm = tmp_path / "euclides.asm"

        compilador = CompiladorSPL()
        comp = compilador.compilar_archivo(
            fuente,
            emitir_pre=True,
            ruta_salida_asm=ruta_asm,
        )

        assert isinstance(comp, ResultadoCompilacion)
        assert comp.ok, comp.errores
        assert (tmp_path / "euclides.pre").is_file()
        assert "1071" in comp.codigo_pre and "462" in comp.codigo_pre
        assert ruta_asm.is_file()
        # Sin serializacion: solo los textos .pre y .asm; la imagen queda en memoria
        assert sorted(p.name for p in tmp_path.iterdir()) == ["euclides.asm", "euclides.pre", "euclides.spl"]
        assert not hasattr(comp, "bytes_e64")
        assert bytes(comp.binario_e64.codigo[: len(comp.binario_usuario)]) == comp.binario_usuario

        ej = compilador.ejecutar(comp, paso_a_paso=True)
        assert isinstance(ej, ResultadoEjecucion)
        assert ej.detenido
        assert ej.valor_retorno == 21
        assert ej.r5_bits == 21
        assert len(ej.traza) > 10
        assert ej.traza[0].pc == 0x00200000
        assert ej.traza[-1].instruccion == "HLT"
        assert "[Dir 0x00200000 (.text+0x0000" in ej.volcado_binario_ram
        # El volcado muestra el tramo del programa; el runtime RTE enlazado detras se resume
        tam_programa = CompiladorSPL._limite_codigo_usuario(comp) - comp.direccion_base
        assert f"Base .text: 0x00200000 ({tam_programa} B)" in ej.volcado_binario_ram
        if comp.rutinas_runtime:
            assert "rutinas del runtime en RAM desde" in ej.volcado_binario_ram
        assert "ENTER 24" in ej.volcado_binario_ram
        assert ("resultado_global", "int", comp.direccion_datos, 21) in ej.globales_en_ram

    def test_fpu_enlazada_como_segundo_modulo_y_traza_con_fpu(self):
        fuente = """
        float main() {
            float x = 3.5;
            return x * 2.0 + 1.0;
        }
        """
        compilador = CompiladorSPL()
        comp = compilador.compilar(fuente, incluir_fpu_en_binario=True)
        assert comp.ok, comp.errores
        # El enlazador ubica .text del programa, .text de la FPU, el .text del runtime RTE
        # (RT_CHECK_STACK en cada prologo) y despues las reservas: DATOS,
        # RT_HEAP_ESTADO y la cola/metadatos del recolector.
        mapa = [(u.modulo, u.seccion) for u in comp.enlace.mapa]
        assert mapa == [
            ("programa", ".text"), ("fpu", ".text"),
            ("rt_heap", ".text"), ("rt_gc", ".text"), ("rt_errores", ".text"),
            ("programa", ".bss"), ("rt_heap", ".bss"), ("rt_gc", ".bss"),
        ]
        assert comp.enlace.simbolos["FMUL"] > comp.direccion_base
        assert comp.direccion_datos >= comp.direccion_base + len(comp.binario_usuario)

        ej = compilador.ejecutar(comp, paso_a_paso=True, incluir_fpu=True)
        assert ej.valor_retorno == 8.0
        assert any(p.en_fpu for p in ej.traza)
        pasos_fpu = [p for p in ej.traza if p.en_fpu]
        assert any(p.instruccion != "?" and p.instruccion != "[FPU IEEE 754]" for p in pasos_fpu)
        assert len(ej.resumir_traza(incluir_fpu=False)) < len(ej.traza)

    def test_reporta_errores_por_etapa(self):
        compilador = CompiladorSPL()

        c_pre = compilador.compilar_texto('#include "no_existe_jamas_12345.h"\nint main() { return 0; }')
        assert not c_pre.ok and c_pre.errores[0].etapa == "preprocesador"

        c_lex = compilador.compilar_texto("int main() { int x = @; return 0; }")
        assert not c_lex.ok and c_lex.errores[0].etapa == "lexico"

        c_sin = compilador.compilar_texto("int main() { int x = ; return 0; }")
        assert not c_sin.ok and c_sin.errores[0].etapa == "sintactico"

        c_sem = compilador.compilar_texto("int main() { return no_declarada; }")
        assert not c_sem.ok and c_sem.errores[0].etapa == "semantico"


class TestCLICompiladorSPL:
    def test_cli_compilar_emitir_pre_binario_y_paso_a_paso(self, tmp_path):
        src = tmp_path / "prog.spl"
        src.write_text(
            """
            #define FACTOR 3
            int total = 0;
            int main() {
                total = 7 * FACTOR;
                return total;
            }
            """.strip()
            + "\n",
            encoding="utf-8",
        )
        asm_out = tmp_path / "salida.asm"

        res = subprocess.run(
            [
                sys.executable,
                "-m",
                "spl.compilador",
                str(src),
                "-o",
                str(asm_out),
                "--emitir-pre",
                "--binario",
                "--ejecutar",
                "--paso-a-paso",
                "--sin-asm",
            ],
            capture_output=True,
            text=True,
            cwd=str(RAIZ),
        )
        assert res.returncode == 0, res.stderr
        assert (tmp_path / "prog.pre").is_file()
        assert asm_out.is_file()
        assert not list(tmp_path.glob("*.e64"))
        assert "00010100" in res.stdout
        assert "rel. a 0x00200000" in res.stdout
        assert "R5 (RV) = 0x0000000000000015 = 21  (int)" in res.stdout
        assert "total = 21" in res.stdout

    def test_cli_error_semantico_devuelve_1_y_cpu_devuelve_2(self, tmp_path):
        err_src = tmp_path / "err.spl"
        err_src.write_text("int main() { return falta; }\n", encoding="utf-8")
        res1 = subprocess.run(
            [sys.executable, "-m", "spl.compilador", str(err_src), "--compilar"],
            capture_output=True,
            text=True,
            cwd=str(RAIZ),
        )
        assert res1.returncode == 1
        assert "[SEMANTICO]" in res1.stderr

        div0_src = tmp_path / "div0.spl"
        div0_src.write_text("int main() { int a = 5; int b = 0; return a / b; }\n", encoding="utf-8")
        res2 = subprocess.run(
            [sys.executable, "-m", "spl.compilador", str(div0_src), "--ejecutar", "--sin-asm"],
            capture_output=True,
            text=True,
            cwd=str(RAIZ),
        )
        assert res2.returncode == 2
        assert "DivisionPorCero" in res2.stderr
