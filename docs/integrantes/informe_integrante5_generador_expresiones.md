# Universidad Nacional de Colombia
## Lenguajes de Programación — Semestre 2026-2
**Taller # 02:** Análisis sintáctico, semántico y generación de código en YACC — SPL Fase 2 (Enigma-64)
**Documento Técnico — Módulo: Generador de Código Parte 1 (expresiones, ALU de 64 bits y FPU IEEE 754) e integración con la GUI Noctua**
**Autor:** Maicol Sebastian Olarte Ramirez (Integrante 5)

---

## 1. Alcance y responsabilidad técnica

Según la tabla de distribución del Taller # 02 (sección 4), al Integrante 5 le corresponden los **Literales d y e (Generador de Código Parte 1 - Expresiones, ALU y FPU IEEE 754 + GUI)**:

1. Emitir ensamblador de Enigma-64 para **expresiones enteras de 64 bits y de punto flotante IEEE 754**, invocando las subrutinas reales de `enigma64/fpu/` (FADD, FSUB, FMUL, FDIV, FCMP y conversiones).
2. **Anotar el desplazamiento de cada salto REL16** relativo al PC de la instrucción siguiente (mejora #3 de la retroalimentación).
3. **Conectar la ejecución paso a paso con la GUI Noctua** (mejora #4).
4. Documentación: **Manual de Usuario** (CLI y GUI) y **documentación técnica con diagramas UML** de la generación de código para expresiones e IEEE 754 (este documento).

### Archivos entregados

| Archivo | Rol |
| :--- | :--- |
| `spl/compilador/generador.py` | `GeneradorCodigoSPL(VisitanteAST)`, `EmisorASM`, carga de constantes de 64 bits, comparaciones con signo, llamadas a la FPU, compilación de expresiones con contexto (`compilar_expresion_spl`), volcado binario 0/1, traza paso a paso y CLI `python -m spl.compilador.generador`. |
| `spl/compilador/__init__.py` | Exportación diferida (`__getattr__`) de la API del generador. |
| `enigma64/ui/servicios/traduccion.py` | Nuevo servicio `AdaptadorCompiladorSPL` (compilar, cargar, paso, paso fuente, ejecutar, verificar) y catálogo `EJEMPLOS_SPL`. |
| `enigma64/ui/servicios/fabrica.py`, `servicios/__init__.py` | La `Maquina` compartida expone `compilador_spl` sobre la misma RAM, banco, cargador y CPU. |
| `enigma64/ui/paneles/panel_compilador_spl.py` | Pestaña **Compilador SPL** de la ventana Noctua (también ejecutable de forma aislada). |
| `enigma64/ui/shell/ventana.py`, `ui/paneles/__init__.py` | Registro de la nueva pestaña. |
| `tests/test_spl/test_generador_spl.py` | 219 pruebas: cada expresión se compila con el pipeline real y se ejecuta en la CPU. |
| `tests/ui/test_ui_compilador_spl.py` | 26 pruebas del servicio (sin pantalla) y del panel (widgets reales). |
| `docs/integrantes/manual_usuario_compilador_spl.md` | Manual de Usuario. |
| `docs/integrantes/informe_integrante5_generador_expresiones.md` | Este documento. |

---

## 2. Contrato de entrada y salida (etapa 5 de la Matriz de Modularidad)

| | Contenido |
| :--- | :--- |
| **Entrada** | `ProgramaAST` anotado por `AnalizadorSemantico`: cada expresión trae `tipo_inferido` (`'int'`, `'float'`, `'bool'`, `'char'`) y cada `Identificador` su `SimboloVariable` (ubicación, desplazamiento, base relativa). Los nodos `CoercionTipo('int','float', e)` ya están insertados. `TablaNum` (`GestorTablasSimbolos`) aporta `patron_ieee754_hex` de cada literal. |
| **Transformación** | Recorrido Visitante postorden; cada nodo emite instrucciones del ISA de Enigma-64 y deja su valor en **R5 (RV)**. Las operaciones `float` se traducen a `CALL` hacia `enigma64/fpu/`. |
| **Salida** | Texto `.asm` con tres tipos de comentario de trazabilidad: (1) línea fuente y expresión reconstruida, (2) base de toda dirección relativa, (3) desplazamiento REL16 exacto de cada salto condicional. `CompilacionExpresion` agrega el binario, el mapa `PC → línea .asm` y las globales con su dirección absoluta. |
| **Errores** | `ErrorGeneracion` (AST sin anotar o con errores semánticos, código que invade `.data`) y `GeneracionPendiente` (construcciones de la Parte 2). `compilar_expresion_spl` nunca lanza: devuelve `(etapa, línea, mensaje)` por cada error de las etapas léxica, sintáctica, semántica, de generación o de ensamblado. |

---

## 3. Modelo de evaluación y convención de registros

Enigma-64 tiene 7 registros de propósito general y la FPU es software: sus subrutinas reciben los operandos en **R1** y **R2**, devuelven el resultado en **R5** y **destruyen R1..R4**. El generador adopta un modelo de **acumulador en R5 con pila para temporales**, que es compatible con ese ABI sin ninguna instrucción de adaptación:

| Registro | Uso en el código generado |
| :--- | :--- |
| `R0` | Cero cableado: `ADD Rd, Rs, R0` es la copia de registros (`MOV`). |
| `R1`, `R2` | Operando izquierdo y derecho **justo antes de operar** (entrada de la FPU). |
| `R3`, `R4` | Temporales de una sola operación (`%`, máscara de desplazamiento). Nunca sobreviven a un `CALL`. |
| `R5` (RV) | Resultado de toda expresión: entero de 64 bits con signo, 0/1 para `bool`, patrón IEEE 754 para `float`. |
| `R6` (SP) | Pila de temporales: `PUSH R5` / `POP R1` (relativos a SP). |
| `R7` (BP) | Base del marco: locales `[BP - k]`. Nunca se usa como temporal. |

**Colocación de operandos** (`_evaluar_operandos`). Una *hoja* es un literal, `sizeof`, una constante `const` o una variable escalar global/local: se carga en un registro usando ese mismo registro como registro de dirección, sin tocar ningún otro. Así:

| Caso | Secuencia | Usa pila |
| :--- | :--- | :---: |
| derecha es hoja | `eval(izq) → R5; ADD R1, R5, R0; cargar(der) → R2` | no |
| izquierda es hoja | `eval(der) → R5; ADD R2, R5, R0; cargar(izq) → R1` | no |
| ambas complejas | `eval(izq); PUSH R5; eval(der); ADD R2, R5, R0; POP R1` | sí |

Como los valores intermedios viven en la pila y no en registros, una subexpresión que llame a la FPU (que destruye R1..R4) nunca corrompe el operando pendiente.

---

## 4. Literal d: interpretación semántica y traducción de cada producción de expresión

Las producciones son las de `spl/compilador/gramatica_spl.ebnf` (13 niveles). En cada una: **semántica** (qué significa, ya verificado por el semántico del Integrante 4), **traducción** (lo que emite `generador.py`) y **ejemplo** real del generador.

### 4.1 `LiteralConstante ::= ENTERO_DEC | ENTERO_HEX | ENTERO_BIN | FLOTANTE | CHAR_LITERAL | 'true' | 'false'`

- **Semántica:** valor constante de 64 bits; `char` es su código, `bool` es 0/1, `float` es su patrón IEEE 754 binary64 Big-Endian.
- **Traducción:** `cargar_constante(R5, valor)` con la secuencia **ADDI + SHL** (sección 5.1). Para `FLOTANTE` el patrón se toma de `tablaNum[simbolo_idx].patron_ieee754_hex` (ajuste 3 del Literal b).
- **Ejemplo** (`2.5`, patrón `0x4004000000000000`):
  ```asm
  ADDI R2, R0, 0x4004             ; R2 = float 2.5 = 0x4004000000000000 IEEE 754 (tablaNum[1])
  SHL R2, R2, 48                  ; R2 <<= 48
  ```

### 4.2 `ExprPrimaria ::= ID`

- **Semántica:** el valor actual de la variable. El semántico resolvió su `SimboloVariable`; si es `const` con valor conocido se propaga como constante.
- **Traducción:** global → dirección `0x00201000 + d` partida en `(alta << 16) + baja` con `baja` en el rango con signo del desplazamiento de `LOAD`; local → `LOAD R, [BP - k]`. El comentario indica la base:
  ```asm
  ADDI R2, R0, 0x0020             ; R2 = 0x00200000 (base de direccion)
  SHL R2, R2, 16                  ; R2 <<= 16
  LOAD R2, [R2 + 4104]            ; R2 = k @ 0x00201008 (base de datos 0x00201000 + 8)
  LOAD R5, [BP - 8]               ; R5 = x @ [BP - 8] (relativo a R7/BP)
  ```

### 4.3 `ExprPrimaria ::= '(' Expresion ')'`

- **Semántica y traducción:** solo agrupa; no emite código propio (el árbol ya refleja la precedencia).

### 4.4 `CoercionTipo(int → float)` (nodo insertado por el semántico, no por el parser)

- **Semántica:** conversión implícita de un entero (int/char/bool) a IEEE 754, exigida cuando un operador o una asignación mezcla `int` con `float`.
- **Traducción:** si el operando es constante, la conversión se hace **en compilación** y se carga el patrón resultante; si no, `ADD R1, R5, R0` + `CALL FPU_INT_TO_FLOAT` (redondeo al par más cercano, implementado en `fconv.s`). `float → int` emite `CALL FPU_FLOAT_TO_INT` (truncado hacia cero), aunque el semántico rechaza esa conversión implícita.

### 4.5 `ExprUnaria ::= ( '+' | '-' | '!' | '~' ) ExprUnaria`

| Op. | Semántica | Traducción |
| :--- | :--- | :--- |
| `+x` | identidad | nada |
| `-x` (int) | opuesto en complemento a dos | `SUB R5, R0, R5` |
| `-x` (float) | negación IEEE 754 (§5.5.1: invierte solo el signo) | `ADDI R1,R0,1; SHL R1,R1,63; XOR R5,R5,R1` |
| `!x` | 1 si x es falso (0, o ±0.0 en float) | prueba de verdad + `JZ` (sección 5.4) |
| `~x` | complemento bit a bit | `NOT R5` |

`-literal` se pliega en compilación (`-2.5` carga directamente `0xC004000000000000`).

### 4.6 `ExprMultiplicativa ::= ExprUnaria ( ( '*' | '/' | '%' ) ExprUnaria )*` y `ExprAditiva` (`+`, `-`)

- **Semántica:** asociatividad izquierda. En `int`: aritmética de 64 bits con envoltura módulo 2^64; `/` trunca hacia cero (convención del hardware, `-7 / 2 = -3`); `%` tiene el signo del dividendo (`-7 % 3 = -1`), de modo que `(a/b)*b + a%b == a`. En `float`: IEEE 754 binary64 con redondeo al par más cercano.
- **Traducción int:** `ADD | SUB | MUL | DIV R5, R1, R2`. La ISA no tiene MOD: `a % b` emite **DIV + MUL + SUB**:
  ```asm
  DIV R3, R1, R2                  ; R3 = R1 / R2 (truncado hacia cero)
  MUL R3, R3, R2                  ; R3 = (R1 / R2) * R2
  SUB R5, R1, R3                  ; R5 = R1 % R2 = R1 - (R1 / R2) * R2
  ```
- **Traducción float:** `CALL FADD | FSUB | FMUL | FDIV` con los operandos ya en R1, R2.
- **División por cero entera:** el hardware la detecta (`DivisionPorCero`); el generador no la oculta.

### 4.7 `ExprShift ::= ExprAditiva ( ( '<<' | '>>' ) ExprAditiva )*`

- **Semántica:** solo enteros. `<<` lógico; `>>` **aritmético** (ASR) porque `int` es con signo: `-16 >> 2 = -4`. La cantidad se toma módulo 64.
- **Traducción:** cantidad constante → una sola instrucción `SHL/ASR R5, R5, n`. Cantidad variable → la ISA solo desplaza por inmediato, así que se emite un bucle de 1 bit por vuelta (`AND R2, R2, R3` con `R3 = 63`, `CMP R2, R0`, `JZ`, `SHL R1, R1, 1`, `SUBI R2, R2, 1`, `JMP`).

### 4.8 `ExprRelacional` (`<`, `<=`, `>`, `>=`) y `ExprIgualdad` (`==`, `!=`)

- **Semántica:** resultado `bool` (0/1). En `int` la comparación es **con signo en todo el rango de 64 bits**; en `float` sigue IEEE 754: `+0.0 == -0.0`, y toda comparación con NaN es falsa salvo `!=`.
- **Traducción int:** `==`/`!=` usan la bandera Z de `CMP R1, R2`. Las de orden se reducen a una sola rutina `x < y` intercambiando operandos y/o negando el resultado: `a > b ≡ b < a`, `a <= b ≡ ¬(b < a)`, `a >= b ≡ ¬(a < b)`. La rutina corrige el desbordamiento de la resta (sección 5.3).
- **Traducción float:** `CALL FCMP` (R5 = -1, 0, 1, o 2 si *unordered*) seguido de la selección de la tabla de la sección 5.2.

### 4.9 `ExprBitAnd` (`&`), `ExprBitXor` (`^`), `ExprBitOr` (`|`)

- **Semántica:** solo enteros, bit a bit sobre 64 bits.
- **Traducción:** `AND | XOR | OR R5, R1, R2`.

### 4.10 `ExprAnd ::= ExprBitOr ( '&&' ExprBitOr )*` y `ExprOr` (`||`)

- **Semántica:** evaluación **en cortocircuito** (el operando derecho solo se evalúa si hace falta) y resultado normalizado a 0/1. Los operandos `float` son verdaderos si no son ±0.0.
- **Traducción:** prueba de verdad del izquierdo, `JZ` (`&&`) o `JNZ` (`||`) a la etiqueta de cortocircuito, prueba del derecho y fijación de 0/1. La prueba verifica `b != 0 && a / b > 1` con `b = 0` sin que la CPU llegue a ejecutar `DIV` (`test_cortocircuito_and_no_evalua_el_derecho`).

### 4.11 `ExprUnaria ::= 'sizeof' '(' ( EspecificadorTipo | Expresion ) ')'`

- **Semántica:** tamaño en bytes calculado en compilación por el semántico (escalar 8 B, vector 8·N B, matriz 16 + 8·F·C B).
- **Traducción:** se carga como constante entera (`sizeof(v)` con `int v[10]` → `ADDI R5, R0, 0x0050`).

### 4.12 Construcciones de la Parte 2 (Integrante 6)

`AccesoIndice` (`v[i]`, `m[i][j]`), `AccesoCampo` (`s.campo`), `LlamadaFuncion`, `LiteralCadena` y el acceso a parámetros lanzan `GeneracionPendiente` con un mensaje que nombra al Integrante 6. Deben dejar su valor en R5 como el resto (sección 9).

---

## 5. Aritmética IEEE 754 y decisiones de bajo nivel

### 5.1 Carga de constantes de 64 bits con ADDI + SHL

`ADDI` extiende el signo de su inmediato de 16 bits, así que un trozo con el bit 15 encendido *resta* en vez de sumar. `descomponer_constante_64` resuelve esto como el par LUI/ADDI de RISC-V: descompone el valor en dígitos **con signo** de 16 bits y suma 1 al trozo superior cuando el inferior es negativo.

```
x = valor con signo
mientras x no quepa en [-32768, 32767] y haya menos de 3 dígitos:
    d = extensión de signo de (x & 0xFFFF)
    agregar d;  x = (x - d) >> 16
superior = extensión de signo de (x & 0xFFFF)     ; el acarreo sobrante se descarta al desplazar 48
emitir: ADDI R, R0, superior; por cada dígito d: SHL R, R, 16·(dígitos cero acumulados + 1); ADDI R, R, d
```

Resultado: **a lo sumo 7 instrucciones** por constante (1 si cabe en 16 bits con signo, 2 para `2.5`). Los desplazamientos consecutivos sobre dígitos cero se fusionan (`SHL R2, R2, 48`). Está verificado con 2.000 valores aleatorios y con los casos límite `INT64_MIN`, `INT64_MAX`, `0x8000800080008000`.

### 5.2 Comparaciones de punto flotante con FCMP

| Operador | Verdadero si FCMP devuelve | NaN (2) |
| :--- | :--- | :--- |
| `==` | 0 | falso |
| `!=` | ≠ 0 | **verdadero** |
| `<` | -1 | falso |
| `>` | 1 | falso |
| `<=` | -1 o 0 | falso |
| `>=` | 1 o 0 | falso |

Las pruebas cubren las 6 relaciones con `(1, 2)`, `(2, 1)`, `(-0.5, -0.5)`, `(0.0, -0.0)`, `(-3, 2)` y con NaN.

### 5.3 Comparación entera con signo sin error por desbordamiento

`CMP x, y` calcula `x - y`. Usar solo `JN` (como sugiere el diseño original) falla cuando la resta desborda: `INT64_MIN < INT64_MAX` daría falso. La rutina `_menor_con_signo` consulta también V: sin desbordamiento `x < y ⇔ N = 1`; con desbordamiento el signo está invertido y `x < y ⇔ N = 0`.

```asm
ADDI R5, R0, 0                  ; R5 = 0 (valor si no se cumple)  [R1 < R2]
CMP R1, R2                      ; banderas de R1 - R2
JV L_CMP_OVF_0                  ; hubo desbordamiento con signo | REL16 +8 B (relativo al PC siguiente: P + 3)
JN L_CMP_SI_0                   ; sin V: N = 1 -> R1 < R2 | REL16 +8 B (relativo al PC siguiente: P + 3)
JMP L_CMP_FIN_0                 ; R1 >= R2
L_CMP_OVF_0:
JN L_CMP_FIN_0                  ; con V: N = 1 -> R1 >= R2 | REL16 +4 B (relativo al PC siguiente: P + 3)
L_CMP_SI_0:
ADDI R5, R0, 1                  ; R5 = 1 (R1 < R2)
L_CMP_FIN_0:
```

`R5` se inicializa **antes** del `CMP` porque `ADDI` modifica las banderas. Las 60 combinaciones (6 operadores × 10 pares, incluidos `INT64_MIN`/`INT64_MAX`) se verifican en la CPU.

### 5.4 Prueba de verdad

`int`/`bool`/`char`: `CMP R5, R0`. `float`: `SHL R5, R5, 1` descarta el bit de signo, de modo que +0.0 y -0.0 dan 0 y Z queda lista para el salto.

### 5.5 Negación IEEE 754

El diseño original proponía `FSUB(0.0, x)`. Esa resta da **+0.0** para `x = +0.0`, cuando IEEE 754 exige -0.0, y en general cambia NaN. El generador invierte el bit 63 con `XOR`, que es la definición exacta de `negate()` y cuesta 3 instrucciones en vez de ~120. Lo verifica `test_negacion_de_cero_produce_menos_cero`.

### 5.6 Coste medido de cada operación en la CPU

Instrucciones ejecutadas por la expresión completa (código de usuario + subrutinas), medidas con `ejecutar_en_cpu(..., trazar=True)`:

| Expresión | Resultado | Usuario | FPU | Total |
| :--- | ---: | ---: | ---: | ---: |
| `a * b` (int) | 42 | 12 | 0 | 12 |
| `g + h` | 3.75 | 12 | 99 | 111 |
| `g - h` | -0.75 | 12 | 119 | 131 |
| `g * h` | 3.375 | 12 | 150 | 162 |
| `g / h` | 0.666… | 12 | 1415 | 1427 |
| `g < h` | 1 | 18 | 39 | 57 |
| `k + 0.5` (coerción) | 7.5 | 13 | 377 | 390 |

FDIV es la operación más costosa (división por restauración, 1 bit por iteración). Esto justifica plegar en compilación las coerciones de literales.

---

## 6. Diagramas UML

### 6.1 Diagrama de clases

```mermaid
classDiagram
    class VisitanteAST {
        +visitar(nodo)
        +visitar_generico(nodo)
    }
    class GeneradorCodigoSPL {
        -tablas: GestorTablasSimbolos
        -emisor: EmisorASM
        -plegar_constantes: bool
        +rutinas_fpu_usadas: set
        +generar_expresion(expr)
        +generar_condicion(expr, etiqueta_falso)
        +cargar_constante(reg, valor)
        +valor_constante(nodo)
        +operando_parametro(simbolo, nodo)
        +codigo_asm() str
        -_evaluar_operandos(izq, der)
        -_comparar_enteros(op)
        -_menor_con_signo(x, y, si, no)
        -_comparar_flotantes(op)
        -_logica_cortocircuito(nodo)
        -_llamar_fpu(rutina)
    }
    class EmisorASM {
        +lineas: List~LineaASM~
        +instr(texto, comentario)
        +etiqueta(nombre)
        +comentario(texto)
        +nueva_etiqueta(prefijo) str
        +texto() str
        -_desplazamientos_rel16() dict
    }
    class LineaASM {
        +tipo: str
        +texto: str
        +comentario: str
        +mnemonico
        +operandos
    }
    class CompilacionExpresion {
        +ok: bool
        +tipo: str
        +asm: str
        +binario: bytes
        +errores: list
        +globales: List~VariableGlobal~
        +mapa_pc: dict
        +fin_usuario: int
        +rutinas_fpu: tuple
        +instruccion_en(direccion) str
    }
    class VariableGlobal {
        +nombre: str
        +tipo: str
        +direccion: int
        +valor_inicial: int
    }
    class PasoTraza {
        +numero: int
        +pc: int
        +instruccion: str
        +en_fpu: bool
        +registros: dict
        +banderas: dict
        +texto() str
    }
    class ErrorGeneracion
    class GeneracionPendiente
    class AdaptadorCompiladorSPL {
        +compilar(expresion, declaraciones)
        +enviar_a_ram(comp, valores)
        +paso() PasoTraza
        +paso_fuente() PasoTraza
        +ejecutar()
        +resultado() dict
        +verificar(clave, valor)
    }
    class PanelCompiladorSPL

    VisitanteAST <|-- GeneradorCodigoSPL
    GeneradorCodigoSPL --> EmisorASM
    EmisorASM "1" *-- "*" LineaASM
    ErrorGeneracion <|-- GeneracionPendiente
    CompilacionExpresion "1" *-- "*" VariableGlobal
    AdaptadorCompiladorSPL ..> CompilacionExpresion : compilar_expresion_spl()
    AdaptadorCompiladorSPL ..> PasoTraza : paso_desde_instantanea()
    PanelCompiladorSPL --> AdaptadorCompiladorSPL : unico servicio
```

### 6.2 Secuencia: compilar y ejecutar paso a paso desde la GUI

```mermaid
sequenceDiagram
    actor U as Usuario
    participant P as PanelCompiladorSPL
    participant S as AdaptadorCompiladorSPL
    participant C as compilar_expresion_spl
    participant G as GeneradorCodigoSPL
    participant K as CargadorEnigma
    participant CPU as CPU Enigma-64

    U->>P: Compilar
    P->>S: compilar(expresion, declaraciones)
    S->>C: compilar_expresion_spl(...)
    C->>C: Lexer -> Parser LALR(1) -> AnalizadorSemantico
    C->>G: generar_programa_expresion(expr anotada)
    G-->>C: .asm comentado (+ biblioteca FPU si se uso)
    C->>C: ensamblar_programa() y mapa_pc_a_linea()
    C-->>P: CompilacionExpresion
    U->>P: Enviar al Cargador / RAM
    P->>S: enviar_a_ram(comp, valores)
    S->>CPU: reiniciar()
    S->>K: cargar_bytes(binario, 0x00200000)
    S->>S: escribir globales en 0x00201000 + d
    loop cada clic en "Paso (atraviesa FPU)"
        P->>S: paso_fuente()
        S->>CPU: paso_instruccion()
        alt PC entro en la biblioteca FPU
            S->>CPU: paso_instruccion() hasta volver al codigo de usuario
        end
        S-->>P: PasoTraza(pc, instruccion, R1..R5, SP, BP, ZNCV)
        P->>P: anexar fila a la traza y resaltar la linea del PC
        P-)P: bus: CPU_AVANZO (refresca Registros y Memoria)
    end
    P->>S: resultado() y verificar()
    S-->>P: R5 interpretado segun el tipo
```

### 6.3 Actividad: traducción de `ExpresionBinaria`

```mermaid
flowchart TD
    A([ExpresionBinaria op]) --> B{op es && o ||}
    B -- si --> L[cortocircuito: probar izq, saltar, probar der, R5 = 0/1]
    B -- no --> C{op es de comparacion}
    C -- si --> D[evaluar operandos -> R1, R2]
    D --> E{algun operando es float}
    E -- si --> F[CALL FCMP y seleccion segun la tabla 5.2]
    E -- no --> G[== / != con Z, orden con _menor_con_signo]
    C -- no --> H{tipo del nodo es float}
    H -- si --> I[evaluar operandos -> R1, R2; CALL FADD/FSUB/FMUL/FDIV]
    H -- no --> J{op es << o >>}
    J -- si --> K{cantidad constante}
    K -- si --> K1[SHL/ASR R5, R5, n & 63]
    K -- no --> K2[bucle de 1 bit por vuelta]
    J -- no --> M[evaluar operandos -> R1, R2]
    M --> N{op es %}
    N -- si --> N1[DIV + MUL + SUB]
    N -- no --> N2[ADD/SUB/MUL/DIV/AND/OR/XOR R5, R1, R2]
    L & F & G & I & K1 & K2 & N1 & N2 --> Z([valor en R5])
```

### 6.4 Actividad: colocación de operandos en R1 y R2

```mermaid
flowchart TD
    A([izq, der]) --> B{der es hoja}
    B -- si --> C[eval izq -> R5; ADD R1, R5, R0; cargar der en R2]
    B -- no --> D{izq es hoja}
    D -- si --> E[eval der -> R5; ADD R2, R5, R0; cargar izq en R1]
    D -- no --> F[eval izq; PUSH R5; eval der; ADD R2, R5, R0; POP R1]
    C & E & F --> Z([R1 = izq, R2 = der: entrada del ABI de la FPU])
```

### 6.5 Actividad: coerción `int → float`

```mermaid
flowchart TD
    A([CoercionTipo int -> float]) --> B{operando constante en compilacion}
    B -- si --> C[convertir con IEEE 754 en el compilador]
    C --> D[cargar_constante R5, patron]
    B -- no --> E[evaluar operando -> R5]
    E --> F[ADD R1, R5, R0]
    F --> G[CALL FPU_INT_TO_FLOAT]
    D & G --> Z([R5 = patron IEEE 754])
```

---

## 7. Mejoras de la retroalimentación del Taller # 01 atendidas

| Mejora | Cómo la cubre el generador |
| :--- | :--- |
| **#2 Binario estricto 0/1** | `formatear_binario()` (CLI `--binario`, botón *Ver binario 0/1* del panel) imprime cada instrucción con su dirección, su desplazamiento respecto a la base de código y su tamaño real de 1 a 5 B: `[Dir 0x00200000 (+0x0000) \| 4 B] 00010100 01100000 00000000 01000000 -> ADDI SP, R0, 0x0040`. Una prueba reconstruye el binario a partir del texto y lo compara byte a byte. |
| **#3 "Relativo a qué"** | Cada salto condicional lleva `REL16 +8 B (relativo al PC siguiente: P + 3)`, calculado con la tabla oficial de longitudes y verificado contra los bytes ensamblados. Globales: `(base de datos 0x00201000 + d)`; locales: `(relativo a R7/BP)`; temporales: `(relativo a R6/SP)`. |
| **#4 Paso a paso** | `ejecutar_en_cpu(trazar=True)` / CLI `--paso-a-paso` / botones *Paso* del panel: estado de R1..R5, SP, BP y ZNCV tras cada instrucción, con la opción de atravesar cada subrutina de la FPU como un solo paso. |

---

## 8. Integración con la GUI Noctua

- **Servicio** (`AdaptadorCompiladorSPL`, en el mismo módulo que el traductor de la Tarea 27): reúne el compilador con la `Maquina` compartida, así que lo que se carga desde la pestaña se ve en *Memoria RAM*, *Registros* y *Unidad de Control*. Si falta `ply` o algún módulo, el servicio queda *no disponible* y el panel lo explica sin cerrar la ventana.
- **Panel** (`PanelCompiladorSPL`): editor de declaraciones, editor de expresión, valores iniciales, vista `.asm`/binario con la instrucción del PC resaltada, traza, y verificación contra el valor esperado de 7 ejemplos (aritmética entera, bits y módulo, IEEE 754 con coerción, un paso de Newton-Raphson, comparaciones mixtas, cortocircuito, `const`/`sizeof`).
- **Aislamiento:** el panel no importa ni el compilador ni el hardware (lo verifica `tests/ui/test_ui_aislamiento.py`) y se puede arrancar solo con `python -m enigma64.ui.paneles.panel_compilador_spl`.
- **Bus de eventos:** publica `TRADUCCION_REALIZADA`, `PROGRAMA_CARGADO`, `CPU_AVANZO` e `IR_A_DIRECCION`, los mismos que ya consumen los demás paneles.

---

## 9. Contrato con la Parte 2 del generador (Integrante 6)

1. **Una sola clase.** Las sentencias, funciones y accesos a memoria se agregan como métodos `visitar_*` de `GeneradorCodigoSPL`; todos comparten el `EmisorASM` (etiquetas únicas `L_<PREFIJO>_<k>` y anotación REL16 automática).
2. **API de expresiones:** `generar_expresion(expr)` deja el valor en R5; `generar_condicion(expr, etiqueta_falso)` evalúa y salta si es falsa (para `if`, `while`, `for`, `do-while`).
3. **Parámetros:** llegan en R1..R4, pero esos registros son temporales de las expresiones y la FPU los destruye. El prólogo debe copiarlos al marco y sobrescribir `operando_parametro(simbolo, nodo)` para devolver `("[BP - k]", comentario)`.
4. **Accesos compuestos:** `visitar_AccesoIndice`, `visitar_AccesoCampo`, `visitar_LlamadaFuncion` y `visitar_LiteralCadena` deben dejar el valor en R5 y pueden usar R1..R4 libremente; si necesitan preservar algo durante la evaluación de un índice, deben usar la pila.
5. **Biblioteca FPU:** `generar_programa_expresion` agrega `CODIGO_FPU_ASM` cuando `rutinas_fpu_usadas` no está vacío; la fachada `CompiladorSPL` debe hacer lo mismo (o enlazar `fpu.obj`).

---

## 10. Pruebas

```
.venv/bin/python -m pytest tests/test_spl/test_generador_spl.py tests/ui/test_ui_compilador_spl.py
```

| Suite | Pruebas | Qué verifica |
| :--- | ---: | :--- |
| `test_generador_spl.py` | 219 | Carga de constantes (incl. 2.000 aleatorias), aritmética entera con signo y envoltura, bits y desplazamientos (constantes y variables), 60 comparaciones enteras con desbordamiento, lógica y cortocircuito, IEEE 754 (+, -, *, /, coerción en compilación y en ejecución, -0.0), 30 comparaciones float + NaN, trazabilidad REL16 contra el binario, errores por etapa, volcado binario reconstruible, traza, CLI y `--emitir-pre`. |
| `test_ui_compilador_spl.py` | 26 | Servicio sobre la máquina compartida (los 7 ejemplos verificados, siembra de globales, paso por instrucción, paso fuente, sin CPU) y panel con widgets reales (carga, resaltado del PC, traza, valores de usuario, vista binaria, errores). |

Cada prueba de expresión recorre el **pipeline real** (lexer → parser → semántico → generador → ensamblador → CPU de 5 fases) y compara R5 con el valor calculado por Python.

---

## 11. Riesgos y decisiones abiertas para el equipo

1. **Nombres de las rutinas de conversión:** el documento del taller usa `FCONV_INT_A_FLOAT` / `FCONV_FLOAT_A_INT`, pero las etiquetas reales de `enigma64/fpu/fconv.s` son `FPU_INT_TO_FLOAT` / `FPU_FLOAT_TO_INT`. El generador usa las reales; conviene corregir el documento.
2. **Negación float por XOR del signo** en lugar de `FSUB(0.0, x)` (sección 5.5): conviene reflejarlo en la sección 2.5 del documento general.
3. **Espacio de código antes de `.data`:** la biblioteca FPU ocupa **3.141 B** y las globales empiezan en `0x00201000`, es decir 4 KiB después de la base de código. Un programa completo con aritmética float puede invadir la sección de datos. `ensamblar_programa()` lo detecta y falla con un mensaje explícito, pero la ubicación definitiva de la FPU (por ejemplo, otro segmento enlazado) la deben decidir los Integrantes 6 y 7 en el enlazador/cargador.
