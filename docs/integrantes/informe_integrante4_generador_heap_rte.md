# Universidad Nacional de Colombia
## Lenguajes de Programación — Semestre 2026-2
**Proyecto Final:** Enigma-64 RTE (entorno de ejecución del SPL v3)  
**Documento Técnico — Generador de código para montículo dinámico, punteros, errores en tiempo de ejecución y enlace reubicable del runtime**  
**Autor:** Juan Luis Vergara Novoa (Integrante 4)

---

## 1. Alcance

El plan del proyecto asigna al Integrante 4 la rama `feat/rte-generador-heap`, construida sobre el
generador de pila y funciones anidadas del Integrante 3 (`feat/rte-generador-pila`). El encargo
comprende cinco frentes:

1. Generar código ensamblador Enigma-64 para las construcciones dinámicas del SPL v3: `null`,
   `new T` (`RT_ALLOC`), `delete p` (`RT_FREE`), `gc()` (`RT_GC_COLLECT`) y acceso por puntero
   `p->campo` con chequeo obligatorio de puntero nulo (`RT_CHECK_NULL`).
2. Emitir la inicialización del montículo (`RT_HEAP_INIT(HEAP, tam_heap, politica)`) en `SPL_INICIO`
   y la reserva `.bss HEAP, <tam_heap>` únicamente cuando el programa utiliza memoria dinámica.
3. Implementar el módulo objeto reubicable de errores en tiempo de ejecución
   (`spl/compilador/rt_errores.py`) exportando `RT_ERROR(R1=codigo, R2=linea)` y
   `RT_CHECK_NULL(R1=ptr, R2=linea)`, con salida por pantalla MMIO (`0xFF001010`) y parada `HLT`.
4. Conectar en `ensamblar_programa_completo` y `CompiladorSPL` el enlace reubicable de la imagen
   completa (`programa + fpu + rt_heap + rt_gc + rt_errores`), la autodetección de
   `enigma64/runtime/` (activando `verificar_pila=True` si y solo si existe quien exporte
   `RT_CHECK_STACK`) y las opciones `--politica-heap` y `--tam-heap`.
5. Escribir la suite `tests/test_spl/test_generador_heap_rte.py` y aportar el diagrama de
   actividades UML de los 5 errores en tiempo de ejecución junto con la especificación del enlace
   reubicable del runtime.

### Archivos

| Archivo | Cambio |
| :--- | :--- |
| `spl/compilador/rt_errores.py` | Módulo reubicable `RT_ERROR` / `RT_CHECK_NULL`, constantes ABI (`ERR_*`, `POLITICAS_HEAP`, `TAMANO_HEAP_*`), validación de opciones y descubrimiento automático de `enigma64/runtime/` |
| `spl/compilador/generador.py` | Emisión de `null`, `new`, `delete`, `gc()`, `p->campo`, `RT_HEAP_INIT`, `.bss HEAP`, soporte `ref T` en `_parsear_tipo_inferido` / `AccesoIndice`, enlace reubicable del runtime en `ensamblar_programa_completo` |
| `spl/compilador/compilador.py` | Opciones `politica_heap`, `tam_heap` y `modulos_runtime_extra` en `CompiladorSPL`; activación automática de `verificar_pila` cuando existe `RT_CHECK_STACK`; propiedades `rutinas_runtime` y `direccion_heap` |
| `spl/compilador/__main__.py` | Banderas CLI `--politica-heap {first-fit,best-fit}` y `--tam-heap <16384..65536>` |
| `spl/compilador/__init__.py` | Reexportación pública de constantes y utilidades del runtime de errores y montículo |
| `tests/test_spl/test_generador_heap_rte.py` | 30 pruebas nuevas (validación, emisión ASM, CPU+MMIO para los 5 errores, E2E con stub de heap/GC, `quicksort_anidado.spl`, reubicabilidad, autodetección y CLI) |
| `docs/integrantes/informe_integrante4_generador_heap_rte.md` | Este informe técnico y diagrama de actividades UML |

Se respetan estrictamente las fronteras con los integrantes restantes: no se crean ni modifican
archivos en `enigma64/runtime/` (Integrantes 5 y 6), ni en `CompiladorSPL.ejecutar()` o
`enigma64/ui/` (Integrante 7).

---

## 2. Generación de código: montículo dinámico y punteros (`SPL v3`)

### 2.1 Inicialización condicional del montículo

