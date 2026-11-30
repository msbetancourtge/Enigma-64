"""
Suite de pruebas del Generador de Código Parte 2 (Integrante 6):
funciones, marcos ENTER/LEAVE/RET, parámetros en R1..R4 y pila, memoria
global/local, arreglos 1D, matrices 2D Row-Major, TDA, cadenas y control de flujo.

Cada programa se compila desde texto fuente SPL real a través de:
  CompiladorParser -> AnalizadorSemantico -> generar_programa_completo
  -> ensamblar_programa_completo -> RAMMemory + CPU Enigma-64.
"""

from __future__ import annotations

import math

import pytest

from enigma64 import CPU, BancoRegistros, CargadorEnigma, RAMMemory
from enigma64.registros import MASK64
from spl.compilador import (
    BASE_DATOS_GLOBAL,
    DIRECCION_BASE_FPU,
    AnalizadorSemantico,
    CompiladorParser,
    compilar_expresion_spl,
    ensamblar_programa_completo,
    generar_programa_completo,
)
from spl.compilador.generador import (
    DIRECCION_BASE_CODIGO,
    ErrorGeneracion,
    a_con_signo_64,
    bits_a_float,
    float_a_bits,
)


def compilar_y_ejecutar_spl(
    fuente: str,
    tipo_retorno: str = "int",
    forzar_fpu_separada: bool = False,
    max_ciclos: int = 2_000_000,
):
    """Compila un programa SPL completo y lo ejecuta en la CPU de Enigma-64."""
    parser = CompiladorParser()
    ast, errs_sin = parser.analizar(fuente)
    assert not parser.errores_lexicos, parser.errores_lexicos
    assert not errs_sin, errs_sin

    sem = AnalizadorSemantico(tablas_lexicas=parser.tablas, exigir_main=True).analizar(ast)
    assert sem.exito, sem.errores

    asm_usr, rutinas = generar_programa_completo(ast, sem, parser.tablas)
    ens = ensamblar_programa_completo(
        asm_usr, rutinas, forzar_fpu_separada=forzar_fpu_separada
    )

    ram = RAMMemory()
    banco = BancoRegistros()
    cpu = CPU(ram=ram, banco=banco)
    cargador = CargadorEnigma(ram=ram, banco=banco, cpu=cpu)

    cargador.cargar_bytes(
        ens.binario_usuario,
        direccion_destino=ens.direccion_base,
        configurar_cpu=True,
    )
    if ens.fpu_separada and ens.binario_fpu and ens.direccion_fpu is not None:
        cargador.cargar_bytes(
            ens.binario_fpu,
            direccion_destino=ens.direccion_fpu,
            configurar_cpu=False,
        )
        banco.pc = ens.direccion_base
        banco.escribir_nombre("R5", ens.direccion_base)

    cpu.ejecutar(max_ciclos=max_ciclos)
    assert cpu.detenido, "La CPU no alcanzo HLT dentro del limite de ciclos"

    r5 = banco.leer(5)
    valor = bits_a_float(r5) if tipo_retorno == "float" else a_con_signo_64(r5)
    return valor, r5, cpu, ram, sem, ens


