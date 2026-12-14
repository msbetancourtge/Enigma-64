# Universidad Nacional de Colombia
## Lenguajes de Programación — Semestre 2026-2
**Proyecto Final:** Enigma-64 RTE (entorno de ejecución del SPL v3)  
**Manual Técnico del Runtime — Administrador de memoria dinámica (`rt_heap.asm`)**  
**Autor:** Integrante 5

---

## 1. Alcance

El plan asigna al Integrante 5 la rama `feat/rte-rt-heap`, construida sobre la del Integrante 4
(`feat/rte-generador-heap`), que ya emite `RT_HEAP_INIT`, `RT_ALLOC`, `RT_FREE` y `RT_GC_COLLECT` y
busca el runtime en `enigma64/runtime/`. El encargo:

1. Implementar `RT_HEAP_INIT`, `RT_ALLOC` y `RT_FREE` en ensamblador Enigma-64 sobre un montículo de
   16–64 KiB, con alineación estricta a 8 bytes.
2. Usar etiquetas de frontera (cabecera de 24 B y pie de 8 B), fusión inmediata de bloques libres
   hacia atrás y hacia adelante, y división del hueco cuando el sobrante alcanza para otro bloque.
3. Soportar las políticas *first-fit* y *best-fit*.
4. Detectar en tiempo de ejecución el choque pila-montículo, el puntero nulo o fuera de rango, la
   doble liberación y la memoria agotada, invocando antes `RT_GC_COLLECT`.
5. Aportar al informe el manual técnico del runtime (este documento).

### Archivos

| Archivo | Cambio |
| :--- | :--- |
| `enigma64/runtime/rt_heap.asm` | **Nuevo.** `RT_HEAP_INIT`, `RT_ALLOC`, `RT_FREE`, `RT_CHECK_STACK`, `RT_HEAP_LIBERAR_BLOQUE` y el estado `.bss RT_HEAP_ESTADO` |
| `enigma64/runtime/__init__.py` | **Nuevo.** `modulo_rt_heap()`, `modulo_rt_gc()` (recolector nulo mientras no exista `rt_gc.asm`), constantes del formato, lectura del montículo desde la RAM y `ModeloMonticulo` (modelo de referencia) |
| `tests/test_rt_heap.py` | **Nuevo.** 67 pruebas (sección 9) |
| `spl/compilador/rt_errores.py` | Código de error 6 `ERR_PTR_INVALIDO` («puntero invalido»); `RT_ERROR` despacha todos los códigos de `MENSAJES_ERROR_RUNTIME` |
| `spl/compilador/compilador.py` | `RT_CHECK_STACK` se activa según los módulos que de verdad se enlazan (los inyectados o, si no hay, los de `enigma64/runtime/`); el volcado de RAM rotula el runtime como «rutinas del runtime» |
| `enigma64/ui/servicio.py` | Los listados del ensamblador incluyen `rt_heap`, `rt_gc` y `rt_errores` |
| `tests/…` (4 archivos) | Ajustes a pruebas que suponían que ningún programa enlaza el runtime (sección 8) |

---

## 2. Organización de la memoria

```
0xF0000000  ┌──────────────────────────────┐  SP inicial (primer dato en 0xEFFFFFF8)
            │ Pila ↓                       │
0xEFFF0000  ├╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌┤  LIMITE_PILA: debajo → «recursion infinita»
            │            libre             │
            │                              │  SP <= TOPE → «choque pila-monticulo»
     TOPE   ├╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌┤  fin del bloque ocupado más alto (sube)
            │ Montículo ↑  (.bss HEAP)     │  16–64 KiB, lo reserva el generador
            ├──────────────────────────────┤
            │ Static: DATOS, DISPLAY,      │
            │         RT_HEAP_ESTADO       │
            ├──────────────────────────────┤
            │ Code: programa, FPU, rt_heap,│
            │       rt_gc, rt_errores      │
0x00200000  └──────────────────────────────┘
```

