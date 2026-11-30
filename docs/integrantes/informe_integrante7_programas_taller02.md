# Informe Técnico — Integrante 7 (Taller # 02: Programas Complejos, Pipeline E2E y Traza Paso a Paso)

**Responsable:** Alejandro Argüello Muñoz (Integrante 7)  
**Entregables de código:** `spl/compilador/programas_taller02/prog1..5.spl`, `spl/pipeline.py`, `spl/__init__.py`, `spl/__main__.py`, `tests/test_spl/test_programas_taller02.py`  
**Cobertura del enunciado:** Literal **f** (5 programas complejos con pruebas de escritorio, ejecución real y análisis de resultados) + Mejoras 1, 2, 3 y 4 del pipeline SPL (`OrquestadorSPL`).

---

## 1. Resumen Consolidado de Experimentación (5 Programas E2E en Enigma-64)

| # | Archivo fuente SPL | Constructos ejercitados | Retorno `R5 (RV)` | Patrón 64 bits (Hex) | Instrucciones | Ciclos CPU | Estado |
| :-: | :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| 1 | `prog1_euclides.spl` | `#define`, función, `while`, `%`, `if-then-else`, RAM global | `21` | `0x0000000000000015` | 225 | 1125 | PASS (HLT) |
| 2 | `prog2_newton_ieee754.spl` | `float` IEEE 754, coerción `int->float`, `for`, `break`, FPU | `5.0` | `0x4014000000000000` | 26079 | 130395 | PASS (HLT) |
| 3 | `prog3_vectores_busqueda.spl` | Arreglo 1D `int[8]`, `while` anidados, swap, búsqueda binaria | `4` | `0x0000000000000004` | 2835 | 14175 | PASS (HLT) |
| 4 | `prog4_matrices_2d.spl` | Matrices 2D Row-Major `int[2][2]`, 3 `for` anidados, traza | `41` | `0x0000000000000029` | 950 | 4750 | PASS (HLT) |
| 5 | `prog5_tda_registros.spl` | `tda RegistroSensor`, operador `.`, `switch-case`, `float` IEEE 754 | `40.5` | `0x4044400000000000` | 517 | 2585 | PASS (HLT) |

---

## 2. Integración del Pipeline SPL (`OrquestadorSPL` en `spl/pipeline.py`)

Se extendió `OrquestadorSPL` conservando el 100% de compatibilidad con los 3 escenarios del Taller # 01 y añadiendo la ejecución completa de la Fase 2 del compilador (`ResultadoCompilacionPipeline`):

- `compilar_y_ejecutar_spl(...)`: invoca `CompiladorSPL` de principio a fin (`.spl -> .pre -> Lexer -> Parser LALR(1) -> Semántico -> Generador ASM -> Ensamblador/Cargador -> CPU Enigma-64`).
- `ejecutar_programa_taller02(numero, emitir_pre=..., paso_a_paso=True)` y `ejecutar_todos_programas_taller02(...)`: ejecutan los 5 programas oficiales y emiten el informe consolidado por etapas con el código `.pre`, el volcado binario en `0s` y `1s` desde `CargadorEnigma` y la traza paso a paso.
- CLI unificada: `python -m spl --taller02 1..5|todos [--emitir-pre]`.

---

## 3. Experimentación Detallada por Programa (Literal f)

### 3.1. Programa 1 (Obligatorio): Algoritmo de Euclides MCD(a, b) (`prog1_euclides.spl`)

#### Prueba de escritorio algorítmica paso a paso (`mcd(1071, 462)` y `mcd(48, 18)`)

| Llamada | Iteración | `a` | `b` | `b != 0` | `r = a % b` | Nuevo `(a, b)` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `mcd(1071, 462)` | Inicio | `1071` | `462` | `true` | — | `(1071, 462)` |
| `mcd(1071, 462)` | 1 | `1071` | `462` | `true` | `147` | `(462, 147)` |
| `mcd(1071, 462)` | 2 | `462` | `147` | `true` | `21` | `(147, 21)` |
| `mcd(1071, 462)` | 3 | `147` | `21` | `true` | `0` | `(21, 0)` |
| `mcd(1071, 462)` | Fin | `21` | `0` | `false` | — | **Retorna `21`** |
| `mcd(48, 18)` | 1 | `48` | `18` | `true` | `12` | `(18, 12)` |
| `mcd(48, 18)` | 2 | `18` | `12` | `true` | `6` | `(12, 6)` |
| `mcd(48, 18)` | 3 | `12` | `6` | `true` | `0` | `(6, 0)` |
| `mcd(48, 18)` | Fin | `6` | `0` | `false` | — | **Retorna `6`** |

#### Código precompilado (`.pre`)

```c
int resultado_mcd = 0;
int resultado_mcd2 = 0;

function int mcd(int a, int b) {
    while (b != 0) {
        int r = a % b;
        a = b;
        b = r;
    }
    return a;
}

function int main() {
    int r1 = mcd(1071, 462);
    int r2 = mcd(48, 18);

    if (r1 == 21 && r2 == 6) then {
        resultado_mcd = r1;
        resultado_mcd2 = r2;
    } else {
        resultado_mcd = 0;
        resultado_mcd2 = 0;
    }

    return resultado_mcd;
}
```

#### Volcado binario puro (`0s` y `1s`) en `CargadorEnigma` (extracto desde `0x00200000`)