class TestFuncionesYPila:
    def test_funcion_sin_parametros_y_retorno(self):
        fuente = """
        function int base_val() {
            return 42;
        }
        int main() {
            return base_val();
        }
        """
        valor, *_ = compilar_y_ejecutar_spl(fuente)
        assert valor == 42

    def test_cuatro_y_seis_parametros_abi(self):
        fuente = """
        int combinar(int a, int b, int c, int d, int e, int f) {
            return a * 1 + b * 2 + c * 3 + d * 4 + e * 5 + f * 6;
        }
        int main() {
            return combinar(1, 2, 3, 4, 5, 6);
        }
        """
        # 1 + 4 + 9 + 16 + 25 + 36 = 91
        valor, *_ = compilar_y_ejecutar_spl(fuente)
        assert valor == 91

    def test_llamadas_anidadas_y_preservacion_r1_r4_con_float(self):
        fuente = """
        float mezcla(float a, float b, float c) {
            float t = a * 2.0;
            return t + b - c;
        }
        float doble_f(float x) {
            return x * 2.0;
        }
        float main() {
            return mezcla(doble_f(1.5), doble_f(2.0), 0.5);
        }
        """
        # mezcla(3.0, 4.0, 0.5) = 3.0*2.0 + 4.0 - 0.5 = 9.5
        valor, *_ = compilar_y_ejecutar_spl(fuente, tipo_retorno="float", forzar_fpu_separada=True)
        assert valor == 9.5

    def test_recursion_euclides_y_factorial(self):
        fuente = """
        int mcd_rec(int a, int b) {
            if (b == 0) {
                return a;
            }
            return mcd_rec(b, a % b);
        }
        int fact(int n) {
            if (n <= 1) return 1;
            return n * fact(n - 1);
        }
        int main() {
            return mcd_rec(1071, 462) + fact(6);
        }
        """
        # 21 + 720 = 741
        valor, *_ = compilar_y_ejecutar_spl(fuente)
        assert valor == 741

    def test_marco_pila_mayor_a_limite_enter_falla_en_generador(self):
        # Un arreglo local de 4200 palabras = 33600 B > 32767 B (limite Imm16 de ENTER)
        fuente = """
        int main() {
            int buf[4200];
            return 0;
        }
        """
        parser = CompiladorParser()
        ast, _ = parser.analizar(fuente)
        sem = AnalizadorSemantico(tablas_lexicas=parser.tablas).analizar(ast)
        assert sem.exito
        with pytest.raises(ErrorGeneracion, match="ENTER"):
            generar_programa_completo(ast, sem, parser.tablas)


class TestVariablesYAsignaciones:
    def test_globales_en_ram_y_locales_en_marco(self):
        fuente = """
        int g_res = 0;
        int g_init = 100;
        int main() {
            int x = 15;
            int y = 27;
            g_res = g_init + x + y;
            return g_res;
        }
        """
        valor, _, _, ram, sem, _ = compilar_y_ejecutar_spl(fuente)
        assert valor == 142
        sim_res = sem.tabla.ambitos.buscar("g_res")
        dato_ram, _ = ram.mem_read(BASE_DATOS_GLOBAL + sim_res.desplazamiento, 8)
        assert a_con_signo_64(dato_ram) == 142

    def test_asignaciones_compuestas_y_inc_dec_int_y_float(self):
        fuente = """
        float main() {
            int a = 10;
            a += 5;
            a -= 3;
            a *= 2;
            a /= 4;
            a %= 4;
            a++;
            a++;
            a--;
            a <<= 2;
            a >>= 1;
            float f = 2.5;
            f += 1.5;
            f *= 2.0;
            f++;
            return f + a;
        }
        """
        # a: 10 -> 15 -> 12 -> 24 -> 6 -> 2 -> 3 -> 4 -> 3 -> 12 -> 6
        # f: 2.5 -> 4.0 -> 8.0 -> 9.0
        # f + a = 15.0
        valor, *_ = compilar_y_ejecutar_spl(fuente, tipo_retorno="float", forzar_fpu_separada=True)
        assert valor == 15.0


