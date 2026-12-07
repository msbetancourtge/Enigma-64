"""
Pruebas del Analizador Semántico SPL v3 (Proyecto Final Enigma-64 RTE, Integrante 2).

Cubre:
1. Profundidad léxica de funciones y símbolos (global = 0, primer nivel = 1, hija = 2, ...),
   nombres calificados, padre/hijas y registro en TablaSimbolosSemantica.funciones_anidadas.
2. Resolución de identificadores no locales: anotación delta_nivel = prof_uso - prof_def en
   Identificador y, en LlamadaFuncion, profundidad_llamador / delta_nivel / saltos_enlace
   sobre el ejemplo de Aho et al. (Fig. 7.11 d: sort, exchange, quicksort, partition).
3. Reglas de funciones anidadas: solo en el bloque principal, sin hermanas duplicadas,
   prototipos anidados con definición, visibilidad léxica y marcos independientes.
4. Tipo 'ref T' (8 B, compatible con null), igualdad entre referencias y condiciones.
5. 'new T' (ref T con su tamaño en bytes), 'delete p' (exige ref T) y 'gc()'.
6. 'p->campo' (exige ref TDA) frente a 's.campo' (exige un valor TDA).
7. Programas integrales: lista enlazada, ciclo A -> B -> C -> A y quicksort anidado completo.
"""

from __future__ import annotations

from dataclasses import fields, is_dataclass
from typing import List, Type

import pytest