```text
Volcado binario estricto (0s y 1s) - CargadorEnigma (RAM fisica)
Base .text: 0x00200000 (377 B) | Base .data: 0x00200179 (0 B) | Entrada: 0x00200000 | Total: 377 B

Seccion .text (direcciones relativas a la base de codigo usuario 0x00200000):
  [Dir 0x00200000 (.text+0x0000, rel. a 0x00200000) | 4 B] 00010100 01100000 00000000 01000000 -> ADDI R6, R0, 64 (Opcode:00010100 | Rd:0110 Rs1:0000 | Imm16:0000000001000000)
  [Dir 0x00200004 (.text+0x0004, rel. a 0x00200000) | 4 B] 00100100 01100110 00000000 00010000 -> SHL R6, R6, 16 (Opcode:00100100 | Rd:0110 Rs1:0110 | Imm16:0000000000010000)
  [Dir 0x00200008 (.text+0x0008, rel. a 0x00200000) | 3 B] 00010000 01110110 00000000 -> ADD R7, R6, R0 (Opcode:00010000 | Rd:0111 Rs1:0110 | Rs2:0000 Relleno:0000)
  [Dir 0x0020000B (.text+0x000B, rel. a 0x00200000) | 4 B] 00010100 01010000 00000000 00000000 -> ADDI R5, R0, 0 (Opcode:00010100 | Rd:0101 Rs1:0000 | Imm16:0000000000000000)
  [Dir 0x0020000F (.text+0x000F, rel. a 0x00200000) | 4 B] 00010100 00110000 00000000 00100000 -> ADDI R3, R0, 32 (Opcode:00010100 | Rd:0011 Rs1:0000 | Imm16:0000000000100000)
  [Dir 0x00200013 (.text+0x0013, rel. a 0x00200000) | 4 B] 00100100 00110011 00000000 00010000 -> SHL R3, R3, 16 (Opcode:00100100 | Rd:0011 Rs1:0011 | Imm16:0000000000010000)
  [Dir 0x00200017 (.text+0x0017, rel. a 0x00200000) | 4 B] 00110001 01010011 00010000 00000000 -> STORE R5, [R3 + 4096] (Opcode:00110001 | Rd:0101 Rs1:0011 | Off16:0001000000000000)
  [Dir 0x0020001B (.text+0x001B, rel. a 0x00200000) | 4 B] 00010100 01010000 00000000 00000000 -> ADDI R5, R0, 0 (Opcode:00010100 | Rd:0101 Rs1:0000 | Imm16:0000000000000000)
  [Dir 0x0020001F (.text+0x001F, rel. a 0x00200000) | 4 B] 00010100 00110000 00000000 00100000 -> ADDI R3, R0, 32 (Opcode:00010100 | Rd:0011 Rs1:0000 | Imm16:0000000000100000)
  [Dir 0x00200023 (.text+0x0023, rel. a 0x00200000) | 4 B] 00100100 00110011 00000000 00010000 -> SHL R3, R3, 16 (Opcode:00100100 | Rd:0011 Rs1:0011 | Imm16:0000000000010000)
; ... (96 líneas adicionales en la imagen .e64)
```

#### Traza paso a paso en la CPU Enigma-64 (225 instrucciones, 1125 ciclos)

```text
  Paso  PC          Instrucción                    SR    Registros
---------------------------------------------------------------------------------------------------------
     1  0x00200000  ADDI SP, R0, 0x0040            ----  R1=0 R2=0 R3=0 R4=0 R5=2097152 SP=0x00000040 BP=0x00000000
     2  0x00200004  SHL SP, SP, 16                 ----  R1=0 R2=0 R3=0 R4=0 R5=2097152 SP=0x00400000 BP=0x00000000
     3  0x00200008  ADD BP, SP, R0                 ----  R1=0 R2=0 R3=0 R4=0 R5=2097152 SP=0x00400000 BP=0x00400000
     4  0x0020000B  ADDI R5, R0, 0x0000            Z---  R1=0 R2=0 R3=0 R4=0 R5=0 SP=0x00400000 BP=0x00400000
     5  0x0020000F  ADDI R3, R0, 0x0020            ----  R1=0 R2=0 R3=32 R4=0 R5=0 SP=0x00400000 BP=0x00400000
     6  0x00200013  SHL R3, R3, 16                 ----  R1=0 R2=0 R3=2097152 R4=0 R5=0 SP=0x00400000 BP=0x00400000
     7  0x00200017  STORE R5, [R3 + 4096]          ----  R1=0 R2=0 R3=2097152 R4=0 R5=0 SP=0x00400000 BP=0x00400000
     8  0x0020001B  ADDI R5, R0, 0x0000            Z---  R1=0 R2=0 R3=2097152 R4=0 R5=0 SP=0x00400000 BP=0x00400000
     9  0x0020001F  ADDI R3, R0, 0x0020            ----  R1=0 R2=0 R3=32 R4=0 R5=0 SP=0x00400000 BP=0x00400000
    10  0x00200023  SHL R3, R3, 16                 ----  R1=0 R2=0 R3=2097152 R4=0 R5=0 SP=0x00400000 BP=0x00400000
  ... (210 pasos intermedios de usuario omitidos) ...
   221  0x0020016D  LOAD R5, [R5 + 4096]           ----  R1=6 R2=6 R3=2097152 R4=0 R5=21 SP=0x003FFFE0 BP=0x003FFFF0
   222  0x00200171  JMP L_RET_MAIN_0               ----  R1=6 R2=6 R3=2097152 R4=0 R5=21 SP=0x003FFFE0 BP=0x003FFFF0
   223  0x00200176  LEAVE                          ----  R1=6 R2=6 R3=2097152 R4=0 R5=21 SP=0x003FFFF8 BP=0x00400000
   224  0x00200177  RET                            ----  R1=6 R2=6 R3=2097152 R4=0 R5=21 SP=0x00400000 BP=0x00400000
   225  0x00200035  HLT                            ----  R1=6 R2=6 R3=2097152 R4=0 R5=21 SP=0x00400000 BP=0x00400000
```

#### Estado final en registros y RAMMemory

- **Registro de retorno `R5 (RV)`:** `21` (`0x0000000000000015`)
- **PC final:** `0x00200036` | **SP (`R6`):** `0x00400000` | **BP (`R7`):** `0x00400000`

| Símbolo / Elemento | Tipo | Dirección RAM | Valor final |
| :--- | :--- | :--- | :--- |
| `resultado_mcd` | `int` | `0x00201000` | `21` (`0x0000000000000015`) |
| `resultado_mcd2` | `int` | `0x00201008` | `6` (`0x0000000000000006`) |

### 3.2. Programa 2: Raíz Cuadrada por Newton-Raphson IEEE 754 (`prog2_newton_ieee754.spl`)

#### Prueba de escritorio algorítmica paso a paso (`raiz_newton(25.0)` y `raiz_newton(2.0)`)

