"""
Ensamblador -> módulo reubicable -> enlazador en el flujo del compilador SPL.

1. ensamblar_modulo: secciones, símbolos y marcas ABS32 / HI16 / LO16; pseudoinstrucción LA
   y directiva .bss.
2. CompiladorSPL: el programa ya no depende de 0x00200000; los cinco programas del Taller 02
   dan el mismo resultado cargados en dos bases distintas.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from enigma64 import CPU, BancoRegistros, CargadorEnigma, RAMMemory
from enigma64.ensamblador import ErrorEnsamblador, ensamblar, ensamblar_modulo
from enigma64.fpu import CODIGO_FPU_ASM, modulo_fpu
from spl.compilador import CompiladorSPL
from spl.enlazador import EnlazadorEnigma
from spl.enlazador.objeto import REUB_ABS32, REUB_HI16, REUB_LO16

RAIZ = Path(__file__).resolve().parent.parent.parent
PROGRAMAS = sorted((RAIZ / "spl" / "compilador" / "programas_taller02").glob("*.spl"))
BASES = (0x00200000, 0x00340000)


def _ejecutar_enlazado(resultado_enlace) -> BancoRegistros:
    ram, banco = RAMMemory(), BancoRegistros()
    cpu = CPU(ram=ram, banco=banco)
    CargadorEnigma(ram=ram, banco=banco, cpu=cpu).cargar_binario(resultado_enlace.binario)
    cpu.ejecutar(max_ciclos=10_000)
    return banco


class TestEnsamblarModulo:
    @pytest.mark.parametrize("base", [0x00200000, 0x00340000, 0x00300008])
    def test_fpu_enlazada_en_cualquier_base_es_igual_al_ensamblado_absoluto(self, base):
        enlace = EnlazadorEnigma([modulo_fpu()]).enlazar(base)
        assert bytes(enlace.binario.codigo) == ensamblar(CODIGO_FPU_ASM, base)

    def test_la_lleva_hi16_y_lo16_y_carga_la_direccion(self):
        modulo = ensamblar_modulo("SPL_INICIO:\n    LA R3, DATOS+8\n    HLT\n.bss DATOS, 16\n")
        assert [(m.offset, m.tipo, m.sumando) for m in modulo.reubicaciones] == [
            (2, REUB_HI16, 8), (10, REUB_LO16, 8),
        ]
        # Base elegida para que lo16 tenga el bit 15 encendido (ADDI extiende el signo)
        enlace = EnlazadorEnigma([modulo]).enlazar(0x00347FF0)
        datos = enlace.simbolos["DATOS"]
        assert datos == 0x00348000 and (datos + 8) & 0x8000
        assert bytes(enlace.binario.codigo[:12]) == ensamblar(f"LA R3, 0x{datos + 8:08X}")
        assert _ejecutar_enlazado(enlace).leer(3) == datos + 8

    def test_jmp_y_call_llevan_abs32_e_importan_lo_que_no_definen(self):
        modulo = ensamblar_modulo("SPL_INICIO:\n    CALL FADD\n    JMP fin\nfin:\n    HLT\n")
        assert [(m.offset, m.tipo) for m in modulo.reubicaciones] == [(1, REUB_ABS32), (6, REUB_ABS32)]
        assert [s.nombre for s in modulo.importaciones] == ["FADD"]
        assert modulo.entrada == (0, 0)

    def test_salto_condicional_a_otro_modulo_es_error(self):
        with pytest.raises(ErrorEnsamblador, match="mismo modulo"):
            ensamblar_modulo("    JZ FADD\n")

    def test_etiqueta_como_inmediato_es_error(self):
        with pytest.raises(ErrorEnsamblador, match="use LA"):
            ensamblar_modulo("x:\n    ADDI R1, R0, x\n")

    def test_bss_solo_con_el_enlazador(self):
        with pytest.raises(ErrorEnsamblador, match="ensamblar_modulo"):
            ensamblar("    HLT\n.bss DATOS, 8\n")


class TestCompiladorReubicable:
    def test_hay_cinco_programas(self):
        assert len(PROGRAMAS) == 5

    @pytest.mark.parametrize("ruta", PROGRAMAS, ids=lambda r: r.stem)
    def test_mismo_resultado_en_dos_bases(self, ruta):
        resultados = []
        for base in BASES:
            compilador = CompiladorSPL(direccion_base=base)
            comp = compilador.compilar_archivo(ruta)
            assert comp.ok, comp.errores
            assert comp.direccion_base == base and comp.direccion_datos > base
            ej = compilador.ejecutar(comp)
            assert ej.detenido
            tam = comp.resultado_semantico.tabla.tamano_datos_globales
            region = bytes(
                ej.ram.mem_read(comp.direccion_datos + i, 1, check_alignment=False)[0] for i in range(tam)
            )
            resultados.append((ej.r5_bits, region))
        assert resultados[0] == resultados[1]

    def test_sin_direcciones_fijas_y_con_reubicaciones(self):
        comp = CompiladorSPL().compilar_archivo(
            RAIZ / "spl" / "compilador" / "programas_taller02" / "prog2_newton_ieee754.spl"
        )
        assert comp.ok, comp.errores
        assert "0x00201000" not in comp.asm_usuario and "0x00300000" not in comp.asm_usuario
        tipos = {r.tipo for r in comp.enlace.detalle_reubicaciones}
        assert {REUB_ABS32, REUB_HI16, REUB_LO16} <= tipos
        # Cada CALL a la FPU apunta a la rutina que exporta el módulo 'fpu'
        llamadas_fpu = [r for r in comp.enlace.detalle_reubicaciones if r.simbolo in comp.rutinas_fpu]
        assert llamadas_fpu
        assert all(r.direccion_simbolo == comp.enlace.simbolos[r.simbolo] for r in llamadas_fpu)

    def test_programa_de_mas_de_4_kib_con_globales(self):
        cuerpo = "\n".join("    g = g + 1;" for _ in range(220))
        fuente = f"int g = 0;\nint main() {{\n{cuerpo}\n    return g;\n}}\n"
        compilador = CompiladorSPL()
        comp = compilador.compilar(fuente)
        assert comp.ok, comp.errores
        assert len(comp.binario_usuario) > 0x1000
        ej = compilador.ejecutar(comp)
        assert ej.valor_retorno == 220
        assert ("g", "int", comp.direccion_datos, 220) in ej.globales_en_ram
