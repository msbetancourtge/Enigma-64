# Universidad Nacional de Colombia
## Lenguajes de Programación — Semestre 2026-2
**Taller # 02:** Análisis sintáctico, semántico y generación de código en YACC — SPL Fase 2 (Enigma-64)  
**Manual Técnico del Compilador SPL — Módulo: Generador de Código (Parte 2), Fachada `CompiladorSPL`, CLI y Volcado Binario `0/1` del Cargador**  
**Autor:** Integrante 6

---

## 1. Alcance y Responsabilidad Técnica

El presente Manual Técnico documenta el diseño, la arquitectura interna, las convenciones de bajo nivel y la verificación de los componentes asignados al **Integrante 6** para el **Taller # 02** sobre la arquitectura **Enigma-64 (Noctua Systems)**:

1. **Generador de Código Parte 2 (`spl/compilador/generador.py`):**
   - Arranque de programa completo (`SPL_INICIO`: inicialización de `SP`, `BP`, variables globales, cadenas en `.data`, llamada a `FN_main` y `HLT`).
   - Marcos de pila y ABI de funciones (`ENTER`, respaldo de `R1..R4`, parámetros 5+ en `[BP + 16 + 8*(i-4)]`, retorno en `R5/RV`, `LEAVE`, `RET`).
   - Memoria estructurada: arreglos 1D, matrices 2D en orden *Row-Major* con cabeceras `[Base - 16] = F` y `[Base - 8] = C`, Tipos de Datos Abstractos (`struct`/`tda`) con copia por bloque y acceso a campos, arreglos de TDAs y cadenas literales.
   - Sentencias de asignación (`=` y compuestas `+=`..`>>=`, `++`/`--` en `int` y `float` IEEE 754) y control de flujo (`if/then/else`, `switch/case/default`, `while`, `do-while`, `for`, `break`, `continue`).
   - Anotación explícita en comentarios `.asm` de la base de referencia de toda dirección relativa (Mejora #3) y soporte automático de biblioteca FPU separada en `0x00300000` cuando el código supera `0x00201000`.
2. **Fachada `CompiladorSPL` (`spl/compilador/compilador.py`) y CLI (`spl/compilador/__main__.py`):**
   - Orquestación completa: `.spl` $\rightarrow$ `.pre` $\rightarrow$ tokens/tablas $\rightarrow$ `ProgramaAST` $\rightarrow$ semántico $\rightarrow$ `.asm` $\rightarrow$ `.e64` $\rightarrow$ `CargadorEnigma` $\rightarrow$ `CPU` paso a paso.
   - CLI unificado con soporte para `-o`, `--emitir-pre`, `--binario`, `--ejecutar`, `--paso-a-paso`, `--con-fpu` y `--e64`, conservando retrocompatibilidad con el modo léxico de la Fase 1.
3. **Volcado Binario Estricto `0`s y `1`s en el Cargador (`enigma64/cargador.py`):**
   - Implementación de `BinarioEnigma.formatear_binario_bits()` y `CargadorEnigma.formatear_binario_bits()` (Mejoras #2 y #3), leyendo directamente los bytes cargados en `RAMMemory` y desglosando cada instrucción de 1 a 5 bytes por sus campos reales del ISA (`Opcode`, `Rd`, `Rs1`, `Rs2`, `Imm16`/`Off16`/`Rel16`/`Addr32`) con referencia explícita de base relativa.

### Archivos Entregados y Actualizados

| Archivo | Rol en el Sistema |
| :--- | :--- |
| `spl/compilador/generador.py` | Parte 2 de `GeneradorCodigoSPL`, `generar_programa_completo()`, `resolver_direcciones_fpu()` y `ensamblar_programa_completo()`. |
| `spl/compilador/compilador.py` | Fachada `CompiladorSPL`, `ResultadoCompilacion`, `ResultadoEjecucion`, `PasoEjecucionCPU` y `ErrorCompilacion`. |
| `spl/compilador/__main__.py` | CLI completo de compilación, emisión `.pre`, volcado `0/1` y ejecución `--paso-a-paso` con retrocompatibilidad léxica. |
| `spl/compilador/__init__.py` | Exportación pública unificada del generador completo y la fachada `CompiladorSPL`. |
| `enigma64/cargador.py` | `BinarioEnigma.formatear_binario_bits()` y `CargadorEnigma.formatear_binario_bits()` sobre la RAM física. |
| `tests/core/test_cargador.py` | Clase `TestVolcadoBinarioBits` verificando todos los formatos `1..5 B`, `.data` y saltos `REL16`. |
| `tests/test_spl/test_generador_parte2_spl.py` | Suite E2E en CPU Enigma-64 para funciones, pila, 1D, 2D *Row-Major*, TDA, cadenas, control de flujo y FPU. |
| `tests/test_spl/test_compilador_fachada_cli.py` | Pruebas de integración de `CompiladorSPL` y del CLI por `subprocess`. |
| `docs/integrantes/informe_integrante6_compilador_cargador.md` | Este Manual Técnico del Compilador. |

---

## 2. Arquitectura Interna y Contratos de Entrada/Salida

El compilador SPL funciona como una tubería modular desacoplada donde cada etapa valida invariantes y produce estructuras tipadas explícitas para la siguiente:

| Etapa | Módulo | Entrada Exacta | Salida Exacta |
| :--- | :--- | :--- | :--- |
| **1. Preprocesador** | `spl/preprocesador/motor.py` | Archivo `.spl` (UTF-8) + cabeceras `spl/include/` | Archivo `.pre` (`--emitir-pre`) + `ResultadoPreprocesamiento(texto, macros, mapa_lineas)` |
| **2. Lexer** | `spl/compilador/lexer.py` | Texto expandido `.pre` | Flujo `List[LexToken]` + `GestorTablasSimbolos` (`tablaID`, `tablaNum` IEEE 754, `tablaString`) |
| **3. Parser LALR(1)** | `spl/compilador/parser.py` | Flujo de tokens + `_FlujoTokens` (`TIPO_ID`) | `ProgramaAST` (`ast_nodos.py`) + `List[ErrorSintactico]` |
| **4. Semántico** | `spl/compilador/semantico.py` | `ProgramaAST` + `GestorTablasSimbolos` | `ResultadoSemantico(ast anotado, TablaSimbolosSemantica, List[ErrorSemantico])` |
| **5. Generador ASM** | `spl/compilador/generador.py` | `ProgramaAST` anotado + `TablaSimbolosSemantica` + `TablaNum` | Texto `programa.asm` comentado + `rutinas_fpu_usadas` |
| **6. Ensamblador** | `enigma64/ensamblador.py` + `generador.py` | `programa.asm` + `CODIGO_FPU_ASM` (si aplica) | `ResultadoEnsambladoPrograma` (`binario_usuario`, `binario_fpu`, `mapa_pc`) |
| **7. Cargador `.e64`** | `enigma64/cargador.py` | `BinarioEnigma` (`.e64`) | Imagen depositada en `RAMMemory` + volcado binario `0/1` (`formatear_binario_bits()`) |
| **8. CPU y Traza** | `enigma64/cpu.py` + `compilador.py` | `RAMMemory` + `BancoRegistros` (`PC = 0x00200000`, `SP = 0x00400000`) | `ResultadoEjecucion` (`R5/RV`, globales en RAM, `List[PasoEjecucionCPU]`) |

### 2.1. Diagrama de Clases (`GeneradorCodigoSPL`, `CompiladorSPL` y `CargadorEnigma`)

```mermaid
classDiagram
    class VisitanteAST {
        +visitar(nodo) Any
        +visitar_generico(nodo) Any
    }
    class GeneradorCodigoSPL {
        +tabla_semantica: TablaSimbolosSemantica
        +rutinas_fpu_usadas: set
        +generar_programa(programa, tabla) str
        +generar_expresion(expr) None
        +generar_condicion(expr, etiqueta_falso) None
        +operando_parametro(simbolo, nodo) tuple
        -_emitir_direccion(nodo, reg) TipoResuelto
        -_emitir_inicializacion_variable(decl, es_global) None
    }
    class CompiladorSPL {
        +direccion_base: int
        +direccion_fpu: int
        +compilar_texto(fuente, ...) ResultadoCompilacion
        +compilar_archivo(ruta, ...) ResultadoCompilacion
        +ejecutar(comp, paso_a_paso, incluir_fpu) ResultadoEjecucion
    }
    class ResultadoCompilacion {
        +ok: bool
        +asm_usuario: str
        +asm_completo: str
        +binario_e64: BinarioEnigma
        +volcado_binario: str
        +errores: List~ErrorCompilacion~
    }
    class CargadorEnigma {
        +cargar_binario(binario, direccion_destino) dict
        +formatear_binario_bits(...) str
    }
    class BinarioEnigma {
        +serializar_e64() bytes
        +formatear_binario_bits() str
    }

    VisitanteAST <|-- GeneradorCodigoSPL
    CompiladorSPL ..> GeneradorCodigoSPL : genera .asm y .e64
    CompiladorSPL ..> ResultadoCompilacion : produce
    CompiladorSPL --> CargadorEnigma : carga en RAM
    ResultadoCompilacion o-- BinarioEnigma
```

### 2.2. Diagrama de Secuencia E2E (`CompiladorSPL`)

```mermaid
sequenceDiagram
    actor U as Usuario / CLI
    participant F as CompiladorSPL
    participant P as Preprocesador
    participant LP as Lexer + Parser
    participant S as AnalizadorSemantico
    participant G as GeneradorCodigoSPL
    participant E as Ensamblador
    participant K as CargadorEnigma
    participant C as CPU Enigma-64

    U->>F: compilar_archivo(prog.spl, emitir_pre=True)
    F->>P: exportar_archivo_pre(prog.spl)
    P-->>F: prog.pre + ResultadoPreprocesamiento
    F->>LP: analizar(pre.texto)
    LP-->>F: ProgramaAST + GestorTablasSimbolos
    F->>S: analizar(ast)
    S-->>F: AST anotado + TablaSimbolosSemantica
    F->>G: generar_programa_completo(ast, sem)
    G-->>F: asm_usuario + rutinas_fpu
    F->>E: ensamblar_programa_completo(asm_usuario, rutinas_fpu)
    E-->>F: ResultadoEnsambladoPrograma
    F-->>U: ResultadoCompilacion (.e64 + volcado 0/1)
    U->>F: ejecutar(comp, paso_a_paso=True)
    F->>K: cargar_binario(binario_e64)
    F->>K: formatear_binario_bits(leer_desde_ram=True)
    loop hasta HLT
        F->>C: paso_instruccion()
    end
    F-->>U: ResultadoEjecucion (R5, RAM, PasoEjecucionCPU[])
```

---

## 3. Mapa Unificado de Memoria (`0x00200000` .. `0x00400000`)

El compilador y el cargador respetan estrictamente las fronteras arquitectónicas de Enigma-64 (RAM Big-Endian de 4 GiB, alineación natural a 8 bytes `addr % 8 == 0`):

| Rango de Direcciones | Región | Contenido y Responsable |
| :--- | :--- | :--- |
| `0x00000000` .. `0x00000FFF` | Vectores del sistema | Región protegida (el cargador rechaza escrituras de usuario). |
| `0x00001000` .. `0x000FFFFF` | Firmware / Sistema | Rutina firmware del cargador y área de sistema. |
| `0x00200000` .. `0x00200FFF` | `.text` (Código usuario) | `SPL_INICIO`, funciones `FN_<nombre>`, `SPL_INIT_CADENAS` (y FPU contigua si el total $\le 4\text{ KiB}$). |
| `0x00201000` .. `0x0020FFFF` | `.data` (Globales SPL) | Variables globales escalares, arreglos 1D, matrices 2D (con cabecera 16 B), TDAs y literales de cadena. |
| `0x00210000` .. `0x002FFFFF` | Región `layout_datos.inc` | Reservada para bibliotecas auxiliares (`cabeceras`, `vectores`, `matrices`, `buffers`). |
| `0x00300000` .. `0x00300C45` | `.text` (Runtime FPU) | Biblioteca `CODIGO_FPU_ASM` (`enigma64/fpu/`) reubicada automáticamente por `ensamblar_programa_completo()` cuando el programa unido supera `0x00201000`. |
| $\dots \leftarrow$ `0x00400000` | Pila de ejecución (`SP`) | `SP` inicia en `0x00400000` y crece hacia direcciones menores (`PUSH`, `CALL`, `ENTER`). |
| `0xC0000000` .. `0xEFFFFFFF` | Región de pila alta hardware | Límite superior validado por `CargadorEnigma.validar_limites()`. |
| `0xFF001010` | MMIO Pantalla | Periférico de salida mapeado en memoria. |

### 3.1. Separación Automática de la FPU (`DIRECCION_BASE_FPU = 0x00300000`)

La biblioteca completa de punto flotante IEEE 754 (`CODIGO_FPU_ASM`) ocupa **3.141 bytes**, mientras que la brecha entre `0x00200000` y `BASE_DATOS_GLOBAL` (`0x00201000`) es de **4.096 bytes**. Para evitar que programas complejos con aritmética `float` invadan la sección de datos:

1. Si el código de usuario no usa FPU, o si `usuario + FPU` cabe en `[0x00200000, 0x00201000]`, se ensambla contiguo en `0x00200000`.
2. Si `usuario + FPU` supera `0x00201000` (o si `forzar_fpu_separada=True`), `resolver_direcciones_fpu(0x00300000)` ensambla `CODIGO_FPU_ASM` en `0x00300000`, recolecta las direcciones absolutas reales (`FADD`, `FSUB`, `FMUL`, `FDIV`, `FCMP`, `FPU_INT_TO_FLOAT`, `FPU_FLOAT_TO_INT`, `FSQRT`), sustituye las instrucciones `CALL <rutina>` del código usuario por `CALL 0x0030XXXX` (manteniendo intacta la longitud de 5 bytes) y carga ambos segmentos en RAM.

---

## 4. ABI Oficial (`R0..R7`) y Protocolo de Pila

### 4.1. Uso de Registros

| Registro | Alias | Rol en el Código Generado |
| :--- | :--- | :--- |
| `R0` | — | Cero cableado permanente (escrituras ignoradas). |
| `R1..R4` | — | Paso de argumentos `1..4` en `CALL` y temporales de evaluación / entrada a la FPU (`R1`, `R2`). |
| `R5` | `RV` | Acumulador de expresiones y valor de retorno oficial de toda función (entero 64-bit, `0/1` bool o patrón IEEE 754). |
| `R6` | `SP` | Puntero de pila (inicia en `0x00400000` en `SPL_INICIO`; decrece en 8 B por `PUSH`/`CALL`/`ENTER`). |
| `R7` | `BP` | Puntero base del marco de activación actual. |
| `PC` | — | Contador de programa (inicia en `0x00200000`). |
| `SR` | — | Banderas de estado (`Z`, `N`, `C`, `V`, `M`, `I`, `S`). |

### 4.2. Anatomía del Marco de Activación (`CALL` + `ENTER` / `LEAVE` + `RET`)

Cuando una función llama a `f(a0, a1, a2, a3, a4, a5)`:
1. El llamador evalúa los argumentos de derecha a izquierda apilándolos con `PUSH R5`, extrae `a0..a3` hacia `R1..R4` mediante `POP R1..R4`, y deja `a4, a5` en la pila.
2. `CALL FN_f` apila `PC_retorno` y salta a `FN_f`.
3. `ENTER tam_marco` apila el `BP` anterior, hace `BP = SP` y reserva `tam_marco = firma.tam_locales + 8 * n_reg_params` bytes.
4. El prólogo respalda `R1..R4` en `[BP - (tam_locales + 8*(idx+1))]` porque las expresiones y las rutinas FPU modifican `R1..R4`.

```text
Direcciones altas (hacia 0x00400000)
  +------------------+
  | arg #5 (a5)      |  [BP + 24]  (relativo a R7/BP)
  | arg #4 (a4)      |  [BP + 16]  (relativo a R7/BP)
  | PC de retorno    |  [BP + 8]   (apilado por CALL)
  +------------------+
  | BP anterior      |  [BP + 0]   <-- R7 (BP) apunta aqui tras ENTER
  +------------------+
  | Local 1          |  [BP - 8]   (relativo a R7/BP)
  | ...              |  ...
  | Ultima local     |  [BP - tam_locales]
  +------------------+
  | Copia param R1   |  [BP - (tam_locales + 8)]
  | Copia param R2   |  [BP - (tam_locales + 16)]
  | ...              |  ...        <-- R6 (SP) tras ENTER tam_marco
  +------------------+
Direcciones bajas
```

Al ejecutar `return expr;`, el generador evalúa `expr` dejando el resultado en `R5` y salta (`JMP`) a la etiqueta única `L_RET_<fn>_k`, donde `LEAVE` (`SP = BP; BP = POP()`) y `RET` (`PC = POP()`) restauran el marco. Tras volver al llamador, este libera los argumentos `5+` con `ADDI SP, SP, 8*(n-4)`.

---

## 5. Direccionamiento Relativo Explícito ("Relativa a qué")

Todo acceso a memoria y salto emitido por `GeneradorCodigoSPL` documenta explícitamente su base de referencia:

| Construcción | Fórmula de Dirección Efectiva | Base de Referencia en Comentarios `.asm` |
| :--- | :--- | :--- |
| **Variable Global** | `0x00201000 + offset` | `(base de datos 0x00201000 + d)` |
| **Variable Local** | `BP - k` | `(relativo a R7/BP)` |
| **Parámetro `1..4`** | `BP - (tam_locales + 8*(idx+1))` | `(relativo a R7/BP)` |
| **Parámetro `5+`** | `BP + 16 + 8*(idx-4)` | `(relativo a R7/BP)` |
| **Arreglo 1D `V[i]`** | `Base(V) + (i << 3)` (o `i * tam_elem` si es TDA) | `(relativo a direccion base)` |
| **Matriz 2D `M[i][j]`** | `Base(M) + ((i * C + j) * tam_elem)` con `[Base - 16] = F`, `[Base - 8] = C` | `(relativo a direccion base)` |
| **Campo TDA `s.campo`** | `Base(s) + offset(campo)` | `(relativo a instancia TDA)` |
| **Salto Condicional `REL16`** | `PC_destino - (PC_instr + 3)` | `REL16 +d B (relativo al PC siguiente: P + 3)` |

*(Nota sobre matrices como parámetro abierto `int m[][]`: cuando `C` es `None` en el tipo, `_emitir_direccion` lee dinámicamente `C` desde `[Base(M) - 8]` mediante `LOAD R4, [R3 - 8]`, manteniendo compatibilidad total con `mat.asm`).*

---

## 6. Volcado Binario Estricto (`0`s y `1`s) del Cargador (`CargadorEnigma`)

Tanto `BinarioEnigma.formatear_binario_bits()` como `CargadorEnigma.formatear_binario_bits()` implementan el formato binario puro de 1 a 5 bytes leyendo directamente la memoria cargada en `RAMMemory`:

* **Ejemplo real capturado** compilando y ejecutando el algoritmo de Euclides (`mcd(1071, 462)` con variable global `res` en `0x00201000`):

```text
Volcado binario estricto (0s y 1s) - CargadorEnigma (RAM fisica)
Base .text: 0x00200000 (194 B) | Base .data: 0x002000C2 (0 B) | Entrada: 0x00200000 | Total: 194 B

Seccion .text (direcciones relativas a la base de codigo usuario 0x00200000):
  [Dir 0x00200000 (.text+0x0000, rel. a 0x00200000) | 4 B] 00010100 01100000 00000000 01000000 -> ADDI R6, R0, 64 (Opcode:00010100 | Rd:0110 Rs1:0000 | Imm16:0000000001000000)
  [Dir 0x00200004 (.text+0x0004, rel. a 0x00200000) | 4 B] 00100100 01100110 00000000 00010000 -> SHL R6, R6, 16 (Opcode:00100100 | Rd:0110 Rs1:0110 | Imm16:0000000000010000)
  [Dir 0x00200008 (.text+0x0008, rel. a 0x00200000) | 3 B] 00010000 01110110 00000000 -> ADD R7, R6, R0 (Opcode:00010000 | Rd:0111 Rs1:0110 | Rs2:0000 Relleno:0000)
  ...
  [Dir 0x00200025 (.text+0x0025, rel. a 0x00200000) | 1 B] 00000000 -> HLT (Opcode:00000000)
  [Dir 0x00200026 (.text+0x0026, rel. a 0x00200000) | 4 B] 01001111 00000000 00000000 00011000 -> ENTER 24 (Opcode:01001111 | Relleno:00000000 | Imm16:0000000000011000)
  [Dir 0x0020002A (.text+0x002A, rel. a 0x00200000) | 4 B] 00110001 00010111 11111111 11110000 -> STORE R1, [R7 - 16] (Opcode:00110001 | Rd:0001 Rs1:0111 | Off16:1111111111110000)
  ...
  [Dir 0x002000BF (.text+0x00BF, rel. a 0x00200000) | 1 B] 01010000 -> LEAVE (Opcode:01010000)
  [Dir 0x002000C0 (.text+0x00C0, rel. a 0x00200000) | 1 B] 01001100 -> RET (Opcode:01001100)
```

* **Ejemplo de resultado tras ejecución paso a paso en la CPU (`106` instrucciones ejecutadas):**
  - `R5 (RV) = 21`
  - `RAM[0x00201000]` (global `res`, base `0x00201000 + 0`) = `21`
  - `SP = 0x00400000`, `BP = 0x00400000` (pila equilibrada al retornar de `main()`).

---

## 7. Uso del CLI Completo (`python -m spl.compilador`)

```bash
python -m spl.compilador programa.spl -o salida.asm --emitir-pre --binario --ejecutar --paso-a-paso
```

| Opción | Descripción |
| :--- | :--- |
| `-o, --salida RUTA.asm` | Escribe el código ensamblador generado en `RUTA.asm`. |
| `--emitir-pre` | Guarda explícitamente `<programa>.pre` junto al fuente tras expandir `#include`/`#define`/`#ifdef`. |
| `--binario` | Imprime el volcado binario puro (`0`s y `1`s) emitido por `CargadorEnigma`. |
| `--ejecutar` | Carga el ejecutable `.e64` en `RAMMemory` y ejecuta en `CPU`, reportando `R5` y globales en RAM. |
| `--paso-a-paso` | Ejecuta e imprime la traza instrucción a instrucción (`PC`, mnemónico, banderas `ZNCV`, `R1..R5`, `SP`, `BP`). |
| `--con-fpu` | Incluye las instrucciones internas de la biblioteca FPU IEEE 754 en `--binario` y `--paso-a-paso`. |
| `--e64 RUTA.e64` | Serializa la imagen ejecutable `.e64` en disco. |
| `--compilar` / `--sin-asm` | Activa la compilación completa explícita / oculta el listado `.asm` por consola. |
| `--solo-lex` / `--sin-tablas` | Mantiene el modo léxico de Fase 1 para compatibilidad retroactiva. |

---

## 8. Verificación Automatizada

| Suite | Alcance |
| :--- | :--- |
| `tests/core/test_cargador.py` | Validación de límites de memoria, formatos `.bin`/`.e64` y `TestVolcadoBinarioBits` (`0`s/`1`s, formatos `1..5 B` y `REL16`). |
| `tests/test_spl/test_generador_spl.py` | Expresiones aritméticas, lógicas, relacionales, IEEE 754, constantes y contexto de expresiones. |
| `tests/test_spl/test_generador_parte2_spl.py` | Ejecución E2E en CPU de funciones (0..6 parámetros, recursión), `while`/`do-while`/`for`/`switch`, arreglos 1D, matrices 2D *Row-Major* con dimensión abierta, TDA, cadenas y FPU separada en `0x00300000`. |
| `tests/test_spl/test_compilador_fachada_cli.py` | Fachada `CompiladorSPL` (emisión `.pre`, `.asm`, `.e64`, FPU separada, traza paso a paso y errores por etapa) y CLI vía `subprocess`. |