| Llamada | Iteración `k` | `x_k` | `s / x_k` | `x_{k+1} = 0.5*(x_k + s/x_k)` | `|x_{k+1} - x_k|` | `break` (`< 1e-12`) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `raiz_newton(25.0)` | 0 | `12.5` | `2.0` | `7.25` | `5.25` | No |
| `raiz_newton(25.0)` | 1 | `7.25` | `3.448275862069` | `5.349137931034` | `1.900862068966` | No |
| `raiz_newton(25.0)` | 2 | `5.349137931034` | `4.673650281804` | `5.011394106419` | `0.337743824615` | No |
| `raiz_newton(25.0)` | 3 | `5.011394106419` | `4.988631800051` | `5.000012953235` | `0.011381153184` | No |
| `raiz_newton(25.0)` | 4 | `5.000012953235` | `4.999987046798` | `5.000000000017` | `1.295e-05` | No |
| `raiz_newton(25.0)` | 5 | `5.000000000017` | `4.999999999983` | `5.0` | `1.678e-11` | No |
| `raiz_newton(25.0)` | 6 | `5.0` | `5.0` | `5.0` | `0.0` | **Sí → `5.0` (`0x4014000000000000`)** |
| `raiz_newton(2.0)` | 0..5 | `1.0 → 1.5 → 1.416667 → 1.414216 → 1.414213562375 → 1.414213562373095` | — | `1.414213562373095` | `< 1e-12` | **Sí → `0x3FF6A09E667F3BCC`** |

#### Código precompilado (`.pre`)

```c
float raiz_25 = 0.0;
float raiz_2 = 0.0;

function float raiz_newton(float s) {
    float x = s * 0.5;
    float tol = 1.0e-12;
    int k = 0;

    for (k = 0; k < 20; k++) {
        float sig = 0.5 * (x + s / x);
        float diff = sig - x;
        if (diff < 0.0) {
            diff = 0.0 - diff;
        }
        x = sig;
        if (diff < tol) {
            break;
        }
    }
    return x;
}

function float main() {
    int entrada_entera = 25;
    float s1 = entrada_entera;
    raiz_25 = raiz_newton(s1);
    raiz_2 = raiz_newton(2.0);
    return raiz_25;
}
```

#### Volcado binario puro (`0s` y `1s`) en `CargadorEnigma` (extracto desde `0x00200000`)

```text
Volcado binario estricto (0s y 1s) - CargadorEnigma (RAM fisica)
Base .text: 0x00200000 (491 B) | Base .data: 0x00200E30 (0 B) | Entrada: 0x00200000 | Total: 491 B

Seccion .text (direcciones relativas a la base de codigo usuario 0x00200000):
  [Dir 0x00200000 (.text+0x0000, rel. a 0x00200000) | 4 B] 00010100 01100000 00000000 01000000 -> ADDI R6, R0, 64 (Opcode:00010100 | Rd:0110 Rs1:0000 | Imm16:0000000001000000)
  [Dir 0x00200004 (.text+0x0004, rel. a 0x00200000) | 4 B] 00100100 01100110 00000000 00010000 -> SHL R6, R6, 16 (Opcode:00100100 | Rd:0110 Rs1:0110 | Imm16:0000000000010000)
  [Dir 0x00200008 (.text+0x0008, rel. a 0x00200000) | 3 B] 00010000 01110110 00000000 -> ADD R7, R6, R0 (Opcode:00010000 | Rd:0111 Rs1:0110 | Rs2:0000 Relleno:0000)
  [Dir 0x0020000B (.text+0x000B, rel. a 0x00200000) | 4 B] 00010100 01010000 00000000 00000000 -> ADDI R5, R0, 0 (Opcode:00010100 | Rd:0101 Rs1:0000 | Imm16:0000000000000000)
  [Dir 0x0020000F (.text+0x000F, rel. a 0x00200000) | 4 B] 00010100 00110000 00000000 00100000 -> ADDI R3, R0, 32 (Opcode:00010100 | Rd:0011 Rs1:0000 | Imm16:0000000000100000)
  [Dir 0x00200013 (.text+0x0013, rel. a 0x00200000) | 4 B] 00100100 00110011 00000000 00010000 -> SHL R3, R3, 16 (Opcode:00100100 | Rd:0011 Rs1:0011 | Imm16:0000000000010000)
  [Dir 0x00200017 (.text+0x0017, rel. a 0x00200000) | 4 B] 00110001 01010011 00010000 00000000 -> STORE R5, [R3 + 4096] (Opcode:00110001 | Rd:0101 Rs1:0011 | Off16:0001000000000000)
  [Dir 0x0020001B (.text+0x001B, rel. a 0x00200000) | 4 B] 00010100 01010000 00000000 00000000 -> ADDI R5, R0, 0 (Opcode:00010100 | Rd:0101 Rs1:0000 | Imm16:0000000000000000)
  [Dir 0x0020001F (.text+0x001F, rel. a 0x00200000) | 4 B] 00010100 00110000 00000000 00100000 -> ADDI R3, R0, 32 (Opcode:00010100 | Rd:0011 Rs1:0000 | Imm16:0000000000100000)
  [Dir 0x00200023 (.text+0x0023, rel. a 0x00200000) | 4 B] 00100100 00110011 00000000 00010000 -> SHL R3, R3, 16 (Opcode:00100100 | Rd:0011 Rs1:0011 | Imm16:0000000000010000)
; ... (121 líneas adicionales en la imagen .e64)
```

#### Traza paso a paso en la CPU Enigma-64 (26079 instrucciones, 130395 ciclos)

