# Enigma-64

Emulador, cadena de herramientas y compilador de la arquitectura **Enigma-64** de **Noctua Systems**.

Enigma-64 es un computador Von Neumann de 64 bits con memoria paginada dispersa, unidad de control FSM multiciclo, unidad de punto flotante (FPU) IEEE 754, subsistema de E/S mapeada en memoria (MMIO), enlazador de módulos objeto reubicables, cargador con protección de memoria, conjunto de herramientas de procesamiento de lenguaje (SPL) e interfaz gráfica interactiva.

---

## Especificaciones de la máquina

| Característica | Especificación |
|---|---|
| **Arquitectura** | Von Neumann (código y datos unificados) |
| **Tamaño de palabra** | 64 bits (8 bytes) |
| **Unidad direccionable** | Byte (8 bits) |
| **Buses de datos y direcciones** | 64 bits |
| **Ordenamiento de bytes** | Big-Endian |
| **Espacio de direcciones** | 4 GiB físicos (`0x00000000` – `0xFFFFFFFF`), espacio lógico de 64 bits |
| **Registros arquitectónicos** | `R0`–`R7`, `PC`, `SR` (registro de estado con banderas Z, N, C, V, M, I, S) |
| **Registro `R0`** | Cableado a cero constante (`0x0`); escrituras descartadas |
| **Punteros especiales** | `SP` (`R6`, inicializado en `0x00000000EFFFFFFF`), `BP` (`R7`), `RV` (`R5`) |
| **Formatos de instrucción** | 6 formatos variables (longitud de 1 a 5 bytes) |
| **Entrada / Salida** | Mapeada en memoria (MMIO) en el rango `0xFF000000` – `0xFFFFFFFF` |
| **Espacio de usuario** | `0x00200000` – `0xBFFFFFFF` (código en `0x00200000`, datos en `0x00201000`) |

### Mapa de memoria

| Rango de direcciones | Tamaño | Propósito / Región |
|---|---|---|
| `0x00000000` – `0x00000FFF` | 4 KiB | Vectores de interrupción y reset (Modo Supervisor) |
| `0x00001000` – `0x000FFFFF` | ~1 MiB | Firmware residente y subrutina de carga inicial |
| `0x00100000` – `0x001FFFFF` | 1 MiB | Área de trabajo del sistema y tablas del monitor |
| `0x00200000` – `0xBFFFFFFF` | ~3 GiB | Espacio de usuario: código (`.text`), datos (`.data`) y montículo (*heap*) |
| `0xC0000000` – `0xEFFFFFFF` | 768 MiB | Pila de usuario (*stack*), decrece desde `0xEFFFFFFF`; los programas del compilador SPL arrancan con SP = `0xF0000000` (primer dato en `0xEFFFFFF8`, alineado a 8) |
| `0xFF000000` – `0xFFFFFFFF` | 16 MiB | Espacio reservado para E/S mapeada en memoria (MMIO) |

---

## Estructura del repositorio