El generador inspecciona el AST (`_programa_usa_heap`) antes de emitir `SPL_INICIO`. Si el programa
contiene al menos un nodo `ExprNew`, `SentenciaDelete` o `SentenciaGC` (o si se solicita con
`forzar_heap=True`), emite al inicio de `SPL_INICIO`, justo después de inicializar `SP` y `BP` y
antes de inicializar las variables globales:

```asm
    LA R1, HEAP                ; R1 = base del monticulo (reubicable)
    ADDI R2, R0, 0x4000        ; R2 = tam_heap (ej. 16384 B)
    ADDI R3, R0, 0             ; R3 = politica (0 = first-fit, 1 = best-fit)
    CALL RT_HEAP_INIT          ; inicializar administrador de memoria dinamica
```

Y al final del módulo, dentro de `emitir_zona_datos()`, reserva el espacio del montículo:

```asm
    .bss HEAP, 16384           ; monticulo dinamico (alineado a 8 B)
```

Los programas que no utilizan `new`, `delete` ni `gc()` —incluyendo todos los programas de SPL v2 y
aquellos que solo declaran `ref T p = null`— no reservan `.bss HEAP` ni importan `RT_HEAP_INIT`.

### 2.2 Tabla de traducción de construcciones SPL v3

| Construcción SPL | Contrato ABI emitido | Notas de implementación |
| :--- | :--- | :--- |
| `null` | `ADDI R5, R0, 0` | Valor constante `0` en 64 bits (`_valor_constante` devuelve `(0, "null")`) |
| `new T` | `R1 = sizeof(T)` · `R2 = linea` · `CALL RT_ALLOC` | `sizeof(T)` proviene de `nodo.simbolo` anotado por el semántico; puntero devuelto en `R5` |
| `delete p` | evalúa `p` → `R5` · `ADD R1, R5, R0` · `R2 = linea` · `CALL RT_FREE` | Permite al runtime detectar liberación de nulo, dirección inválida o doble liberación |
| `gc()` | `ADD R1, SP, R0` · `ADD R2, BP, R0` · `CALL RT_GC_COLLECT` | Entrega el tope de pila y marco actual para escaneo conservador de raíces |
| `p->campo` | evalúa `p` → `R5` · `ADD R1, R5, R0` · `R2 = linea` · `CALL RT_CHECK_NULL` · `reg = R1 + offset` | `RT_CHECK_NULL` preserva `R1`; sirve uniformemente para lectura, escritura, `+=`, `++`, encadenado (`a->sig->dato`), campos TDA anidados (`p->origen.x`) y arreglos de referencias (`ref Caja cajas[2]`) |

Además, se extendió `_parsear_tipo_inferido` para reconstruir recursivamente `TipoResuelto(base="ref", referido=...)` y se corrigió `AccesoIndice` en `_emitir_direccion` para propagar `referido=t_base.referido`, habilitando expresiones como `cajas[0]->contador += 10` y `cajas[1]->origen.x = 20`. Las variables `ref T` declaradas en una función contenedora son resueltas sin cambios adicionales por los mecanismos `enlaces` y `display` del Integrante 3.

---

## 3. Rutinas base de errores en tiempo de ejecución (`rt_errores.py`)

El módulo `spl/compilador/rt_errores.py` construye el módulo objeto reubicable `rt_errores` con
`ensamblar_modulo(..., exportar=("RT_ERROR", "RT_CHECK_NULL"), entrada=None)`.

### 3.1 Códigos canónicos y formato de salida MMIO

| Código | Constante | Descripción emitida | Invocador esperado |
| :---: | :--- | :--- | :--- |
| `1` | `ERR_RECURSION` | `recursion infinita` | `RT_CHECK_STACK` (`rt_heap.asm`, Int. 5) |
| `2` | `ERR_CHOQUE` | `choque pila-monticulo` | `RT_CHECK_STACK` / `RT_ALLOC` (`rt_heap.asm`, Int. 5) |
| `3` | `ERR_NULL` | `puntero nulo` | `RT_CHECK_NULL` (`rt_errores.py`, Int. 4) |
| `4` | `ERR_DOUBLE_FREE` | `doble liberacion` | `RT_FREE` (`rt_heap.asm`, Int. 5) |
| `5` | `ERR_OOM` | `memoria agotada` | `RT_ALLOC` (`rt_heap.asm`, Int. 5) |
| otro | — | `error runtime` | Respaldo defensivo |

Formato exacto emitido carácter a carácter hacia el registro `DATA` de la pantalla MMIO en
`0xFF001010` (`BASE_PANTALLA + OFFSET_DATA`, escritura de 8 bytes alineada `STORE R4, [R3 + 0]`):

```text
ERROR[L<linea>]: <descripcion>\n
```