```text
  Paso  PC          Instrucción                    SR    Registros
---------------------------------------------------------------------------------------------------------
     1  0x00200000  ADDI SP, R0, 0x0040            ----  R1=0 R2=0 R3=0 R4=0 R5=2097152 SP=0x00000040 BP=0x00000000
     2  0x00200004  SHL SP, SP, 16                 ----  R1=0 R2=0 R3=0 R4=0 R5=2097152 SP=0x00400000 BP=0x00000000
     3  0x00200008  ADD BP, SP, R0                 ----  R1=0 R2=0 R3=0 R4=0 R5=2097152 SP=0x00400000 BP=0x00400000
     4  0x0020000B  ADDI R5, R0, 0x0000            Z---  R1=0 R2=0 R3=0 R4=0 R5=0 SP=0x00400000 BP=0x00400000
     5  0x0020000F  ADDI R3, R0, 0x0020            ----  R1=0 R2=0 R3=32 R4=0 R5=0 SP=0x00400000 BP=0x00400000
     6  0x00200013  SHL R3, R3, 16                 ----  R1=0 R2=0 R3=2097152 R4=0 R5=0 SP=0x00400000 BP=0x00400000
     7  0x00200017  STORE R5, [R3 + 4096]          ----  R1=0 R2=0 R3=2097152 R4=0 R5=0 SP=0x00400000 BP=0x00400000
     8  0x0020001B  ADDI R5, R0, 0x0000            Z---  R1=0 R2=0 R3=2097152 R4=0 R5=0 SP=0x00400000 BP=0x00400000
     9  0x0020001F  ADDI R3, R0, 0x0020            ----  R1=0 R2=0 R3=32 R4=0 R5=0 SP=0x00400000 BP=0x00400000
    10  0x00200023  SHL R3, R3, 16                 ----  R1=0 R2=0 R3=2097152 R4=0 R5=0 SP=0x00400000 BP=0x00400000
  ... (845 pasos intermedios de usuario omitidos) ...
 26075  0x002001DF  LOAD R5, [R5 + 4096]           ----  R1=-1 R2=-1 R3=2097152 R4=4427486594234968593 R5=4617315517961601024 SP=0x003FFFE0 BP=0x003FFFF0
 26076  0x002001E3  JMP L_RET_MAIN_0               ----  R1=-1 R2=-1 R3=2097152 R4=4427486594234968593 R5=4617315517961601024 SP=0x003FFFE0 BP=0x003FFFF0
 26077  0x002001E8  LEAVE                          ----  R1=-1 R2=-1 R3=2097152 R4=4427486594234968593 R5=4617315517961601024 SP=0x003FFFF8 BP=0x00400000
 26078  0x002001E9  RET                            ----  R1=-1 R2=-1 R3=2097152 R4=4427486594234968593 R5=4617315517961601024 SP=0x00400000 BP=0x00400000
 26079  0x00200035  HLT                            ----  R1=-1 R2=-1 R3=2097152 R4=4427486594234968593 R5=4617315517961601024 SP=0x00400000 BP=0x00400000
```

#### Estado final en registros y RAMMemory

- **Registro de retorno `R5 (RV)`:** `5.0` (`0x4014000000000000`)
- **PC final:** `0x00200036` | **SP (`R6`):** `0x00400000` | **BP (`R7`):** `0x00400000`

| Símbolo / Elemento | Tipo | Dirección RAM | Valor final |
| :--- | :--- | :--- | :--- |
| `raiz_25` | `float` | `0x00201000` | `5.0` (`0x4014000000000000`) |
| `raiz_2` | `float` | `0x00201008` | `1.414213562373095` (`0x3FF6A09E667F3BCC`) |

### 3.3. Programa 3: Ordenamiento y Búsqueda Binaria sobre Arreglo 1D (`prog3_vectores_busqueda.spl`)

#### Prueba de escritorio algorítmica paso a paso (Burbuja + Búsqueda Binaria de `23`)

**Fase 1 — Ordenamiento burbuja sobre `datos[8] = [42, 15, 8, 99, 23, 4, 16, 50]`:**

| Pasada `i` | Estado del arreglo `datos[0..7]` al finalizar la pasada |
| :---: | :--- |
| Inicial | `[42, 15, 8, 99, 23, 4, 16, 50]` |
| `i = 0` | `[15, 8, 42, 23, 4, 16, 50, 99]` |
| `i = 1` | `[8, 15, 23, 4, 16, 42, 50, 99]` |
| `i = 2` | `[8, 15, 4, 16, 23, 42, 50, 99]` |
| `i = 3` | `[8, 4, 15, 16, 23, 42, 50, 99]` |
| `i = 4..6` | `[4, 8, 15, 16, 23, 42, 50, 99]` |

**Fase 2 — Búsqueda binaria (`OBJETIVO = 23`):**

| Iteración | `izq` | `der` | `med = (izq+der)/2` | `datos[med]` | Comparación | Acción |
| :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| 1 | `0` | `7` | `3` | `16` | `16 < 23` | `izq = 4` |
| 2 | `4` | `7` | `5` | `42` | `42 > 23` | `der = 4` |
| 3 | `4` | `4` | `4` | `23` | `23 == 23` | `encontrado = 4`, **`break` → Retorna `4`** |

#### Código precompilado (`.pre`)

```c
int datos[8];
int indice_encontrado = 0;

function int main() {
    datos[0] = 42;
    datos[1] = 15;
    datos[2] = 8;
    datos[3] = 99;
    datos[4] = 23;
    datos[5] = 4;
    datos[6] = 16;
    datos[7] = 50;

     
    int i = 0;
    while (i < 8 - 1) {
        int j = 0;
        while (j < 8 - 1 - i) {
            if (datos[j] > datos[j + 1]) {
                int tmp = datos[j];
                datos[j] = datos[j + 1];
                datos[j + 1] = tmp;
            }
            j = j + 1;
        }
        i = i + 1;
    }

     
    int izq = 0;
    int der = 8 - 1;
    int encontrado = -1;
    while (izq <= der) {
        int med = (izq + der) / 2;
        if (datos[med] == 23) {
            encontrado = med;
            break;
        } else if (datos[med] < 23) {
            izq = med + 1;
        } else {
            der = med - 1;
        }
    }

    indice_encontrado = encontrado;
    return encontrado;
}
```

#### Volcado binario puro (`0s` y `1s`) en `CargadorEnigma` (extracto desde `0x00200000`)