```text
Enigma-64/
├── main.py                     Punto de entrada: lanza la interfaz gráfica del emulador
├── Makefile                    Atajos: programas del SPL por las 4 etapas, pruebas y módulo C
├── requirements.txt            Dependencias del proyecto (pytest y ply)
├── environment.yml             Entorno conda equivalente
├── enigma64/                   Núcleo del emulador
│   ├── cpu.py                  Unidad de Control FSM (5 fases) y PrefetchBuffer
│   ├── alu.py                  Unidad Aritmético-Lógica (ALU) pura de 64 bits
│   ├── registros.py            Banco de registros y registro de estado (SR)
│   ├── memoria.py              Controlador de memoria RAM física y buses
│   ├── cargador.py             Cargador de imágenes en memoria (y de .e64, .tobj, .bin) y editor de bits
│   ├── ensamblador.py          Ensamblador de dos pasadas de Enigma-64 (lo usan la FPU y el traductor)
│   ├── perifericos.py          Subsistema MMIO y controlador de pantalla CRT
│   ├── oraculo_ieee754.py      Oráculo IEEE 754 de referencia para las pruebas de la FPU
│   ├── programas.py            Programas oficiales de prueba
│   ├── fpu/                    Emulador de la FPU, tabla canónica FPU_VECTORES y sus rutinas en ensamblador (.s)
│   └── ui/                     Interfaz gráfica del SPL (Tkinter): una pestaña por etapa de la cadena
│       ├── ventana.py          Ventana principal: fuente, preprocesador, compilador, ensamblador y enlazador-cargador
│       ├── vistas.py           Las pestañas
│       ├── servicio.py         Lógica sin Tkinter: corre la cadena y prepara los datos de cada pestaña
│       └── tema.py             Paleta, tipografías y estilos ttk
├── spl/                        Sistema de Procesamiento del Lenguaje (SPL)
│   ├── preprocesador/          Preprocesador de directivas (#include, #define, etc.)
│   ├── compilador/             Analizador léxico del compilador (PLY) y tablas de símbolos en Python y C
│   ├── ensamblador/            Analizador léxico del ensamblador SPL
│   ├── enlazador/              Enlazador-cargador de módulos objeto en memoria o en texto .tobj (lex.py)
│   ├── traductor/              Traductor de ensamblador CacaoCore-64 a Enigma-64
│   ├── include/                Cabecera estándar enigma64.h
│   ├── ejemplos/               Ejemplos en SPL y ensamblador (Taller 01 y librería de estructuras)
│   └── pipeline.py             Orquestador de las 4 etapas: .pre -> .asm -> módulos reubicables -> RAM -> CPU (python -m spl)
├── programas/                  Binarios ejecutables (.bin, .hex, .e64) y bibliotecas
├── docs/
│   ├── reportes/               Reportes técnicos en PDF (Tareas 09, 10, 17 y 27; Taller 01)
│   ├── integrantes/            Informes técnicos individuales por módulo
│   └── figuras/                Figuras de los reportes y bocetos SVG de la interfaz (mockups/)
└── tests/                      Batería completa de pruebas automatizadas
    ├── core/                   CPU, ALU, registros, memoria, periféricos y cargador
    ├── fpu/                    Rutinas de la FPU y oráculo IEEE 754
    ├── integration/            Algoritmos completos sobre la máquina emulada
    ├── test_spl/               Preprocesador, compilador, ensamblador, enlazador, pipeline y traductor (traductor/)
    └── ui/                     Interfaz gráfica
```

`enigma64/` es la máquina y `spl/` la cadena de herramientas. Cada componente es un módulo, y pasa a ser un subpaquete solo cuando tiene varios archivos: `enigma64/fpu/` (emulador y rutinas `.s`), `enigma64/ui/` y cada fase de `spl/`.

El Enlazador-Cargador del SPL tiene dos partes: el enlazador es una fase del SPL (`spl/enlazador/`) y el cargador es parte de la máquina (`enigma64/cargador.py`), que recurre al enlazador cuando recibe un módulo objeto.

---

## Requisitos e instalación

- **Python 3.10** o superior.
- **Tkinter** (incluido por defecto en la distribución estándar de Python para Windows y macOS; en Linux disponible mediante `sudo apt install python3-tk`).
- Dependencias de desarrollo (`pytest` y `ply`):

```bash
pip install -r requirements.txt
```

---

## Cómo ejecutar

### Interfaz gráfica y herramientas CLI

