# Informe Integrante 7 — Visualización del Entorno de Ejecución (GUI Noctua), Escenarios de Prueba E2E y Manual de Usuario

**Proyecto Final:** Entorno de Ejecución (RTE) para el Compilador SPL v3 sobre Enigma-64 (Noctua Systems)  
**Autor:** Alejandro Argüello Muñoz (Integrante 7)  
**Rama:** `feat/rte-gui-pruebas`  
**Asignatura:** Lenguajes de Programación (LP02) — Universidad Nacional de Colombia

---

## 1. Título y Resumen del Proyecto (≤ 250 palabras)

**Título:** *Entorno de Ejecución (RTE) para SPL v3 sobre el Computador Enigma-64: Funciones Anidadas, Montículo Dinámico, Recolección de Basura Tricolor e Inspección Visual.*

**Resumen:**  
Este proyecto extiende el Sistema de Procesamiento del Lenguaje (SPL) del computador emulado Enigma-64 (arquitectura Von Neumann de 64 bits, Big-Endian) para incorporar un Entorno de Ejecución (RTE) completo de tercera versión (SPL v3). Sobre el compilador y la máquina virtual construidos previamente, se añadieron funciones anidadas con ámbito léxico estático —implementadas mediante dos mecanismos configurables: enlaces de acceso en `[BP+16]` y tabla `DISPLAY` en memoria estática—, estructuras autorreferenciadas (`struct` y punteros tipados `ref T`), asignación dinámica en el montículo (`new`/`delete`) con etiquetas de frontera, coalescencia inmediata y políticas `first-fit` y `best-fit`, recolección de basura conservadora de marcar-y-barrer tricolor (`blanco`, `gris`, `negro`) ejecutada tanto explícitamente (`gc()`) como automáticamente ante agotamiento de memoria, y detección en tiempo de ejecución de cinco fallos críticos (puntero nulo, doble liberación, recursión infinita, memoria agotada y choque pila-montículo) reportados con número de línea fuente por el puerto de pantalla MMIO (`0xFF001010`). Adicionalmente, se integró una nueva pestaña de inspección visual en la interfaz gráfica Noctua (`6 · Entorno de Ejecucion`) que exhibe los marcos de pila, la tabla `DISPLAY`, el mapa tricolor del montículo y la consola MMIO, validando el sistema mediante cuatro escenarios experimentales y pruebas de regresión sobre los cinco programas del Taller # 02.

*(198 palabras)*

---

## 2. Manual de Usuario — CLI y GUI Noctua

### 2.1 Ejecución por Línea de Comandos (CLI)

#### A. Compilador SPL directo (`python -m spl.compilador`)
```bash
# Compilar y ejecutar un programa SPL v3 con opciones del RTE
python -m spl.compilador programa.spl --ejecutar --sin-asm \
    --modo-acceso enlaces \
    --politica-heap first-fit \
    --tam-heap 16384

# Cambiar a tabla DISPLAY y política best-fit con montículo de 32 KiB
python -m spl.compilador programa.spl --ejecutar --sin-asm \
    --modo-acceso display \
    --politica-heap best-fit \
    --tam-heap 32768
```

| Opción | Valores permitidos | Defecto | Descripción |
| :--- | :--- | :--- | :--- |
| `--modo-acceso` | `enlaces`, `display` | `enlaces` | Mecanismo de acceso a variables no locales en funciones anidadas. |
| `--politica-heap` | `first-fit`, `best-fit` | `first-fit` | Estrategia de búsqueda de bloques libres en `RT_ALLOC`. |
| `--tam-heap` | `16384..65536` (múltiplo de 8) | `16384` | Tamaño en bytes de la región `.bss` reservada para el montículo dinámico. |
| `--ejecutar` | bandera | `False` | Carga la imagen enlazada en RAM, ejecuta hasta `HLT` y muestra `R5` y la salida MMIO. |
| `--paso-a-paso` | bandera | `False` | Imprime la traza instrucción por instrucción (`PC`, `ZNCV`, `R1..R5`, `SP`, `BP`). |