```text
Volcado binario estricto (0s y 1s) - CargadorEnigma (RAM fisica)
Base .text: 0x00200000 (1171 B) | Base .data: 0x00200493 (0 B) | Entrada: 0x00200000 | Total: 1171 B

Seccion .text (direcciones relativas a la base de codigo usuario 0x00200000):
  [Dir 0x00200000 (.text+0x0000, rel. a 0x00200000) | 4 B] 00010100 01100000 00000000 01000000 -> ADDI R6, R0, 64 (Opcode:00010100 | Rd:0110 Rs1:0000 | Imm16:0000000001000000)
  [Dir 0x00200004 (.text+0x0004, rel. a 0x00200000) | 4 B] 00100100 01100110 00000000 00010000 -> SHL R6, R6, 16 (Opcode:00100100 | Rd:0110 Rs1:0110 | Imm16:0000000000010000)
  [Dir 0x00200008 (.text+0x0008, rel. a 0x00200000) | 3 B] 00010000 01110110 00000000 -> ADD R7, R6, R0 (Opcode:00010000 | Rd:0111 Rs1:0110 | Rs2:0000 Relleno:0000)
  [Dir 0x0020000B (.text+0x000B, rel. a 0x00200000) | 4 B] 00010100 01010000 00000000 00000000 -> ADDI R5, R0, 0 (Opcode:00010100 | Rd:0101 Rs1:0000 | Imm16:0000000000000000)
  [Dir 0x0020000F (.text+0x000F, rel. a 0x00200000) | 4 B] 00010100 00110000 00000000 00100000 -> ADDI R3, R0, 32 (Opcode:00010100 | Rd:0011 Rs1:0000 | Imm16:0000000000100000)
  [Dir 0x00200013 (.text+0x0013, rel. a 0x00200000) | 4 B] 00100100 00110011 00000000 00010000 -> SHL R3, R3, 16 (Opcode:00100100 | Rd:0011 Rs1:0011 | Imm16:0000000000010000)
  [Dir 0x00200017 (.text+0x0017, rel. a 0x00200000) | 4 B] 00110001 01010011 00010000 01000000 -> STORE R5, [R3 + 4160] (Opcode:00110001 | Rd:0101 Rs1:0011 | Off16:0001000001000000)
  [Dir 0x0020001B (.text+0x001B, rel. a 0x00200000) | 5 B] 01001010 00000000 00100000 00000100 10010010 -> CALL 0x00200492 (Opcode:01001010 | Addr32:00000000001000000000010010010010)
  [Dir 0x00200020 (.text+0x0020, rel. a 0x00200000) | 5 B] 01001010 00000000 00100000 00000000 00100110 -> CALL 0x00200026 (Opcode:01001010 | Addr32:00000000001000000000000000100110)
  [Dir 0x00200025 (.text+0x0025, rel. a 0x00200000) | 1 B] 00000000 -> HLT (Opcode:00000000)
; ... (334 líneas adicionales en la imagen .e64)
```

#### Traza paso a paso en la CPU Enigma-64 (2835 instrucciones, 14175 ciclos)

```text
  Paso  PC          Instrucción                    SR    Registros
---------------------------------------------------------------------------------------------------------
     1  0x00200000  ADDI SP, R0, 0x0040            ----  R1=0 R2=0 R3=0 R4=0 R5=2097152 SP=0x00000040 BP=0x00000000
     2  0x00200004  SHL SP, SP, 16                 ----  R1=0 R2=0 R3=0 R4=0 R5=2097152 SP=0x00400000 BP=0x00000000
     3  0x00200008  ADD BP, SP, R0                 ----  R1=0 R2=0 R3=0 R4=0 R5=2097152 SP=0x00400000 BP=0x00400000
     4  0x0020000B  ADDI R5, R0, 0x0000            Z---  R1=0 R2=0 R3=0 R4=0 R5=0 SP=0x00400000 BP=0x00400000
     5  0x0020000F  ADDI R3, R0, 0x0020            ----  R1=0 R2=0 R3=32 R4=0 R5=0 SP=0x00400000 BP=0x00400000
     6  0x00200013  SHL R3, R3, 16                 ----  R1=0 R2=0 R3=2097152 R4=0 R5=0 SP=0x00400000 BP=0x00400000
     7  0x00200017  STORE R5, [R3 + 4160]          ----  R1=0 R2=0 R3=2097152 R4=0 R5=0 SP=0x00400000 BP=0x00400000
     8  0x0020001B  CALL SPL_INIT_CADENAS          ----  R1=0 R2=0 R3=2097152 R4=0 R5=0 SP=0x003FFFF8 BP=0x00400000
     9  0x00200492  RET                            ----  R1=0 R2=0 R3=2097152 R4=0 R5=0 SP=0x00400000 BP=0x00400000
    10  0x00200020  CALL FN_main                   ----  R1=0 R2=0 R3=2097152 R4=0 R5=0 SP=0x003FFFF8 BP=0x00400000
  ... (2820 pasos intermedios de usuario omitidos) ...
  2831  0x00200487  LOAD R5, [BP - 48]             ----  R1=23 R2=23 R3=2097152 R4=0 R5=4 SP=0x003FFFB8 BP=0x003FFFF0
  2832  0x0020048B  JMP L_RET_MAIN_0               ----  R1=23 R2=23 R3=2097152 R4=0 R5=4 SP=0x003FFFB8 BP=0x003FFFF0
  2833  0x00200490  LEAVE                          ----  R1=23 R2=23 R3=2097152 R4=0 R5=4 SP=0x003FFFF8 BP=0x00400000
  2834  0x00200491  RET                            ----  R1=23 R2=23 R3=2097152 R4=0 R5=4 SP=0x00400000 BP=0x00400000
  2835  0x00200025  HLT                            ----  R1=23 R2=23 R3=2097152 R4=0 R5=4 SP=0x00400000 BP=0x00400000
```

#### Estado final en registros y RAMMemory

- **Registro de retorno `R5 (RV)`:** `4` (`0x0000000000000004`)
- **PC final:** `0x00200026` | **SP (`R6`):** `0x00400000` | **BP (`R7`):** `0x00400000`

| Símbolo / Elemento | Tipo | Dirección RAM | Valor final |
| :--- | :--- | :--- | :--- |
| `datos[0..7]` | `int[8]` | `0x00201000..0x00201038` | `[4, 8, 15, 16, 23, 42, 50, 99]` |
| `indice_encontrado` | `int` | `0x00201040` | `4` (`0x0000000000000004`) |

### 3.4. Programa 4: Multiplicación de Matrices 2D Row-Major y Traza (`prog4_matrices_2d.spl`)

#### Prueba de escritorio algorítmica paso a paso (`C = A × B` y `Tr(C)`)

Con `A = [[2, 3], [1, 4]]` y `B = [[5, 1], [2, 6]]`:

| Celda `C[i][j]` | Dirección Row-Major (`Base + ((i*2 + j) << 3)`) | `k = 0` (`A[i][0]*B[0][j]`) | `k = 1` (`A[i][1]*B[1][j]`) | Valor `C[i][j]` |
| :---: | :---: | :---: | :---: | :---: |
| `C[0][0]` | `0x00201070 + 0` | `2 * 5 = 10` | `3 * 2 = 6` | **`16`** |
| `C[0][1]` | `0x00201070 + 8` | `2 * 1 = 2` | `3 * 6 = 18` | **`20`** |
| `C[1][0]` | `0x00201070 + 16` | `1 * 5 = 5` | `4 * 2 = 8` | **`13`** |
| `C[1][1]` | `0x00201070 + 24` | `1 * 1 = 1` | `4 * 6 = 24` | **`25`** |