El montículo es la zona `.bss HEAP` que reserva el Integrante 4. Su base la entrega el enlazador y
`SPL_INICIO` la pasa a `RT_HEAP_INIT`. El administrador no mueve esa zona: el **TOPE** es el fin del
bloque ocupado más alto que se ha alcanzado. Con *first-fit* los bloques se toman de abajo hacia
arriba, así que el TOPE crece como en la figura del video. `RT_CHECK_STACK` compara el SP contra él.

---

## 3. Formato del bloque (etiquetas de frontera)

Todas las cantidades son múltiplos de 8 B, de modo que `LOAD`/`STORE` siempre están alineados.

| Desplazamiento | Campo | Contenido |
| :--- | :--- | :--- |
| `hdr + 0` | `tamano_util` | Bytes del payload (múltiplo de 8, mínimo 8) |
| `hdr + 8` | `flags` | bit 0 ocupado · bits 1–2 color del GC (0 blanco, 1 gris, 2 negro) · bit 3 liberado |
| `hdr + 16` | `sig_hdr` | Cabecera del siguiente bloque físico (0 = último) |
| `hdr + 24` | payload | **`ptr`** que recibe el programa (`ptr = hdr + 24`) |
| `ptr + tamano_util` | pie | `tamano_util \| ocupado` |

- **Bloque mínimo:** 24 + 8 + 8 = **40 B**. Sobrecarga por bloque: 32 B.
- **Siguiente bloque:** `hdr + 32 + tamano_util` (también guardado en `sig_hdr`).
- **Bloque anterior:** su pie está en `hdr − 8`. De ahí salen su tamaño y si está ocupado, y su
  cabecera es `hdr − 32 − tamaño_anterior`. Por eso la fusión hacia atrás es O(1).
- `sig_hdr` encadena **todos** los bloques en orden de direcciones (lista implícita). Así la recorren
  la búsqueda, la validación de `RT_FREE`, el barrido del GC (Integrante 6) y el panel de la GUI
  (Integrante 7).

### Estado global: `.bss RT_HEAP_ESTADO` (112 B)

| Offset | Campo | Uso |
| :--- | :--- | :--- |
| +0 | `BASE` | Primer bloque (0 = montículo vacío) |
| +8 | `FIN` | `BASE + tamaño` (exclusivo) |
| +16 | `POLITICA` | 0 *first-fit*, 1 *best-fit* |
| +24 | `TOPE` | Fin del bloque ocupado más alto alcanzado |
| +32 | `LISTO` | 1 tras `RT_HEAP_INIT` |
| +40 | `N_ALLOC` | Reservas exitosas |
| +48 | `N_FREE` | Liberaciones exitosas con `RT_FREE` |
| +56 | `N_FUSIONES` | Fusiones de bloques libres vecinos |
| +64 | `BYTES_OCUPADOS` | Payload ocupado ahora |
| +72 | `N_GC` | Veces que `RT_ALLOC` llamó a `RT_GC_COLLECT` |
| +80 | `VISITAS` | Bloques recorridos al buscar hueco (métrica *first-fit* vs *best-fit*) |
| +88 | `LIMITE_PILA` | SP mínimo permitido (0 ⇒ `0xEFFF0000`, pila de 64 KiB) |
| +96 | `N_DIVISIONES` | Huecos partidos al reservar |
| +104 | `PICO_OCUPADO` | Máximo histórico de `BYTES_OCUPADOS` |

En Python, `enigma64.runtime.leer_estado_heap(ram, dir)` y `leer_bloques_heap(ram, dir)` leen el
estado y los bloques desde la RAM del emulador. `dir` es `comp.enlace.simbolos["RT_HEAP_ESTADO"]`.
`verificar_invariantes` comprueba que los bloques cubran el montículo sin huecos, que cada pie
coincida con su cabecera y que no queden dos libres vecinos sin fusionar.

---

## 4. ABI del runtime

Todas las rutinas **conservan R1..R4, SP y BP**. R5 lleva el resultado. Un error salta a
`RT_ERROR(R1 = código, R2 = línea)` (Integrante 4), que imprime `ERROR[L<línea>]: <mensaje>` en la
pantalla MMIO `0xFF001010` y ejecuta `HLT`.

