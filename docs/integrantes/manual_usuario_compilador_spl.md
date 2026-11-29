# Universidad Nacional de Colombia
## Lenguajes de Programación — Semestre 2026-2
**Taller # 02:** SPL Fase 2 (Enigma-64)
**Manual de Usuario — Compilación de expresiones SPL por línea de comandos y desde la GUI Noctua**
**Autor:** Maicol Sebastian Olarte Ramirez (Integrante 5)

---

## 1. ¿Qué hace esta herramienta?

Toma **declaraciones globales** y una **expresión** escritas en SPL, las compila al ensamblador de **Enigma-64** y las ejecuta en el emulador. El resultado queda en el registro **R5 (RV)**. Por el camino se puede ver:

- el ensamblador generado, con un comentario en cada instrucción;
- el código máquina como **0s y 1s**, instrucción por instrucción;
- la ejecución **paso a paso**, con los registros y las banderas tras cada instrucción.

Se ofrece de dos formas que hacen exactamente lo mismo: la **línea de comandos** (sección 3) y la pestaña **Compilador SPL** de la interfaz Noctua (sección 4).

> **Alcance actual.** Las expresiones pueden usar variables escalares globales (`int`, `float`, `bool`, `char`), literales, `const` y `sizeof`. Vectores, matrices, campos de TDA, llamadas a funciones y sentencias (`if`, `while`, …) son parte del generador del Integrante 6 y se compilarán con la fachada `CompiladorSPL` (sección 6).

---

## 2. Requisitos e instalación

1. Python 3.10 o superior (el repositorio se prueba con 3.14) con `tkinter` para la GUI.
2. Desde la raíz del repositorio:

   ```bash
   python -m venv .venv
   .venv/bin/pip install -r requirements.txt      # instala pytest y ply
   ```

3. Comprobación rápida:

   ```bash
   .venv/bin/python -m spl.compilador.generador "1 + 2" --ejecutar --sin-asm
   ```

   Debe terminar con `; R5 (RV) = 0x0000000000000003 = 3  (int)`.

En el resto del manual `python` significa `.venv/bin/python` (o el Python del entorno conda de `environment.yml`).

---

## 3. Uso por línea de comandos

```
python -m spl.compilador.generador EXPRESION [opciones]
```

### 3.1 Opciones

| Opción | Efecto |
| :--- | :--- |
| `EXPRESION` | Expresión SPL entre comillas, por ejemplo `"g * 2.5 + k"`. El punto y coma final es opcional. |
| `-d, --declaraciones TEXTO` | Declaraciones globales, por ejemplo `"float g = 4.0; int k = 3;"`. |
| `-f, --archivo RUTA.spl` | Lee las declaraciones de un archivo. El archivo **pasa por el preprocesador**, así que admite `#include`, `#define` e `#ifdef`. Se puede combinar con `-d`. |
| `--emitir-pre` | Con `-f`, guarda el código precompilado en `RUTA.pre`, junto al archivo fuente. |
| `-o, --salida RUTA.asm` | Guarda el ensamblador generado, incluida la biblioteca FPU si se usó. |
| `--binario` | Muestra el volcado binario en 0s y 1s de cada instrucción. |
| `--ejecutar` | Ejecuta en la CPU y muestra R5. |
| `--paso-a-paso` | Ejecuta mostrando el estado tras cada instrucción. |
| `--con-fpu` | Incluye las instrucciones internas de la biblioteca FPU en `--binario`, `--paso-a-paso` y en el `.asm` mostrado. Sin esta opción, cada `CALL` a la FPU se ve como un solo paso. |
| `-v, --valor NOMBRE=VALOR` | Fija el valor de una global antes de ejecutar (repetible). Gana sobre el inicializador de la declaración. Acepta `10`, `-3`, `0x1F`, `2.5`, `true`, `'A'`. |
| `--sin-asm` | No imprime el ensamblador en pantalla. |

**Códigos de salida:** `0` correcto; `1` error de compilación (léxico, sintáctico, semántico, de generación o de ensamblado); `2` fallo en la ejecución (por ejemplo, división entera por cero).

