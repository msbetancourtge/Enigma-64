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
        assert 'extern "libreria" function int sumar(int a, int b);' in texto   # el encabezado documenta las firmas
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


# ---------------------------------------------------------------------------
# extern "libreria": la biblioteca se nombra en el código y el compilador la busca
# ---------------------------------------------------------------------------

PROGRAMA_NOMBRADO = PROGRAMA.replace("extern function", 'extern "matlib" function')


def _guardar(fuente: str, ruta: Path, nombre: str = None) -> Path:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    guardar_modulo_tobj(_biblioteca(fuente, nombre or ruta.stem), ruta)
    return ruta


def _escribir(ruta: Path, texto: str) -> Path:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(texto, encoding="utf-8")
    return ruta


def _ejecutar_archivo(ruta: Path, **kw):
    compilador = CompiladorSPL(**kw)
    comp = compilador.compilar_archivo(ruta)
    return compilador, comp


class TestNombreDeBiblioteca:
    def test_normalizacion(self):
        from spl.compilador.bibliotecas import normalizar_nombre_biblioteca as norm
        assert norm("libreria") == "libreria"
        assert norm(" libreria.tobj ") == "libreria"
        assert norm("mate/vectores") == "mate/vectores"
        assert norm("Mate/Vec.TOBJ") == "Mate/Vec"

    @pytest.mark.parametrize("nombre", ["", "   ", "/etc/x", "C:/x", "../x", "a/../b", "./x",
                                        "a\\b", "carpeta/", ".tobj"])
    def test_nombres_invalidos(self, nombre):
        from spl.compilador.bibliotecas import normalizar_nombre_biblioteca as norm
        with pytest.raises(ValueError):
            norm(nombre)


class TestSintaxisExternNombrado:
    def test_se_reconoce_con_y_sin_function(self):
        ast, errores = CompiladorParser().analizar(
            'extern "libreria" function int f(int a);\nextern "libreria" int g();\n'
            "function int main() { return f(1) + g(); }")
        assert not errores
        externas = [f for f in ast.declaraciones if getattr(f, "es_externa", False)]
        assert [(f.nombre, f.biblioteca) for f in externas] == [("f", "libreria"), ("g", "libreria")]

    def test_extern_sin_nombre_no_lleva_biblioteca(self):
        ast, errores = CompiladorParser().analizar("extern int f();\nfunction int main() { return f(); }")
        assert not errores
        assert ast.declaraciones[0].biblioteca is None

    def test_el_nombre_debe_ser_una_cadena(self):
        _ast, errores = CompiladorParser().analizar("extern libreria int f();\nfunction int main() { return 0; }")
        assert errores

    def test_nombre_invalido_es_error_semantico(self):
        comp = CompiladorSPL().compilar_texto('extern "../x" int f();\nfunction int main() { return f(); }')
        assert not comp.ok
        assert any(e.etapa == "semantico" and "'..'" in e.mensaje for e in comp.errores)

    def test_misma_funcion_en_dos_bibliotecas_distintas(self):
        comp = CompiladorSPL().compilar_texto(
            'extern "a" int f();\nextern "b" int f();\nfunction int main() { return f(); }')
        assert any(e.etapa == "semantico" and e.linea == 2 and "'a'" in e.mensaje for e in comp.errores)

    def test_repetir_la_misma_biblioteca_es_valido(self):
        comp = CompiladorSPL().compilar_texto(
            'extern "libreria" int sumar(int a, int b);\nextern "libreria.tobj" int sumar(int a, int b);\n'
            "function int main() { return sumar(1, 2); }")
        assert comp.ok, [str(e) for e in comp.errores]

    def test_el_informe_semantico_muestra_la_biblioteca(self):
        comp = CompiladorSPL().compilar_texto(
            'extern "libreria" int sumar(int a, int b);\nfunction int main() { return sumar(1, 2); }')
        assert "[extern: libreria.tobj]" in comp.resultado_semantico.tabla.generar_informe()