```bash
# Iniciar la interfaz gráfica interactiva
python main.py

# Analizar módulos objeto en texto (.tobj); --tokens imprime los tokens del lexer
python -m spl.enlazador spl/enlazador/objetos/principal.tobj spl/enlazador/objetos/libmat.tobj --tokens

# Enlazar módulos objeto en una dirección de carga e imprimir el mapa de enlace (no se escribe ningún archivo)
python -m spl.enlazador spl/enlazador/objetos/principal.tobj spl/enlazador/objetos/libmat.tobj --mapa --base 0x00300000

# Volcado en 0 y 1 de cada módulo y de la imagen enlazada, con la base de cada dirección relativa
python -m spl.enlazador spl/enlazador/objetos/principal.tobj spl/enlazador/objetos/libmat.tobj --binario --mapa --sin-informe

# Correr un programa por las 4 etapas (preprocesador -> compilador -> ensamblador -> enlazador-cargador)
# y ejecutarlo en la CPU; sin --taller02 corre los 5 programas del Taller 02
python -m spl --taller02 1
python -m spl --spl spl/compilador/programas_taller02/prog4_matrices_2d.spl

# Compilar y ejecutar con el compilador; --modo-acceso elige cómo se alcanzan las variables
# de las funciones contenedoras (SPL v3): enlaces de acceso (por omisión) o display
python -m spl.compilador programa.spl --ejecutar --modo-acceso display

# Bibliotecas precompiladas: compilar una biblioteca (sin main) a .tobj una sola vez
# y usarla desde un programa que declara sus funciones con 'extern "libreria" ...':
# el compilador encuentra libreria.tobj solo (carpeta del .spl, -L CARPETA o la del proyecto)
python -m spl.compilador spl/compilador/ejemplos/bibliotecas/libreria.spl --compilar-modulo
python -m spl.compilador spl/compilador/ejemplos/bibliotecas/actual.spl --ejecutar
# Con 'extern' sin nombre la biblioteca se pasa a mano: --enlazar ruta/libreria.tobj

# Tokenizar un archivo en ensamblador (analizador léxico del ensamblador SPL)
python -m spl.ensamblador spl/ensamblador/ejemplos/prueba.asm

# Traducir un programa de CacaoCore-64 a Enigma-64 y ejecutarlo
python -m spl.traductor spl/traductor/ejemplos/cacao_euclides.asm --ejecutar
```

### Uso programático desde Python

```python
from enigma64.cpu import CPU
from enigma64.memoria import RAMMemory
from enigma64.registros import BancoRegistros
from enigma64.ensamblador import ensamblar

# Inicializar hardware
ram = RAMMemory()
banco = BancoRegistros()
cpu = CPU(ram=ram, banco=banco)

# Ensamblar instrucciones y cargar en RAM (espacio de usuario)
codigo = ensamblar("""
    ADDI R1, R0, 40
    ADDI R2, R0, 2
    ADD  R5, R1, R2
    HLT
""")
for i, byte in enumerate(codigo):
    ram.mem_write(0x00200000 + i, byte, 1, check_alignment=False)

banco.pc = 0x00200000
cpu.ejecutar()
print("Resultado en R5:", banco.leer_nombre("R5"))  # 42
```

### Programas de demostración incluidos

El directorio `programas/` contiene ejecutables listos para su carga y validación:

- **Factorial ($N!$):** Ubicado en `0x00200000`, calcula $5! = 120$ en `0x00201008`.
- **Algoritmo de Euclides ($MCD$):** Ubicado en `0x00200100`, calcula $\text{MCD}(48, 18) = 6$ en `0x00202010`.
- **Sucesión de Fibonacci:** Ubicado en `0x00200200`, genera los primeros términos en `0x00203000`–`0x00203030`.
- **Constante de Brun ($B_2$):** En `programas/constante_brun.s`, estima la suma de recíprocos de primos gemelos usando la FPU.

---

## Arquitectura del sistema

### Unidad de Control (CPU) y Microarquitectura FSM
- **FSM síncrona de 5 fases**:
  - `FETCH`: Lectura continua de instrucciones mediante una cola FIFO (`PrefetchBuffer` de 16 bytes) que resuelve cruces de fronteras de palabra.
  - `DECODE`: Decodificación de los 6 formatos de instrucción (1 a 5 bytes) y extensión de signo para inmediatos de 16 bits.
  - `EXECUTE`: Despacho de operaciones aritmético-lógicas a la ALU, evaluación de saltos y bifurcaciones condicionales.
  - `MEMORY`: Accesos a RAM (`LOAD`, `STORE`, `LDB`, `STB`), verificación de alineación natural y desvío a MMIO.
  - `WRITE-BACK`: Actualización del banco de registros, `PC`, `SP` y registro de estado (`SR`).

