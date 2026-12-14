# Universidad Nacional de Colombia
## Lenguajes de Programación — Semestre 2026-2
**Proyecto Final:** Enigma-64 RTE (entorno de ejecución del SPL v3)  
**Documento Técnico — Pila, marcos de activación y funciones anidadas en el generador de código**  
**Autor:** Michael Stiven Betancourt Gelves (Integrante 3)

---

## 1. Alcance

El plan del proyecto asigna al Integrante 3 la rama `feat/rte-generador-pila`, construida sobre el
analizador semántico v3 del Integrante 2 (`feat/rte-semantico`). El encargo tiene cinco partes:

1. Llevar la pila inicial a `0xF0000000` y actualizar las dos pruebas que comparaban texto con la dirección anterior.
2. Emitir las funciones anidadas de forma diferida, cada una tras el epílogo de su padre.
3. Implementar los tres casos de enlace de acceso de Aho et al. (Fig. 7.11), con el enlace apilado antes
   del `CALL` en `[BP+16]`, y un modo alternativo con *display* en la zona estática, elegido con `--modo-acceso`.
4. Emitir en cada prólogo la llamada a `RT_CHECK_STACK` con el número de línea.
5. Escribir las pruebas `tests/test_spl/test_generador_pila_rte.py` y aportar al informe final el diagrama de
   secuencia de la Fig. 7.11 (d) y la especificación del mapa de memoria y del marco.

### Archivos

| Archivo | Cambio |
| :--- | :--- |
| `enigma64/cargador.py` | Región de pila: `STACK_START = 0xC0000000`, `STACK_END = 0xF0000000` |
| `spl/compilador/generador.py` | Pila desde `STACK_END`, marco con enlace de acceso, emisión diferida, modos `enlaces` y `display`, `RT_CHECK_STACK` |
| `spl/compilador/compilador.py` | Opción `modo_acceso` de `CompiladorSPL` |
| `spl/compilador/__main__.py` | Opción `--modo-acceso {enlaces,display}` |
| `spl/compilador/semantico.py` | `DESPLAZAMIENTO_ARGS_PILA` pasa de 16 a 24 (el comentario del Integrante 2 delegaba este cambio en el Integrante 3) |
| `tests/test_spl/test_generador_pila_rte.py` | 44 pruebas nuevas |
| `tests/test_spl/test_generador_spl.py`, `test_semantico_spl.py` | Las direcciones de pila y el desplazamiento del 5.º argumento |

`SP_RESET` (`enigma64/registros.py`, `0xEFFFFFFF`) no cambia: es el valor de reinicio que fija la Tarea 9.
La pila de los programas compilados la fija el propio programa al arrancar.

## 2. Mapa de memoria

| Región | Rango | Uso |
| :--- | :--- | :--- |
| Vectores y firmware | `0x00000000` – `0x001FFFFF` | Reservado (el cargador no carga programas aquí) |
| Código | desde `0x00200000` | `.text` del programa, seguido por la FPU si el programa la usa |
| Zona estática | tras el código | `.bss DATOS` (globales y cadenas) y, en modo `display`, `.bss DISPLAY`; la ubica el enlazador |
| Montículo | espacio de usuario | Su ubicación y tamaño (`--tam-heap`) los fija el runtime (`rt_heap.asm`, Integrantes 4 y 5) |
| Pila | `0xC0000000` – `0xEFFFFFFF` | Crece hacia abajo. El programa arranca con SP = BP = `0xF0000000`, así que el primer dato queda en `0xEFFFFFF8`, alineado a 8 |
| MMIO | `0xFF000000` – `0xFFFFFFFF` | E/S mapeada (mensajes de `RT_ERROR` en `0xFF001010`) |

El arranque que emite el generador es:

```
SPL_INICIO:
    ADDI SP, R0, 0x0001    ; SP = 0xF0000000 en cuatro instrucciones
    SHL SP, SP, 16
    ADDI SP, SP, -4096
    SHL SP, SP, 16
    ADD BP, SP, R0
    CALL SPL_INIT_CADENAS
    PUSH R0                ; [BP+16] de main (modo enlaces: no tiene contenedora)
    CALL FN_main
    ADDI SP, SP, 0x0008    ; el llamador libera el enlace
    HLT
```

## 3. Marco de activación

Todas las funciones usan el mismo marco, alineado a 8 bytes:

| Dirección | Contenido | Quién lo escribe |
| :--- | :--- | :--- |
| `[BP + 24 + 8·(i−5)]` | Argumento *i* ≥ 5 | Llamador (`PUSH` de derecha a izquierda) |
| `[BP + 16]` | Enlace de acceso (modo `enlaces`) o `DISPLAY[d]` guardado (modo `display`) | Llamador, justo antes del `CALL` |
| `[BP + 8]` | Dirección de retorno | `CALL` |
| `[BP + 0]` | BP del llamador (enlace de control) | `ENTER` |
| `[BP − 8]` … `[BP − L]` | Locales (L = `tam_locales`) | Función |
| `[BP − L − 8·(i+1)]` | Respaldo del parámetro *i* (R1..R4) | Prólogo |

Secuencia de llamada:

1. El llamador deja los argumentos 1 a 4 en R1..R4 y apila del 5.º en adelante, de derecha a izquierda.
2. Apila el enlace de acceso (o el `DISPLAY[d]` vigente) usando solo R5, porque R1..R4 ya llevan argumentos.
3. `CALL FN_<etiqueta>`; al volver, `ADDI SP, SP, 8·(1 + argumentos en pila)`.
4. El llamado ejecuta `ENTER n`, respalda R1..R4, y luego llama a `RT_CHECK_STACK` (si está activo) y fija
   `DISPLAY[d] = BP` (en modo `display`).
5. En el epílogo, en modo `display`, restaura `DISPLAY[d]` desde `[BP+16]` con R3 y R4 (R5 conserva el valor
   de retorno). Después vienen `LEAVE` y `RET`.

Medido en la CPU: el BP de `main` es `0xEFFFFFE8`, `[BP+0] = 0xF0000000`, `[BP+8]` es la dirección de la
instrucción siguiente al `CALL FN_main` y `[BP+16] = 0`.

## 4. Funciones anidadas: emisión diferida

El ensamblador no admite código de una función dentro de otra, así que cada función anidada se emite después
del epílogo de su padre. Al encontrar una definición anidada, el generador la guarda en una lista de
pendientes. Cuando termina la función de primer nivel que la contiene, emite las pendientes en orden
FIFO, y estas pueden agregar a su vez sus propias hijas. La etiqueta usa el nombre calificado del
Integrante 2 (`sort.quicksort` → `FN_sort__quicksort`). Para el programa de la Fig. 7.11 el orden es:

```
FN_sort, FN_sort__exchange, FN_sort__quicksort, FN_sort__quicksort__partition, FN_main
```

## 5. Enlaces de acceso (modo `enlaces`, por omisión)

El analizador semántico anota cada llamada con `saltos_enlace = prof_llamador − prof_llamado + 1`, y cada
uso de variable con `delta_nivel` = niveles que hay que subir. Antes del `CALL`, el generador apila:

| Caso (Aho, Fig. 7.11) | `saltos_enlace` | Código | Ejemplo |
| :--- | :--- | :--- | :--- |
| Primer nivel | — | `PUSH R0` | `main`, `sort` |
| 1. Hija directa | 0 | `PUSH BP` | `sort → quicksort`, `quicksort → partition` |
| 2. Misma profundidad | 1 | `LOAD R5, [BP+16]` · `PUSH R5` | `quicksort → quicksort` |
| 3. Subir k > 1 niveles | k | `LOAD R5, [BP+16]` · (k−1)× `LOAD R5, [R5+16]` · `PUSH R5` | `partition → exchange` (k = 2) |

Para leer una variable de una contenedora (`delta_nivel = k > 0`), se siguen k enlaces y se usa el
desplazamiento de la variable en el marco de su dueña. Por ejemplo, `partition` lee `a`, parámetro de `sort`:

```
LOAD R5, [BP + 16]     ; enlace 1 de 2
LOAD R5, [R5 + 16]     ; enlace 2 de 2: BP de sort
LOAD R5, [R5 - 16]     ; 'a' respaldado en [BP_sort - 16]
```

## 6. Modo `display` (`--modo-acceso display`)

`DISPLAY[d]` es el BP del marco activo de profundidad *d* y se guarda en la zona estática:
`.bss DISPLAY, 8·(profundidad máxima + 1)`. En este modo:

- El llamador apila el `DISPLAY[d]` vigente del llamado: `LA R5, DISPLAY+8d` · `LOAD R5, [R5+0]` · `PUSH R5`.
- El prólogo fija `DISPLAY[d] = BP` y el epílogo lo restaura desde `[BP+16]`.
- Una variable de profundidad *p* se alcanza en dos instrucciones, sin importar la distancia:
  `LA R3, DISPLAY+8p` · `LOAD R3, [R3+0]`.