Traza: `traza_c = C[0][0] + C[1][1] = 16 + 25 = 41` (`0x0000000000000029`).

#### Código precompilado (`.pre`)

```c
int A[2][2];
int B[2][2];
int C[2][2];
int traza_c = 0;

function int main() {
    A[0][0] = 2;
    A[0][1] = 3;
    A[1][0] = 1;
    A[1][1] = 4;

    B[0][0] = 5;
    B[0][1] = 1;
    B[1][0] = 2;
    B[1][1] = 6;

    int i = 0;
    int j = 0;
    int k = 0;
    for (i = 0; i < 2; i++) {
        for (j = 0; j < 2; j++) {
            int acc = 0;
            for (k = 0; k < 2; k++) {
                acc = acc + A[i][k] * B[k][j];
            }
            C[i][j] = acc;
        }
    }

    traza_c = C[0][0] + C[1][1];
    return traza_c;
}
```

#### Volcado binario puro (`0s` y `1s`) en `CargadorEnigma` (extracto desde `0x00200000`)

```text
Volcado binario estricto (0s y 1s) - CargadorEnigma (RAM fisica)
Base .text: 0x00200000 (1225 B) | Base .data: 0x002004C9 (0 B) | Entrada: 0x00200000 | Total: 1225 B

Seccion .text (direcciones relativas a la base de codigo usuario 0x00200000):
  [Dir 0x00200000 (.text+0x0000, rel. a 0x00200000) | 4 B] 00010100 01100000 00000000 01000000 -> ADDI R6, R0, 64 (Opcode:00010100 | Rd:0110 Rs1:0000 | Imm16:0000000001000000)
  [Dir 0x00200004 (.text+0x0004, rel. a 0x00200000) | 4 B] 00100100 01100110 00000000 00010000 -> SHL R6, R6, 16 (Opcode:00100100 | Rd:0110 Rs1:0110 | Imm16:0000000000010000)
  [Dir 0x00200008 (.text+0x0008, rel. a 0x00200000) | 3 B] 00010000 01110110 00000000 -> ADD R7, R6, R0 (Opcode:00010000 | Rd:0111 Rs1:0110 | Rs2:0000 Relleno:0000)
  [Dir 0x0020000B (.text+0x000B, rel. a 0x00200000) | 4 B] 00010100 00110000 00000000 00100000 -> ADDI R3, R0, 32 (Opcode:00010100 | Rd:0011 Rs1:0000 | Imm16:0000000000100000)
  [Dir 0x0020000F (.text+0x000F, rel. a 0x00200000) | 4 B] 00100100 00110011 00000000 00010000 -> SHL R3, R3, 16 (Opcode:00100100 | Rd:0011 Rs1:0011 | Imm16:0000000000010000)
  [Dir 0x00200013 (.text+0x0013, rel. a 0x00200000) | 4 B] 00010100 00110011 00010000 00010000 -> ADDI R3, R3, 4112 (Opcode:00010100 | Rd:0011 Rs1:0011 | Imm16:0001000000010000)
  [Dir 0x00200017 (.text+0x0017, rel. a 0x00200000) | 4 B] 00010100 01000000 00000000 00000010 -> ADDI R4, R0, 2 (Opcode:00010100 | Rd:0100 Rs1:0000 | Imm16:0000000000000010)
  [Dir 0x0020001B (.text+0x001B, rel. a 0x00200000) | 4 B] 00110001 01000011 11111111 11110000 -> STORE R4, [R3 - 16] (Opcode:00110001 | Rd:0100 Rs1:0011 | Off16:1111111111110000)
  [Dir 0x0020001F (.text+0x001F, rel. a 0x00200000) | 4 B] 00010100 01000000 00000000 00000010 -> ADDI R4, R0, 2 (Opcode:00010100 | Rd:0100 Rs1:0000 | Imm16:0000000000000010)
  [Dir 0x00200023 (.text+0x0023, rel. a 0x00200000) | 4 B] 00110001 01000011 11111111 11111000 -> STORE R4, [R3 - 8] (Opcode:00110001 | Rd:0100 Rs1:0011 | Off16:1111111111111000)
; ... (354 líneas adicionales en la imagen .e64)
```

#### Traza paso a paso en la CPU Enigma-64 (950 instrucciones, 4750 ciclos)

```text
  Paso  PC          Instrucción                    SR    Registros
---------------------------------------------------------------------------------------------------------
     1  0x00200000  ADDI SP, R0, 0x0040            ----  R1=0 R2=0 R3=0 R4=0 R5=2097152 SP=0x00000040 BP=0x00000000
     2  0x00200004  SHL SP, SP, 16                 ----  R1=0 R2=0 R3=0 R4=0 R5=2097152 SP=0x00400000 BP=0x00000000
     3  0x00200008  ADD BP, SP, R0                 ----  R1=0 R2=0 R3=0 R4=0 R5=2097152 SP=0x00400000 BP=0x00400000
     4  0x0020000B  ADDI R3, R0, 0x0020            ----  R1=0 R2=0 R3=32 R4=0 R5=2097152 SP=0x00400000 BP=0x00400000
     5  0x0020000F  SHL R3, R3, 16                 ----  R1=0 R2=0 R3=2097152 R4=0 R5=2097152 SP=0x00400000 BP=0x00400000
     6  0x00200013  ADDI R3, R3, 0x1010            ----  R1=0 R2=0 R3=2101264 R4=0 R5=2097152 SP=0x00400000 BP=0x00400000
     7  0x00200017  ADDI R4, R0, 0x0002            ----  R1=0 R2=0 R3=2101264 R4=2 R5=2097152 SP=0x00400000 BP=0x00400000
     8  0x0020001B  STORE R4, [R3 - 16]            ----  R1=0 R2=0 R3=2101264 R4=2 R5=2097152 SP=0x00400000 BP=0x00400000
     9  0x0020001F  ADDI R4, R0, 0x0002            ----  R1=0 R2=0 R3=2101264 R4=2 R5=2097152 SP=0x00400000 BP=0x00400000
    10  0x00200023  STORE R4, [R3 - 8]             ----  R1=0 R2=0 R3=2101264 R4=2 R5=2097152 SP=0x00400000 BP=0x00400000
  ... (935 pasos intermedios de usuario omitidos) ...
   946  0x002004BD  LOAD R5, [R5 + 4240]           ----  R1=16 R2=25 R3=2097152 R4=2 R5=41 SP=0x003FFFD0 BP=0x003FFFF0
   947  0x002004C1  JMP L_RET_MAIN_0               ----  R1=16 R2=25 R3=2097152 R4=2 R5=41 SP=0x003FFFD0 BP=0x003FFFF0
   948  0x002004C6  LEAVE                          ----  R1=16 R2=25 R3=2097152 R4=2 R5=41 SP=0x003FFFF8 BP=0x00400000
   949  0x002004C7  RET                            ----  R1=16 R2=25 R3=2097152 R4=2 R5=41 SP=0x00400000 BP=0x00400000
   950  0x00200079  HLT                            ----  R1=16 R2=25 R3=2097152 R4=2 R5=41 SP=0x00400000 BP=0x00400000
```

