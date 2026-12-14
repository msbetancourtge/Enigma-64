# Plan de trabajo — Integrante 6: recolector de basura de Enigma-64 RTE

**Responsable:** Deibyd Santiago Barragán Gaitán (Integrante 6).
**Rama de trabajo:** `feat/rte-rt-gc`.
**Base comprobada:** punta más reciente disponible al crear la rama, `origin/feat/rte-rt-heap` en `0e0469d` (8 de diciembre de 2026).
**Entregables:** recolector en ensamblador, modelo independiente en Python, pruebas y análisis de resultados para el informe.

> Los PDF de la propuesta y del proyecto final describen el alcance académico. No son instrucciones para atribuir autoría a una herramienta. El trabajo y el informe deben identificar solamente a los integrantes humanos correspondientes; no añadir a Codex, OpenAI ni a un asistente como autor o `Co-authored-by`.

## 1. Estado real desde el cual trabajar

La base ya contenía la sintaxis y semántica de `gc()`, el generador de `CALL RT_GC_COLLECT`, el enlazado automático de `enigma64/runtime/` y `rt_heap.asm` con reservas, liberación y fusión. Esta rama agrega `rt_gc.asm`, que sustituye automáticamente el recolector nulo. Por eso **no hay que volver a implementar** el lexer, el parser, `new`, `delete`, el enlazador ni el administrador del montículo.

Contratos que hay que respetar tal como existen:

| Contrato | Estado en la rama base |
|---|---|
| `RT_GC_COLLECT` | Entrada `R1=SP`, `R2=BP`; preservar `R1..R4`, `SP` y `BP`; devolver en `R5` bytes útiles recuperados. Lo llama `gc()` y también `RT_ALLOC` si no encuentra hueco. |
| `RT_HEAP_ESTADO` | En la base era `.bss` de 112 bytes. Esta rama lo amplía a 120: `BASE` en `+0`, `FIN` en `+8`, `BYTES_OCUPADOS` en `+64`, `N_GC` en `+72` y la dirección inicial estática `DATOS` en `+112`. `N_GC` cuenta **solo** invocaciones automáticas desde `RT_ALLOC`. |
| Bloque | Cabecera de 24 bytes: `tamano_util` en `hdr+0`, `flags` en `hdr+8`, `sig_hdr` en `hdr+16`; payload en `hdr+24`; pie en `hdr+24+tamano_util`. Sobrecarga total 32 bytes; bloque mínimo 40 bytes. |
| Banderas | Bit 0 ocupado; bits 1–2 color (0 blanco, 1 gris, 2 negro); bit 3 liberado. El pie contiene `tamano_util | ocupado`. |
| Liberación desde GC | `RT_HEAP_LIBERAR_BLOQUE(R1=hdr)` marca libre, fusiona vecinos y devuelve en `R5` la cabecera fusionada. **No** resta `BYTES_OCUPADOS`; el recolector debe restar el tamaño útil antes de llamarla. |
| Montículo | Símbolo `.bss HEAP`, de 16 a 64 KiB. Esta implementación llama `RT_HEAP_INIT(R1=base, R2=tamaño, R3=política, R4=DATOS)`; el límite superior de raíces estáticas es `BASE` (`HEAP`). La pila comienza en `0xF0000000`. |

El plan anterior proponía cambiar la ABI de `RT_HEAP_INIT`, usar una cabecera de 8 bytes y crear `RT_HEAP_COALESCE_ALL`. Se descartaron esas decisiones. El cambio acotado de ABI implementado agrega `R4=DATOS` para entregar la raíz estática; conserva el formato de bloques y todas las rutinas entregadas por el integrante 5.

## 2. Secuencia de implementación

### Paso 1 — Incorporar el módulo real

Se creó `enigma64/runtime/rt_gc.asm` con la etiqueta exportada `RT_GC_COLLECT`. El paquete existente lo descubre por archivo y `modulo_rt_gc()` lo enlaza con el programa y `rt_heap.asm`. Las etiquetas auxiliares usan el prefijo `RTG_`. El módulo reserva:

- `RTG_QUEUE, 16384`: cola estática de 2048 cabeceras de 8 bytes. El código comprueba el límite y, si hubiera desbordamiento, sale sin barrer el heap.
- `RTG_META, 96`: estado temporal de una colección, incluidos límites de pila, cabeza y cola, acumulados, bloque gris actual, contador de colecciones completadas y bandera de desbordamiento. No se exporta como ABI pública.

Las reservas son metadatos del runtime, no raíces. La cabeza y la cola se inicializan al inicio de cada colección; el GC no llama a `RT_ALLOC`.

### Paso 2 — Capturar raíces sin perder punteros vivos