Comparación medida (instrucciones ejecutadas hasta `HLT`):

| Programa | enlaces | display |
| :--- | ---: | ---: |
| Quicksort anidado (Fig. 7.11) | 2222 | 2730 |
| `suma_hasta(10)` con anidada recursiva | 347 | 566 |
| 6 argumentos en una anidada | 82 | 124 |
| Taller 02: prog1 / prog2 / prog3 / prog4 / prog5 | 238 / 26092 / 2842 / 957 / 524 | 277 / 26131 / 2855 / 970 / 537 |

El display cuesta más en Enigma-64 porque `LA` ocupa dos instrucciones y cada función guarda y restaura su
entrada. Los enlaces solo cuestan instrucciones en los accesos no locales.

## 7. Diagrama de secuencia — Fig. 7.11 (d)

Con `a[1..9] = {2, 3, 7, 6, 9, 8, 5, 1, 4}`, la cadena de la figura ocurre tal cual. La prueba
`TestFigura711d` detiene la CPU en el epílogo de `exchange(1,3)`, recorre la pila real por los enlaces de
control y lee `[BP+16]` de cada marco. Los BP son iguales en los dos modos:

| Marco | BP | `[BP+16]` modo enlaces | `[BP+16]` modo display |
| :--- | :--- | :--- | :--- |
| `main` | `0xEFFFFFE8` | `0` | `0` (DISPLAY[1] inicial) |
| `sort` | `0xEFFFFF70` | `0` | `0xEFFFFFE8` (DISPLAY[1] de `main`) |
| `quicksort(1,9)` | `0xEFFFFF40` | `0xEFFFFF70` = sort | `0` (DISPLAY[2] inicial) |
| `quicksort(1,3)` | `0xEFFFFF10` | `0xEFFFFF70` = sort | `0xEFFFFF40` = quicksort(1,9) |
| `partition(1,3)` | `0xEFFFFEE0` | `0xEFFFFF10` = quicksort(1,3) | `0` (`partition(1,9)` ya restauró DISPLAY[3]) |
| `exchange(1,3)` | `0xEFFFFEA0` | `0xEFFFFF70` = sort | `0xEFFFFF10` = quicksort(1,3) |

En ese instante del modo display, `DISPLAY[1..3] = {0xEFFFFF70, 0xEFFFFEA0, 0xEFFFFEE0}` (sort, exchange, partition).

En el diagrama, las flechas llevan el código del modo enlaces. Las notas muestran lo que cada marco recibe en
`[BP+16]` en los dos modos y, en display, el valor nuevo de `DISPLAY[d]`.

```mermaid
sequenceDiagram
    autonumber
    participant M as main
    participant S as sort
    participant Q9 as quicksort(1,9)
    participant Q3 as quicksort(1,3)
    participant P as partition(1,3)
    participant E as exchange(1,3)

    M->>S: PUSH R0 · CALL FN_sort
    Note over S: enlaces: [BP+16]=0<br/>display: [BP+16]=BP_main, DISPLAY[1]:=BP_sort
    S->>Q9: caso 1: PUSH BP · CALL
    Note over Q9: enlaces: [BP+16]=BP_sort<br/>display: [BP+16]=0, DISPLAY[2]:=BP_q9
    Q9->>Q3: caso 2: LOAD R5,[BP+16] · PUSH R5 · CALL
    Note over Q3: enlaces: [BP+16]=BP_sort<br/>display: [BP+16]=BP_q9, DISPLAY[2]:=BP_q3
    Q3->>P: caso 1: PUSH BP · CALL
    Note over P: enlaces: [BP+16]=BP_q3<br/>display: [BP+16]=0, DISPLAY[3]:=BP_p
    P->>E: caso 3: LOAD R5,[BP+16] · LOAD R5,[R5+16] · PUSH R5 · CALL
    Note over E: enlaces: [BP+16]=BP_sort<br/>display: [BP+16]=BP_q3, DISPLAY[2]:=BP_e
    E-->>P: RET (display: DISPLAY[2] := BP_q3)
    P-->>Q3: RET (display: DISPLAY[3] := 0)
```

En modo enlaces, `exchange` llega a `a` con un enlace (su `[BP+16]` es el BP de sort) y `partition` con dos.
En modo display, ambas lo leen de `DISPLAY[1]`.

## 8. `RT_CHECK_STACK`

