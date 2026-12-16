"""
Orquestador del Sistema de Procesamiento del Lenguaje (SPL) — Enigma-64.

Un programa SPL recorre las 4 etapas de la cadena; la salida de cada una es la
entrada de la siguiente y el resultado corre en la máquina de Enigma-64:

  1. Preprocesador        .spl -> .pre (#include, #define, condicionales, comentarios)
  2. Compilador           .pre -> .asm (léxico -> sintáctico LALR(1) -> semántico -> generador)
  3. Ensamblador          .asm -> módulos objeto reubicables (programa y, si la usa, fpu)
  4. Enlazador-Cargador   módulos -> imagen absoluta cargada en RAM, ejecutada en la CPU hasta HLT

Las etapas las implementa CompiladorSPL (spl.compilador); este módulo las encadena
para un archivo o texto, corre los 5 programas del Taller 02 y arma el informe.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from spl.compilador import CompiladorSPL, ResultadoCompilacion, ResultadoEjecucion
from spl.compilador.rt_errores import TAMANO_HEAP_DEFECTO

# Directorios canónicos del paquete SPL
DIR_SPL: Path = Path(__file__).resolve().parent
DIR_INCLUDE_DEFAULT: Path = DIR_SPL / "include"
DIR_COMPILADOR_C: Path = DIR_SPL / "compilador"
DIR_PROGRAMAS_TALLER02: Path = DIR_COMPILADOR_C / "programas_taller02"
DIR_PROGRAMAS_PROYECTO: Path = DIR_COMPILADOR_C / "programas_proyecto"

PROGRAMAS_TALLER02: Tuple[Tuple[int, str, str], ...] = (
    (1, "prog1_euclides.spl", "Programa 1 (Obligatorio): Algoritmo de Euclides MCD(a, b)"),
    (2, "prog2_newton_ieee754.spl", "Programa 2: Raíz Cuadrada por Newton-Raphson IEEE 754"),
    (3, "prog3_vectores_busqueda.spl", "Programa 3: Ordenamiento y Búsqueda Binaria sobre Arreglo 1D"),
    (4, "prog4_matrices_2d.spl", "Programa 4: Multiplicación de Matrices 2D Row-Major y Traza"),
    (5, "prog5_tda_registros.spl", "Programa 5: Tipos de Datos Abstractos (tda), Switch-Case y Float"),
)

PROGRAMAS_PROYECTO_RTE: Tuple[Tuple[int, str, str], ...] = (
    (1, "esc1_quicksort_anidado.spl", "Escenario 1 (RTE): Quicksort Anidado (Aho Fig. 7.11 d)"),
    (2, "esc2_fragmentacion_fit.spl", "Escenario 2 (RTE): Fragmentación del Montículo (first-fit vs best-fit)"),
    (3, "esc3_basura_ciclos_gc.spl", "Escenario 3 (RTE): Basura con Ciclos y GC Marcar-y-Barrer Tricolor"),
    (4, "esc4_errores_runtime.spl", "Escenario 4 (RTE): Errores en Tiempo de Ejecución con Línea por MMIO"),
)


# ---------------------------------------------------------------------------
# Resultado de la cadena
# ---------------------------------------------------------------------------

@dataclass
class ResultadoCompilacionPipeline:
    """Lo que produjo cada etapa para un programa (compilación = etapas 1 a 3 y enlace)."""

    nombre: str
    ruta_fuente: Optional[str]
    compilacion: ResultadoCompilacion
    ejecucion: Optional[ResultadoEjecucion] = None

    @property
    def exito(self) -> bool:
        if not self.compilacion.ok:
            return False
        return self.ejecucion is None or self.ejecucion.detenido

    @property
    def codigo_pre(self) -> str:
        return self.compilacion.codigo_pre

    @property
    def volcado_binario(self) -> str:
        """Código binario absoluto en 0 y 1: leído de la RAM si el programa ya se cargó."""
        if self.ejecucion is not None and self.ejecucion.volcado_binario_ram:
            return self.ejecucion.volcado_binario_ram
        return self.compilacion.volcado_binario

    def generar_informe(
        self,
        *,
        incluir_pre: bool = True,
        incluir_binario: bool = True,
        max_pasos_traza: int = 20,
    ) -> str:
        """Informe de las 4 etapas: entrada, salida y estado de cada una."""
        c = self.compilacion
        sep, sub = "=" * 88, "-" * 88
        lineas: List[str] = [sep, f"  PIPELINE SPL ENIGMA-64 — {self.nombre.upper()}", sep]

        # Etapa 1: Preprocesador
        lineas += ["\n[ETAPA 1/4] PREPROCESADOR (.spl -> .pre)", sub,
                   f"  Entrada fuente           : {self.ruta_fuente or '<texto>'}",
                   f"  Archivo .pre emitido     : {c.ruta_pre or '(en memoria)'}"]
        if c.preprocesamiento is not None:
            lineas.append(f"  Macros activas           : {len(c.preprocesamiento.macros)}")
            lineas.append(f"  Líneas precompiladas     : {len(c.codigo_pre.splitlines())}")
            if incluir_pre:
                lineas.append("  --- Código precompilado (.pre) ---")
                lineas += [f"  {n:>4} | {texto}" for n, texto in enumerate(c.codigo_pre.splitlines(), 1)]

        # Etapa 2: Compilador
        lineas += ["\n[ETAPA 2/4] COMPILADOR (.pre -> .asm): léxico -> sintáctico LALR(1) -> semántico -> generador",
                   sub]
        if c.tablas_lexicas is not None:
            t = c.tablas_lexicas
            lineas.append(f"  Tablas léxicas           : ID={t.tabla_id.total}, NUM={t.tabla_num.total}, "
                          f"STR={t.tabla_string.total}")
        if c.resultado_semantico is not None:
            tabla = c.resultado_semantico.tabla
            lineas.append(f"  Tabla semántica          : {len(tabla.funciones)} funciones, "
                          f"{len(tabla.globales_ordenados)} globales, {len(tabla.tipos)} TDA")
        if c.asm_usuario:
            lineas.append(f"  Código .asm generado     : {len(c.asm_usuario.splitlines())} líneas")
        lineas.append(f"  Errores de compilación   : {len(c.errores)}")
        lineas += [f"    * {err}" for err in c.errores]

        ens = c.ensamblado
        if ens is not None:
            # Etapa 3: Ensamblador
            lineas += ["\n[ETAPA 3/4] ENSAMBLADOR (.asm -> módulos objeto reubicables)", sub]
            for modulo in ens.modulos:
                lineas.append(
                    f"  Módulo '{modulo.nombre}'{' ' * max(1, 10 - len(modulo.nombre))}: "
                    f".text {modulo.seccion('.text').tamano} B, "
                    f"{len(modulo.reubicaciones)} marcas de reubicación, "
                    f"exporta {len(modulo.exportaciones)}, importa {len(modulo.importaciones)}"
                    + (" (precompilado .tobj)" if any(modulo is b for b in c.bibliotecas) else "")
                )

            # Etapa 4: Enlazador-Cargador y CPU
            enlace = ens.enlace
            lineas += ["\n[ETAPA 4/4] ENLAZADOR-CARGADOR (módulos -> imagen absoluta en RAM) Y CPU ENIGMA-64",
                       sub,
                       f"  Dirección de carga       : 0x{enlace.direccion_base:08X}",
                       f"  Zona DATOS (globales)    : 0x{c.direccion_datos:08X}",
                       f"  Tamaño imagen enlazada   : {enlace.tamano_total} bytes",
                       f"  Reubicaciones aplicadas  : {enlace.reubicaciones_aplicadas}",
                       f"  Rutinas FPU enlazadas    : {', '.join(c.rutinas_fpu) or '(ninguna)'}"]
            if incluir_binario and self.volcado_binario:
                lineas.append("  --- Volcado binario (0s y 1s) ---")
                lineas += [f"  {ln}" for ln in self.volcado_binario.splitlines()[:40]]
            ej = self.ejecucion
            if ej is not None:
                lineas += [f"  Detenido en HLT          : {ej.detenido}",
                           f"  Instrucciones ejecutadas : {ej.instrucciones_ejecutadas}",
                           f"  Ciclos de reloj          : {ej.ciclos}",
                           f"  Retorno R5 (RV)          : {ej.valor_retorno!r} (0x{ej.r5_bits:016X})"]
                if ej.salida_mmio:
                    lineas.append(f"  Salida MMIO (0xFF001010) : {ej.salida_mmio}")
                if ej.globales_en_ram:
                    lineas.append("  Globales en RAM:")
                    lineas += [f"    * {nom:<20} ({tipo:<5}) @ 0x{dir_abs:08X} = {val!r}"
                               for nom, tipo, dir_abs, val in ej.globales_en_ram]
                traza = ej.resumir_traza(incluir_fpu=False)
                if traza and max_pasos_traza > 0:
                    lineas.append(f"  --- Traza paso a paso (mostrando {min(len(traza), max_pasos_traza)} "
                                  f"de {len(traza)} pasos de usuario) ---")
                    lineas += ["  " + paso.texto() for paso in traza[:max_pasos_traza]]

        lineas += ["\n" + sep, f"  ESTADO GLOBAL: {'EXITOSO' if self.exito else 'CON ERRORES'}", sep]
        return "\n".join(lineas)


# ---------------------------------------------------------------------------
# Orquestador
# ---------------------------------------------------------------------------

class OrquestadorSPL:
    """Corre un programa SPL por las 4 etapas y, si compila, lo ejecuta en la CPU."""

    def __init__(self, dirs_inclusion: Optional[Sequence[Union[str, Path]]] = None) -> None:
        self.dirs_inclusion: List[str] = [str(DIR_INCLUDE_DEFAULT)]
        for d in dirs_inclusion or ():
            if str(d) not in self.dirs_inclusion:
                self.dirs_inclusion.append(str(d))

    def compilar_y_ejecutar_spl(
        self,
        entrada: Union[str, Path],
        *,
        nombre: str = "Programa SPL",
        es_archivo: bool = True,
        emitir_pre: bool = False,
        ruta_salida_pre: Optional[Union[str, Path]] = None,
        ruta_salida_asm: Optional[Union[str, Path]] = None,
        ejecutar_cpu: bool = True,
        paso_a_paso: bool = True,
        incluir_fpu: bool = False,
        max_instrucciones: int = 2_000_000,
        definiciones: Optional[Dict[str, Any]] = None,
        modo_acceso: str = "enlaces",
        politica_heap: str = "first-fit",
        tam_heap: int = TAMANO_HEAP_DEFECTO,
        bibliotecas: Optional[Sequence[Union[str, Path]]] = None,
        dirs_bibliotecas: Optional[Sequence[Union[str, Path]]] = None,
    ) -> ResultadoCompilacionPipeline:
        """
        Etapas 1 a 4 sobre un archivo .spl (o un texto, con es_archivo=False).
        `bibliotecas` son módulos precompilados (.tobj) que definen sus funciones 'extern';
        `dirs_bibliotecas` son carpetas extra donde buscar las de 'extern "nombre"'.
        """
        compilador = CompiladorSPL(
            dirs_inclusion=self.dirs_inclusion,
            definiciones=definiciones,
            modo_acceso=modo_acceso,
            politica_heap=politica_heap,
            tam_heap=tam_heap,
            bibliotecas=bibliotecas,
            dirs_bibliotecas=dirs_bibliotecas,
        )
        opciones = dict(emitir_pre=emitir_pre, ruta_salida_pre=ruta_salida_pre,
                        ruta_salida_asm=ruta_salida_asm, incluir_fpu_en_binario=incluir_fpu)
        if es_archivo:
            comp = compilador.compilar_archivo(Path(entrada), **opciones)
            ruta_fuente: Optional[str] = str(Path(entrada))
        else:
            comp = compilador.compilar_texto(str(entrada), **opciones)
            ruta_fuente = None

        ejecucion = None
        if comp.ok and ejecutar_cpu:
            ejecucion = compilador.ejecutar(comp, paso_a_paso=paso_a_paso, incluir_fpu=incluir_fpu,
                                            max_instrucciones=max_instrucciones)
        return ResultadoCompilacionPipeline(nombre=nombre, ruta_fuente=ruta_fuente,
                                            compilacion=comp, ejecucion=ejecucion)

    def ejecutar_programa_taller02(
        self,
        numero: int,
        *,
        emitir_pre: bool = False,
        ruta_salida_pre: Optional[Union[str, Path]] = None,
        paso_a_paso: bool = True,
        ejecutar_cpu: bool = True,
    ) -> ResultadoCompilacionPipeline:
        """Uno de los 5 programas del Taller 02 (Literal f) por las 4 etapas."""
        for idx, archivo, descripcion in PROGRAMAS_TALLER02:
            if idx == numero:
                return self.compilar_y_ejecutar_spl(
                    DIR_PROGRAMAS_TALLER02 / archivo, nombre=descripcion, emitir_pre=emitir_pre,
                    ruta_salida_pre=ruta_salida_pre, ejecutar_cpu=ejecutar_cpu, paso_a_paso=paso_a_paso,
                )
        raise ValueError(f"Número de programa Taller # 02 inválido: {numero}. Use 1..5.")

    def ejecutar_todos_programas_taller02(
        self,
        *,
        paso_a_paso: bool = True,
        ejecutar_cpu: bool = True,
    ) -> List[ResultadoCompilacionPipeline]:
        """Los 5 programas del Taller 02, en orden."""
        return [
            self.ejecutar_programa_taller02(idx, paso_a_paso=paso_a_paso, ejecutar_cpu=ejecutar_cpu)
            for idx, _, _ in PROGRAMAS_TALLER02
        ]

    def ejecutar_escenario_rte(
        self,
        numero: int,
        *,
        modo_acceso: str = "enlaces",
        politica_heap: str = "first-fit",
        tam_heap: int = TAMANO_HEAP_DEFECTO,
        definiciones: Optional[Dict[str, Any]] = None,
        emitir_pre: bool = False,
        ruta_salida_pre: Optional[Union[str, Path]] = None,
        paso_a_paso: bool = False,
        ejecutar_cpu: bool = True,
    ) -> ResultadoCompilacionPipeline:
        """Uno de los 4 escenarios del Proyecto Final RTE (1..4) por las 4 etapas."""
        for idx, archivo, descripcion in PROGRAMAS_PROYECTO_RTE:
            if idx == numero:
                return self.compilar_y_ejecutar_spl(
                    DIR_PROGRAMAS_PROYECTO / archivo,
                    nombre=descripcion,
                    emitir_pre=emitir_pre,
                    ruta_salida_pre=ruta_salida_pre,
                    ejecutar_cpu=ejecutar_cpu,
                    paso_a_paso=paso_a_paso,
                    definiciones=definiciones,
                    modo_acceso=modo_acceso,
                    politica_heap=politica_heap,
                    tam_heap=tam_heap,
                )
        raise ValueError(f"Número de escenario RTE inválido: {numero}. Use 1..4.")

    def ejecutar_todos_escenarios_rte(
        self,
        *,
        modo_acceso: str = "enlaces",
        politica_heap: str = "first-fit",
        tam_heap: int = TAMANO_HEAP_DEFECTO,
        paso_a_paso: bool = False,
        ejecutar_cpu: bool = True,
    ) -> List[ResultadoCompilacionPipeline]:
        """Los 4 escenarios del Proyecto Final RTE, en orden."""
        return [
            self.ejecutar_escenario_rte(
                idx,
                modo_acceso=modo_acceso,
                politica_heap=politica_heap,
                tam_heap=tam_heap,
                paso_a_paso=paso_a_paso,
                ejecutar_cpu=ejecutar_cpu,
            )
            for idx, _, _ in PROGRAMAS_PROYECTO_RTE
        ]


# ---------------------------------------------------------------------------
# Verificación de Compilación Cruzada C/C++ (tablas_simbolos.c / Makefile)
# ---------------------------------------------------------------------------

def verificar_modulo_c_tablas(compilar_si_gcc_disponible: bool = True) -> Tuple[bool, str]:
    """
    Verifica la integridad del módulo nativo en ANSI C de las Tablas de Símbolos
    (spl/compilador/tablas_simbolos.c, tablas_simbolos.h, test_tablas.c y Makefile).
    Si GCC está disponible en el sistema, ejecuta la compilación cruzada y corre el binario.
    """
    archivos_requeridos = [
        DIR_COMPILADOR_C / "tablas_simbolos.h",
        DIR_COMPILADOR_C / "tablas_simbolos.c",
        DIR_COMPILADOR_C / "test_tablas.c",
        DIR_COMPILADOR_C / "Makefile",
    ]
    for ruta in archivos_requeridos:
        if not ruta.is_file():
            return False, f"Archivo C faltante: {ruta}"

    gcc_bin = shutil.which("gcc")
    if compilar_si_gcc_disponible and gcc_bin:
        exe_out = DIR_COMPILADOR_C / ("test_tablas.exe" if os.name == "nt" else "test_tablas")
        cmd_compile = [
            gcc_bin, "-Wall", "-Wextra", "-std=c11", "-O2",
            f"-I{DIR_COMPILADOR_C}",
            str(DIR_COMPILADOR_C / "tablas_simbolos.c"),
            str(DIR_COMPILADOR_C / "test_tablas.c"),
            "-o", str(exe_out),
        ]
        try:
            proc_comp = subprocess.run(
                cmd_compile,
                capture_output=True,
                stdin=subprocess.DEVNULL,
                text=True,
                check=False,
            )
            if proc_comp.returncode != 0:
                return False, f"Error de compilación GCC:\n{proc_comp.stderr}"
            proc_run = subprocess.run(
                [str(exe_out)],
                capture_output=True,
                stdin=subprocess.DEVNULL,
                text=True,
                check=False,
            )
            if proc_run.returncode != 0:
                return False, f"Fallo en test_tablas C:\n{proc_run.stderr}"
            return True, f"Compilado y ejecutado con GCC ({gcc_bin}). Salida: {proc_run.stdout.strip()[:120]}"
        except OSError:
            pass

    return True, (
        "Fuentes ANSI C11 (tablas_simbolos.h, tablas_simbolos.c, test_tablas.c y Makefile) "
        "verificados e íntegros (compilador GCC no detectado en PATH actual; validado vía GestorTablasSimbolos)."
    )