| Rutina | Entrada | Salida | Errores |
| :--- | :--- | :--- | :--- |
| `RT_HEAP_INIT` | R1 base, R2 tamaño, R3 política | R5 = base | — |
| `RT_ALLOC` | R1 bytes, R2 línea | R5 = `ptr` (payload en cero) | 5 memoria agotada, 2 choque |
| `RT_FREE` | R1 `ptr`, R2 línea | R5 = 0 | 3 nulo, 4 doble liberación, 6 puntero inválido |
| `RT_CHECK_STACK` | R1 SP, R2 línea | R5 = 0 | 2 choque, 1 recursión infinita |
| `RT_HEAP_LIBERAR_BLOQUE` | R1 `hdr` | R5 = `hdr` fusionado | — (no valida; para el barrido del GC) |
| `RT_GC_COLLECT` *(importada)* | R1 SP, R2 BP | — | La provee `rt_gc.asm` (Integrante 6) |

| Código | Mensaje | Lo detecta |
| :---: | :--- | :--- |
| 1 | `recursion infinita` | `RT_CHECK_STACK`: SP < `LIMITE_PILA` |
| 2 | `choque pila-monticulo` | `RT_CHECK_STACK` y `RT_ALLOC`: SP ≤ `TOPE` |
| 3 | `puntero nulo` | `RT_FREE(0)` (y `RT_CHECK_NULL` del Integrante 4) |
| 4 | `doble liberacion` | `RT_FREE` de un bloque libre o absorbido por una fusión |
| 5 | `memoria agotada` | `RT_ALLOC` sin hueco ni siquiera después del GC |
| 6 | `puntero invalido` | `RT_FREE` desalineado, fuera del montículo o en medio de un bloque vivo |

---

## 5. Algoritmos

### 5.1 `RT_HEAP_INIT`

```
tamaño ← tamaño & ~7
BASE ← base; FIN ← base + tamaño; POLITICA ← política; TOPE ← base; LISTO ← 1; métricas ← 0
si tamaño < 40: BASE ← 0                      // no cabe un bloque: toda reserva agota
si no: un único bloque libre  [tamaño − 32 | flags 0 | sig 0] … pie = tamaño − 32
```

### 5.2 `RT_ALLOC(n, línea)`

```
si no LISTO: RT_ERROR(5, línea)
n ← max(n, 8) redondeado a múltiplo de 8
hdr ← BUSCAR(n)
si hdr = 0:
    N_GC++ ; RT_GC_COLLECT(SP, BP) ; hdr ← BUSCAR(n)
    si hdr = 0: RT_ERROR(5, línea)
si hdr.tamaño − n ≥ 40:                        // división
    resto ← hdr + 32 + n ; resto ← [hdr.tamaño − n − 32 | libre | hdr.sig] con su pie
    hdr.tamaño ← n ; hdr.sig ← resto ; N_DIVISIONES++
hdr.flags ← ocupado (color blanco) ; pie ← hdr.tamaño | 1
TOPE ← max(TOPE, hdr + 32 + hdr.tamaño) ; si SP ≤ TOPE: RT_ERROR(2, línea)
N_ALLOC++ ; BYTES_OCUPADOS += hdr.tamaño ; PICO_OCUPADO ← max(...)
payload ← 0                                     // los campos ref nacen en null
devolver hdr + 24
```

`BUSCAR` recorre la lista desde `BASE` y suma a `VISITAS` cada bloque que mira:

- ***first-fit***: devuelve el primer bloque libre con `tamaño ≥ n`.
- ***best-fit***: devuelve el bloque libre más pequeño con `tamaño ≥ n`. Con un ajuste exacto se
  detiene; en un empate gana el de menor dirección.

Poner el payload en cero no aparece en el plan, pero tiene dos razones: un `new` con un campo `ref`
debe dar `null`, y el GC conservador no debe ver punteros viejos en un bloque reutilizado.

### 5.3 `RT_FREE(ptr, línea)`