### 3.2 Ejemplo 1: ver el ensamblador generado

```bash
python -m spl.compilador.generador "g * 2.5 + k" -d "float g = 4.0; int k = 3;"
```

```asm
SPL_INICIO:
    ADDI SP, R0, 0x0040             ; SP = 0x00400000 (tope de pila)
    SHL SP, SP, 16                  ; SP <<= 16
    ADD BP, SP, R0                  ; BP = SP
    ; [linea 3] ((g * 2.5) + (float)k)  -> R5 (float)
    ADDI R5, R0, 0x0020             ; R5 = 0x00200000 (base de direccion)
    SHL R5, R5, 16                  ; R5 <<= 16
    LOAD R5, [R5 + 4096]            ; R5 = g @ 0x00201000 (base de datos 0x00201000 + 0)
    ADD R1, R5, R0                  ; R1 = operando izquierdo
    ADDI R2, R0, 0x4004             ; R2 = float 2.5 = 0x4004000000000000 IEEE 754 (tablaNum[1])
    SHL R2, R2, 48                  ; R2 <<= 48
    CALL FMUL                       ; R5 = R1 * R2 (IEEE 754, enigma64/fpu FMUL)
    PUSH R5                         ; preservar operando izquierdo (relativo a R6/SP)
    ...
    CALL FPU_INT_TO_FLOAT           ; R5 = (float) R1  [int64 -> IEEE 754]
    ...
    CALL FADD                       ; R5 = R1 + R2 (IEEE 754, enigma64/fpu FADD)
    HLT                             ; resultado en R5 (RV)

; tipo de la expresion: float  |  codigo: 3213 B en 0x00200000  |  rutinas FPU: FADD, FMUL, FPU_INT_TO_FLOAT
;   global float g @ 0x00201000 (base 0x00201000 + 0)
;   global int k @ 0x00201008 (base 0x00201000 + 8)
```

Cómo leerlo:

- La línea `; [linea N] ...` muestra la expresión reconstruida, con los paréntesis de precedencia y las conversiones `(float)k` que agregó el analizador semántico.
- Cada dirección dice **respecto a qué es relativa**: `base de datos 0x00201000 + 8`, `relativo a R7/BP` o `relativo a R6/SP`.
- Los saltos condicionales muestran su desplazamiento exacto, por ejemplo `REL16 +8 B (relativo al PC siguiente: P + 3)`.

### 3.3 Ejemplo 2: volcado binario en 0s y 1s

```bash
python -m spl.compilador.generador "g * 2.5 + k" -d "float g = 4.0; int k = 3;" --binario --sin-asm
```

```
[Dir 0x00200000 (+0x0000) | 4 B] 00010100 01100000 00000000 01000000          -> ADDI SP, R0, 0x0040
[Dir 0x00200004 (+0x0004) | 4 B] 00100100 01100110 00000000 00010000          -> SHL SP, SP, 16
[Dir 0x00200008 (+0x0008) | 3 B] 00010000 01110110 00000000                   -> ADD BP, SP, R0
...
[Dir 0x00200022 (+0x0022) | 5 B] 01001010 00000000 00100000 00000001 11110001 -> CALL FMUL
...
[Dir 0x00200047 (+0x0047) | 1 B] 00000000                                     -> HLT
; ... biblioteca FPU desde 0x00200048 (3141 B, use --con-fpu)
```

Cada fila muestra la dirección absoluta, el desplazamiento desde la base de código `0x00200000`, el tamaño real de la instrucción (1 a 5 bytes) y sus bits agrupados por byte.

### 3.4 Ejemplo 3: ejecución paso a paso

```bash
python -m spl.compilador.generador "g * 2.5 + k" -d "float g = 4.0; int k = 3;" --paso-a-paso --sin-asm
```