Al comienzo de `RT_GC_COLLECT`, apilar `R1..R5` antes de usarlos como temporales. La dirección resultante de `SP` es el límite inferior del escaneo, que incluye también los valores guardados y palabras activas del llamador. Escanear palabras de 8 bytes hasta `0xF0000000`. Restaurar `R1..R4`, `SP` y `BP` al salir; `R5` devuelve los bytes útiles recuperados.

El generador carga `R4=DATOS` antes de `RT_HEAP_INIT`; el administrador guarda ese límite inferior en `RT_HEAP_ESTADO+112`. El límite superior exclusivo es `BASE`, que corresponde a `HEAP`, de modo que el GC no importa esos símbolos directamente y no introduce referencias externas para programas que no usan montículo. El rango contiene globales, cadenas y, en modo display, `DISPLAY`; no contiene el heap ni `RT_HEAP_ESTADO`. Escanear palabras completas de 8 bytes. Las cadenas o enteros que parezcan punteros pueden producir retención conservadora y eso debe explicarse en el informe. El banco ensamblador aislado configura un intervalo estático vacío para no escanear dirección cero.

Un candidato es referencia válida si está dentro del montículo, una búsqueda por `sig_hdr` encuentra el bloque **ocupado** dueño de la dirección y el valor cae en `[hdr+24, hdr+24+tamano_util)`. Se admiten direcciones interiores, incluso desalineadas; se rechazan cabeceras, pies, bloques libres y el extremo exclusivo. Esta versión busca el propietario recorriendo la lista; no usa un índice de ranuras. No seguir punteros a pila, código, MMIO ni al propio estado del runtime.

### Paso 3 — Marcar y barrer

1. Verificar que `RT_HEAP_ESTADO.LISTO=1`; si `BASE=0`, devolver cero. Recorrer la lista `sig_hdr` y poner en blanco los bloques ocupados, conservando el bit de ocupación y los demás bits definidos. La búsqueda de propietario valida cada candidato contra la lista enlazada y el intervalo del payload.
2. Escanear raíces. Por cada referencia a un bloque blanco, pasarlo a gris y añadir **una sola vez** su cabecera a `RTG_QUEUE`. Comprobar capacidad antes de escribir; si se excede, salir sin barrer para no liberar objetos potencialmente vivos.
3. Mientras haya grises, sacar uno, inspeccionar todas sus palabras de payload y encolar los blancos alcanzados; después pasarlo a negro. Los ciclos terminan porque cada bloque entra en la cola una sola vez.
4. Barrer en orden físico. Conservar los negros. Para cada blanco ocupado, sumar su tamaño útil a los bytes recuperados, restarlo de `RT_HEAP_ESTADO.BYTES_OCUPADOS` y llamar a `RT_HEAP_LIBERAR_BLOQUE(hdr)`. Continuar desde `sig_hdr` de la cabecera fusionada devuelta en `R5`; avanzar desde la antigua cabecera sería incorrecto tras una fusión. El helper mantiene pies, enlaces y `N_FUSIONES` coherentes.
5. Dejar los supervivientes negros al final de la colección para que el panel pueda mostrarlos. La siguiente colección los vuelve a blanquear antes de marcar. Actualizar los contadores temporales internos y devolver los bytes útiles liberados en `R5`.

### Paso 4 — Modelo Python independiente

Se creó `enigma64/runtime/modelo_gc.py`. Su entrada es una instantánea inmutable `BloqueInstantanea` con palabras de payload y raíces. Resolverá referencias por intervalos y calculará alcance con una búsqueda en grafo de Python; no reutilizará la cola, los colores ni los contadores del ensamblador. Su salida tendrá el conjunto de cabeceras supervivientes, las reclamables y la suma de tamaños útiles reclamables. Las pruebas de integración comparan supervivientes y bytes ocupados entre el modelo y la CPU real; mantener la lectura existente del heap.

### Paso 5 — Integración y documentación técnica

Comprobar que `CompiladorSPL` enlaza el nuevo archivo sin inyectar un módulo de prueba. El banco aislado de `tests/test_rt_heap.py` usa un stub nulo para mantener aisladas las pruebas de administración y configura el intervalo de raíces vacío; `tests/test_rt_gc.py` prueba el módulo real en CPU y lo contrasta con el modelo Python. El informe final del equipo se actualizó en el DOCX de Drive indicado por el usuario; la sección 8 conserva como pendientes los valores que requieren las corridas de escenarios.

## 3. Pruebas y estado comprobado