#### B. Orquestador del Pipeline (`python -m spl`)
```bash
# Ejecutar los 4 escenarios del Proyecto Final RTE
python -m spl --rte todos

# Ejecutar un escenario puntual (1..4) con opciones RTE y macros del preprocesador
python -m spl --rte 1 --modo-acceso display
python -m spl --rte 2 --politica-heap best-fit
python -m spl --rte 3
python -m spl --rte 4 -D ERR_DOUBLE_FREE=1
python -m spl --rte 4 -D ERR_RECURSION=1
python -m spl --rte 4 -D ERR_OOM=1

# Regresión: ejecutar los 5 programas del Taller # 02
python -m spl --taller02 todos
```

### 2.2 Uso de la Interfaz Gráfica Noctua (`python -m enigma64.ui`)

La ventana principal (`VentanaEnigma`) conserva intactas las cinco pestañas de la cadena de traducción (`1 · Codigo fuente` a `5 · Enlazador-Cargador`) e incorpora una sexta pestaña dedicada al proyecto:

- **`6 · Entorno de Ejecucion` (`VistaRTE`)**:
  1. **Barra de configuración RTE:** permite elegir cualquiera de los 4 escenarios de `spl/compilador/programas_proyecto/`, configurar `Acceso` (`enlaces` / `display`), `Monticulo` (`first-fit` / `best-fit`) y `Tamano (B)` (`16384`, `32768`, `65536`), y disparar la compilación + ejecución con el botón **Compilar y ejecutar RTE**.
  2. **Subpestaña `Pila y enlaces`:** muestra `SP`, `BP`, `SP mínimo`, los registros de activación inspeccionados (`BP`, enlace de control `[BP+0]`, dirección de retorno `[BP+8]`, enlace de acceso `[BP+16]`) y los niveles activos de la tabla `DISPLAY`.
  3. **Subpestaña `Monticulo y GC tricolor`:** dibuja una barra proporcional del montículo diferenciando visualmente bloques **libres**, **blancos**, **grises** y **negros**, acompañada de la tabla detallada de bloques (`Cabecera`, `Payload`, `Tamano`, `Estado`, `Color GC`, `Liberado`, `Pie`) y la verificación de invariantes.
  4. **Subpestaña `Consola MMIO (0xFF001010)`:** presenta los mensajes emitidos por `RT_ERROR` (o cualquier escritura al puerto MMIO de pantalla) incluyendo el número de línea fuente exacto.

---

## 3. Documentación de los 4 Escenarios de Prueba y Análisis de Resultados

Todos los programas viven en `spl/compilador/programas_proyecto/` y se validan automáticamente en `tests/test_spl/test_proyecto_rte_e2e.py`.

### Escenario 1 — Quicksort Anidado (`esc1_quicksort_anidado.spl`)
Implementa la jerarquía de anidamiento clásico de Aho, Lam, Sethi y Ullman (Fig. 7.11 d): `sort(a, n)` contiene a `exchange(i, j)` y `quicksort(m, n_qs)`, y `quicksort` contiene a `partition(y, z)`. El vector `a[1..9] = {2, 3, 7, 6, 9, 8, 5, 1, 4}` se ordena in-situ accediendo a `a` y `pivote` desde profundidades 2 y 3, devolviendo `ok * 100 + a[1] * 10 + a[9] = 119`.

| Modo de acceso | Retorno (`R5`) | Instrucciones ejecutadas | Ciclos de reloj | Símbolo `DISPLAY` | Salida MMIO |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `enlaces` | `119` | `2 787` | `13 935` | No | *(vacía)* |
| `display` | `119` | `3 295` | `16 475` | Sí | *(vacía)* |

**Análisis:** Ambos modos producen exactamente el mismo resultado (`119`), confirmando equivalencia semántica. En este escenario particular, `enlaces` requiere 508 instrucciones menos que `display` (2 787 vs 3 295): como la profundidad máxima es baja (3 niveles) y `exchange(k, j)` se invoca con alta frecuencia dentro del ciclo de `partition`, el costo fijo de guardar y restaurar `DISPLAY[d]` en cada prólogo/epílogo supera el costo de recorrer 1 o 2 saltos por `[BP+16]`. Esto coincide con el compromiso clásico descrito en Aho §7.3.6.