class TestControlDeFlujo:
    def test_if_then_else_y_while_euclides(self):
        fuente = """
        int mcd(int a, int b) {
            while (b != 0) {
                int r = a % b;
                a = b;
                b = r;
            }
            return a;
        }
        int main() {
            int r1 = mcd(1071, 462);
            int r2 = mcd(48, 18);
            if (r1 > r2) then {
                return r1 * 10 + r2;
            } else {
                return 0;
            }
        }
        """
        valor, *_ = compilar_y_ejecutar_spl(fuente)
        assert valor == 216

    def test_do_while_y_for_con_declaracion_local(self):
        fuente = """
        int main() {
            int x = 10;
            do {
                x += 5;
            } while (x < 0);

            int suma = 0;
            for (int i = 1; i <= 5; i++) {
                if (i == 3) continue;
                if (i == 5) break;
                suma += i;
            }
            return x + suma;
        }
        """
        # x = 15; suma = 1 + 2 + 4 = 7 -> 22
        valor, *_ = compilar_y_ejecutar_spl(fuente)
        assert valor == 22

    def test_switch_con_break_fallthrough_default_y_continue_externo(self):
        fuente = """
        int main() {
            int acc = 0;
            int i = 0;
            while (i < 5) {
                i++;
                switch (i) {
                    case 1:
                        acc += 10;
                        break;
                    case 2:
                    case 3:
                        acc += 100;
                        continue;
                    default:
                        acc += 1;
                        break;
                }
                acc += 1000;
            }
            return acc;
        }
        """
        # i=1: +10 +1000 = 1010
        # i=2: +100 (continue -> salta +1000)
        # i=3: +100 (continue -> salta +1000)
        # i=4: +1 +1000 = 1001
        # i=5: +1 +1000 = 1001
        # Total = 3212
        valor, *_ = compilar_y_ejecutar_spl(fuente)
        assert valor == 3212


class TestArreglosYMatrices:
    def test_vector_1d_ordenamiento_y_busqueda_binaria(self):
        fuente = """
        void ordenar(int v[], int n) {
            int i = 0;
            while (i < n - 1) {
                int j = 0;
                while (j < n - i - 1) {
                    if (v[j] > v[j + 1]) {
                        int tmp = v[j];
                        v[j] = v[j + 1];
                        v[j + 1] = tmp;
                    }
                    j++;
                }
                i++;
            }
        }

        int buscar(int v[], int n, int objetivo) {
            int izq = 0;
            int der = n - 1;
            while (izq <= der) {
                int med = (izq + der) / 2;
                if (v[med] == objetivo) return med;
                if (v[med] < objetivo) izq = med + 1;
                else der = med - 1;
            }
            return -1;
        }

        int datos[8] = {42, 15, 8, 99, 23, 4, 16, 50};

        int main() {
            ordenar(datos, 8);
            return buscar(datos, 8, 23);
        }
        """
        valor, _, _, ram, sem, _ = compilar_y_ejecutar_spl(fuente)
        assert valor == 4
        sim_datos = sem.tabla.ambitos.buscar("datos")
        base = BASE_DATOS_GLOBAL + sim_datos.desplazamiento
        ordenado = [ram.mem_read(base + i * 8, 8)[0] for i in range(8)]
        assert ordenado == [4, 8, 15, 16, 23, 42, 50, 99]

    def test_matriz_2d_row_major_cabeceras_y_multiplicacion(self):
        fuente = """
        int A[2][2] = {{2, 3}, {1, 4}};
        int B[2][2] = {{5, 1}, {2, 6}};
        int C[2][2];

        int traza(int m[][]) {
            return m[0][0] + m[1][1];
        }

        int main() {
            for (int i = 0; i < 2; i++) {
                for (int j = 0; j < 2; j++) {
                    int s = 0;
                    for (int k = 0; k < 2; k++) {
                        s += A[i][k] * B[k][j];
                    }
                    C[i][j] = s;
                }
            }
            return traza(C);
        }
        """
        # C = [[16, 20], [13, 25]], Tr(C) = 41
        valor, _, _, ram, sem, _ = compilar_y_ejecutar_spl(fuente)
        assert valor == 41
        sim_c = sem.tabla.ambitos.buscar("C")
        base_c = BASE_DATOS_GLOBAL + sim_c.desplazamiento
        assert ram.mem_read(base_c - 16, 8)[0] == 2
        assert ram.mem_read(base_c - 8, 8)[0] == 2
        assert [ram.mem_read(base_c + k * 8, 8)[0] for k in range(4)] == [16, 20, 13, 25]

    def test_cadenas_y_char_array(self):
        fuente = """
        char saludo[8] = "hola";
        int sumar_extremos(char s[]) {
            return s[0] + s[3];
        }
        int main() {
            return sumar_extremos(saludo);
        }
        """
        valor, _, _, ram, sem, _ = compilar_y_ejecutar_spl(fuente)
        assert valor == ord("h") + ord("a")
        sim_sal = sem.tabla.ambitos.buscar("saludo")
        base = BASE_DATOS_GLOBAL + sim_sal.desplazamiento
        assert [ram.mem_read(base + i * 8, 8)[0] for i in range(5)] == [
            ord("h"), ord("o"), ord("l"), ord("a"), 0
        ]

    def test_literal_cadena_en_data_e_inicializacion(self):
        from spl.compilador.ast_nodos import LiteralCadena, SentenciaReturn

        fuente = """
        int g = 11;
        int main() {
            return 0;
        }
        """
        parser = CompiladorParser()
        ast, _ = parser.analizar(fuente)
        sem = AnalizadorSemantico(tablas_lexicas=parser.tablas).analizar(ast)
        assert sem.exito
        fn_main = next(f for f in ast.funciones() if f.nombre == "main")
        lit = LiteralCadena(valor="SPL", lexema='"SPL"', linea=3, columna=1, tipo_inferido="string")
        fn_main.cuerpo.elementos[0] = SentenciaReturn(valor=lit, linea=3, columna=1, tipo_inferido="string")

        asm_usr, rutinas = generar_programa_completo(ast, sem, parser.tablas)
        ens = ensamblar_programa_completo(asm_usr, rutinas)
        ram = RAMMemory()
        banco = BancoRegistros()
        cpu = CPU(ram=ram, banco=banco)
        CargadorEnigma(ram=ram, banco=banco, cpu=cpu).cargar_bytes(
            ens.binario_usuario, direccion_destino=ens.direccion_base, configurar_cpu=True
        )
        cpu.ejecutar(max_ciclos=50_000)
        dir_cad = banco.leer(5)
        assert dir_cad == BASE_DATOS_GLOBAL + 8
        leido = bytes(ram.mem_read(dir_cad + i, 1, check_alignment=False)[0] for i in range(4))
        assert leido == b"SPL\x00"