#### Estado final en registros y RAMMemory

- **Registro de retorno `R5 (RV)`:** `41` (`0x0000000000000029`)
- **PC final:** `0x0020007A` | **SP (`R6`):** `0x00400000` | **BP (`R7`):** `0x00400000`

| Símbolo / Elemento | Tipo | Dirección RAM | Valor final |
| :--- | :--- | :--- | :--- |
| `A[2][2]` | `int[2][2]` | `0x00201010` (cabecera `2x2` en `0x00201000`) | `[[2, 3], [1, 4]]` |
| `B[2][2]` | `int[2][2]` | `0x00201040` (cabecera `2x2` en `0x00201030`) | `[[5, 1], [2, 6]]` |
| `C[2][2]` | `int[2][2]` | `0x00201070` (cabecera `2x2` en `0x00201060`) | `[[16, 20], [13, 25]]` |
| `traza_c` | `int` | `0x00201090` | `41` (`0x0000000000000029`) |

### 3.5. Programa 5: Tipos de Datos Abstractos (tda), Switch-Case y Float (`prog5_tda_registros.spl`)

#### Prueba de escritorio algorítmica paso a paso (`tda RegistroSensor` + `switch-case`)

| Instancia | Dirección Base RAM | Campos iniciales `(id, modo, lectura, escala)` | Rama `switch (modo)` | Operación FPU | `resultado` (`offset +32`) |
| :---: | :---: | :--- | :---: | :---: | :---: |
| `s1` | `0x00201000` | `(1, 1, 12.5, 2.0)` | `case 1` | `FMUL(12.5, 2.0)` | **`25.0`** (`0x4039000000000000`) |
| `s2` | `0x00201028` | `(2, 2, 10.0, 5.5)` | `case 2` | `FADD(10.0, 5.5)` | **`15.5`** (`0x402F000000000000`) |

Suma final: `suma_resultados = s1.resultado + s2.resultado = FADD(25.0, 15.5) = 40.5` (`0x4044400000000000`).

#### Código precompilado (`.pre`)

```c
tda RegistroSensor {
    int id;
    int modo;
    float lectura;
    float escala;
    float resultado;
};

tda RegistroSensor s1;
tda RegistroSensor s2;
float suma_resultados = 0.0;

function float main() {
    s1.id = 1;
    s1.modo = 1;
    s1.lectura = 12.5;
    s1.escala = 2.0;
    s1.resultado = 0.0;

    s2.id = 2;
    s2.modo = 2;
    s2.lectura = 10.0;
    s2.escala = 5.5;
    s2.resultado = 0.0;

    switch (s1.modo) {
        case 1:
            s1.resultado = s1.lectura * s1.escala;
            break;
        case 2:
            s1.resultado = s1.lectura + s1.escala;
            break;
        default:
            s1.resultado = s1.lectura;
            break;
    }

    switch (s2.modo) {
        case 1:
            s2.resultado = s2.lectura * s2.escala;
            break;
        case 2:
            s2.resultado = s2.lectura + s2.escala;
            break;
        default:
            s2.resultado = s2.lectura;
            break;
    }

    suma_resultados = s1.resultado + s2.resultado;
    return suma_resultados;
}
```

#### Volcado binario puro (`0s` y `1s`) en `CargadorEnigma` (extracto desde `0x00200000`)

```text
Volcado binario estricto (0s y 1s) - CargadorEnigma (RAM fisica)
Base .text: 0x00200000 (956 B) | Base .data: 0x002003BC (0 B) | Entrada: 0x00200000 | Total: 956 B

Seccion .text (direcciones relativas a la base de codigo usuario 0x00200000):
  [Dir 0x00200000 (.text+0x0000, rel. a 0x00200000) | 4 B] 00010100 01100000 00000000 01000000 -> ADDI R6, R0, 64 (Opcode:00010100 | Rd:0110 Rs1:0000 | Imm16:0000000001000000)
  [Dir 0x00200004 (.text+0x0004, rel. a 0x00200000) | 4 B] 00100100 01100110 00000000 00010000 -> SHL R6, R6, 16 (Opcode:00100100 | Rd:0110 Rs1:0110 | Imm16:0000000000010000)
  [Dir 0x00200008 (.text+0x0008, rel. a 0x00200000) | 3 B] 00010000 01110110 00000000 -> ADD R7, R6, R0 (Opcode:00010000 | Rd:0111 Rs1:0110 | Rs2:0000 Relleno:0000)
  [Dir 0x0020000B (.text+0x000B, rel. a 0x00200000) | 4 B] 00010100 00110000 00000000 00100000 -> ADDI R3, R0, 32 (Opcode:00010100 | Rd:0011 Rs1:0000 | Imm16:0000000000100000)
  [Dir 0x0020000F (.text+0x000F, rel. a 0x00200000) | 4 B] 00100100 00110011 00000000 00010000 -> SHL R3, R3, 16 (Opcode:00100100 | Rd:0011 Rs1:0011 | Imm16:0000000000010000)
  [Dir 0x00200013 (.text+0x0013, rel. a 0x00200000) | 4 B] 00010100 00110011 00010000 00000000 -> ADDI R3, R3, 4096 (Opcode:00010100 | Rd:0011 Rs1:0011 | Imm16:0001000000000000)
  [Dir 0x00200017 (.text+0x0017, rel. a 0x00200000) | 4 B] 00010100 00110000 00000000 00100000 -> ADDI R3, R0, 32 (Opcode:00010100 | Rd:0011 Rs1:0000 | Imm16:0000000000100000)
  [Dir 0x0020001B (.text+0x001B, rel. a 0x00200000) | 4 B] 00100100 00110011 00000000 00010000 -> SHL R3, R3, 16 (Opcode:00100100 | Rd:0011 Rs1:0011 | Imm16:0000000000010000)
  [Dir 0x0020001F (.text+0x001F, rel. a 0x00200000) | 4 B] 00010100 00110011 00010000 00101000 -> ADDI R3, R3, 4136 (Opcode:00010100 | Rd:0011 Rs1:0011 | Imm16:0001000000101000)
  [Dir 0x00200023 (.text+0x0023, rel. a 0x00200000) | 4 B] 00010100 01010000 00000000 00000000 -> ADDI R5, R0, 0 (Opcode:00010100 | Rd:0101 Rs1:0000 | Imm16:0000000000000000)
; ... (254 líneas adicionales en la imagen .e64)
```