```
si ptr = 0: RT_ERROR(3, línea)
si BASE = 0 o ptr mod 8 ≠ 0 o ptr − 24 < BASE: RT_ERROR(6, línea)
para cada bloque b desde BASE (por sig_hdr):
    si b = ptr − 24:
        si b libre: RT_ERROR(4, línea)
        N_FREE++ ; BYTES_OCUPADOS −= b.tamaño ; LIBERAR_BLOQUE(b) ; volver
    si ptr − 24 cae dentro de b:
        RT_ERROR(4 si b está libre — fue liberado y se fusionó — si no 6, línea)
RT_ERROR(6, línea)                              // más allá del último bloque
```

Validar recorriendo la lista cuesta O(número de bloques). A cambio, la doble liberación se
reconoce incluso cuando el bloque ya se fusionó con un vecino, porque entonces su cabecera cae
dentro de un hueco libre. Un puntero arbitrario tampoco puede corromper las etiquetas, porque se
rechaza antes de escribir nada. Con montículos de 16–64 KiB el recorrido es corto.

### 5.4 `RT_HEAP_LIBERAR_BLOQUE(hdr)`: fusión inmediata

```
hdr.flags ← liberado ; pie ← hdr.tamaño
si hdr.sig ≠ 0 y hdr.sig libre:                         // hacia adelante
    hdr.tamaño ← hdr.tamaño + 32 + sig.tamaño ; hdr.sig ← sig.sig ; pie ; N_FUSIONES++
si hdr ≠ BASE y pie(hdr − 8) libre:                     // hacia atrás, O(1) por el pie
    ant ← hdr − 32 − tamaño_ant
    ant.tamaño ← tamaño_ant + 32 + hdr.tamaño ; ant.sig ← hdr.sig ; pie ; N_FUSIONES++
    hdr ← ant
devolver hdr
```

La invariante resultante es que **nunca hay dos bloques libres vecinos**. Es la operación que debe
usar el barrido del GC: libera y fusiona sin pasar por la validación de `RT_FREE`.

### 5.5 `RT_CHECK_STACK(sp, línea)`

Cada prólogo la llama (Integrante 3). Primero el choque: si `sp ≤ TOPE`, error 2. Luego la recursión:
si `sp < LIMITE_PILA`, error 1. Sin montículo, `TOPE` es 0 y solo actúa el límite. El límite por
omisión es una pila de 64 KiB (`0xEFFF0000`). Con ~38 000 instrucciones/s, una recursión infinita se
detiene en ~1,6 s de emulación y no tras recorrer los 768 MiB de la región de pila. Cuesta unas 20
instrucciones por llamada, contando las 3 que emite el llamador.

> **Para el escenario 4 (Integrante 7):** el montículo es la `.bss HEAP`, cerca de `0x0020xxxx`, y
> la pila empieza en `0xF0000000`. Los separan ~3,7 GB, así que un programa real agota los 64 KiB de
> pila (error 1) mucho antes de tocar el `TOPE`. Un choque «natural» no se alcanza en un tiempo de
> emulación razonable. Para mostrarlo en vivo hay que acercar los dos extremos antes de ejecutar.
> Por ejemplo, desde la GUI se escribe en `RT_HEAP_ESTADO + 88` (`LIMITE_PILA`) el valor 1, que
> desactiva el límite, y en `RT_HEAP_ESTADO + 24` (`TOPE`) una dirección unos KiB por debajo de
> `0xF0000000`, como si el montículo hubiera crecido hasta ahí. `RT_HEAP_INIT` reescribe el `TOPE`,
> así que este paso va después de la inicialización. Las pruebas comprueban el choque llamando a
> `RT_CHECK_STACK` con un SP ≤ `TOPE`.

---

## 6. Trazas *first-fit* vs *best-fit* (escenario 2)

Montículo de 4096 B, medido en el emulador (`tests/test_rt_heap.py::TestPoliticas`). Notación:
`+desplazamiento:tamaño_util`, con `*` para ocupado.

