# Interfaz del SPL de Enigma-64 — Noctua Systems

Interfaz gráfica de la cadena del SPL, construida solo con la biblioteca estándar
de Python (`tkinter` / `ttk`). Muestra lo que produce cada etapa para un mismo
programa: del código fuente al código binario absoluto cargado en memoria.

```
Código fuente → Preprocesador → Compilador (léxico → sintáctico → semántico → generador)
              → Ensamblador (binario reubicable) → Enlazador-Cargador (binario absoluto) → CPU
```

Todo el código binario se muestra **en texto (0 y 1)**: la interfaz no escribe
ni lee archivos binarios.

---

## 1. Cómo se arranca

```bash
python main.py            # o: python -m enigma64.ui   /   python -m enigma64
```

La ventana abre con el primer programa del Taller 02 en el editor. `Compilar`
(o Ctrl+Enter) ejecuta toda la cadena y llena todas las pestañas.

---

## 2. Las pestañas

| Pestaña | Qué muestra |
|---|---|
| **1 · Código fuente** | Editor del programa. Se escribe aquí, se abre un `.spl` o se elige uno de los cinco programas del Taller 02. Debajo, los errores de cada etapa con su línea en el `.pre` y su origen en el fuente. |
| **2 · Preprocesador** | El `.pre` línea por línea, con el archivo y la línea del fuente de donde viene cada una; las macros definidas y los archivos incluidos. |
| **3 · Compilador** | **a. Léxico:** cada token con su lexema, categoría y la expresión regular (patrón) de la regla de `ply.lex` que lo produjo, más las tablas de símbolos `tablaID`, `tablaNum` y `tablaString`. **b. Sintáctico:** el árbol de sintaxis abstracta que entrega el parser LALR(1) de `ply.yacc`. **c. Semántico:** tabla de símbolos por ámbitos, layouts de TDA y direcciones relativas, y el árbol anotado con el tipo de cada nodo (incluidas las coerciones `int → float`). **d. Ensamblador generado:** el `.asm` de Enigma-64. |
| **4 · Ensamblador** | El código binario **reubicable** de cada módulo objeto (`programa` y, si se usa, `fpu`), línea por línea junto al `.asm`: offset dentro de `.text`, bits, campos de la instrucción y marcas de reubicación (`ABS32`, `HI16`, `LO16`). Los campos que dependen de la dirección de carga quedan en cero. Debajo, las tablas del módulo (secciones, símbolos y reubicaciones). |
| **5 · Enlazador-Cargador** | Dirección de carga elegible. **Mapa y símbolos:** dónde quedó cada sección de cada módulo y la ESTAB. **Reubicaciones aplicadas:** campo, símbolo, fórmula y bits escritos. **Imagen absoluta (bits):** el código binario absoluto con cada dirección y su offset relativo a su sección. **Memoria cargada:** la RAM leída después de la carga (verificada byte a byte). **Ejecución:** R5, globales y traza paso a paso (con o sin los pasos dentro de la FPU). |

Cambiar la dirección de carga y pulsar `Enlazar y cargar` muestra el mismo
programa en otra posición de memoria: el binario reubicable (pestaña 4) no
cambia; las direcciones y los campos parchados (pestaña 5) sí.

---

## 3. Organización

```
enigma64/ui/
├── servicio.py   corre la cadena (CompiladorSPL) y prepara los datos de cada pestaña; sin tkinter
├── vistas.py     las pestañas: cada una recibe el resultado y lo muestra
├── ventana.py    la ventana: compila, carga, ejecuta y entrega el resultado a las vistas
└── tema.py       paleta, tipografías y estilos ttk (identidad visual de Noctua, Integrante 5)
```

Las vistas no compilan nada: toda la lógica está en `servicio.py`, que se prueba
sin pantalla.

---

## 4. Pruebas

```bash
python -m pytest tests/ui/ -q
```

`tests/ui/test_interfaz_spl.py` cubre el servicio (cada etapa de los cinco
programas, el listado reubicable contra el módulo objeto, la dirección de carga,
los errores por etapa y la ejecución) y la ventana real (pestañas, llenado tras
compilar, enlace en otra dirección y ejecución). Las pruebas de la ventana se
omiten solas si no hay pantalla.