### Escenario 2 — Fragmentación del Montículo (`esc2_fragmentacion_fit.spl`)
Reserva bloques alternados `A(128 B)`, `B(32 B)`, `C(64 B)`, `D(32 B)`, `E(128 B)`, libera `A` y `C` (sin posibilidad de fusión al quedar `B`, `D` y `E` vivos), y luego solicita `F(64 B)` y `G(128 B)`. Retorna `F->d[0] + G->d[0] + B->d[0] + D->d[0] + E->d[0] = 410`.

| Política | Retorno (`R5`) | Instrucciones | Bloques totales | Huecos intermedios | Cola libre final | Invariantes |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `first-fit` | `410` | `1 834` | `8` | `2` (`32 B` y `64 B`) | `15 648 B` | `OK` |
| `best-fit` | `410` | `1 801` | `6` | `0` | `15 808 B` | `OK` |

**Análisis:** Bajo `first-fit`, `F(64 B)` divide el primer hueco disponible (`A`, de 128 B) dejando un fragmento libre de 32 B y otro de 64 B (`C`), obligando a `G(128 B)` a expandirse sobre la cola del montículo. Bajo `best-fit`, `F(64 B)` encaja exactamente en `C(64 B)` y `G(128 B)` reutiliza `A(128 B)` sin fragmentación interna ni expansión adicional (+160 B preservados en la cola libre).

### Escenario 3 — Basura con Ciclos y GC Tricolor (`esc3_basura_ciclos_gc.spl`)
Reserva un nodo `raiz` vivo (`dato = 42`), invoca `crear_ciclo()` para construir la lista circular `A -> B -> C -> A`, limpia registros temporales y dispara `gc()` (`RT_GC_COLLECT`). También se prueba el disparo automático del GC cuando un `new` encuentra el montículo lleno de basura cíclica.

- **Resultado:** `R5 = 42`, `2 252` instrucciones (`11 260` ciclos), `pico_ocupado = 64 B` (4 nodos × 16 B), `bytes_ocupados = 16 B` tras la recolección, `n_fusiones = 3`, `RTG_META+64 = 3` bloques reclamados (`48 B` útiles), estado tricolor final `{blanco: 0, gris: 0, negro: 1, libre: 1}`, invariantes del montículo `OK`, y concordancia exacta con `enigma64/runtime/modelo_gc.py`.

### Escenario 4 — Los 5 Errores en Tiempo de Ejecución por MMIO (`esc4_errores_runtime.spl`)
Verifica que los 5 errores críticos se interceptan en runtime y emiten el diagnóstico con número de línea por el puerto MMIO `0xFF001010` antes de detener la CPU en `HLT`:

| Caso | Cómo se dispara | Salida exacta capturada en MMIO (`0xFF001010`) |
| :--- | :--- | :--- |
| Puntero nulo | `python -m spl --rte 4` (`delete null`) | `ERROR[L24]: puntero nulo` |
| Doble liberación | `python -m spl --rte 4 -D ERR_DOUBLE_FREE=1` | `ERROR[L26]: doble liberacion` |
| Recursión infinita | `python -m spl --rte 4 -D ERR_RECURSION=1` | `ERROR[L21]: recursion infinita` |
| Memoria agotada (OOM) | `python -m spl --rte 4 -D ERR_OOM=1` | `ERROR[L24]: memoria agotada` |
| Choque pila-montículo | `RT_CHECK_STACK` con `SP <= tope` (`test_proyecto_rte_e2e.py`) | `ERROR[L14]: choque pila-monticulo` |

---

## 4. Integración y Regresión

- **Conexión MMIO en `CompiladorSPL.ejecutar()`:** se conectó `Perifericos` a la instancia de `CPU` y se expuso `ResultadoEjecucion.salida_mmio`, permitiendo que tanto la CLI, el orquestador (`spl/pipeline.py`) como la GUI capturen la pantalla MMIO de manera uniforme.
- **Regresión Taller # 02:** los 5 programas (`prog1_euclides.spl` .. `prog5_tda_registros.spl`) ejecutan sin fallos ni salidas de error MMIO con la pila inicializada en `0xF0000000`.
- **Conservación de la GUI Noctua:** las 5 pestañas existentes y todas las pruebas de `tests/ui/test_interfaz_spl.py` (incluida la prohibición de serialización binaria en `servicio.py`) pasan sin modificaciones destructivas.