```
  paso  PC          instruccion                  ZNCV  registros despues del paso
     1  0x00200000  ADDI SP, R0, 0x0040          ----  R1=0 R2=0 ... SP=0x00000040 BP=0x00000000
     2  0x00200004  SHL SP, SP, 16               ----  R1=0 R2=0 ... SP=0x00400000 BP=0x00000000
   ...
    10  0x00200022  CALL FMUL                    ----  R1=4616189618054758400 R2=4612811918334230528 ...
   161  0x00200027  PUSH R5                      ----  ... R5=4621819117588971520 ...
   ...
   547  0x00200047  HLT                          ----  ... R5=4623507967449235456 ...
;   (527 instrucciones internas de la FPU ocultas; use --con-fpu)
; R5 (RV) = 0x402A000000000000 = 13.0  (float)
```

- La columna **paso** cuenta todas las instrucciones ejecutadas. El salto de 10 a 161 corresponde a las 150 instrucciones de `FMUL`.
- **ZNCV** muestra las banderas encendidas (`-` = apagada).
- R1..R5 se muestran como enteros con signo. Para un `float`, el valor final se interpreta en la última línea (`0x402A000000000000 = 13.0`).

### 3.5 Ejemplo 4: valores desde la línea de comandos

```bash
python -m spl.compilador.generador "a % b == 1 && t < 1.0" \
    -d "int a; int b; float t;" -v a=7 -v b=2 -v t=0.5 --ejecutar --sin-asm
```

Termina con `; R5 (RV) = 0x0000000000000001 = 1  (bool)`.

### 3.6 Ejemplo 5: declaraciones en un archivo con preprocesador

`datos.spl`:

```c
#define ESCALA 4
int k = ESCALA;
```

```bash
python -m spl.compilador.generador "k * 10" -f datos.spl --emitir-pre --ejecutar --sin-asm
```

Escribe `datos.pre` (código precompilado, sin directivas) y termina con `= 40  (int)`.

### 3.7 Ejemplo 6: guardar el .asm

```bash
python -m spl.compilador.generador "x << 3" -d "int x = 5;" -o desplazamiento.asm --sin-asm
```

El archivo contiene el programa completo (incluida la biblioteca FPU si hace falta) y es ensamblador válido para `enigma64.ensamblador.ensamblar()` con base `0x00200000`. `python -m spl.ensamblador desplazamiento.asm` lo pasa por el analizador léxico del ensamblador (0 errores léxicos).

---

## 4. Uso desde la GUI Noctua

### 4.1 Abrir la pestaña

- **Ventana completa:** `python -m enigma64.ui` y elegir la pestaña **Compilador SPL**. Comparte RAM, registros y CPU con las demás pestañas, de modo que lo que se carga aquí se ve en *Memoria RAM*, *Registros* y *Unidad de Control*.
- **Panel suelto:** `python -m enigma64.ui.paneles.panel_compilador_spl`. Abre solo esta pestaña con una máquina propia.

### 4.2 Distribución de la pestaña

```
┌ Ejemplo [IEEE 754 con coercion int -> float ▼] [Abrir declaraciones .spl...]  esperado: 13.0 ┐
├─────────────────────────────────┬──────────────────────────────────────── [Ver binario 0/1] ┤
│ DECLARACIONES GLOBALES SPL      │ ENIGMA-64 GENERADO (.ASM COMENTADO)                         │
│ float g = 4.0;                  │ SPL_INICIO:                                                 │
│ int k = 3;                      │     ADDI SP, R0, 0x0040   ; SP = 0x00400000 (tope de pila)  │
│                                 │ ▌   LOAD R5, [R5 + 4096]  ; R5 = g @ 0x00201000 ...   ◄ PC  │
│ EXPRESION SPL (RESULTADO EN R5) │     CALL FMUL             ; R5 = R1 * R2 (IEEE 754 ...)     │
│ g * 2.5 + k                     │     ...                                                     │
│ VALORES INICIALES               │                                                             │
│ [ k = 5                       ] │                                                             │
├─────────────────────────────────┴─────────────────────────────────────────────────────────────┤
│ TIPO float   CODIGO 72 B   RUTINAS FPU FADD, FMUL, FPU_INT_TO_FLOAT   GLOBALES 2   PASOS 0    │
│ [Compilar] [Enviar al Cargador / RAM] [Paso (instruccion)] [Paso (atraviesa FPU)]            │
│ [Ejecutar hasta HLT] [Guardar .asm...]                                                        │
│ TRAZA PASO A PASO                                                                             │
│   paso  PC          instruccion                  ZNCV  registros despues del paso             │
│      1  0x00200000  ADDI SP, R0, 0x0040          ----  R1=0 ... SP=0x00000040                 │
├───────────────────────────────────────────────────────────────────────────────────────────────┤
│ VERIFICADO · IEEE 754 con coercion int -> float                                               │
│ R5 (RV) = 0x402A000000000000 = 13.0 (float) · 547 instrucciones · g = 4.0  k = 3              │
└───────────────────────────────────────────────────────────────────────────────────────────────┘
```