class TestBusquedaDeBibliotecas:
    def test_se_encuentra_junto_al_programa(self, tmp_path):
        _guardar(LIBRERIA, tmp_path / "matlib.tobj")
        prog = _escribir(tmp_path / "actual.spl", PROGRAMA_NOMBRADO)
        compilador, comp = _ejecutar_archivo(prog)
        assert comp.ok, [str(e) for e in comp.errores]
        assert [m.nombre for m in comp.bibliotecas] == ["matlib"]
        assert compilador.ejecutar(comp).valor_retorno == 13

    def test_con_extension_y_en_subcarpeta(self, tmp_path):
        _guardar(LIBRERIA, tmp_path / "libs" / "mate" / "matlib.tobj")
        prog = _escribir(tmp_path / "actual.spl",
                         PROGRAMA.replace("extern function", 'extern "libs/mate/matlib.tobj" function'))
        compilador, comp = _ejecutar_archivo(prog)
        assert comp.ok, [str(e) for e in comp.errores]
        assert compilador.ejecutar(comp).valor_retorno == 13

    def test_carpeta_extra(self, tmp_path):
        _guardar(LIBRERIA, tmp_path / "otra" / "matlib.tobj")
        prog = _escribir(tmp_path / "prog" / "actual.spl", PROGRAMA_NOMBRADO)
        _c, comp = _ejecutar_archivo(prog)
        assert not comp.ok
        compilador, comp = _ejecutar_archivo(prog, dirs_bibliotecas=[tmp_path / "otra"])
        assert comp.ok, [str(e) for e in comp.errores]
        assert compilador.ejecutar(comp).valor_retorno == 13

    def test_la_carpeta_del_programa_gana(self, tmp_path):
        # Dos 'matlib' distintas: la de la carpeta del .spl tiene prioridad sobre -L
        _guardar(LIBRERIA, tmp_path / "matlib.tobj")
        _guardar(LIBRERIA.replace("return a + b;", "return a - b;"), tmp_path / "otra" / "matlib.tobj")
        prog = _escribir(tmp_path / "actual.spl", PROGRAMA_NOMBRADO)
        compilador, comp = _ejecutar_archivo(prog, dirs_bibliotecas=[tmp_path / "otra"])
        assert compilador.ejecutar(comp).valor_retorno == 13   # 9 + 4, no 9 - 4

    def test_carpeta_de_bibliotecas_del_proyecto(self, tmp_path):
        # Un texto sin archivo encuentra 'libreria' en la carpeta del proyecto
        compilador = CompiladorSPL()
        comp = compilador.compilar_texto(
            'extern "libreria" int sumar(int a, int b);\nfunction int main() { return sumar(40, 2); }')
        assert comp.ok, [str(e) for e in comp.errores]
        assert compilador.ejecutar(comp).valor_retorno == 42

    def test_biblioteca_no_encontrada(self, tmp_path):
        prog = _escribir(tmp_path / "actual.spl", PROGRAMA_NOMBRADO)
        _c, comp = _ejecutar_archivo(prog)
        assert not comp.ok
        (error,) = comp.errores
        assert error.etapa == "enlazador" and error.linea == 2
        assert "no se encontro la biblioteca 'matlib'" in error.mensaje
        assert str(tmp_path) in error.mensaje

    def test_la_biblioteca_no_exporta_la_funcion(self, tmp_path):
        _guardar("function int sumar(int a, int b) { return a + b; }", tmp_path / "matlib.tobj")
        prog = _escribir(tmp_path / "actual.spl", PROGRAMA_NOMBRADO)
        _c, comp = _ejecutar_archivo(prog)
        assert [(e.linea, "no exporta la funcion 'cuadrado'" in e.mensaje) for e in comp.errores] == [(3, True)]

    def test_tobj_corrupto(self, tmp_path):
        _escribir(tmp_path / "matlib.tobj", "esto no es un modulo objeto\n")
        prog = _escribir(tmp_path / "actual.spl", PROGRAMA_NOMBRADO)
        _c, comp = _ejecutar_archivo(prog)
        assert not comp.ok and "no es un .tobj valido" in comp.errores[0].mensaje

    def test_extern_sin_usar_tambien_se_busca(self, tmp_path):
        # Nombrar la biblioteca es pedirla: si falta se avisa aunque no se llame
        prog = _escribir(tmp_path / "a.spl", 'extern "nada" int f();\nfunction int main() { return 0; }')
        _c, comp = _ejecutar_archivo(prog)
        assert not comp.ok and "'nada'" in comp.errores[0].mensaje

    def test_definida_en_el_archivo_no_busca_biblioteca(self, tmp_path):
        prog = _escribir(tmp_path / "a.spl",
                         'extern "nada" int f();\nfunction int f() { return 7; }\n'
                         "function int main() { return f(); }")
        compilador, comp = _ejecutar_archivo(prog)
        assert comp.ok, [str(e) for e in comp.errores]
        assert compilador.ejecutar(comp).valor_retorno == 7

    def test_dos_bibliotecas_nombradas(self, tmp_path):
        _guardar("function int sumar(int a, int b) { return a + b; }", tmp_path / "suma.tobj")
        _guardar("function int cuadrado(int x) { return x * x; }", tmp_path / "pot.tobj")
        prog = _escribir(tmp_path / "a.spl", PROGRAMA.replace(
            "extern function int sumar", 'extern "suma" int sumar').replace(
            "extern function int cuadrado", 'extern "pot" int cuadrado'))
        compilador, comp = _ejecutar_archivo(prog)
        assert comp.ok, [str(e) for e in comp.errores]
        assert sorted(m.nombre for m in comp.bibliotecas) == ["pot", "suma"]
        assert compilador.ejecutar(comp).valor_retorno == 13

    def test_mezcla_con_extern_sin_nombre_y_enlace_manual(self, tmp_path):
        _guardar("function int sumar(int a, int b) { return a + b; }", tmp_path / "suma.tobj")
        manual = _biblioteca("function int cuadrado(int x) { return x * x; }", "pot")
        prog = _escribir(tmp_path / "a.spl", PROGRAMA.replace(
            "extern function int sumar", 'extern "suma" int sumar'))
        compilador, comp = _ejecutar_archivo(prog, bibliotecas=[manual])
        assert comp.ok, [str(e) for e in comp.errores]
        assert compilador.ejecutar(comp).valor_retorno == 13

    def test_no_se_enlaza_dos_veces_si_tambien_se_pasa_a_mano(self, tmp_path):
        ruta = _guardar(LIBRERIA, tmp_path / "matlib.tobj")
        prog = _escribir(tmp_path / "actual.spl", PROGRAMA_NOMBRADO)
        for manual in (ruta, ModuloObjeto.desde_archivo(ruta)):
            compilador, comp = _ejecutar_archivo(prog, bibliotecas=[manual])
            assert comp.ok, [str(e) for e in comp.errores]
            assert [m.nombre for m in comp.bibliotecas] == ["matlib"]
            assert compilador.ejecutar(comp).valor_retorno == 13

    def test_programas_sin_extern_nombrado_no_cambian(self):
        comp_a = CompiladorSPL(bibliotecas=[_biblioteca(LIBRERIA)]).compilar_texto(PROGRAMA)
        assert comp_a.ok and len(comp_a.bibliotecas) == 1