from spl.compilador import AnalizadorSemantico, CompiladorParser
from spl.compilador.ast_nodos import (
    AccesoCampo,
    DefinicionFuncion,
    ExprNew,
    ExprNull,
    Identificador,
    LlamadaFuncion,
    NodoAST,
    SentenciaDelete,
    SentenciaGC,
    Sizeof,
)
from spl.compilador.semantico import (
    DESPLAZAMIENTO_ARGS_PILA,
    TIPO_NULL,
    DescriptorCampo,
    FirmaFuncion,
    ResultadoSemantico,
    TipoResuelto,
    tipo_ref,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def analizar(codigo: str, *, exigir_main: bool = False) -> ResultadoSemantico:
    """Lexer + Parser reales y luego AnalizadorSemantico."""
    parser = CompiladorParser()
    ast, err_sint = parser.analizar(codigo)
    assert not parser.errores_lexicos, f"Errores lexicos inesperados: {parser.errores_lexicos}"
    assert not err_sint, f"Errores sintacticos inesperados: {err_sint}"
    sem = AnalizadorSemantico(tablas_lexicas=parser.tablas, exigir_main=exigir_main)
    return sem.analizar(ast)


def analizar_ok(codigo: str, *, exigir_main: bool = False) -> ResultadoSemantico:
    res = analizar(codigo, exigir_main=exigir_main)
    assert res.exito, "Errores semanticos inesperados:\n" + "\n".join(str(e) for e in res.errores)
    return res


def mensajes(res: ResultadoSemantico) -> str:
    return "\n".join(e.mensaje for e in res.errores)


def nodos(raiz: NodoAST, clase: Type[NodoAST]) -> List[NodoAST]:
    """Recorre el AST (solo campos que son nodos o listas de nodos) y devuelve las instancias de 'clase'."""
    encontrados: List[NodoAST] = []
    vistos: set[int] = set()

    def recorrer(valor) -> None:
        if isinstance(valor, list):
            for v in valor:
                recorrer(v)
            return
        if not isinstance(valor, NodoAST) or id(valor) in vistos:
            return
        vistos.add(id(valor))
        if isinstance(valor, clase):
            encontrados.append(valor)
        if is_dataclass(valor):
            for f in fields(valor):
                if f.name in ("simbolo", "tipo_inferido"):
                    continue
                recorrer(getattr(valor, f.name))

    recorrer(raiz)
    return encontrados


def funcion_ast(raiz: NodoAST, nombre: str) -> DefinicionFuncion:
    candidatas = [f for f in nodos(raiz, DefinicionFuncion) if f.nombre == nombre and f.cuerpo is not None]
    assert len(candidatas) == 1, f"se esperaba una definicion de '{nombre}'"
    return candidatas[0]


def usos(raiz: NodoAST, nombre: str) -> List[Identificador]:
    return [i for i in nodos(raiz, Identificador) if i.nombre == nombre]


def llamadas(raiz: NodoAST, nombre: str) -> List[LlamadaFuncion]:
    return [c for c in nodos(raiz, LlamadaFuncion) if c.nombre == nombre]


NODO = "struct Nodo { int dato; ref Nodo sig; };\n"

PROGRAMA_AHO = """
void sort(int a[], int n) {
    int pivote = 0;

    void exchange(int i, int j) {
        int t = a[i];
        a[i] = a[j];
        a[j] = t;
    }

    void quicksort(int m, int n_qs) {
        int i = m;

        int partition(int y, int z) {
            int v = a[z];
            int k = y - 1;
            int j;
            for (j = y; j < z; j++) {
                if (a[j] <= v) {
                    k++;
                    exchange(k, j);
                }
            }
            exchange(k + 1, z);
            pivote = k + 1;
            return k + 1;
        }

        if (n_qs > m) {
            i = partition(m, n_qs);
            quicksort(m, i - 1);
            quicksort(i + 1, n_qs);
        }
    }

    quicksort(0, n - 1);
}

int main() {
    int datos[5] = {5, 3, 1, 4, 2};
    sort(datos, 5);
    return 0;
}
"""


@pytest.fixture(scope="module")
def aho() -> ResultadoSemantico:
    return analizar_ok(PROGRAMA_AHO, exigir_main=True)


# ===========================================================================
# 1. Profundidad léxica, nombres calificados y descriptores de anidamiento
# ===========================================================================


class TestProfundidadYDescriptores:
    def test_profundidad_de_cada_funcion(self, aho):
        t = aho.tabla
        assert t.funciones["sort"].profundidad == 1
        assert t.funciones["main"].profundidad == 1
        assert t.buscar_funcion("sort.exchange").profundidad == 2
        assert t.buscar_funcion("sort.quicksort").profundidad == 2
        assert t.buscar_funcion("sort.quicksort.partition").profundidad == 3

    def test_funciones_de_primer_nivel_no_mezclan_anidadas(self, aho):
        t = aho.tabla
        assert "exchange" not in t.funciones and "partition" not in t.funciones
        assert set(t.funciones_anidadas) == {
            "sort.exchange",
            "sort.quicksort",
            "sort.quicksort.partition",
        }

    def test_padre_hijas_y_etiqueta(self, aho):
        t = aho.tabla
        sort = t.funciones["sort"]
        quick = t.buscar_funcion("sort.quicksort")
        part = t.buscar_funcion("sort.quicksort.partition")
        assert [h.nombre for h in sort.hijas] == ["exchange", "quicksort"]
        assert [h.nombre for h in quick.hijas] == ["partition"]
        assert part.padre is quick and quick.padre is sort and sort.padre is None
        assert part.es_anidada and not sort.es_anidada
        assert part.etiqueta == "sort__quicksort__partition"
        assert t.funciones["main"].hijas == []

    def test_todas_las_funciones_en_preorden(self, aho):
        nombres = [f.nombre_calificado for f in aho.tabla.todas_las_funciones()]
        assert nombres == [
            "sort",
            "sort.exchange",
            "sort.quicksort",
            "sort.quicksort.partition",
            "main",
        ]

    def test_profundidad_y_duenio_de_simbolos(self, aho):
        t = aho.tabla
        sort = t.funciones["sort"]
        part = t.buscar_funcion("sort.quicksort.partition")
        assert {(s.nombre, s.profundidad, s.funcion) for s in sort.simbolos_parametros} == {
            ("a", 1, "sort"),
            ("n", 1, "sort"),
        }
        assert [(s.nombre, s.profundidad) for s in part.simbolos_locales] == [("v", 3), ("k", 3), ("j", 3)]
        assert all(s.funcion == "sort.quicksort.partition" for s in part.simbolos_locales)

    def test_globales_tienen_profundidad_cero(self):
        res = analizar_ok("int G = 1; void f() { int x = G; }")
        g = res.tabla.globales_ordenados[0]
        assert g.profundidad == 0 and g.funcion is None

    def test_marco_del_padre_no_incluye_locales_de_hijas(self, aho):
        t = aho.tabla
        assert t.funciones["sort"].tam_locales == 8  # pivote
        assert t.buscar_funcion("sort.quicksort").tam_locales == 8  # i
        assert t.buscar_funcion("sort.exchange").tam_locales == 8  # t
        assert t.buscar_funcion("sort.quicksort.partition").tam_locales == 24  # v, k, j
        # Los locales de cada marco empiezan de nuevo en [BP - 8]
        assert t.buscar_funcion("sort.quicksort.partition").simbolos_locales[0].desplazamiento == -8

    def test_quinto_parametro_de_funcion_anidada_va_a_la_pila(self):
        res = analizar_ok("void f() { int g(int a, int b, int c, int d, int e) { return e; } }")
        g = res.tabla.buscar_funcion("f.g")
        e = g.simbolos_parametros[4]
        assert e.base_relativa == "R7/BP"
        assert e.desplazamiento == DESPLAZAMIENTO_ARGS_PILA
        assert e.profundidad == 2

    def test_simbolos_accedidos_desde_hijas_quedan_marcados(self, aho):
        sort = aho.tabla.funciones["sort"]
        por_nombre = {s.nombre: s for s in sort.simbolos_parametros + sort.simbolos_locales}
        assert por_nombre["a"].accedido_desde_anidada
        assert por_nombre["pivote"].accedido_desde_anidada
        assert not por_nombre["n"].accedido_desde_anidada

    def test_informe_lista_funciones_anidadas(self, aho):
        informe = aho.tabla.generar_informe()
        assert "anidada void sort.exchange(int i, int j)" in informe
        assert "sort.quicksort.partition" in informe
        assert "profundidad 3" in informe
        assert "(prof 3)" in informe

    def test_informe_sin_anidadas_no_cambia(self):
        informe = analizar_ok("int f(int x) { return x; }").tabla.generar_informe()
        assert "anidada" not in informe


# ===========================================================================
# 2. delta_nivel y enlaces de acceso (Aho, Fig. 7.11 d)
# ===========================================================================


class TestDeltaNivelYEnlaces:
    def test_variables_no_locales_en_partition(self, aho):
        part = funcion_ast(aho.ast, "partition")
        assert {u.delta_nivel for u in usos(part, "a")} == {2}
        assert {u.delta_nivel for u in usos(part, "pivote")} == {2}
        assert {u.delta_nivel for u in usos(part, "v")} == {0}
        assert {u.delta_nivel for u in usos(part, "y")} == {0}

    def test_variables_no_locales_en_exchange_y_quicksort(self, aho):
        exch = funcion_ast(aho.ast, "exchange")
        quick = funcion_ast(aho.ast, "quicksort")
        assert {u.delta_nivel for u in usos(exch, "a")} == {1}
        assert {u.delta_nivel for u in usos(exch, "t")} == {0}
        # 'i' de quicksort se usa en su propio cuerpo (fuera de partition)
        ids_part = {id(u) for u in usos(funcion_ast(aho.ast, "partition"), "i")}
        usos_i = [u for u in usos(quick, "i") if id(u) not in ids_part]
        assert usos_i and {u.delta_nivel for u in usos_i} == {0}

    def test_caso_1_partition_llamada_por_quicksort(self, aho):
        (llamada,) = llamadas(funcion_ast(aho.ast, "quicksort"), "partition")
        assert llamada.profundidad_llamador == 2
        assert llamada.delta_nivel == -1
        assert llamada.saltos_enlace == 0  # el enlace es el BP del llamador

    def test_caso_2_quicksort_recursivo(self, aho):
        recursivas = [
            c for c in llamadas(funcion_ast(aho.ast, "quicksort"), "quicksort")
        ]
        assert len(recursivas) == 2
        for c in recursivas:
            assert c.delta_nivel == 0 and c.saltos_enlace == 1  # copiar el enlace del llamador

    def test_caso_3_exchange_llamada_por_partition(self, aho):
        llamadas_exchange = llamadas(funcion_ast(aho.ast, "partition"), "exchange")
        assert len(llamadas_exchange) == 2
        for c in llamadas_exchange:
            assert c.profundidad_llamador == 3
            assert c.delta_nivel == 1
            assert c.saltos_enlace == 2  # seguir 2 enlaces

    def test_caso_1_quicksort_llamada_por_sort(self, aho):
        sort = funcion_ast(aho.ast, "sort")
        directas = [c for c in llamadas(sort, "quicksort") if c.profundidad_llamador == 1]
        assert len(directas) == 1
        assert directas[0].delta_nivel == -1 and directas[0].saltos_enlace == 0

    def test_llamada_entre_funciones_de_primer_nivel(self, aho):
        (c,) = llamadas(funcion_ast(aho.ast, "main"), "sort")
        assert (c.profundidad_llamador, c.delta_nivel, c.saltos_enlace) == (1, 0, 1)

    def test_llamada_resuelve_a_la_firma_anidada(self, aho):
        (c,) = llamadas(funcion_ast(aho.ast, "quicksort"), "partition")
        assert isinstance(c.simbolo, FirmaFuncion)
        assert c.simbolo.nombre_calificado == "sort.quicksort.partition"

    def test_globales_tienen_delta_cero_en_cualquier_nivel(self):
        res = analizar_ok("int G = 0; void f() { void g() { void h() { G = G + 1; } h(); } g(); }")
        h = funcion_ast(res.ast, "h")
        assert {u.delta_nivel for u in usos(h, "G")} == {0}

    def test_ocultamiento_en_la_hija(self):
        res = analizar_ok(
            """
            void f() {
                int x = 1;
                void g() {
                    int x = 2;
                    x = x + 1;
                }
                x = 5;
            }
            """
        )
        g = funcion_ast(res.ast, "g")
        assert {u.delta_nivel for u in usos(g, "x")} == {0}
        assert {u.simbolo.profundidad for u in usos(g, "x")} == {2}
        ids_g = {id(u) for u in usos(g, "x")}
        f_usos = [u for u in usos(funcion_ast(res.ast, "f"), "x") if id(u) not in ids_g]
        assert len(f_usos) == 1
        assert {u.simbolo.profundidad for u in f_usos} == {1}

    def test_constante_del_padre_en_dimension_de_la_hija(self):
        res = analizar_ok("void f() { const int N = 3; void g() { int v[N]; v[0] = N; } }")
        g = res.tabla.buscar_funcion("f.g")
        assert g.simbolos_locales[0].tipo.dimensiones == (3,)
        assert {u.delta_nivel for u in usos(funcion_ast(res.ast, "g"), "N")} == {1}


# ===========================================================================
# 3. Reglas de funciones anidadas
# ===========================================================================


class TestReglasFuncionesAnidadas:
    def test_hermanas_visibles_sin_importar_el_orden(self):
        analizar_ok("void f() { void a() { b(); } void b() { a(); } a(); }")

    def test_prototipo_anidado_seguido_de_definicion(self):
        res = analizar_ok(
            NODO
            + """
            void f() {
                ref Nodo crear_par(int x);
                ref Nodo p = crear_par(2);
                ref Nodo crear_par(int x) {
                    ref Nodo n = new Nodo;
                    n->dato = x;
                    return n;
                }
            }
            """
        )
        firma = res.tabla.buscar_funcion("f.crear_par")
        assert firma.definida and str(firma.retorno) == "ref struct Nodo"
        assert len(res.tabla.funciones["f"].hijas) == 1

    def test_funcion_anidada_en_bloque_interno_es_error(self):
        res = analizar("void f() { if (1) { void g() { } } }")
        assert "debe declararse en el bloque principal de 'f'" in mensajes(res)

    def test_hermana_duplicada_es_error(self):
        res = analizar("void f() { void g() { } void g() { } }")
        assert "funcion anidada redefinida: 'g' en 'f'" in mensajes(res)

    def test_prototipo_anidado_sin_definicion(self):
        res = analizar("void f() { int g(int x); }")
        assert "nunca definida: 'f.g'" in mensajes(res)

    def test_prototipo_anidado_incompatible(self):
        res = analizar("void f() { int g(int x); float g(int x) { return 1.0; } }")
        assert "incompatible con su prototipo previo" in mensajes(res)

    def test_hija_no_visible_fuera_del_padre(self):
        res = analizar("void f() { void g() { } } void h() { g(); }")
        assert "funcion no declarada: 'g'" in mensajes(res)

    def test_nieta_no_visible_desde_el_abuelo(self):
        res = analizar("void f() { void g() { void h() { } } h(); }")
        assert "funcion no declarada: 'h'" in mensajes(res)

    def test_variable_del_padre_declarada_despues_no_es_visible(self):
        res = analizar("void f() { void g() { x = 1; } int x = 0; }")
        assert "variable no declarada: 'x'" in mensajes(res)

    def test_hija_oculta_funcion_global_homonima(self):
        res = analizar_ok(
            """
            int g() { return 1; }
            void f() {
                float g() { return 2.0; }
                float r = g();
            }
            """
        )
        (c,) = [c for c in llamadas(funcion_ast(res.ast, "f"), "g") if c.profundidad_llamador == 1]
        assert c.simbolo.nombre_calificado == "f.g"

    def test_nombre_de_hija_colisiona_con_local_del_padre(self):
        res = analizar("void f() { int g = 0; void g() { } }")
        assert "colisiona con una variable local de 'f'" in mensajes(res)

    def test_return_obligatorio_en_hija(self):
        res = analizar("void f() { int g() { } }")
        assert "la funcion 'g' de tipo 'int' debe retornar un valor" in mensajes(res)

    def test_return_de_hija_no_afecta_al_padre(self):
        res = analizar("int f() { void g() { return; } }")
        assert "la funcion 'f' de tipo 'int' debe retornar un valor" in mensajes(res)

    def test_break_de_la_hija_no_usa_el_bucle_del_padre(self):
        res = analizar("void f() { void g() { break; } while (1) { g(); } }")
        assert "'break' solo puede aparecer" in mensajes(res)

    def test_aridad_y_tipos_en_llamadas_anidadas(self):
        res = analizar("void f() { void g(int x) { } g(); }")
        assert "la funcion 'g' espera 1 argumento(s)" in mensajes(res)


# ===========================================================================
# 4. Tipo 'ref T' y null
# ===========================================================================


class TestTipoRef:
    def test_tipo_resuelto_ref(self):
        nodo = TipoResuelto("Nodo", clase_tda="struct")
        r = tipo_ref(nodo)
        assert r.es_ref and r.es_ref_a_tda and not r.es_primitivo and not r.es_numerico
        assert str(r) == "ref struct Nodo"
        assert r.tamano_bytes({}) == 8
        assert r.mismo_tipo(tipo_ref(nodo))
        assert not r.mismo_tipo(tipo_ref(TipoResuelto("int")))
        assert TIPO_NULL.es_null and not TIPO_NULL.es_ref

    def test_campo_autorreferenciado_en_tda(self):
        res = analizar_ok(NODO)
        tda = res.tabla.tipos["Nodo"]
        sig = tda.obtener_campo("sig")
        assert str(sig.tipo) == "ref struct Nodo"
        assert (sig.offset, sig.tamano_bytes) == (8, 8)
        assert tda.tamano_bytes == 16

    def test_variables_ref_globales_y_locales(self):
        res = analizar_ok(NODO + "ref Nodo cabeza = null; void f() { ref int r = new int; ref ref Nodo d = null; }")
        g = res.tabla.globales_ordenados[0]
        assert g.tipo.es_ref and g.tamano_bytes == 8
        f = res.tabla.funciones["f"]
        assert [str(s.tipo) for s in f.simbolos_locales] == ["ref int", "ref ref struct Nodo"]
        assert f.tam_locales == 16

    def test_typedef_de_referencia(self):
        res = analizar_ok(NODO + "typedef ref Nodo PtrNodo; PtrNodo q = null; ref Nodo p = q;")
        assert res.tabla.alias["PtrNodo"].tipo.es_ref
        assert res.tabla.globales_ordenados[0].tipo.mismo_tipo(res.tabla.globales_ordenados[1].tipo)

    def test_sizeof_de_referencia(self):
        res = analizar_ok(NODO + "int a = sizeof(ref Nodo); int b = sizeof(struct Nodo);")
        tamanos = [s.simbolo for s in nodos(res.ast, Sizeof)]
        assert tamanos == [8, 16]

    def test_arreglo_de_referencias(self):
        res = analizar_ok(
            NODO + "void f() { ref Nodo nodos[3]; nodos[0] = new Nodo; nodos[0]->dato = 1; delete nodos[0]; }"
        )
        sim = res.tabla.funciones["f"].simbolos_locales[0]
        assert str(sim.tipo) == "ref struct Nodo[3]" and sim.tamano_bytes == 24

    @pytest.mark.parametrize(
        "decl",
        ["int x = null;", "float y = null;", "struct Nodo s = null;"],
    )
    def test_null_solo_para_referencias(self, decl):
        res = analizar(NODO + f"void f() {{ {decl} }}")
        assert "'null' solo puede asignarse a una referencia" in mensajes(res)

    def test_referencias_de_distinto_tipo_son_incompatibles(self):
        res = analizar(NODO + "void f() { ref int r = new Nodo; }")
        assert "no se puede asignar 'ref struct Nodo' a 'ref int'" in mensajes(res)

    def test_entero_no_es_asignable_a_referencia(self):
        res = analizar(NODO + "void f() { ref Nodo p = 0; }")
        assert "tipos incompatibles" in mensajes(res)

    def test_comparaciones_validas(self):
        analizar_ok(
            NODO
            + """
            void f() {
                ref Nodo p = null;
                ref Nodo q = new Nodo;
                bool a = p == null;
                bool b = null != q;
                bool c = p == q;
                bool d = null == null;
            }
            """
        )

    @pytest.mark.parametrize(
        "expr",
        ["p == r", "p == 0", "1 != p"],
    )
    def test_comparaciones_invalidas(self, expr):
        res = analizar(NODO + f"void f() {{ ref Nodo p = null; ref int r = null; bool b = {expr}; }}")
        assert "solo compara referencias del mismo tipo o con 'null'" in mensajes(res)

    def test_relacionales_y_aritmetica_no_aplican_a_referencias(self):
        res = analizar(NODO + "void f() { ref Nodo p = null; bool b = p < p; int x = p + 1; }")
        texto = mensajes(res)
        assert "requiere operandos numericos/booleanos" in texto
        assert "requiere operandos numericos (se encontro 'ref struct Nodo'" in texto

    def test_referencias_en_condiciones(self):
        analizar_ok(
            NODO
            + """
            void f() {
                ref Nodo p = new Nodo;
                if (p) { p->dato = 1; }
                while (p != null && !(p->sig == null)) { p = p->sig; }
                bool vacio = !p || p;
            }
            """
        )

    def test_null_en_condicion_es_error(self):
        res = analizar("void f() { if (null) { } }")
        assert "debe ser booleana o numerica" in mensajes(res)

    def test_parametros_y_retorno_ref(self):
        analizar_ok(
            NODO
            + """
            ref Nodo crear(int x) {
                ref Nodo n = new Nodo;
                n->dato = x;
                return n;
            }
            ref Nodo vacia() { return null; }
            int primero(ref Nodo p) { return p->dato; }
            void f() {
                int x = primero(crear(3));
                int y = primero(null);
                ref Nodo z = vacia();
            }
            """
        )

    def test_argumento_incompatible_con_parametro_ref(self):
        res = analizar(NODO + "int primero(ref Nodo p) { return p->dato; } void f() { int x = primero(5); }")
        assert "argumento #1 de 'primero'" in mensajes(res)

    def test_arreglo_de_referencias_como_parametro(self):
        analizar_ok(NODO + "void g(ref Nodo v[]) { v[0] = null; } void f() { ref Nodo w[2]; g(w); }")
        res = analizar(NODO + "void g(ref Nodo v[]) { } void f() { ref int w[2]; g(w); }")
        assert "tipo base incompatible" in mensajes(res)

    def test_const_ref_protege_la_variable_no_el_objeto(self):
        res = analizar(NODO + "const ref Nodo fijo = null; void f() { fijo->dato = 1; fijo = null; }")
        texto = mensajes(res)
        assert "no se puede modificar la constante 'fijo'" in texto
        assert len(res.errores) == 1

    def test_ref_a_arreglo_es_error(self):
        res = analizar("typedef int Vec[4]; ref Vec r;")
        assert "'ref' debe apuntar a un tipo escalar o TDA" in mensajes(res)


# ===========================================================================
# 5. new, delete y gc
# ===========================================================================


class TestNewDeleteGC:
    def test_new_anota_tipo_y_tamano(self):
        res = analizar_ok(
            NODO
            + """
            tda Pila { int tope; int datos[10]; };
            void f() {
                ref Nodo a = new Nodo;
                ref Nodo b = new struct Nodo;
                ref Pila c = new tda Pila;
                ref int d = new int;
                ref ref Nodo e = new ref Nodo;
            }
            """
        )
        news = nodos(res.ast, ExprNew)
        assert [(n.tipo_inferido, n.simbolo) for n in news] == [
            ("ref struct Nodo", 16),
            ("ref struct Nodo", 16),
            ("ref tda Pila", 88),
            ("ref int", 8),
            ("ref ref struct Nodo", 8),
        ]

    def test_new_de_tda_no_declarado(self):
        res = analizar("void f() { ref int x = new Desconocido; }")
        assert "TDA no declarado: 'Desconocido'" in mensajes(res)

    def test_new_de_arreglo_es_error(self):
        res = analizar("typedef int Vec[4]; void f() { ref int v = new Vec; }")
        assert "'new' no admite arreglos" in mensajes(res)

    def test_null_anota_tipo(self):
        res = analizar_ok(NODO + "ref Nodo p = null;")
        (n,) = nodos(res.ast, ExprNull)
        assert n.tipo_inferido == "null"

    def test_delete_valido(self):
        res = analizar_ok(
            NODO
            + """
            void f() {
                ref Nodo p = new Nodo;
                p->sig = new Nodo;
                delete p->sig;
                delete p;
            }
            """
        )
        dels = nodos(res.ast, SentenciaDelete)
        assert len(dels) == 2 and all(d.tipo_inferido == "void" for d in dels)

    @pytest.mark.parametrize(
        "sentencia, esperado",
        [
            ("delete null;", "no se puede aplicar 'delete' sobre 'null'"),
            ("delete x;", "'delete' requiere una referencia 'ref T' (se encontro 'int')"),
            ("delete s;", "'delete' requiere una referencia 'ref T' (se encontro 'struct Nodo')"),
            ("delete v;", "'delete' requiere una referencia 'ref T' (se encontro 'ref struct Nodo[2]')"),
        ],
    )
    def test_delete_invalido(self, sentencia, esperado):
        res = analizar(NODO + f"void f() {{ int x = 0; struct Nodo s; ref Nodo v[2]; {sentencia} }}")
        assert esperado in mensajes(res)

    def test_gc(self):
        res = analizar_ok("void f() { gc(); }")
        (g,) = nodos(res.ast, SentenciaGC)
        assert g.tipo_inferido == "void"


# ===========================================================================
# 6. Acceso a campos: '->' frente a '.'
# ===========================================================================


class TestAccesoCampo:
    def test_flecha_sobre_referencia(self):
        res = analizar_ok(NODO + "void f() { ref Nodo p = new Nodo; int x = p->sig->sig->dato; p->dato = 5; }")
        accesos = [a for a in nodos(res.ast, AccesoCampo) if a.por_puntero]
        assert accesos
        sig = [a for a in accesos if a.campo == "sig"][0]
        assert isinstance(sig.simbolo, DescriptorCampo) and sig.simbolo.offset == 8
        assert sig.tipo_inferido == "ref struct Nodo"

    def test_punto_sobre_valor_tda(self):
        analizar_ok(NODO + "void f() { struct Nodo s; s.dato = 1; s.sig = null; }")

    def test_punto_sobre_referencia_sugiere_flecha(self):
        res = analizar(NODO + "void f() { ref Nodo p = new Nodo; p.dato = 1; }")
        assert "use '->dato' en lugar de '.dato'" in mensajes(res)

    def test_flecha_sobre_valor_sugiere_punto(self):
        res = analizar(NODO + "void f() { struct Nodo s; s->dato = 1; }")
        texto = mensajes(res)
        assert "el operador '->' requiere una referencia 'ref' a un TDA" in texto
        assert "use '.dato'" in texto

    def test_flecha_sobre_no_tda(self):
        res = analizar("void f() { int x = 0; ref int r = new int; int a = x->dato; int b = r->dato; }")
        assert mensajes(res).count("el operador '->' requiere una referencia 'ref' a un TDA") == 2

    def test_flecha_sobre_null(self):
        res = analizar(NODO + "void f() { int x = null->dato; }")
        assert "no se puede acceder a '->dato' sobre 'null'" in mensajes(res)

    def test_campo_inexistente(self):
        res = analizar(NODO + "void f() { ref Nodo p = null; p->valor = 1; }")
        assert "el TDA 'Nodo' no tiene un campo llamado 'valor'" in mensajes(res)

    def test_resultado_de_llamada_es_lvalue_con_flecha(self):
        analizar_ok(NODO + "ref Nodo crear() { return new Nodo; } void f() { crear()->dato = 3; }")


# ===========================================================================
# 7. Programas integrales
# ===========================================================================


class TestProgramasIntegrales:
    def test_lista_enlazada(self):
        analizar_ok(
            NODO
            + """
            ref Nodo insertar(ref Nodo cabeza, int valor) {
                ref Nodo n = new Nodo;
                n->dato = valor;
                n->sig = cabeza;
                return n;
            }

            int sumar(ref Nodo cabeza) {
                int suma = 0;
                for (ref Nodo cur = cabeza; cur != null; cur = cur->sig) {
                    suma += cur->dato;
                }
                return suma;
            }

            void liberar(ref Nodo cabeza) {
                while (cabeza != null) {
                    ref Nodo sig = cabeza->sig;
                    delete cabeza;
                    cabeza = sig;
                }
            }

            int main() {
                ref Nodo lista = null;
                int i;
                for (i = 0; i < 5; i++) {
                    lista = insertar(lista, i);
                }
                print_int(sumar(lista));
                liberar(lista);
                return 0;
            }
            """,
            exigir_main=True,
        )

    def test_ciclo_a_b_c_a_y_gc(self):
        analizar_ok(
            NODO
            + """
            int main() {
                ref Nodo a = new Nodo;
                ref Nodo b = new Nodo;
                ref Nodo c = new Nodo;
                a->sig = b;
                b->sig = c;
                c->sig = a;
                a = null;
                b = null;
                c = null;
                gc();
                return 0;
            }
            """,
            exigir_main=True,
        )

    def test_quicksort_anidado_completo_sin_errores(self, aho):
        assert aho.exito
        assert aho.tabla.funciones["main"].definida