Contrato del plan: `RT_CHECK_STACK(R1 = sp, R2 = línea)`. El runtime aborta si `sp <= heap_top` o si se
supera la profundidad máxima. Tras respaldar R1..R4, cada prólogo emite:

```
ADD R1, SP, R0         ; SP con el marco ya reservado
ADDI R2, R0, <línea>   ; línea de la definición de la función
CALL RT_CHECK_STACK
```

Como la llamada va después de respaldar R1..R4, la rutina puede usar libremente R1..R5; debe conservar
SP, BP y el contenido de la pila, y volver con `RET`.

La rutina vive en el runtime de los Integrantes 4 y 5, que aún no está en el repositorio. Si el generador la
llamara siempre, todos los programas quedarían con una importación sin resolver. Por eso la emisión está
detrás de `verificar_pila` (en `GeneradorCodigoSPL` y en `generar_programa_completo`), con `False` por
omisión: hoy todo programa compila, enlaza y corre igual que sin la verificación.

Para activarla, el Integrante 4, al enlazar `rt_heap.asm` en `compilador.py`, solo tiene que pasar
`verificar_pila=True`. Si lo olvida, falla la prueba
`test_activa_si_y_solo_si_el_compilador_enlaza_quien_la_define`, que exige que la llamada esté activa si y
solo si el compilador enlaza un módulo que define `RT_CHECK_STACK`, y su mensaje dice qué cambiar.

Las pruebas ejecutan la verificación con un `RT_CHECK_STACK` sustituto, enlazado como segundo módulo, que
además borra R1..R5 antes de volver. En el factorial de 5 recibe 6 llamadas (main y fact(5..1)); en la
última, SP es `0xEFFFFFE8 − 5·32` y la línea es la de `fact`. El quicksort anidado da el mismo resultado
(119) en los dos modos.

La línea es la del árbol sintáctico, es decir, la del `.pre`. Si un programa usa `#include`, esa línea puede
no coincidir con la del `.spl` original; la correspondencia `.pre` → `.spl` sigue abierta.

## 9. Pruebas

`tests/test_spl/test_generador_pila_rte.py` (45 pruebas): cada programa se compila, se enlaza y corre en la
CPU hasta `HLT`.

| Grupo | Qué verifica |
| :--- | :--- |
| `TestPilaYMarco` | `STACK_END = 0xF0000000`, primer dato en `0xEFFFFFF8`, pila balanceada al final, contenido de `[BP+0]`, `[BP+8]` y `[BP+16]` de `main`, 5.º y 6.º argumento de una anidada en `[BP+24]` y `[BP+32]` |
| `TestEnlacesDeAcceso` | Orden de emisión diferida, `PUSH R0` de primer nivel, casos 1, 2 y 3 en el código, lectura de `a` y escritura de `pivote` por dos enlaces, liberación del enlace tras cada `CALL` |
| `TestEjecucionAnidada` | Quicksort anidado (119) y anidada recursiva que escribe la local de su contenedora (55), en los dos modos; los 5 programas del Taller 02 dan 21, 5.0, 4, 41 y 40.5 en los dos modos |
| `TestFigura711d` | La cadena real de la Fig. 7.11 (d) leída de la pila: parámetros de cada marco, enlaces de acceso y display |
| `TestModoDisplay` | `.bss DISPLAY` por profundidad, prólogo y epílogo, el llamador apila el display vigente, lectura con `DISPLAY[1]`, modo inválido = `ValueError` |
| `TestVerificacionDePila` | `RT_CHECK_STACK` solo si se activa; activa si y solo si se enlaza quien la define; R1 = SP y R2 = línea; ejecución con un runtime sustituto que borra R1..R5 |
| CLI | `python -m spl.compilador --modo-acceso display --ejecutar` |

Suite completa: 2235 pruebas aprobadas (incluye las del equipo en `feat/rte-sintaxis` y `feat/rte-semantico`).

## 10. Pendientes que dependen de otros integrantes

- **Integrante 4:** pasar `verificar_pila=True` al enlazar el runtime; la generación de `new`, `delete`, `->` y `gc`
  (el ejemplo `spl/compilador/ejemplos/rte/quicksort_anidado.spl` se detiene hoy en `ExprNew`).
- **Integrante 7:** `python -m spl` (orquestador) todavía no expone `--modo-acceso`; el compilador sí.
- **General:** las funciones intrínsecas (`print_int`, `sqrt_f`, …) aún no tienen definición que enlazar
  (limitación previa). `LA` alcanza direcciones hasta `0x7FFF7FFF`, suficiente para la zona estática.