class TestTDAs:
    def test_tda_arreglo_de_estructuras_switch_y_float(self):
        fuente = """
        tda RegistroSensor {
            int id;
            int modo;
            float lectura;
            float escala;
            float resultado;
        };

        void procesar(tda RegistroSensor s) {
            switch (s.modo) {
                case 1:
                    s.resultado = s.lectura * s.escala;
                    break;
                case 2:
                    s.resultado = s.lectura + s.escala;
                    break;
                default:
                    s.resultado = 0.0;
                    break;
            }
        }

        float main() {
            tda RegistroSensor regs[2];
            regs[0].id = 1;
            regs[0].modo = 1;
            regs[0].lectura = 12.5;
            regs[0].escala = 2.0;

            regs[1].id = 2;
            regs[1].modo = 2;
            regs[1].lectura = 10.0;
            regs[1].escala = 5.5;

            procesar(regs[0]);
            procesar(regs[1]);
            return regs[0].resultado + regs[1].resultado;
        }
        """
        valor, r5, _, _, _, ens = compilar_y_ejecutar_spl(
            fuente, tipo_retorno="float", forzar_fpu_separada=True
        )
        assert valor == 40.5
        assert r5 == float_a_bits(40.5)
        assert ens.fpu_separada
        assert ens.direccion_fpu == DIRECCION_BASE_FPU

    def test_tda_copia_y_matriz_interna(self):
        fuente = """
        struct Caja {
            int etiqueta;
            int mat[2][2];
        };
        int main() {
            struct Caja a;
            struct Caja b;
            a.etiqueta = 7;
            a.mat[0][0] = 3;
            a.mat[1][1] = 4;
            b = a;
            return b.etiqueta + b.mat[0][0] + b.mat[1][1];
        }
        """
        valor, *_ = compilar_y_ejecutar_spl(fuente)
        assert valor == 14