| Paso | *first-fit* | *best-fit* |
| :--- | :--- | :--- |
| `A=new 64, s1=new 8, C=new 32, s2=new 8` | `+0:64* \| +96:8* \| +136:32* \| +200:8* \| +240:3824` | igual |
| `delete A; delete C` | `+0:64 \| +96:8* \| +136:32 \| +200:8* \| +240:3824` | igual |
| `x = new 24` | `+0:24* \| +56:8 \| +96:8* \| +136:32 \| +200:8* \| +240:3824` | `+0:64 \| +96:8* \| +136:32* \| +200:8* \| +240:3824` |
| `x` | `+24` (hueco de A) | `+160` (hueco de C) |
| `VISITAS` acumuladas | 11 | 15 |

- ***first-fit*** toma el primer hueco (64 B) y lo parte: el sobrante de 40 B se convierte en un
  bloque con 8 B útiles, un **fragmento** que casi nunca se podrá reutilizar.
- ***best-fit*** recorre toda la lista (más visitas) y toma el hueco de 32 B. El sobrante de 8 B no
  alcanza para un bloque, así que lo entrega entero. El hueco grande de 64 B queda intacto.

El mismo programa en SPL (`TestProgramasSPL::test_fragmentacion_coincide_con_el_modelo`) da estas
mismas listas con el compilador completo.

### Coste medido por operación (instrucciones, con la secuencia de llamada)

| Operación | Instrucciones |
| :--- | ---: |
| `RT_ALLOC` de 16 B en montículo vacío | ~120 |
| `RT_ALLOC` de 64 B (incluye poner en cero 8 palabras) | ~150 |
| `RT_ALLOC` con 10 bloques ocupados delante (*first-fit* / *best-fit*) | ~230 / ~240 |
| `RT_FREE` del único bloque, con fusión | ~85 |
| `RT_FREE` del bloque n.º 10 (recorre 9) | ~185 |
| `RT_CHECK_STACK` | ~20 |

---

## 7. Integración con los demás integrantes

```
CompiladorSPL ──► generar_programa_completo(verificar_pila = runtime_disponible_define("RT_CHECK_STACK"))
             └──► ensamblar_programa_completo
                    ├─ programa      (SPL_INICIO: LA R1, HEAP · R2 tam · R3 política · CALL RT_HEAP_INIT)
                    ├─ fpu           (si hay float)
                    ├─ rt_heap  ◄── enigma64.runtime.modulo_rt_heap()      (Integrante 5)
                    ├─ rt_gc    ◄── enigma64.runtime.modulo_rt_gc()        (Integrante 6 / nulo)
                    └─ rt_errores ◄─ spl.compilador.rt_errores             (Integrante 4)
```

- **Integrante 4.** `cargar_modulos_runtime_disponibles()` ya buscaba las fábricas `modulo_rt_heap`
  y `modulo_rt_gc` en `enigma64.runtime`, así que no hizo falta tocar el generador. Hubo un solo
  ajuste en `compilador.py`. Antes, `RT_CHECK_STACK` se activaba mirando el runtime en disco aunque
  se inyectaran módulos (`modulos_runtime_extra`). Esos módulos reemplazan al runtime al enlazar, así
  que un sustituto de pruebas sin `RT_CHECK_STACK` dejaba la llamada sin resolver. Ahora la decisión
  sigue la misma regla que el enlace.
- **Integrante 3.** Al existir `RT_CHECK_STACK`, `CompiladorSPL` la activa en **todo** programa, como
  pedía su prueba `test_activa_si_y_solo_si_el_compilador_enlaza_quien_la_define`. Todo programa con
  funciones enlaza ahora `rt_heap`, `rt_gc` y `rt_errores`.
- **Integrante 6.** Mientras no exista `enigma64/runtime/rt_gc.asm`, `modulo_rt_gc()` entrega un
  **recolector nulo** (`RT_GC_COLLECT: ADD R5, R0, R0 · RET`). Cuando lo agregue, se enlaza sin
  cambiar nada más. Contrato desde el lado del administrador:
  - `RT_ALLOC` lo llama con R1 = SP y R2 = BP, después de guardar sus propios registros. Puede usar
    R1..R5, pero debe conservar SP, BP y la pila.
  - Para liberar un bloque blanco en el barrido, llamar a `RT_HEAP_LIBERAR_BLOQUE(R1 = hdr)`. Ya
    fusiona y devuelve en R5 la cabecera del bloque resultante; el barrido debe continuar desde
    `R5.sig`. Si quiere mantener `BYTES_OCUPADOS` exacto, resta el tamaño antes de liberar.
  - Los colores van en los bits 1–2 de `flags`. `RT_ALLOC` deja todo bloque nuevo en blanco y el
    administrador solo mira el bit 0.
  - La prueba `test_si_el_recolector_libera_espacio_la_reserva_tiene_exito` muestra un recolector
    de juguete que usa este contrato.
