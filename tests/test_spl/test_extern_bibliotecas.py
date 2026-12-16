"""
Bibliotecas precompiladas (.tobj) y funciones 'extern' en SPL.

Un archivo sin main se compila a un módulo objeto reubicable que exporta
FN_<nombre> por cada función; otro programa las declara con
'extern function ...;' y el enlazador resuelve las llamadas contra el .tobj.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from spl.compilador import CompiladorSPL
from spl.compilador.__main__ import main as cli_compilador
from spl.compilador.parser import CompiladorParser
from spl.compilador.tobj import escribir_objeto_texto, guardar_modulo_tobj
from spl.enlazador.objeto import ModuloObjeto, ObjetoInvalido
from spl.pipeline import OrquestadorSPL

DIR_EJEMPLO = Path(__file__).resolve().parents[2] / "spl" / "compilador" / "ejemplos" / "bibliotecas"

LIBRERIA = """
function int sumar(int a, int b) { return a + b; }
function int cuadrado(int x) { return x * x; }
"""

PROGRAMA = """
extern function int sumar(int a, int b);
extern function int cuadrado(int x);
int resultado = 0;
function int main() {
    resultado = sumar(cuadrado(3), 4);
    print_int(resultado);
    return resultado;
}
"""

LIB_AVANZADA = """
tda Nodo { int valor; ref Nodo sig; };
int contador = 100;
function int siguiente() { contador = contador + 1; return contador; }
function void saludar() { print("hola lib"); }
function float mitad(float x) { return x / 2.0; }
function int suma_lista(int n) {
    ref Nodo cabeza = null;
    int i = 0;
    while (i < n) {
        ref Nodo nuevo = new Nodo;
        nuevo->valor = i;
        nuevo->sig = cabeza;
        cabeza = nuevo;
        i = i + 1;
    }
    int total = 0;
    while (cabeza != null) { total = total + cabeza->valor; cabeza = cabeza->sig; }
    return total;
}
function int factorial_anidado(int n) {
    function int paso(int k) {
        if (k <= 1) then { return 1; }
        return k * paso(k - 1);
    }
    return paso(n);
}
"""

USA_AVANZADA = """
extern function int siguiente();
extern function void saludar();
extern function float mitad(float x);
extern function int suma_lista(int n);
extern function int factorial_anidado(int n);
int a = 0; int b = 0; float m = 0.0; int s = 0; int f = 0;
function int main() {
    saludar();
    a = siguiente();
    b = siguiente();
    m = mitad(5.0);
    s = suma_lista(5);
    f = factorial_anidado(5);
    return a + b;
}
"""


def _biblioteca(fuente: str, nombre: str = "libreria", **kw) -> ModuloObjeto:
    comp = CompiladorSPL(modo_biblioteca=True, nombre_biblioteca=nombre, **kw).compilar_texto(fuente)
    assert comp.ok, [str(e) for e in comp.errores]
    return comp.modulo_biblioteca


def _globales(ejecucion) -> dict:
    return {nombre: valor for nombre, _tipo, _dir, valor in ejecucion.globales_en_ram}


class TestSintaxisExtern:
    def test_extern_se_reconoce_en_el_nivel_superior(self):
        ast, errores = CompiladorParser().analizar("extern function int f(int a);")
        assert not errores
        fn = ast.declaraciones[0]
        assert fn.es_externa and fn.es_prototipo and fn.nombre == "f"

    def test_extern_sin_palabra_function(self):
        ast, errores = CompiladorParser().analizar("extern int f(int a);")
        assert not errores and ast.declaraciones[0].es_externa

    def test_extern_no_admite_cuerpo(self):
        _ast, errores = CompiladorParser().analizar("extern function int f(int a) { return a; }")
        assert errores

    def test_extern_dentro_de_una_funcion_es_error_sintactico(self):
        comp = CompiladorSPL().compilar_texto("function int main() { extern function int f(); return 0; }")
        assert not comp.ok and comp.errores[0].etapa == "sintactico"

    def test_la_gramatica_no_gana_conflictos(self):
        parser = CompiladorParser()
        assert parser.conflictos_reduce_reduce == 0


class TestSemanticoExtern:
    def test_prototipo_sin_extern_sigue_siendo_error(self):
        comp = CompiladorSPL().compilar_texto(
            "function int f(int a);\nfunction int main() { return f(1); }")
        assert not comp.ok
        assert "nunca definida" in comp.errores[0].mensaje

    def test_aridad_se_verifica_contra_la_firma_extern(self):
        comp = CompiladorSPL().compilar_texto(
            "extern function int sumar(int a, int b);\nfunction int main() { return sumar(1); }")
        assert not comp.ok and comp.errores[0].etapa == "semantico"

    def test_main_no_puede_ser_extern(self):
        comp = CompiladorSPL().compilar_texto("extern function int main();")
        assert not comp.ok and "extern" in comp.errores[0].mensaje

    def test_extern_sin_usar_no_exige_biblioteca(self):
        comp = CompiladorSPL().compilar_texto(
            "extern function int nada(int a);\nfunction int main() { return 1; }")
        assert comp.ok

    def test_extern_y_definicion_en_el_mismo_archivo(self):
        compilador = CompiladorSPL()
        comp = compilador.compilar_texto(
            "extern function int f(int a);\nfunction int f(int a) { return a * 2; }\n"
            "function int main() { return f(21); }")
        assert comp.ok
        assert compilador.ejecutar(comp).valor_retorno == 42


class TestModoBiblioteca:
    def test_exporta_sus_funciones_sin_punto_de_entrada(self):
        modulo = _biblioteca(LIBRERIA)
        assert {s.nombre for s in modulo.exportaciones} == {"FN_sumar", "FN_cuadrado"}
        assert modulo.entrada is None

    def test_sus_zonas_bss_son_locales(self):
        modulo = _biblioteca(LIBRERIA)
        exportados = {s.nombre for s in modulo.exportaciones}
        assert "DATOS" not in exportados and "SPL_MODULO_INICIADO" not in exportados

    def test_una_biblioteca_no_define_main(self):
        comp = CompiladorSPL(modo_biblioteca=True).compilar_texto("function int main() { return 0; }")
        assert not comp.ok and "biblioteca" in comp.errores[0].mensaje

    def test_tobj_ida_y_vuelta(self, tmp_path):
        comp = CompiladorSPL(modo_biblioteca=True, nombre_biblioteca="libreria").compilar_texto(LIBRERIA)
        ruta = CompiladorSPL.guardar_biblioteca(comp, tmp_path / "libreria.tobj")
        texto = Path(ruta).read_text(encoding="utf-8")
        assert "extern function int sumar(int a, int b);" in texto   # el encabezado documenta las firmas
        assert ModuloObjeto.desde_archivo(ruta) == comp.modulo_biblioteca

    def test_guardar_exige_extension_tobj(self, tmp_path):
        with pytest.raises(ObjetoInvalido):
            guardar_modulo_tobj(_biblioteca(LIBRERIA), tmp_path / "libreria.obj")


    def test_escritor_fiel_a_los_ejemplos_del_enlazador(self):
        dir_objetos = Path(__file__).resolve().parents[2] / "spl" / "enlazador" / "objetos"
        for nombre in ("principal", "libmat"):
            original = ModuloObjeto.desde_archivo(dir_objetos / f"{nombre}.tobj")
            assert ModuloObjeto.desde_texto(escribir_objeto_texto(original, ["copia"])) == original

    def test_nombres_reservados_van_entre_comillas(self):
        modulo = _biblioteca(LIBRERIA, "DATO")   # 'DATO' es palabra reservada del formato .tobj
        texto = escribir_objeto_texto(modulo)
        assert '[MODULO] "DATO"' in texto
        assert ModuloObjeto.desde_texto(texto) == modulo


class TestEnlaceYEjecucion:
    def test_programa_con_biblioteca_en_memoria(self):
        compilador = CompiladorSPL(bibliotecas=[_biblioteca(LIBRERIA)])
        comp = compilador.compilar_texto(PROGRAMA)
        assert comp.ok, [str(e) for e in comp.errores]
        ej = compilador.ejecutar(comp)
        assert ej.valor_retorno == 13
        assert ej.salida_mmio == "13"
        assert _globales(ej)["resultado"] == 13

    def test_programa_con_biblioteca_desde_tobj(self, tmp_path):
        comp_lib = CompiladorSPL(modo_biblioteca=True, nombre_biblioteca="libreria").compilar_texto(LIBRERIA)
        ruta = CompiladorSPL.guardar_biblioteca(comp_lib, tmp_path / "libreria.tobj")
        compilador = CompiladorSPL(bibliotecas=[ruta])
        comp = compilador.compilar_texto(PROGRAMA)
        assert comp.ok and [m.nombre for m in comp.bibliotecas] == ["libreria"]
        assert compilador.ejecutar(comp).valor_retorno == 13

    @pytest.mark.parametrize("modo_lib", ["enlaces", "display"])
    @pytest.mark.parametrize("modo_prog", ["enlaces", "display"])
    def test_globales_cadenas_fpu_heap_y_anidadas(self, modo_lib, modo_prog):
        lib = _biblioteca(LIB_AVANZADA, "libavanzada", modo_acceso=modo_lib)
        compilador = CompiladorSPL(bibliotecas=[lib], modo_acceso=modo_prog)
        comp = compilador.compilar_texto(USA_AVANZADA)
        assert comp.ok, [str(e) for e in comp.errores]
        # La biblioteca usa FDIV y new: se enlazan la FPU y el runtime, y el programa reserva el montículo
        assert "FDIV" in comp.rutinas_fpu
        assert comp.direccion_heap is not None
        ej = compilador.ejecutar(comp)
        assert ej.salida_mmio == "hola lib"
        assert _globales(ej) == {"a": 101, "b": 102, "m": 2.5, "s": 10, "f": 120}
        assert ej.valor_retorno == 203

    def test_extern_sin_biblioteca_nombra_cada_funcion(self):
        comp = CompiladorSPL().compilar_texto(PROGRAMA)
        assert not comp.ok
        assert [e.etapa for e in comp.errores] == ["enlazador", "enlazador"]
        assert "'sumar'" in comp.errores[0].mensaje and comp.errores[0].linea == 2
        assert "'cuadrado'" in comp.errores[1].mensaje

    def test_biblioteca_inexistente(self, tmp_path):
        comp = CompiladorSPL(bibliotecas=[tmp_path / "no_existe.tobj"]).compilar_texto(PROGRAMA)
        assert not comp.ok and "no encontrada" in comp.errores[0].mensaje

    def test_dos_bibliotecas_que_exportan_lo_mismo(self):
        lib = _biblioteca(LIBRERIA)
        comp = CompiladorSPL(bibliotecas=[lib, _biblioteca(LIBRERIA, "otra")]).compilar_texto(PROGRAMA)
        assert not comp.ok and "SimboloDuplicado" in comp.errores[0].mensaje

    def test_orquestador_acepta_bibliotecas(self):
        res = OrquestadorSPL().compilar_y_ejecutar_spl(
            PROGRAMA, es_archivo=False, bibliotecas=[_biblioteca(LIBRERIA)], paso_a_paso=False)
        assert res.exito and res.ejecucion.valor_retorno == 13
        assert "(precompilado .tobj)" in res.generar_informe()


class TestEjemploDelRepositorio:
    def test_libreria_tobj_esta_al_dia_con_su_fuente(self):
        comp = CompiladorSPL(modo_biblioteca=True, nombre_biblioteca="libreria").compilar_archivo(
            DIR_EJEMPLO / "libreria.spl")
        assert comp.ok
        assert ModuloObjeto.desde_archivo(DIR_EJEMPLO / "libreria.tobj") == comp.modulo_biblioteca

    def test_actual_spl_con_libreria_tobj(self):
        compilador = CompiladorSPL(bibliotecas=[DIR_EJEMPLO / "libreria.tobj"])
        comp = compilador.compilar_archivo(DIR_EJEMPLO / "actual.spl")
        assert comp.ok, [str(e) for e in comp.errores]
        ej = compilador.ejecutar(comp)
        assert ej.valor_retorno == 13
        assert ej.salida_mmio == "Hola desde libreria.tobj\n13"
        assert _globales(ej) == {"resultado": 13, "id1": 1001, "id2": 1002}


class TestCLI:
    def test_compilar_modulo_y_enlazar(self, tmp_path, capsys):
        fuente_lib = tmp_path / "libreria.spl"
        fuente_lib.write_text(LIBRERIA, encoding="utf-8")
        fuente_prog = tmp_path / "actual.spl"
        fuente_prog.write_text(PROGRAMA, encoding="utf-8")

        assert cli_compilador([str(fuente_lib), "--compilar-modulo", "--sin-asm"]) == 0
        assert (tmp_path / "libreria.tobj").is_file()

        assert cli_compilador([str(fuente_prog), "--enlazar", str(tmp_path / "libreria.tobj"),
                               "--ejecutar", "--sin-asm"]) == 0
        salida = capsys.readouterr().out
        assert "= 13" in salida and "bibliotecas: libreria" in salida

    def test_compilar_modulo_con_salida_explicita(self, tmp_path):
        fuente_lib = tmp_path / "libreria.spl"
        fuente_lib.write_text(LIBRERIA, encoding="utf-8")
        assert cli_compilador([str(fuente_lib), "--compilar-modulo", "-o", str(tmp_path / "mat.tobj"),
                               "--sin-asm"]) == 0
        assert ModuloObjeto.desde_archivo(tmp_path / "mat.tobj").nombre == "mat"

    def test_compilar_modulo_no_se_ejecuta(self, tmp_path):
        fuente_lib = tmp_path / "libreria.spl"
        fuente_lib.write_text(LIBRERIA, encoding="utf-8")
        assert cli_compilador([str(fuente_lib), "--compilar-modulo", "--ejecutar"]) == 1

    def test_programa_sin_enlazar_falla(self, tmp_path, capsys):
        fuente_prog = tmp_path / "actual.spl"
        fuente_prog.write_text(PROGRAMA, encoding="utf-8")
        assert cli_compilador([str(fuente_prog), "--ejecutar", "--sin-asm"]) == 1
        assert "no la exporta ninguna biblioteca" in capsys.readouterr().err