### Repertorio de instrucciones (ISA)
La CPU implementa 41 instrucciones divididas en 6 grupos funcionales:
- **Aritmética entera:** `ADD`, `SUB`, `MUL`, `DIV`, `ADDI`, `SUBI`, `INC`, `DEC`
- **Lógica, desplazamiento y comparación:** `AND`, `OR`, `XOR`, `NOT`, `SHL`, `SHR`, `ASR`, `CMP`
- **Acceso a memoria:** `LOAD`, `STORE` (palabras de 64 bits), `LDB`, `STB` (bytes individuales)
- **Control de flujo y bifurcación:** `JMP`, `JZ`, `JNZ`, `JC`, `JNC`, `JN`, `JP`, `JV`, `JNV`, `JMPR`, `HLT`
- **Subrutinas y marco de pila:** `CALL`, `CALLR`, `RET`, `PUSH`, `POP`, `ENTER`, `LEAVE`
- **Control de interrupciones:** `EI`, `DI`, `IRET`

### Banco de Registros y ALU
- Registros de 64 bits con enmascaramiento automático.
- `R0` cableado a cero constante (las escrituras se ignoran).
- `SR` con banderas de condición: `Z` (cero), `N` (negativo), `C` (acarreo / préstamo), `V` (desbordamiento), `M` (desalineación de memoria), `I` (interrupciones) y `S` (modo supervisor).
- ALU de 64 bits pura y sin estado para las 16 operaciones aritmético-lógicas.

### Memoria RAM y Buses
- **Paginación bajo demanda (*Sparse Memory*)**: Asignación dinámica en bloques de 4 KiB (`PAGE_SIZE = 4096`), optimizando el uso de memoria en el anfitrión.
- **Validación de fronteras y alineación**:
  - Rechazo de accesos fuera de los 4 GiB físicos (`ADDR_FAULT`).
  - Control de alineación natural en accesos de palabra de 64 bits: las direcciones deben ser múltiplos de 8 bytes; un acceso desalineado retorna `MISALIGNED` y activa la bandera `M`.
  - Las lecturas/escrituras de 1 byte (`LDB`, `STB`) no requieren alineación a 8 bytes.
- **MMIO**: Direcciones en el rango `0xFF000000`–`0xFFFFFFFF` se desvían al controlador de periféricos (terminal de pantalla CRT, teclado, temporizador, disco y red).

### Enlazador y Cargador de Programas
- **Cargador (`CargadorEnigma`)**:
  - Carga la imagen absoluta que entrega el enlazador directamente en memoria. Admite además binarios planos (`.bin`), binarios estructurados (`.e64`, que usan el traductor y la librería de estructuras) y módulos objeto en texto (`.tobj`), que enlaza antes de cargar.
  - Protege áreas reservadas del sistema (vectores en `0x00000000`, firmware en `0x00001000`) y restringe la carga de programas de usuario a `>= 0x00200000`.
- **Enlazador (`EnlazadorEnigma`)**:
  - Recibe módulos objeto reubicables en memoria (los que produce `enigma64.ensamblador.ensamblar_modulo`) o en texto (`.tobj`), que se analiza con un lexer de `lex.py` (PLY) con un estado exclusivo para el contenido de las secciones. No hay formato binario de módulo objeto ni se escribe ningún archivo: la imagen absoluta se carga en memoria y el código binario se muestra en texto (0 y 1).
  - Resuelve referencias externas contra la tabla global de símbolos (ESTAB) y genera la sección `.bss` inicializada en cero.
  - Aplica las 5 marcas de reubicación: `ABS64`, `ABS32`, `REL16`, `HI16` (con ajuste `+0x8000` por extensión de signo de `ADDI`) y `LO16`.
  - Muestra módulos e imagen en 0 y 1 por instrucción y por palabra (`--binario`), con los campos de cada instrucción, y un mapa de direcciones reubicadas que dice respecto de qué base se mide cada dirección (sección, base de carga o PC siguiente en `REL16`).