### 3.2 Convención interna de `RT_CHECK_NULL`, `RT_ERROR` y `RT_PRINT_UINT`

1. **`RT_CHECK_NULL(R1=ptr, R2=linea)`**: ejecuta `CMP R1, R0`; si `R1 != 0`, retorna de inmediato
   con `RET` preservando `R1`. Si `R1 == 0`, carga `ADDI R1, R0, 3` (`ERR_NULL`) y salta a `RT_ERROR`.
2. **`RT_ERROR(R1=codigo, R2=linea)`**:
   - Respalda `R1` y `R2` en pila (`PUSH R1`, `PUSH R2`).
   - Construye la dirección sin signo `0x00000000FF001010` en `R3` mediante desplazamientos
     (`0x00FF << 16`, `+ 0x0010`, `<< 8`, `+ 0x0010`), evitando la extensión de signo negativa de `LA`
     sobre direcciones ≥ `0x80000000`.
   - Emite `"ERROR[L"`, invoca `RT_PRINT_UINT` con `R1 = [SP + 0]` (`linea`), emite `"]: "`,
     despacha el texto asociado al código leído de `[SP + 8]` y cierra con `'\n'`.
   - Restaura `R2 = linea`, `R1 = codigo`, copia `R5 = R1` para facilitar la inspección tras parada y
     ejecuta `HLT`.
3. **`RT_PRINT_UINT(R1=valor, R3=0xFF001010)`**: imprime cualquier entero decimal no negativo sin
   alterar `R3` ni `BP`. Para `0` emite `'0'`; para valores positivos apila un centinela `0`, extrae
   los dígitos mediante `DIV`/`MUL`/`SUB` por `10`, los suma con `48` (`'0'`) y los desapila en orden
   más significativo hasta reencontrar el centinela `0`.

---

## 4. Diagrama de actividades UML — 5 errores en tiempo de ejecución

El siguiente diagrama modela el flujo unificado de detección, despacho de diagnóstico por MMIO
(`0xFF001010`) y detención segura (`HLT`) para los cinco errores en tiempo de ejecución de Enigma-64
RTE:

```mermaid
flowchart TD
    Inicio(["Inicio de instruccion vigilada en SPL v3"]) --> Origen{"Origen de la verificacion"}

    Origen -- "Prologo de funcion (RT_CHECK_STACK)" --> CStack{"SP <= heap_top?"}
    CStack -- "Si" --> E2["R1 := 2 (ERR_CHOQUE)<br/>R2 := linea"]
    CStack -- "No" --> CProf{"Profundidad > limite?"}
    CProf -- "Si" --> E1["R1 := 1 (ERR_RECURSION)<br/>R2 := linea"]
    CProf -- "No" --> Ok(["Continuar ejecucion normal (RET)"])

    Origen -- "Acceso p->campo (RT_CHECK_NULL)" --> CNull{"ptr == 0?"}
    CNull -- "Si" --> E3["R1 := 3 (ERR_NULL)<br/>R2 := linea"]
    CNull -- "No" --> Ok

    Origen -- "delete p (RT_FREE)" --> CFree{"Bloque ya libre o invalido?"}
    CFree -- "Si" --> E4["R1 := 4 (ERR_DOUBLE_FREE)<br/>R2 := linea"]
    CFree -- "No" --> Liberar["Marcar libre y fusionar bloques"] --> Ok

    Origen -- "new T (RT_ALLOC)" --> COom{"Existe bloque libre suficiente?"}
    COom -- "No" --> E5["R1 := 5 (ERR_OOM)<br/>R2 := linea"]
    COom -- "Si" --> Reservar["Asignar segun first-fit / best-fit"] --> Ok

    E1 --> RtErr["CALL / JMP RT_ERROR(R1=codigo, R2=linea)"]
    E2 --> RtErr
    E3 --> RtErr
    E4 --> RtErr
    E5 --> RtErr

    RtErr --> Save["PUSH R1 ; PUSH R2<br/>R3 := 0xFF001010 (Pantalla MMIO DATA)"]
    Save --> Prefix["Emitir prefijo 'ERROR[L' en MMIO"]
    Prefix --> Num["RT_PRINT_UINT(linea): emitir digitos decimales"]
    Num --> Sep["Emitir separador ']: ' en MMIO"]
    Sep --> Disp{"Despachar mensaje segun codigo R1"}

    Disp -- "1" --> M1["Emitir 'recursion infinita\\n'"]
    Disp -- "2" --> M2["Emitir 'choque pila-monticulo\\n'"]
    Disp -- "3" --> M3["Emitir 'puntero nulo\\n'"]
    Disp -- "4" --> M4["Emitir 'doble liberacion\\n'"]
    Disp -- "5" --> M5["Emitir 'memoria agotada\\n'"]
    Disp -- "otro" --> MD["Emitir 'error runtime\\n'"]

    M1 --> FinErr["POP R2 ; POP R1 ; R5 := R1"]
    M2 --> FinErr
    M3 --> FinErr
    M4 --> FinErr
    M5 --> FinErr
    MD --> FinErr

    FinErr --> Halt(["HLT — CPU detenida con diagnostico en pantalla MMIO"])
```

