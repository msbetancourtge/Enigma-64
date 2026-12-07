"""
Suite de pruebas de sintaxis para SPL v3 / Enigma-64 RTE.

Valida:
1. Palabras reservadas en lexer.py: ref, new, delete, null, gc (sin colisiones).
2. Gramática E-BNF v3 en gramatica_spl.ebnf (0 no terminales indefinidos).
3. Construcción LALR(1) en parser.py: 0 conflictos shift/reduce, 0 reduce/reduce y 0 avisos.
4. Nodos AST: TipoRef, ExprNew, SentenciaDelete, ExprNull, SentenciaGC y
   AccesoCampo(..., por_puntero=True).
5. Procedimientos anidados en elemento_bloque (incluyendo estructura Fig. 7.11 d),
   declaraciones ref Tipo ID, new Tipo, delete expr;, null, gc(); y p->campo.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from spl.compilador.ast_nodos import (
    CATEGORIA_ALIAS,
    CATEGORIA_PRIMITIVO,
    CATEGORIA_STRUCT,
    CATEGORIA_TDA,
    AccesoCampo,
    AccesoIndice,
    Asignacion,
    DeclaracionVariable,
    DefinicionFuncion,
    DefinicionTDA,
    EspecificadorTipo,
    ExpresionBinaria,
    ExprNew,
    ExprNull,
    Identificador,
    LiteralEntero,
    LlamadaFuncion,
    NodoAST,
    Parametro,
    ProgramaAST,
    SentenciaDelete,
    SentenciaExpresion,
    SentenciaFor,
    SentenciaGC,
    SentenciaIf,
    SentenciaReturn,
    Sizeof,
    TipoRef,
    VisitanteAST,
    es_expresion,
    formatear_ast,
)
from spl.compilador.lexer import (
    CAT_IDENTIFICADOR,
    CAT_MEMORIA_DINAMICA,
    PALABRAS_RESERVADAS,
    PALABRAS_RESERVADAS_MEMORIA,
    SUBCODIGOS_MEMORIA,
    CompiladorLexer,
    obtener_categoria_y_subcodigo,
)
from spl.compilador.parser import CompiladorParser
from spl.preprocesador.motor import preprocesar_archivo
from tests.test_spl.test_gramatica_ebnf import parsear_reglas_ebnf

RAIZ = Path(__file__).resolve().parents[2]
RUTA_EBNF = RAIZ / "spl" / "compilador" / "gramatica_spl.ebnf"


@pytest.fixture
def lexer() -> CompiladorLexer:
    return CompiladorLexer()


@pytest.fixture(scope="module")
def parser() -> CompiladorParser:
    return CompiladorParser()


def analizar_ok(parser: CompiladorParser, texto: str) -> ProgramaAST:
    ast, errores = parser.analizar(texto)
    assert errores == [], [str(e) for e in errores]
    assert parser.errores_lexicos == [], [str(e) for e in parser.errores_lexicos]
    return ast


def cuerpo(parser: CompiladorParser, sentencias: str) -> list:
    ast = analizar_ok(parser, f"void f() {{\n{sentencias}\n}}")
    return ast.declaraciones[0].cuerpo.elementos


# ===========================================================================
# 1. Lexer: palabras reservadas RTE y desambiguación
# ===========================================================================


class TestLexerRTE:
    def test_palabras_reservadas_memoria_registradas(self, lexer):
        codigo = "ref new delete null gc"
        tokens, errores = lexer.tokenizar(codigo)

        assert not errores
        assert [t.type for t in tokens] == ["REF", "NEW", "DELETE", "NULL_LIT", "GC"]
        for tok in tokens:
            assert tok.categoria_codigo == CAT_MEMORIA_DINAMICA
            assert tok.subcodigo == SUBCODIGOS_MEMORIA[tok.type]
            assert obtener_categoria_y_subcodigo(tok.type) == (
                CAT_MEMORIA_DINAMICA,
                SUBCODIGOS_MEMORIA[tok.type],
            )
            assert tok.simbolo_idx is None

        assert set(PALABRAS_RESERVADAS_MEMORIA).issubset(PALABRAS_RESERVADAS)
        assert lexer.tablas.tabla_id.total == 0

    def test_insensibilidad_mayusculas_palabras_rte(self, lexer):
        tokens, errores = lexer.tokenizar("REF New Delete NULL Gc")
        assert not errores
        assert [t.type for t in tokens] == ["REF", "NEW", "DELETE", "NULL_LIT", "GC"]

    def test_desambiguacion_identificadores_similares(self, lexer):
        codigo = "ref_nodo new_val deleted nullable gc_count my_ref is_null"
        tokens, errores = lexer.tokenizar(codigo)

        assert not errores
        assert len(tokens) == 7
        for tok in tokens:
            assert tok.type == "ID"
            assert tok.categoria_codigo == CAT_IDENTIFICADOR

    def test_sin_colisiones_en_programas_existentes(self, lexer):
        carpetas = [
            RAIZ / "spl" / "compilador" / "ejemplos",
            RAIZ / "spl" / "compilador" / "programas_taller02",
            RAIZ / "spl" / "ejemplos",
        ]
        for carpeta in carpetas:
            if not carpeta.exists():
                continue
            for ruta in sorted(carpeta.glob("*.spl")):
                if "errores" in ruta.name:
                    continue
                texto = (
                    preprocesar_archivo(str(ruta)).texto
                    if carpeta.name != "ejemplos" or ruta.parent.name != "compilador"
                    else ruta.read_text(encoding="utf-8")
                )
                tokens, errores = lexer.tokenizar(texto)
                assert not errores, f"{ruta.name}: {errores}"
                tipos = {t.type for t in tokens}
                assert not (tipos & {"REF", "NEW", "DELETE", "NULL_LIT", "GC"}), (
                    f"{ruta.name} usa una nueva palabra reservada como token RTE"
                )


# ===========================================================================
# 2. Gramática E-BNF v3 y construcción LALR(1)
# ===========================================================================


class TestGramaticaYTablaLALR:
    def test_ebnf_v3_contiene_producciones_rte_y_cero_indefinidos(self):
        contenido = RUTA_EBNF.read_text(encoding="utf-8")
        reglas_sint, reglas_lex = parsear_reglas_ebnf(contenido)
        definidos = set(reglas_sint) | set(reglas_lex)

        assert "TipoRef" in reglas_sint
        assert "TipoReferenciable" in reglas_sint
        assert "SentenciaDelete" in reglas_sint
        assert "SentenciaGC" in reglas_sint
        assert "DeclaracionFuncion" in reglas_sint["ElementoBloque"]
        assert "'new'" in reglas_sint["ExprUnaria"]
        assert "'->' ID" in reglas_sint["ExprPostfija"]
        assert "'null'" in reglas_sint["ExprPrimaria"]
        assert definiciones_ok(reglas_sint, definidos) == set()

    def test_cero_conflictos_lalr_y_cero_avisos(self, parser):
        assert parser.conflictos_shift_reduce == 0
        assert parser.conflictos_reduce_reduce == 0
        assert parser.registro.errores == []
        assert parser.registro.avisos == []


def definiciones_ok(reglas_sint: dict[str, str], definidos: set[str]) -> set[str]:
    import re

    referenciados: set[str] = set()
    for cuerpo_regla in reglas_sint.values():
        sin_str = re.sub(r"'(?:\\.|[^'])*'", " ", cuerpo_regla)
        sin_str = re.sub(r'"(?:\\.|[^"])*"', " ", sin_str)
        referenciados.update(re.findall(r"\b[a-zA-Z_][a-zA-Z0-9_]*\b", sin_str))
    return referenciados - definidos


# ===========================================================================
# 3. Nodos AST RTE: estructura, recorrido, visitante y volcado
# ===========================================================================


class TestNodosASTRTE:
    @pytest.mark.parametrize(
        "nodo",
        [
            TipoRef(tipo=EspecificadorTipo("Nodo", CATEGORIA_STRUCT)),
            ExprNew(tipo=EspecificadorTipo("Nodo", CATEGORIA_STRUCT)),
            SentenciaDelete(expresion=Identificador("p")),
            ExprNull(),
            SentenciaGC(),
        ],
    )
    def test_nodos_heredan_de_nodo_ast(self, nodo):
        assert isinstance(nodo, NodoAST)

    def test_expresiones_rte_en_es_expresion(self):
        assert es_expresion(ExprNew(EspecificadorTipo("int")))
        assert es_expresion(ExprNull())
        assert not es_expresion(SentenciaDelete(Identificador("p")))
        assert not es_expresion(SentenciaGC())
        assert not es_expresion(TipoRef(EspecificadorTipo("int")))

    def test_recorrido_y_visitante_en_nodos_rte(self, parser):
        ast = analizar_ok(
            parser,
            """
            struct Nodo { int dato; ref Nodo sig; };
            void main() {
                ref Nodo p = new Nodo;
                p->dato = 1;
                p->sig = null;
                delete p;
                gc();
            }
            """,
        )
        nombres = [type(n).__name__ for n in ast.recorrer()]
        for esperado in ("TipoRef", "ExprNew", "ExprNull", "SentenciaDelete", "SentenciaGC"):
            assert esperado in nombres

        visitados = []

        class Espia(VisitanteAST):
            def visitar_TipoRef(self, nodo):
                visitados.append(("TipoRef", str(nodo)))
                self.visitar_generico(nodo)

            def visitar_ExprNew(self, nodo):
                visitados.append(("ExprNew", nodo.tipo.nombre))
                self.visitar_generico(nodo)

            def visitar_ExprNull(self, nodo):
                visitados.append(("ExprNull", None))

            def visitar_SentenciaDelete(self, nodo):
                visitados.append(("SentenciaDelete", nodo.expresion.nombre))
                self.visitar_generico(nodo)

            def visitar_SentenciaGC(self, nodo):
                visitados.append(("SentenciaGC", None))

        Espia().visitar(ast)
        assert ("TipoRef", "ref struct Nodo") in visitados
        assert ("ExprNew", "Nodo") in visitados
        assert ("ExprNull", None) in visitados
        assert ("SentenciaDelete", "p") in visitados
        assert ("SentenciaGC", None) in visitados

        volcado = formatear_ast(ast)
        assert "TipoRef" in volcado
        assert "ExprNew" in volcado
        assert "ExprNull" in volcado
        assert "SentenciaDelete" in volcado
        assert "SentenciaGC" in volcado


# ===========================================================================
# 4. Parser: ref Tipo ID, new Tipo, delete expr;, null, gc(); y p->campo
# ===========================================================================


class TestParserHeapYReferencias:
    def test_declaracion_ref_con_tda_sin_y_con_struct(self, parser):
        ast = analizar_ok(
            parser,
            """
            struct Nodo {
                int dato;
                ref Nodo sig;
            };
            ref Nodo cabeza;
            ref struct Nodo cola;
            ref tda Nodo extra;
            ref int ptr_entero;
            const ref Nodo fijo = null;
            ref ref Nodo doble;
            """,
        )
        tda = ast.declaraciones[0]
        assert isinstance(tda, DefinicionTDA)
        assert tda.campos[1].tipo == TipoRef(EspecificadorTipo("Nodo", CATEGORIA_STRUCT))

        assert ast.declaraciones[1].tipo == TipoRef(EspecificadorTipo("Nodo", CATEGORIA_STRUCT))
        assert ast.declaraciones[2].tipo == TipoRef(EspecificadorTipo("Nodo", CATEGORIA_STRUCT))
        assert ast.declaraciones[3].tipo == TipoRef(EspecificadorTipo("Nodo", CATEGORIA_TDA))
        assert ast.declaraciones[4].tipo == TipoRef(EspecificadorTipo("int", CATEGORIA_PRIMITIVO))
        assert ast.declaraciones[5].tipo == TipoRef(
            EspecificadorTipo("Nodo", CATEGORIA_STRUCT), es_const=True
        )
        assert ast.declaraciones[5].declaradores[0].inicializador == ExprNull()
        assert ast.declaraciones[6].tipo == TipoRef(
            TipoRef(EspecificadorTipo("Nodo", CATEGORIA_STRUCT))
        )

    def test_ref_con_alias_typedef_y_funciones(self, parser):
        ast = analizar_ok(
            parser,
            """
            struct Nodo { int v; };
            typedef struct Nodo NodoAlias;
            typedef ref Nodo PtrNodo;
            ref NodoAlias crear(ref Nodo orig);
            void inspeccionar(ref int);
            ref Nodo clonar(ref NodoAlias p) {
                int tam = sizeof(ref Nodo);
                return p;
            }
            """,
        )
        assert ast.declaraciones[2].tipo == TipoRef(EspecificadorTipo("Nodo", CATEGORIA_STRUCT))
        proto = ast.declaraciones[3]
        assert proto.tipo_retorno == TipoRef(EspecificadorTipo("NodoAlias", CATEGORIA_ALIAS))
        assert proto.parametros[0].tipo == TipoRef(EspecificadorTipo("Nodo", CATEGORIA_STRUCT))
        proto_anon = ast.declaraciones[4]
        assert proto_anon.parametros == [Parametro(TipoRef(EspecificadorTipo("int")))]
        clonar = ast.declaraciones[5]
        assert clonar.cuerpo.elementos[0].declaradores[0].inicializador == Sizeof(
            TipoRef(EspecificadorTipo("Nodo", CATEGORIA_STRUCT))
        )

    def test_new_tipo_en_todas_sus_formas(self, parser):
        elementos = cuerpo(
            parser,
            """
            p = new Nodo;
            q = new struct Nodo;
            r = new tda Nodo;
            n = new int;
            d = new ref Nodo;
            if (new Nodo != null) { return new Nodo; }
            """,
        )
        assert elementos[0] == Asignacion(
            Identificador("p"), "=", ExprNew(EspecificadorTipo("Nodo", CATEGORIA_STRUCT))
        )
        assert elementos[1].valor == ExprNew(EspecificadorTipo("Nodo", CATEGORIA_STRUCT))
        assert elementos[2].valor == ExprNew(EspecificadorTipo("Nodo", CATEGORIA_TDA))
        assert elementos[3].valor == ExprNew(EspecificadorTipo("int", CATEGORIA_PRIMITIVO))
        assert elementos[4].valor == ExprNew(
            TipoRef(EspecificadorTipo("Nodo", CATEGORIA_STRUCT))
        )
        assert isinstance(elementos[5], SentenciaIf)
        assert elementos[5].condicion == ExpresionBinaria(
            "!=", ExprNew(EspecificadorTipo("Nodo", CATEGORIA_STRUCT)), ExprNull()
        )
        assert elementos[5].entonces.elementos[0] == SentenciaReturn(
            ExprNew(EspecificadorTipo("Nodo", CATEGORIA_STRUCT))
        )

    def test_new_con_typedef(self, parser):
        ast = analizar_ok(
            parser,
            """
            typedef int Entero;
            void f() { ref Entero p = new Entero; }
            """,
        )
        decl = ast.declaraciones[1].cuerpo.elementos[0]
        assert decl.tipo == TipoRef(EspecificadorTipo("Entero", CATEGORIA_ALIAS))
        assert decl.declaradores[0].inicializador == ExprNew(
            EspecificadorTipo("Entero", CATEGORIA_ALIAS)
        )

    def test_delete_y_gc(self, parser):
        elementos = cuerpo(
            parser,
            """
            delete p;
            delete p->sig;
            delete nodos[i];
            gc();
            """,
        )
        assert elementos[0] == SentenciaDelete(Identificador("p"))
        assert elementos[1] == SentenciaDelete(
            AccesoCampo(Identificador("p"), "sig", por_puntero=True)
        )
        assert elementos[2] == SentenciaDelete(
            AccesoIndice(Identificador("nodos"), Identificador("i"))
        )
        assert elementos[3] == SentenciaGC()

    def test_null_y_acceso_por_puntero_preservado(self, parser):
        elementos = cuerpo(
            parser,
            """
            p = null;
            p->dato = 42;
            p->sig->dato += 1;
            int x = p->sig->dato;
            for (ref Nodo cur = p; cur != null; cur = cur->sig) { }
            """,
        )
        assert elementos[0] == Asignacion(Identificador("p"), "=", ExprNull())
        assert elementos[1] == Asignacion(
            AccesoCampo(Identificador("p"), "dato", por_puntero=True),
            "=",
            LiteralEntero(42, "42"),
        )
        assert elementos[2].destino == AccesoCampo(
            AccesoCampo(Identificador("p"), "sig", por_puntero=True),
            "dato",
            por_puntero=True,
        )
        assert elementos[2].operador == "+="
        assert isinstance(elementos[3], DeclaracionVariable)
        assert elementos[3].declaradores[0].inicializador.por_puntero is True
        assert isinstance(elementos[4], SentenciaFor)
        assert elementos[4].inicial.tipo == TipoRef(EspecificadorTipo("Nodo", CATEGORIA_STRUCT))
        assert elementos[4].condicion == ExpresionBinaria("!=", Identificador("cur"), ExprNull())

    def test_posiciones_nodos_rte(self, parser):
        elementos = cuerpo(
            parser,
            "  ref Nodo p = new Nodo;\n  p = null;\n  delete p;\n  gc();",
        )
        # cuerpo() envuelve las sentencias a partir de la línea 2
        decl, asig, borrado, recoleccion = elementos
        assert (decl.linea, decl.columna) == (2, 3)
        init_new = decl.declaradores[0].inicializador
        assert (init_new.linea, init_new.columna) == (2, 16)
        assert (asig.valor.linea, asig.valor.columna) == (3, 7)
        assert (borrado.linea, borrado.columna) == (4, 3)
        assert (recoleccion.linea, recoleccion.columna) == (5, 3)


# ===========================================================================
# 5. Parser: procedimientos anidados (Fig. 7.11 d y múltiples niveles)
# ===========================================================================


class TestParserFuncionesAnidadas:
    def test_anidamiento_multiple_niveles_y_orden_mixto(self, parser):
        ast = analizar_ok(
            parser,
            """
            void sort(int a[], int n) {
                int pivote_global = 0;

                function void exchange(int i, int j) {
                    int t = a[i];
                    a[i] = a[j];
                    a[j] = t;
                }

                void quicksort(int m, int n_qs) {
                    int i = m;
                    int j = n_qs;

                    int partition(int y, int z) {
                        exchange(y, z);
                        return y;
                    }

                    if (n_qs > m) {
                        i = partition(m, n_qs);
                        quicksort(m, i - 1);
                        quicksort(i + 1, n_qs);
                    }
                }

                quicksort(0, n - 1);
            }
            """,
        )
        sort_fn = ast.declaraciones[0]
        assert isinstance(sort_fn, DefinicionFuncion)
        assert sort_fn.nombre == "sort"
        assert [type(e) for e in sort_fn.cuerpo.elementos] == [
            DeclaracionVariable,
            DefinicionFuncion,
            DefinicionFuncion,
            SentenciaExpresion,
        ]
        exchange_fn = sort_fn.cuerpo.elementos[1]
        quicksort_fn = sort_fn.cuerpo.elementos[2]
        assert exchange_fn.nombre == "exchange" and exchange_fn.con_function
        assert quicksort_fn.nombre == "quicksort" and not quicksort_fn.con_function

        partition_fn = quicksort_fn.cuerpo.elementos[2]
        assert isinstance(partition_fn, DefinicionFuncion)
        assert partition_fn.nombre == "partition"
        assert isinstance(partition_fn.cuerpo.elementos[0].expresion, LlamadaFuncion)

    def test_prototipo_y_definicion_anidada_con_ref(self, parser):
        elementos = cuerpo(
            parser,
            """
            ref Nodo crear_par(int x);
            ref Nodo crear_par(int x) {
                ref Nodo n = new Nodo;
                n->dato = x;
                return n;
            }
            """,
        )
        assert isinstance(elementos[0], DefinicionFuncion) and elementos[0].es_prototipo
        assert isinstance(elementos[1], DefinicionFuncion) and not elementos[1].es_prototipo
        assert elementos[1].tipo_retorno == TipoRef(
            EspecificadorTipo("Nodo", CATEGORIA_STRUCT)
        )


# ===========================================================================
# 6. Errores sintácticos y recuperación en construcciones RTE
# ===========================================================================


class TestErroresSintaxisRTE:
    @pytest.mark.parametrize(
        "codigo",
        [
            "void f() { delete p }",
            "void f() { delete ; }",
            "void f() { gc; }",
            "void f() { gc(1); }",
            "void f() { int x = gc(); }",
            "void f() { ref p; }",
            "void f() { p = new ; }",
            "void f() { p = new 123; }",
            "void f() { int null = 0; }",
            "void f() { int delete = 1; }",
        ],
    )
    def test_construcciones_invalidas_reportan_error(self, parser, codigo):
        _, errores = parser.analizar(codigo)
        assert errores

    def test_recuperacion_tras_error_en_sentencia_rte(self, parser):
        ast, errores = parser.analizar(
            """
            void f() {
                delete ;
                gc();
            }
            """
        )
        assert len(errores) == 1
        assert ast.declaraciones[0].cuerpo.elementos == [SentenciaGC()]