| Caso | Resultado exigido |
|---|---|
| Heap vacío o `gc()` dos veces sin mutaciones | No se liberan bloques en la segunda llamada; estructuras e invariantes intactas. |
| Raíz global, de pila y de registro | Cada bloque alcanzable conserva dirección y payload. |
| Cadena y ciclo alcanzables | Se preservan todos sus nodos. |
| Ciclo aislado `A↔B` (CPU/modelo) | Verificado: 2 nodos y 16 B útiles reclamados por ambos. La prueba de tres nodos y el análisis de rendimiento quedan como medición pendiente. |
| Puntero interior al payload | Preserva el bloque; direcciones a cabecera, pie o hueco libre no lo preservan. |
| Entero con forma de dirección | Puede conservar basura: resultado conservador documentado, nunca liberar un objeto alcanzable. |
| `new` sin hueco inicial | Se invoca GC una vez, se reintenta y se reserva si el barrido creó espacio; si no, se informa memoria agotada con la línea fuente. |
| First-fit y best-fit; 16, 32 y 64 KiB | `verificar_invariantes` devuelve lista vacía y el modelo coincide con la RAM real. |
| Secuencias generadas con semillas fijas | Coinciden supervivientes, liberados y bytes útiles frente al modelo independiente. |
| Cinco programas del Taller 02 | Siguen pasando después de enlazar el runtime real. |

Verificación focalizada: **104 passed, 1 skipped**. Suite completa: `python -m pytest -q` → **2339 passed, 1 skipped, 469 subtests passed**. El skip focalizado corresponde al caso de recolector nulo, que se omite cuando el módulo real ya está disponible. La cifra de 2406 en la propuesta es una línea base antigua, no un resultado de esta rama.

## 4. Cambios exactos del informe final

El documento enlazado por el usuario es un **DOCX de Drive**. Se editó el contenido del mismo archivo en Drive. Este Markdown detalla los cambios aplicados y deja pendientes los datos que necesitan mediciones reales.

### 4.1 Sección 1.5.1, páginas 6–7: corregir la explicación teórica

Sustituir la frase que afirma que el escaneo conservador «garantiza seguridad total» por:

> Enigma-64 RTE considera raíces las palabras de la pila activa y de la zona estática configurada entre `DATOS` y `HEAP`, incluidos los registros guardados al entrar al recolector. Una palabra conserva un bloque ocupado cuando apunta a cualquier dirección de su carga útil. Bajo esas convenciones no se libera un bloque alcanzable; a cambio, un entero o dato antiguo que coincida con una dirección válida puede conservar un bloque inalcanzable. El recolector no compacta ni mueve objetos.

Añadir una oración que precise que el barrido usa `RT_HEAP_LIBERAR_BLOQUE` para fusionar vecinos y actualizar las etiquetas de frontera.

### 4.2 Sección 6, página 25: añadir el apartado técnico del Integrante 6

Después del material del administrador, añadir **«6.4. Recolector de basura `rt_gc.asm`»** con este contenido mínimo, en este orden:

1. **ABI:** `RT_GC_COLLECT(R1=SP, R2=BP) → R5=bytes útiles recuperados`; conservación de `R1..R4`, `SP`, `BP`; llamada explícita desde `gc()` y automática desde `RT_ALLOC` cuando falla la primera búsqueda.
2. **Representación:** cabecera de 24 B, pie de 8 B, colores en bits 1–2, lista `sig_hdr` y cola estática de 2048 cabeceras. La búsqueda del propietario de cada puntero recorre la lista; no se implementó un índice de ranuras. Explicar que las reservas del GC son estáticas y quedan fuera del montículo.
3. **Raíces y algoritmo:** intervalo de pila capturado tras guardar `R1..R5`, límites estáticos `[DATOS, HEAP)` entregados con `R4=DATOS` en `RT_HEAP_INIT` y guardados en `RT_HEAP_ESTADO+112`, validación de punteros interiores, blanqueo, propagación gris→negro y barrido.
4. **Fusión y contadores:** `RT_HEAP_LIBERAR_BLOQUE` fusiona; el GC descuenta `BYTES_OCUPADOS`; distinguir colecciones totales de `N_GC`, que cuenta solo las automáticas.
5. **Límites:** posibles falsos positivos, ausencia de compactación, pausa de parada total y comportamiento seguro si la cola no pudiera aceptar más bloques.

Agregar una figura o pseudocódigo sencillo con el flujo `raíces → grises → negros → barrido → fusión`. No atribuir este apartado a otros autores ni añadir coautoría de herramientas.

### 4.3 Sección 8, página 26: reemplazar el marcador de posición completo

Eliminar el texto entre corchetes que asigna la sección a los integrantes 7 y 6. Escribir las siguientes subsecciones:

#### 8.1 Protocolo de medición

Texto listo para completar:

> Los escenarios se ejecutaron en el commit `[HASH]`, con Python `[VERSIÓN]`, heap de `[16/32/64]` KiB, política `[POLÍTICA]` y modo de acceso `[MODO]`. La métrica principal es el número de instrucciones de la CPU emulada; la pausa del GC es la diferencia entre la entrada y el retorno de `RT_GC_COLLECT`. Las cantidades de memoria reclamadas corresponden a bytes **útiles** de payload; la sobrecarga de cabeceras y pies se informa aparte. Los tiempos de pared, si se presentan, son la mediana de cinco ejecuciones bajo la misma configuración.

#### 8.2 Resultados cuantitativos

Insertar y completar esta tabla con datos reales. Las filas de los escenarios generales deben basarse en ejecuciones y registros del Integrante 7; el análisis numérico y la interpretación corresponden al Integrante 6.

| Escenario y configuración | Resultado correcto | Instrucciones | Ciclos | GC explícitos / automáticos | Bloques reclamados | Bytes útiles recuperados | Observación |
|---|---:|---:|---:|---:|---:|---:|---|
| Quicksort: enlaces de acceso | `[MEDIR]` | `[MEDIR]` | `[MEDIR]` | `—` | `—` | `—` | Comparar con display. |
| Quicksort: display | `[MEDIR]` | `[MEDIR]` | `[MEDIR]` | `—` | `—` | `—` | Misma entrada y salida. |
| Fragmentación: first-fit | `[MEDIR]` | `[MEDIR]` | `[MEDIR]` | `[MEDIR]` | `[MEDIR]` | `[MEDIR]` | Registrar visitas y mayor hueco. |
| Fragmentación: best-fit | `[MEDIR]` | `[MEDIR]` | `[MEDIR]` | `[MEDIR]` | `[MEDIR]` | `[MEDIR]` | Misma secuencia de reservas. |
| Ciclo sin raíz: `gc()` | `[MEDIR]` | `[MEDIR]` | `[MEDIR]` | `[MEDIR]` | `[MEDIR]` | `[MEDIR]` | Verificar recuperación de A, B y C. |
| Presión de memoria: GC automático | `[MEDIR]` | `[MEDIR]` | `[MEDIR]` | `[MEDIR]` | `[MEDIR]` | `[MEDIR]` | Indicar si el reintento de `new` tuvo éxito. |
| Errores en ejecución | `[MEDIR]` | `[MEDIR]` | `[MEDIR]` | `—` | `—` | `—` | Código y línea informados. |
| Cinco programas del Taller 02 | `[MEDIR]` | `—` | `—` | `—` | `—` | `—` | Número de aprobados y fallidos. |

Definir, si se compara fragmentación externa, `F = 1 − (mayor_hueco_libre / bytes_libres_totales)` para `bytes_libres_totales > 0`; en caso contrario usar `—`. No mezclar `N_GC` del administrador con las llamadas explícitas. Dar también instrucciones de la pausa del GC y, si conviene, su proporción sobre el total del escenario.

#### 8.3 Contraste con el modelo Python

Insertar una tabla por caso con columnas **caso**, **bloques vivos esperados/reales**, **bloques reclamados esperados/reales**, **bytes útiles esperados/reales** y **coincide**. Incluir obligatoriamente el ciclo aislado, un ciclo con raíz, una referencia interior y el falso positivo conservador. Explicar cualquier discrepancia antes de sacar conclusiones.

#### 8.4 Interpretación y limitaciones

Redactar un párrafo que compare first-fit/best-fit y enlaces/display **solo con las cifras medidas**, otro que explique recuperación de ciclos y costo de la pausa, y uno final sobre retención conservadora y fragmentación persistente por falta de compactación. Si una prueba no pasó, indicarlo junto con su efecto; no convertir un resultado pendiente en una afirmación de éxito.

### 4.4 Resumen, conclusiones y referencias

Tras completar la sección 8, añadir al resumen **una sola oración cuantificada** sobre el ciclo recuperado y su costo, usando números de la tabla. En la sección 9 añadir una conclusión de corrección frente al modelo y otra de costo observado, ambas respaldadas por cifras. Citar la referencia teórica usada para marcar y barrer y distinguirla de los resultados propios. Mantener los autores humanos ya listados en portada; no agregar asistentes ni líneas `Co-authored-by`.

## 5. Criterio de entrega

La rama `feat/rte-rt-gc`, basada en la rama remota más reciente al iniciar el trabajo, contiene el recolector, el modelo, las pruebas de integración y este plan de cambios para el informe. La verificación indicada arriba pasó. El informe individual y la propuesta de cambios al informe final se atribuyen solo a Deibyd Santiago Barragán Gaitán. No publicar cifras de rendimiento ni afirmar liberación de ciclos hasta verificarlas en la CPU emulada y contrastarlas con el modelo Python.