### Unidad de Punto Flotante (FPU)
- Operaciones en formato IEEE 754 binary64 (doble precisión) con redondeo al par más cercano (*roundTiesToEven*), tratamiento de subnormales y casos especiales (NaN, $\pm\infty$, $\pm 0$):
  - `FADD` / `FSUB`: Suma y resta de flotantes.
  - `FMUL`: Multiplicación con producto exacto de 128 bits (`FPU_MUL128`).
  - `FDIV`: División de flotantes con bits de guarda, redondeo y pegajoso (*sticky*).
  - `FCMP`: Comparador quieto (*quiet comparison*).
  - `FSQRT`: Raíz cuadrada iterativa por Newton-Raphson.
  - `FPU_INT_TO_FLOAT` / `FPU_FLOAT_TO_INT`: Conversiones bidireccionales entero $\leftrightarrow$ flotante.
- Mesa de salto canónica desacoplada: `FPU_VECTORES`.

### Sistema de Procesamiento del Lenguaje (SPL)
- **Preprocesador**: Expansión de macros (simples y parametrizadas), inclusión de cabeceras (`#include`) y compilación condicional (`#ifdef`, `#ifndef`).
- **Librería de estructuras**: Biblioteca de estructuras de datos (vectores y matrices) importable mediante `#include "estructuras.inc"`.
- **Compilador SPL**: Analizador léxico PLY para lenguaje imperativo estructurado (tipos primitivos, arreglos, matrices, TDA `struct`, estructuras de control) con gestión integrada de tablas de símbolos (`tablaID`, `tablaNum`, `tablaString`).
- **Funciones anidadas (SPL v3)**: marco `[BP+0]` BP anterior, `[BP+8]` retorno, `[BP+16]` enlace de acceso, `[BP+24]` 5.º argumento; enlaces de acceso (casos de Aho, Fig. 7.11) o display en la zona estática (`--modo-acceso`). Detalle en `docs/integrantes/informe_integrante3_rte_pila.md`.
- **Administrador de memoria (SPL v3)**: `enigma64/runtime/rt_heap.asm` atiende `new`/`delete` con etiquetas de frontera (cabecera 24 B + pie 8 B), división y fusión inmediata de bloques libres, políticas *first-fit*/*best-fit* (`--politica-heap`), y detecta puntero nulo o inválido, doble liberación, memoria agotada (tras invocar al GC), choque pila-montículo y recursión infinita (`RT_CHECK_STACK` en cada prólogo). Manual técnico en `docs/integrantes/informe_integrante5_rt_heap.md`.
- **Bibliotecas precompiladas (`extern`)**: un `.spl` sin `main` se compila con `--compilar-modulo` a un módulo objeto reubicable `.tobj` que exporta `FN_<nombre>` por cada función. Otro programa declara las firmas con `extern function int sumar(int a, int b);` (el semántico verifica tipos y aridad sin tener el cuerpo) y las enlaza con `--enlazar libreria.tobj` (repetible; también en `python -m spl --spl ... --enlazar` y en la GUI con *Compilar a .tobj...* y *Bibliotecas .tobj...*). La biblioteca no tiene punto de entrada: sus globales y cadenas se inicializan en la primera llamada a cualquiera de sus funciones, sus zonas `.bss` son locales al módulo, y si usa la FPU o el montículo se enlazan esos módulos y el programa reserva el montículo. El `.tobj` lo escribe el compilador (`spl/compilador/tobj.py`); el enlazador solo lo lee. Si la declaración nombra la biblioteca, `extern "libreria" int sumar(int a, int b);`, el compilador busca `libreria.tobj` solo, sin `--enlazar` ni elegirla en la GUI: primero en la carpeta del `.spl`, luego en las carpetas `-L CARPETA` / `--dir-bibliotecas` y por último en `spl/compilador/ejemplos/bibliotecas/` (el nombre admite `.tobj` y subcarpetas relativas, no rutas absolutas ni `..`); avisa con la línea si no la encuentra o si no exporta una función pedida. Limitaciones: una biblioteca que a su vez usa `extern "otra"` no arrastra `otra.tobj` (el programa debe nombrarla también), el `.tobj` no guarda tipos (la firma `extern` debe coincidir con la de la biblioteca) y el GC no recorre las globales de la biblioteca como raíces. Ejemplo en `spl/compilador/ejemplos/bibliotecas/`.
- **Ensamblador SPL**: Analizador léxico PLY de la sintaxis ensambladora de Enigma-64.
- **Enlazador-Cargador**: Analizador léxico PLY del módulo objeto en texto (`.tobj`), enlace de dos pasadas, reubicación y carga (ver *Enlazador y Cargador de Programas*).
- **Traductor de compatibilidad**: Traducción automática de ensamblador CacaoCore-64 a Enigma-64 (`LOAD`, `STORE`, `LDB`, `STB`, `LEA`), con reubicación a espacio de usuario y alineación de desplazamientos a múltiplos de 8 bytes; asignación de los 16 registros de CacaoCore a R1–R7 con derrame a memoria, y traducción de su ALU de acumulador a las 16 operaciones de Enigma-64 (`python -m spl.traductor programa.asm --ejecutar`).

### Interfaz Gráfica (GUI)
Una pestaña por etapa de la cadena del SPL (`python main.py`):
1. **Código fuente**: se escribe el programa o se abre un `.spl` (incluye los cinco programas del Taller 02 como ejemplo).
2. **Preprocesador**: el `.pre` con el origen de cada línea en el fuente, las macros y los archivos incluidos.
3. **Compilador**: a. tokens del analizador léxico con la regla (patrón) que los produjo y las tablas de símbolos; b. árbol sintáctico del parser LALR(1); c. salida del analizador semántico (tablas, layouts y árbol anotado con tipos); d. código ensamblador generado.
4. **Ensamblador**: código binario reubicable de cada módulo objeto, línea por línea junto al `.asm`, con las marcas de reubicación.
5. **Enlazador-Cargador**: dirección de carga elegible, mapa de memoria, ESTAB, reubicaciones aplicadas, imagen absoluta en 0 y 1, la RAM cargada y la ejecución con traza paso a paso.

---

## Pruebas automatizadas

El proyecto cuenta con una amplia suite de pruebas unitarias, de integración y de hardware emulado ejecutadas con `pytest`:

```bash
# Ejecutar la suite completa de pruebas
python -m pytest

# Ejecutar únicamente las pruebas del núcleo (CPU, ALU, registros, memoria, periféricos y cargador)
python -m pytest tests/core/

# Ejecutar las pruebas de la FPU
python -m pytest tests/fpu/

# Ejecutar las pruebas del sistema SPL (incluye el enlazador; el traductor está en tests/test_spl/traductor/)
python -m pytest tests/test_spl/

# Ejecutar las pruebas de la interfaz gráfica
python -m pytest tests/ui/
```

---

## Documentación

- `docs/reportes/`: reportes técnicos de cada entrega: `Tarea_09_Diseno_Computador_Enigma64.pdf`, `Tarea_10_Reporte_Tecnico_Enigma64.pdf`, `Tarea_17_Reporte_Tecnico_Enigma64.pdf`, `Taller_01_SPL_Enigma64.pdf` y `Tarea_27_Reporte_Tecnico_Enigma64.pdf`.
- `docs/integrantes/`: informe técnico de cada módulo, con el formato `informe_integranteN_tema.md`.
- `enigma64/ui/README.md` y `programas/README.md`: detalle de la interfaz gráfica y de los programas oficiales.

---

## Autores

- Juan Sebastian Umaña Camacho
- Tomas Felipe Garzón Gómez
- Michael Stiven Betancourt Gelves
- Deibyd Santiago Barragán Gaitán
- Maicol Sebastian Olarte Ramirez
- Juan Luis Vergara Novoa
- Alejandro Argüello Muñoz