class TestFPUProgramasCompletos:
    def test_newton_raphson_ieee754_en_cpu(self):
        fuente = """
        float raiz_newton(float s) {
            float x = s * 0.5;
            for (int i = 0; i < 20; i++) {
                float siguiente = 0.5 * (x + s / x);
                float diff = siguiente - x;
                if (diff < 0.0) diff = -diff;
                x = siguiente;
                if (diff < 1.0e-12) break;
            }
            return x;
        }
        float main() {
            return raiz_newton(25.0) + raiz_newton(2.0);
        }
        """
        valor, _, _, _, _, ens = compilar_y_ejecutar_spl(
            fuente, tipo_retorno="float", max_ciclos=5_000_000
        )
        assert math.isclose(valor, 5.0 + math.sqrt(2.0), rel_tol=1e-12)
        assert len(ens.binario_usuario) <= BASE_DATOS_GLOBAL - DIRECCION_BASE_CODIGO

    def test_fpu_se_separa_automaticamente_cuando_excede_4kib(self):
        # Un programa con varias llamadas FPU que sobrepasa 4096 B al unirle la FPU (3141 B)
        pasos = "\n".join(f"acc = acc + 0.25 * {i + 1};" for i in range(25))
        fuente = f"""
        float calc(float x) {{
            float acc = x;
            {pasos}
            return acc;
        }}
        float main() {{
            return calc(1.0);
        }}
        """
        # 1.0 + 0.25 * (25 * 26 / 2) = 1.0 + 0.25 * 325 = 82.25
        valor, _, _, _, _, ens = compilar_y_ejecutar_spl(
            fuente, tipo_retorno="float", max_ciclos=5_000_000
        )
        assert valor == 82.25
        assert ens.fpu_separada
        assert ens.direccion_fpu == DIRECCION_BASE_FPU
        assert len(ens.binario_usuario) <= BASE_DATOS_GLOBAL - DIRECCION_BASE_CODIGO


class TestAnotacionesBasesRelativas:
    def test_asm_documenta_todas_las_bases_relativas(self):
        fuente = """
        struct Punto { int x; int y; };
        int g = 5;
        int main() {
            int loc = 3;
            int v[2] = {10, 20};
            struct Punto p;
            p.y = 9;
            if (loc < 10) {
                return g + loc + v[1] + p.y;
            }
            return 0;
        }
        """
        parser = CompiladorParser()
        ast, _ = parser.analizar(fuente)
        sem = AnalizadorSemantico(tablas_lexicas=parser.tablas).analizar(ast)
        assert sem.exito
        asm, _ = generar_programa_completo(ast, sem, parser.tablas)

        assert "relativo a R7/BP" in asm
        assert "base de datos 0x00201000" in asm
        assert "relativo a instancia TDA" in asm
        assert "REL16" in asm and "relativo al PC siguiente: P + 3" in asm

    def test_compilar_expresion_spl_con_funcion_auxiliar(self):
        comp = compilar_expresion_spl("doble(21)", "int doble(int x) { return x * 2; }")
        assert comp.ok, comp.errores
        ram = RAMMemory()
        banco = BancoRegistros()
        cpu = CPU(ram=ram, banco=banco)
        for i, b in enumerate(comp.binario):
            ram.mem_write(comp.direccion_base + i, b, 1, check_alignment=False)
        banco.pc = comp.direccion_base
        cpu.ejecutar(max_ciclos=50_000)
        assert a_con_signo_64(banco.leer(5)) == 42