---

## 5. Enlace reubicable del runtime en la imagen enlazada

Siguiendo el mismo patrón de `enigma64/fpu/`, ningún módulo del runtime contiene direcciones físicas
fijas: todos se ensamblan como `ModuloObjeto` reubicables (`ensamblar_modulo`) y se combinan en una
sola imagen absoluta mediante `EnlazadorEnigma(modulos).enlazar(direccion_base)`.

### 5.1 Orden de módulos y resolución automática

En `ensamblar_programa_completo` (`spl/compilador/generador.py`):

1. **`programa`**: módulo reubicable generado desde el código SPL del usuario.
2. **`fpu`** *(condicional)*: `modulo_fpu()` si el programa invoca rutinas IEEE 754.
3. **Runtime de heap y GC** *(condicional)*: si el programa importa cualquiera de
   `{RT_HEAP_INIT, RT_ALLOC, RT_FREE, RT_GC_COLLECT, RT_CHECK_STACK}`, se enlazan los módulos
   descubiertos en `enigma64/runtime/` (`rt_heap.asm` y `rt_gc.asm`, mediante fábricas Python de
   `enigma64.runtime` o ensamblado directo de los archivos `.asm`), o bien los módulos explícitos
   pasados en `modulos_runtime_extra` (útil para pruebas aisladas).
4. **`rt_errores`** *(condicional)*: si el programa o cualquiera de los módulos enlazados importa
   `RT_ERROR` o `RT_CHECK_NULL` y ningún módulo previo los exporta, se añade `modulo_rt_errores()`.

### 5.2 Disposición resultante de la imagen enlazada y reubicabilidad

| Orden en imagen | Sección | Contenido |
| :---: | :--- | :--- |
| 1 | `.text` | Código del usuario (`SPL_INICIO`, funciones, `SPL_INIT_CADENAS`) desde `direccion_base` |
| 2 | `.text` | Módulos auxiliares enlazados (`fpu`, `rt_heap`, `rt_gc`, `rt_errores`) |
| 3 | `.bss` | `DATOS` (globales y cadenas), `DISPLAY` (si `--modo-acceso display`), `HEAP` (si usa memoria dinámica) y `.bss` internos del runtime |

Todas las referencias cruzadas (`CALL RT_*`, `LA R1, HEAP`, `LA R*, DATOS+k`) quedan reubicadas por
`EnlazadorEnigma` con marcas `ABS32` y `HI16/LO16`. Al cambiar `direccion_base` de `0x00200000` a
`0x00210000`, `comp.direccion_heap` se desplaza exactamente `+0x10000` bytes y la ejecución en la CPU
produce idéntico resultado.

### 5.3 Activación automática de `RT_CHECK_STACK` (`verificar_pila`)

En `CompiladorSPL.compilar_texto()`, el compilador consulta:

```python
verificar_pila = runtime_disponible_define(RUTINA_CHECK_STACK, self.modulos_runtime_extra)
```

De este modo:
- Mientras `enigma64/runtime/rt_heap.asm` (Integrante 5) no esté presente en la rama,
  `verificar_pila` vale `False`, manteniendo en verde `TestVerificacionDePila` del Integrante 3 sin
  importaciones sin resolver.
- En cuanto se integre `rt_heap.asm` exportando `RT_CHECK_STACK`, `verificar_pila` pasa
  automáticamente a `True`, cada prólogo emite `CALL RT_CHECK_STACK` y el enlazador vincula
  `rt_heap` junto con `rt_errores` sin tocar una sola línea del compilador.

---

## 6. Opciones de API y banderas CLI

```bash
python -m spl.compilador programa.spl --politica-heap {first-fit,best-fit} --tam-heap 32768
```

| Opción | Valores permitidos | Valor por defecto | Validación (`validar_opciones_heap`) |
| :--- | :--- | :--- | :--- |
| `--politica-heap` / `politica_heap` | `first-fit` (`0`), `best-fit` (`1`) | `first-fit` | Rechaza cualquier otra política con `ValueError` |
| `--tam-heap` / `tam_heap` | Entero en `[16384, 65536]` múltiplo de 8 | `16384` (16 KiB) | Rechaza valores fuera de rango, booleanos o no alineados a 8 B |