- **Integrante 7.** Para el panel RTE: `leer_estado_heap` y `leer_bloques_heap` dan la lista de
  bloques con `ocupado`, `nombre_color` (blanco/gris/negro) y las métricas. Los listados del
  ensamblador de la GUI (`servicio.py`) ya incluyen los tres módulos del runtime.

---

## 8. Ajustes a pruebas existentes

Con el runtime presente cambian algunas suposiciones de pruebas anteriores, que daban por hecho que
ningún módulo define `RT_CHECK_STACK`. Se ajustaron sin cambiar lo que verifican:

| Prueba | Ajuste |
| :--- | :--- |
| `test_generador_pila_rte.py` (Int. 3) | Las pruebas de forma del prólogo quitan primero el trío `ADD R1, SP, R0 · ADDI R2 · CALL RT_CHECK_STACK`; la profundidad máxima de pila suma los 24 B que usa la verificación; «por omisión no se emite» pasa a comprobar el valor por omisión del generador |
| `test_compilador_fachada_cli.py` | El mapa de enlace incluye `rt_heap`, `rt_gc`, `rt_errores` y `RT_HEAP_ESTADO`; el volcado de RAM muestra el tramo del programa y resume el runtime |
| `test_pipeline_integracion.py` | Tras el módulo `programa` vienen los tres del runtime |
| `tests/ui/test_interfaz_spl.py` | El listado de la FPU sigue siendo el segundo; después van los del runtime |

---

## 9. Pruebas (`tests/test_rt_heap.py`, 67 casos)

| Grupo | Qué comprueba |
| :--- | :--- |
| `TestContrato` | Códigos de error y políticas iguales a los del compilador; exportaciones e importaciones del módulo; descubrimiento automático; recolector nulo |
| `TestInicializacion` | Bloque único con pie, truncado a 8, métricas en cero, montículo diminuto y reserva sin inicializar ⇒ memoria agotada |
| `TestReserva` | `ptr = base + 24`, redondeo, contigüidad, división y no división, payload en cero al reutilizar, `TOPE` y pico, conservación de R1..R4, SP y BP |
| `TestLiberacionYFusion` | Fusión hacia adelante, hacia atrás, en ambos sentidos y liberación en desorden |
| `TestPoliticas` | *First-fit* vs *best-fit*, ajuste exacto, igualdad con el modelo y más visitas en *best-fit* |
| `TestErrores` | Nulo, doble liberación (también tras una fusión), desalineado, interior de bloque, fuera del montículo, memoria agotada tras el GC y GC que libera espacio, todo con la línea por MMIO |
| `TestVerificacionDePila` | Pila normal, choque en el `TOPE`, recursión bajo el límite, el límite exacto y sin montículo |
| `test_secuencia_aleatoria_igual_al_modelo` | 6 secuencias aleatorias (3 semillas × 2 políticas): la CPU coincide con `ModeloMonticulo` en cada puntero, cada bloque y cada métrica |
| `TestProgramasSPL` | Programas SPL v3 completos con el runtime real: lista enlazada de 10 nodos (suma 55, montículo devuelto a un solo bloque), fragmentación igual al modelo, doble `delete`, `delete null`, memoria agotada, recursión infinita con su línea y recursión finita sin cambios en ambos modos de acceso |

Suite completa tras el cambio: **2332 pruebas pasan, 0 fallan** (2265 anteriores + 67 nuevas).

```bash
python -m pytest tests/test_rt_heap.py -q
python -m pytest -q
```