### 4.3 Flujo de trabajo

1. **Elegir o escribir el programa.** El selector trae 7 ejemplos con su resultado esperado. También se pueden escribir declaraciones y expresión a mano, o cargar declaraciones desde un `.spl`.
2. **Compilar.** Llena el panel derecho con el `.asm` y la fila de datos (tipo, tamaño del código de usuario, rutinas FPU usadas, número de globales). Si hay errores, el recuadro inferior se pone rojo con la etapa y el mensaje, la línea con el error se marca en rojo y la carga queda bloqueada.
3. **(Opcional) Valores iniciales.** Escribir `nombre = valor` separados por comas, por ejemplo `g = 1.0, k = 10`. Reemplazan al inicializador de la declaración. Se aplican al pulsar *Enviar*.
4. **Enviar al Cargador / RAM.** Reinicia la CPU, deposita el binario en `0x00200000` mediante `CargadorEnigma` (PC configurado) y escribe las globales en `0x00201000 + d`. La primera instrucción queda resaltada.
5. **Ejecutar:**
   - **Paso (instrucción):** ejecuta una instrucción completa (5 fases). Si entra en una subrutina de la FPU, se ve recorrer el código de la biblioteca.
   - **Paso (atraviesa FPU):** como el anterior, pero un `CALL FADD` (o cualquier otra rutina FPU) se completa en un solo clic. La traza indica cuántas instrucciones internas se ejecutaron.
   - **Ejecutar hasta HLT:** corre hasta el final.
6. **Leer el resultado.** Al llegar a `HLT`, el recuadro inferior muestra R5 en hexadecimal y como valor de su tipo, los ciclos e instrucciones, y el valor de cada global en RAM. Con un ejemplo del catálogo indica **VERIFICADO** o **NO COINCIDE · esperado …**.
7. **Ver binario 0/1** alterna el panel derecho entre el `.asm` y el volcado binario; la instrucción del PC queda resaltada en ambas vistas.
8. **Guardar .asm...** guarda el programa generado.

### 4.4 Ejemplos incluidos

| Ejemplo | Declaraciones | Expresión | Esperado |
| :--- | :--- | :--- | ---: |
| Aritmética entera de 64 bits | `int a = 20; int b = -6;` | `a * b + a / b - a % b` | -125 |
| Operadores de bits y módulo | `int x = 0x5A;` | `(x & 0x0F) << 4 \| x % 7` | 166 |
| IEEE 754 con coerción int → float | `float g = 4.0; int k = 3;` | `g * 2.5 + k` | 13.0 |
| Un paso de Newton-Raphson para √2 | `float x = 2.0; float r = 1.5;` | `(r + x / r) / 2.0` | 1.41666… |
| Comparaciones int/float y `&&` | `int n = 7; float t = 0.5;` | `n % 2 == 1 && t < 1.0` | 1 |
| Cortocircuito | `int a = 10; int b = 0;` | `b != 0 && a / b > 1` | 0 |
| `const` y `sizeof` en compilación | `const int N = 10; int v[N];` | `sizeof(v) / sizeof(int) == N` | 1 |

---

## 5. Lenguaje admitido en las expresiones