En la CLI, un valor inválido reporta `[COMPILADOR] ...` por `stderr` y devuelve código de salida `1`.

---

## 7. Pruebas y verificación

`tests/test_spl/test_generador_heap_rte.py` agrega **30 pruebas** enfocadas en los contratos del
Integrante 4:

| Grupo | Casos | Qué verifica |
| :--- | :---: | :--- |
| `TestOpcionesHeapYValidacion` | 6 | Validación de `politica_heap` y `tam_heap` válidos e inválidos en `validar_opciones_heap`, `GeneradorCodigoSPL` y `CompiladorSPL` |
| `TestEmisionASMHeapYPunteros` | 3 | Ausencia de `HEAP` sin memoria dinámica; emisión completa de `RT_HEAP_INIT`, `.bss HEAP`, `first-fit`/`best-fit`, `RT_ALLOC`, `RT_FREE`, `RT_GC_COLLECT`, `RT_CHECK_NULL` y `null`; `p->dato` sobre `null` sin exigir `RT_HEAP_INIT` |
| `TestErroresRuntimeCPU` | 9 | Ejecución real en CPU + `Perifericos()` MMIO (`0xFF001010`) de `RT_ERROR` para los 5 códigos canónicos + respaldo con líneas de 1, 2 y 3 dígitos; `RT_CHECK_NULL` válido preservando `R1`; desreferencia nula de lectura y escritura en SPL con línea exacta (`ERROR[L4]: puntero nulo`) |
| `TestEjecucionE2EConStubHeap` | 8 | Lista enlazada con `first-fit` (16 KiB) y `best-fit` (32 KiB); `+=`, `++`, TDA anidado y arreglo de `ref`; `ref` en función contenedora en modos `enlaces` y `display`; ejecución E2E de `spl/compilador/ejemplos/rte/quicksort_anidado.spl` en ambos modos; disparo real de `ERROR[L5]: memoria agotada` desde `RT_ALLOC` |
| `TestEnlaceReubicableYAutodeteccion` | 2 | Reubicabilidad en `0x00200000` vs `0x00210000` (`ΔHEAP = +0x10000`) con ejecución en CPU; autodetección de `RT_CHECK_STACK` activando `verificar_pila=True` automáticamente |
| `TestCLIHeapFlags` | 2 | Parseo y ejecución de `--politica-heap` y `--tam-heap`, incluyendo rechazo limpio de tamaños fuera de rango |

**Resultados de la verificación completa:**
- `tests/test_spl/test_generador_heap_rte.py`: **30 aprobadas** (0 fallos).
- `tests/test_spl/test_sintaxis_rte.py`: **33 aprobadas** (0 fallos).
- Resto de la suite del repositorio (incluyendo `test_semantico_rte.py` y `test_generador_pila_rte.py`): **2232 aprobadas** y **469 subtests aprobados** (0 fallos).
- **Total acumulado en la rama `feat/rte-generador-heap`:** **2265 pruebas aprobadas** (2235 existentes + 30 nuevas), **469 subtests aprobados**, **0 fallos**.

---

## 8. Integración con los integrantes pendientes

- **Integrante 5 (`feat/rte-heap` — `enigma64/runtime/rt_heap.asm`):** al agregar `rt_heap.asm`
  exportando `RT_HEAP_INIT`, `RT_ALLOC`, `RT_FREE` y `RT_CHECK_STACK` (e importando `RT_ERROR`), el
  compilador lo descubrirá y enlazará automáticamente junto con `rt_errores`, activando además
  `verificar_pila=True` en cada prólogo sin requerir cambios en el generador.
- **Integrante 6 (`feat/rte-gc` — `enigma64/runtime/rt_gc.asm`):** al agregar `rt_gc.asm`
  exportando `RT_GC_COLLECT`, quedará enlazado automáticamente en la misma imagen reubicable cuando
  un programa utilice el montículo o `gc()`.
- **Integrante 7 (`feat/rte-gui`):** `CompiladorSPL.ejecutar()` queda intacto para que conecte
  `Perifericos()` (pantalla MMIO `0xFF001010`) y exponga en `panel_rte.py` el mapa de pila,
  montículo (`comp.direccion_heap`), consola de errores y el selector de `--politica-heap` /
  `--tam-heap` en la interfaz y en el orquestador `python -m spl`.