#### Traza paso a paso en la CPU Enigma-64 (517 instrucciones, 2585 ciclos)

```text
  Paso  PC          Instrucción                    SR    Registros
---------------------------------------------------------------------------------------------------------
     1  0x00200000  ADDI SP, R0, 0x0040            ----  R1=0 R2=0 R3=0 R4=0 R5=2097152 SP=0x00000040 BP=0x00000000
     2  0x00200004  SHL SP, SP, 16                 ----  R1=0 R2=0 R3=0 R4=0 R5=2097152 SP=0x00400000 BP=0x00000000
     3  0x00200008  ADD BP, SP, R0                 ----  R1=0 R2=0 R3=0 R4=0 R5=2097152 SP=0x00400000 BP=0x00400000
     4  0x0020000B  ADDI R3, R0, 0x0020            ----  R1=0 R2=0 R3=32 R4=0 R5=2097152 SP=0x00400000 BP=0x00400000
     5  0x0020000F  SHL R3, R3, 16                 ----  R1=0 R2=0 R3=2097152 R4=0 R5=2097152 SP=0x00400000 BP=0x00400000
     6  0x00200013  ADDI R3, R3, 0x1000            ----  R1=0 R2=0 R3=2101248 R4=0 R5=2097152 SP=0x00400000 BP=0x00400000
     7  0x00200017  ADDI R3, R0, 0x0020            ----  R1=0 R2=0 R3=32 R4=0 R5=2097152 SP=0x00400000 BP=0x00400000
     8  0x0020001B  SHL R3, R3, 16                 ----  R1=0 R2=0 R3=2097152 R4=0 R5=2097152 SP=0x00400000 BP=0x00400000
     9  0x0020001F  ADDI R3, R3, 0x1028            ----  R1=0 R2=0 R3=2101288 R4=0 R5=2097152 SP=0x00400000 BP=0x00400000
    10  0x00200023  ADDI R5, R0, 0x0000            Z---  R1=0 R2=0 R3=2101288 R4=0 R5=0 SP=0x00400000 BP=0x00400000
  ... (173 pasos intermedios de usuario omitidos) ...
   513  0x002003B0  LOAD R5, [R5 + 4176]           ----  R1=0 R2=0 R3=2097152 R4=1196268651020288 R5=4630896685587890176 SP=0x003FFFF0 BP=0x003FFFF0
   514  0x002003B4  JMP L_RET_MAIN_0               ----  R1=0 R2=0 R3=2097152 R4=1196268651020288 R5=4630896685587890176 SP=0x003FFFF0 BP=0x003FFFF0
   515  0x002003B9  LEAVE                          ----  R1=0 R2=0 R3=2097152 R4=1196268651020288 R5=4630896685587890176 SP=0x003FFFF8 BP=0x00400000
   516  0x002003BA  RET                            ----  R1=0 R2=0 R3=2097152 R4=1196268651020288 R5=4630896685587890176 SP=0x00400000 BP=0x00400000
   517  0x0020003D  HLT                            ----  R1=0 R2=0 R3=2097152 R4=1196268651020288 R5=4630896685587890176 SP=0x00400000 BP=0x00400000
```

#### Estado final en registros y RAMMemory

- **Registro de retorno `R5 (RV)`:** `40.5` (`0x4044400000000000`)
- **PC final:** `0x0020003E` | **SP (`R6`):** `0x00400000` | **BP (`R7`):** `0x00400000`

| Símbolo / Elemento | Tipo | Dirección RAM | Valor final |
| :--- | :--- | :--- | :--- |
| `s1` | `tda RegistroSensor` | `0x00201000` (40 B) | `id=1, modo=1, lectura=12.5, escala=2.0, resultado=25.0` |
| `s2` | `tda RegistroSensor` | `0x00201028` (40 B) | `id=2, modo=2, lectura=10.0, escala=5.5, resultado=15.5` |
| `suma_resultados` | `float` | `0x00201050` | `40.5` (`0x4044400000000000`) |

---

## 4. Análisis de Resultados y Verificación Automatizada

1. **Correspondencia exacta con las pruebas de escritorio:** Los 5 programas terminan limpiamente en `HLT` y producen exactamente los valores predichos tanto en `R5 (RV)` como en cada celda de `RAMMemory` (`21` y `6` en Euclides; `5.0` y `1.414213562373095` en Newton-Raphson; `[4, 8, 15, 16, 23, 42, 50, 99]` e índice `4` en vectores; `[[16, 20], [13, 25]]` y traza `41` en matrices 2D con cabecera `[Base-16]=2, [Base-8]=2`; `25.0`, `15.5` y suma `40.5` en TDA `RegistroSensor`).
2. **Aritmética IEEE 754 real en ensamblador:** En `prog2_newton_ieee754.spl` y `prog5_tda_registros.spl`, el compilador enlaza automáticamente las rutinas reales de `enigma64/fpu/` (`FADD`, `FSUB`, `FMUL`, `FDIV`, `FCMP`, `FPU_INT_TO_FLOAT`) logrando exactitud de doble precisión de 64 bits (`0x4014000000000000` para `5.0` y `0x4044400000000000` para `40.5`).
3. **Suite automatizada:** El archivo `tests/test_spl/test_programas_taller02.py` valida de forma repetible la emisión `.pre`, la compilación sin errores, el volcado binario en `0s` y `1s`, la ejecución paso a paso, los registros/RAM y la integración CLI de `OrquestadorSPL`.