| Categoría | Elementos | Notas |
| :--- | :--- | :--- |
| Literales | `42`, `0x2A`, `0b101010`, `2.5`, `1.0e10`, `'A'`, `true`, `false` | Los `float` son IEEE 754 binary64. |
| Variables | globales escalares `int`, `float`, `bool`, `char`; `const` | Una `const` con valor conocido no se lee de memoria. |
| Aritméticos | `+ - * / %` | `/` entero trunca hacia cero (`-7 / 2 = -3`); `%` lleva el signo del dividendo. |
| Bits | `& \| ^ ~ << >>` | Solo enteros; `>>` conserva el signo; la cantidad se toma módulo 64. |
| Relacionales | `== != < <= > >=` | Resultado `bool` (0/1); con NaN todo es falso salvo `!=`. |
| Lógicos | `&& \|\| !` | En cortocircuito; un `float` es verdadero si no es ±0.0. |
| Otros | `( )`, `sizeof(T)`, `sizeof(variable)` | |
| Conversión | `int` mezclado con `float` | El semántico convierte el entero a `float` automáticamente. Lo contrario (`float → int` implícito) es un error. |

Los enteros son de 64 bits con signo y se desbordan con envoltura: `9223372036854775807 + 1` da `-9223372036854775808`.

---

## 6. CLI completo del compilador (fachada `CompiladorSPL`, Integrante 6)

El documento del taller define la orden final para programas completos (con `main`, sentencias, funciones, vectores y matrices):

```
python -m spl.compilador archivo.spl [-o salida.asm] [--emitir-pre] [--binario] [--paso-a-paso]
```

Esa orden la implementa la fachada `CompiladorSPL` del Integrante 6 (`spl/compilador/compilador.py` y `__main__.py`), que usará este mismo generador para cada expresión. Las opciones `--emitir-pre`, `--binario` y `--paso-a-paso` tendrán el mismo significado y el mismo formato de salida que en la sección 3. Mientras esa fachada no esté integrada, `python -m spl.compilador` sigue siendo el analizador léxico del Taller # 01.

---

## 7. Mensajes de error y solución de problemas

| Mensaje | Causa | Qué hacer |
| :--- | :--- | :--- |
| `[SINTACTICO] en la expresion: token inesperado ...` | La expresión no respeta la gramática (`x +* 1`). | Revisar operadores y paréntesis. |
| `[SINTACTICO] linea N: ...` | Error en la línea N de las declaraciones. | Revisar esa línea (falta `;`, tipo mal escrito…). |
| `[SEMANTICO] en la expresion: variable no declarada: 'y'` | Se usa una variable que no está en las declaraciones. | Declararla, por ejemplo `int y;`. |
| `[SEMANTICO] ... no se puede convertir implicitamente 'float' a 'int'` | Inicializador `float` en una variable `int`. | Declarar la variable como `float`. |
| `[GENERADOR] acceso a vector/matriz (Parte 2, Integrante 6)` | `v[i]`, `m[i][j]`, `s.campo`, `f(x)` o cadenas. | Construcción aún no disponible en el generador de expresiones (sección 1). |
| `[GENERADOR] ... invade la base de datos global 0x00201000` | El código más la biblioteca FPU superan los 4 KiB disponibles antes de `.data`. | Simplificar la expresión; ver el riesgo 3 del informe técnico. |
| `[CPU] DivisionPorCero: DIV recibio un divisor igual a cero` | División o módulo entero entre 0 en tiempo de ejecución. | Proteger con `b != 0 && ...` o cambiar el valor. |
| `'zz' no es una variable global escalar del programa` | `-v zz=1` (o *Valores iniciales*) nombra una variable que no existe o que no es escalar. | Corregir el nombre. |
| Pestaña con **MÓDULO NO DISPONIBLE** | Falta `ply` u otro módulo del equipo. | `pip install -r requirements.txt`; el motivo exacto aparece en la pestaña. |
| *Ejecutar necesita la Unidad de Control* | No se pudo importar `enigma64/cpu.py`. | Revisar la instalación; compilar y cargar siguen funcionando. |

---

## 8. Verificación

```bash
python -m pytest tests/test_spl/test_generador_spl.py tests/ui/test_ui_compilador_spl.py
```

245 pruebas compilan expresiones con el compilador real, las ejecutan en la CPU de Enigma-64 y comparan R5 con el resultado calculado por Python. Las pruebas del panel se omiten automáticamente si no hay servidor gráfico.