class TestExternNombradoEnHerramientas:
    def test_actual_spl_del_repositorio_sin_enlazar(self):
        compilador = CompiladorSPL()
        comp = compilador.compilar_archivo(DIR_EJEMPLO / "actual.spl")
        assert comp.ok, [str(e) for e in comp.errores]
        ej = compilador.ejecutar(comp)
        assert ej.salida_mmio == "Hola desde libreria.tobj\n13"
        assert _globales(ej) == {"resultado": 13, "id1": 1001, "id2": 1002}

    def test_cabecera_del_tobj_trae_firmas_con_nombre(self):
        cabecera = (DIR_EJEMPLO / "libreria.tobj").read_text(encoding="utf-8").split("[MODULO]")[0]
        assert ';   extern "libreria" function int sumar(int a, int b);' in cabecera

    def test_cli_sin_enlazar_y_con_carpeta_extra(self, tmp_path, capsys):
        _guardar(LIBRERIA, tmp_path / "libs" / "matlib.tobj")
        prog = _escribir(tmp_path / "prog" / "actual.spl", PROGRAMA_NOMBRADO)
        assert cli_compilador([str(prog), "--ejecutar", "--sin-asm"]) == 1
        assert "no se encontro la biblioteca 'matlib'" in capsys.readouterr().err
        assert cli_compilador([str(prog), "-L", str(tmp_path / "libs"), "--ejecutar", "--sin-asm"]) == 0
        assert "bibliotecas: matlib" in capsys.readouterr().out

    def test_orquestador_con_carpeta_extra(self, tmp_path):
        _guardar(LIBRERIA, tmp_path / "libs" / "matlib.tobj")
        prog = _escribir(tmp_path / "prog" / "actual.spl", PROGRAMA_NOMBRADO)
        res = OrquestadorSPL().compilar_y_ejecutar_spl(
            str(prog), dirs_bibliotecas=[tmp_path / "libs"], paso_a_paso=False)
        assert res.exito and res.ejecucion.valor_retorno == 13

    def test_servicio_de_la_gui_busca_junto_al_archivo(self, tmp_path):
        from enigma64.ui import servicio
        _guardar(LIBRERIA, tmp_path / "matlib.tobj")
        prog = _escribir(tmp_path / "actual.spl", PROGRAMA_NOMBRADO)
        r = servicio.compilar(prog.read_text(encoding="utf-8"), ruta=prog)
        assert r.compilacion.ok, r.errores
        assert [m.nombre for m in r.compilacion.bibliotecas] == ["matlib"]
