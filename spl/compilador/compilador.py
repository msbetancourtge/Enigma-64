"""
Fachada principal del Compilador SPL (Simple Programming Language) para Enigma-64.
Etapa 5 y 7/8 del pipeline SPL (Taller 02 - Integrante 6).

Orquesta de principio a fin las fases del compilador:
  programa.spl -> Preprocesador (.pre) -> CompiladorLexer -> CompiladorParser (AST)
  -> AnalizadorSemantico -> GeneradorCodigoSPL (.asm) -> Ensamblador (modulo reubicable)
  -> Enlazador (imagen absoluta en la direccion de carga, con la FPU como segundo modulo)
  -> CargadorEnigma (volcado binario 0s/1s) -> CPU Enigma-64 (ejecucion paso a paso).

Bibliotecas precompiladas: con modo_biblioteca=True un archivo sin main se
compila a un módulo objeto reubicable (.tobj) que exporta sus funciones; otro
programa las declara con 'extern function ...;' y las recibe en `bibliotecas`,
y el enlazador resuelve las llamadas contra ese módulo. Con
'extern "libreria" int f(int x);' el propio compilador busca libreria.tobj
(carpeta del .spl, dirs_bibliotecas y la carpeta de bibliotecas del proyecto)
y lo enlaza sin que haga falta pasarlo.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from enigma64 import (
    CPU,
    BancoRegistros,
    BinarioEnigma,
    CargadorEnigma,
    Perifericos,
    RAMMemory,
)
from enigma64.cargador import _formatear_imagen_binaria_bits
from spl.compilador.bibliotecas import buscar_biblioteca, carpetas_busqueda
from spl.compilador.ast_nodos import ProgramaAST
from spl.compilador.generador import (
    DIRECCION_BASE_CODIGO,
    MODOS_ACCESO,
    RUTINA_ALLOC,
    RUTINA_FREE,
    RUTINA_GC_COLLECT,
    RUTINA_CHECK_STACK,
    ErrorGeneracion,
    REGISTROS_TRAZA,
    ResultadoEnsambladoPrograma,
    a_con_signo_64,
    ensamblar_modulo_biblioteca,
    ensamblar_programa_completo,
    funciones_exportadas,
    generar_programa_completo,
    interpretar_valor,
)
from spl.compilador.rt_errores import (
    TAMANO_HEAP_DEFECTO,
    runtime_disponible_define,
    simbolo_exportado_por,
    validar_opciones_heap,
)
from spl.compilador.parser import CompiladorParser
from spl.compilador.semantico import (
    AnalizadorSemantico,
    ErrorSemantico,
    ResultadoSemantico,
    SimboloVariable,
)
from spl.compilador.tablas import GestorTablasSimbolos
from spl.compilador.tobj import guardar_modulo_tobj
from spl.enlazador.enlace import ResultadoEnlace, SimboloNoDefinido
from spl.enlazador.objeto import ErrorEnlazador, ModuloObjeto

#: Una biblioteca se entrega ya cargada o como ruta a su .tobj
FuenteBiblioteca = Union[ModuloObjeto, str, Path]
from spl.preprocesador.motor import (
    PreprocesadorError,
    ResultadoPreprocesamiento,
    exportar_archivo_pre,
    preprocesar_archivo,
    preprocesar_texto,
)


@dataclass(frozen=True)
class ErrorCompilacion:
    """Error unificado reportado por cualquiera de las etapas del compilador."""

    etapa: str
    linea: int
    columna: int
    mensaje: str

    def __str__(self) -> str:
        ubic = f"linea {self.linea}" if self.linea else "sin linea"
        if self.columna:
            ubic += f", col {self.columna}"
        return f"[{self.etapa.upper()}] ({ubic}): {self.mensaje}"


@dataclass(frozen=True)
class PasoEjecucionCPU:
    """Instantánea de un paso de instrucción ejecutado en la CPU Enigma-64."""

    numero: int
    pc: int
    instruccion: str
    en_fpu: bool
    registros: Dict[str, int]
    banderas: Dict[str, int]
    detenido: bool = False

    def texto(self) -> str:
        regs = " ".join(
            f"{n}={a_con_signo_64(self.registros[n])}"
            if n not in ("SP", "BP")
            else f"{n}=0x{self.registros[n]:08X}"
            for n in REGISTROS_TRAZA
        )
        flags = "".join(b if self.banderas.get(b) else "-" for b in ("Z", "N", "C", "V"))
        return f"{self.numero:>6}  0x{self.pc:08X}  {self.instruccion:<30} {flags}  {regs}"


@dataclass
class ResultadoCompilacion:
    """Artefactos producidos por CompiladorSPL tras compilar un programa SPL."""

    ok: bool
    fuente_original: str
    ruta_fuente: Optional[str] = None
    ruta_pre: Optional[str] = None
    preprocesamiento: Optional[ResultadoPreprocesamiento] = None
    tablas_lexicas: Optional[GestorTablasSimbolos] = None
    ast: Optional[ProgramaAST] = None
    resultado_semantico: Optional[ResultadoSemantico] = None
    asm_usuario: str = ""
    asm_completo: str = ""
    ensamblado: Optional[ResultadoEnsambladoPrograma] = None
    binario_e64: Optional[BinarioEnigma] = None   # imagen enlazada en memoria (no se serializa)
    volcado_binario: str = ""
    errores: List[ErrorCompilacion] = field(default_factory=list)
    # Bibliotecas precompiladas (.tobj) enlazadas con el programa ('extern')
    bibliotecas: Tuple[ModuloObjeto, ...] = ()
    # Modo biblioteca: el módulo reubicable producido (se guarda como .tobj)
    modulo_biblioteca: Optional[ModuloObjeto] = None
    ruta_tobj: Optional[str] = None

    @property
    def es_biblioteca(self) -> bool:
        return self.modulo_biblioteca is not None

    @property
    def codigo_pre(self) -> str:
        return self.preprocesamiento.texto if self.preprocesamiento is not None else ""

    @property
    def tipo_retorno(self) -> str:
        if self.resultado_semantico is None:
            return "int"
        firma_main = self.resultado_semantico.tabla.funciones.get("main")
        if firma_main is not None:
            return str(firma_main.retorno)
        return "int"

    @property
    def binario_usuario(self) -> bytes:
        return self.ensamblado.binario_usuario if self.ensamblado is not None else b""

    @property
    def direccion_base(self) -> int:
        return self.ensamblado.direccion_base if self.ensamblado is not None else DIRECCION_BASE_CODIGO

    @property
    def direccion_datos(self) -> int:
        """Dirección final del símbolo DATOS (globales y cadenas), fijada por el enlazador."""
        return self.ensamblado.direccion_datos if self.ensamblado is not None else 0

    @property
    def enlace(self) -> Optional[ResultadoEnlace]:
        """Mapa de enlace, ESTAB y reubicaciones aplicadas."""
        return self.ensamblado.enlace if self.ensamblado is not None else None

    @property
    def mapa_pc(self) -> Dict[int, int]:
        return self.ensamblado.mapa_pc if self.ensamblado is not None else {}

    @property
    def rutinas_fpu(self) -> Tuple[str, ...]:
        return self.ensamblado.rutinas_fpu if self.ensamblado is not None else ()

    @property
    def rutinas_runtime(self) -> Tuple[str, ...]:
        return self.ensamblado.rutinas_runtime if self.ensamblado is not None else ()

    @property
    def direccion_heap(self) -> Optional[int]:
        """Dirección final del símbolo HEAP (.bss del montículo), si el programa usa heap."""
        return self.ensamblado.direccion_heap if self.ensamblado is not None else None

    @property
    def globales(self) -> List[SimboloVariable]:
        if self.resultado_semantico is None:
            return []
        return list(self.resultado_semantico.tabla.globales_ordenados)

    def instruccion_en(self, direccion: int) -> str:
        if self.ensamblado is None:
            return "?"
        linea = self.ensamblado.mapa_pc.get(direccion)
        if linea is not None:
            lineas = self.ensamblado.asm_completo.splitlines()
            if 1 <= linea <= len(lineas):
                return lineas[linea - 1].split(";", 1)[0].strip()
        return "?"


@dataclass
class ResultadoEjecucion:
    """Resultado completo de cargar en RAM y ejecutar el programa compilado en la CPU."""

    compilacion: ResultadoCompilacion
    valor_retorno: Any
    r5_bits: int
    registros_finales: Dict[str, int]
    banderas_finales: Dict[str, int]
    ciclos: int
    instrucciones_ejecutadas: int
    detenido: bool
    ram: RAMMemory
    cargador: CargadorEnigma
    volcado_binario_ram: str
    traza: List[PasoEjecucionCPU] = field(default_factory=list)
    globales_en_ram: List[Tuple[str, str, int, Any]] = field(default_factory=list)
    salida_mmio: str = ""
    perifericos: Optional[Perifericos] = None

    def resumir_traza(self, incluir_fpu: bool = False) -> List[PasoEjecucionCPU]:
        return list(self.traza) if incluir_fpu else [p for p in self.traza if not p.en_fpu]


class CompiladorSPL:
    """
    Fachada unificada del Compilador SPL de Enigma-64.

    Integra:
      1. Preprocesador (.spl -> .pre)
      2. Analizador Léxico y Tablas (CompiladorLexer, GestorTablasSimbolos)
      3. Analizador Sintáctico LALR(1) (CompiladorParser -> ProgramaAST)
      4. Analizador Semántico (AnalizadorSemantico -> AST anotado + TablaSimbolosSemantica)
      5. Generador de Código (GeneradorCodigoSPL -> .asm con bases relativas)
      6. Ensamblador (modulo reubicable) y Enlazador (imagen absoluta / BinarioEnigma)
      7. Cargador y CPU Enigma-64 (volcado binario 0/1 y traza paso a paso)
    """

    def __init__(
        self,
        dirs_inclusion: Optional[Sequence[str]] = None,
        definiciones: Optional[Dict[str, Any]] = None,
        direccion_base: int = DIRECCION_BASE_CODIGO,
        exigir_main: bool = True,
        usar_cabeceras_pre: bool = True,
        modo_acceso: str = "enlaces",
        politica_heap: str = "first-fit",
        tam_heap: int = TAMANO_HEAP_DEFECTO,
        modulos_runtime_extra: Optional[Sequence[ModuloObjeto]] = None,
        bibliotecas: Optional[Sequence[FuenteBiblioteca]] = None,
        modo_biblioteca: bool = False,
        nombre_biblioteca: Optional[str] = None,
        dirs_bibliotecas: Optional[Sequence[Union[str, Path]]] = None,
    ) -> None:
        if modo_acceso not in MODOS_ACCESO:
            raise ValueError(f"modo de acceso '{modo_acceso}' invalido: use {' o '.join(MODOS_ACCESO)}")
        politica_ok, tam_ok = validar_opciones_heap(politica_heap, tam_heap)
        self.dirs_inclusion = list(dirs_inclusion) if dirs_inclusion is not None else None
        self.definiciones = dict(definiciones) if definiciones is not None else None
        self.direccion_base = direccion_base
        self.exigir_main = exigir_main
        self.usar_cabeceras_pre = usar_cabeceras_pre
        self.modo_acceso = modo_acceso   # variables de funciones contenedoras: 'enlaces' o 'display'
        self.politica_heap = politica_ok
        self.tam_heap = tam_ok
        self.modulos_runtime_extra: Tuple[ModuloObjeto, ...] = tuple(modulos_runtime_extra or ())
        # Bibliotecas precompiladas (.tobj o ModuloObjeto) que definen las funciones 'extern'
        self.bibliotecas: Tuple[FuenteBiblioteca, ...] = tuple(bibliotecas or ())
        # Compilar a biblioteca (.tobj): sin main ni punto de entrada, exporta sus funciones
        self.modo_biblioteca = modo_biblioteca
        self.nombre_biblioteca = nombre_biblioteca
        # Carpetas extra donde buscar las bibliotecas de 'extern "nombre"' (además de la
        # carpeta del .spl y de DIR_BIBLIOTECAS_DEFECTO)
        self.dirs_bibliotecas: Tuple[Union[str, Path], ...] = tuple(dirs_bibliotecas or ())
        if modo_biblioteca:
            self.exigir_main = False

    def _cargar_bibliotecas(self) -> Tuple[ModuloObjeto, ...]:
        """Lee cada biblioteca .tobj (o la toma ya cargada); ObjetoInvalido si alguna está mal."""
        modulos: List[ModuloObjeto] = []
        for fuente in self.bibliotecas:
            if isinstance(fuente, ModuloObjeto):
                modulos.append(fuente)
            else:
                ruta = Path(fuente)
                if not ruta.is_file():
                    raise ErrorEnlazador(f"biblioteca precompilada no encontrada: {ruta}")
                modulos.append(ModuloObjeto.desde_archivo(ruta))
        return tuple(modulos)

    def _resolver_bibliotecas_nombradas(
        self,
        sem: ResultadoSemantico,
        ruta_fuente: Optional[str],
        ya_cargadas: Sequence[ModuloObjeto],
    ) -> Tuple[Tuple[ModuloObjeto, ...], List[ErrorCompilacion]]:
        """
        Busca y lee el .tobj de cada ``extern "nombre"`` y comprueba que exporte
        las funciones que se le piden. Devuelve (módulos nuevos, errores).

        Una biblioteca que ya llegó por `bibliotecas` (mismo nombre de módulo) no
        se vuelve a cargar, para no enlazarla dos veces.
        """
        # nombre de biblioteca -> funciones extern que se le piden (en orden de línea)
        pedidas: Dict[str, List[Any]] = {}
        for firma in sem.tabla.funciones.values():
            if firma.es_externa and not firma.definida and firma.biblioteca:
                pedidas.setdefault(firma.biblioteca, []).append(firma)
        if not pedidas:
            return (), []

        carpetas = carpetas_busqueda(ruta_fuente, self.dirs_bibliotecas)
        por_nombre_modulo: Dict[str, ModuloObjeto] = {m.nombre: m for m in ya_cargadas}
        nuevas: List[ModuloObjeto] = []
        errores: List[ErrorCompilacion] = []
        for nombre, firmas in sorted(pedidas.items(), key=lambda kv: min(f.linea for f in kv[1])):
            firmas.sort(key=lambda f: (f.linea, f.columna))
            primera = firmas[0]
            ruta = buscar_biblioteca(nombre, carpetas)
            modulo: Optional[ModuloObjeto] = None
            if ruta is None:
                # Puede haber llegado ya cargada (GUI/--enlazar) con ese nombre de módulo
                modulo = por_nombre_modulo.get(PurePosixPath(nombre).name)
                if modulo is None:
                    donde = ", ".join(str(c) for c in carpetas)
                    errores.append(ErrorCompilacion(
                        etapa="enlazador", linea=primera.linea, columna=primera.columna,
                        mensaje=(f"no se encontro la biblioteca '{nombre}' ({nombre}.tobj) que pide "
                                 f"'extern \"{nombre}\"'; se busco en: {donde}. Compilela con "
                                 f"--compilar-modulo o el boton 'Compilar a .tobj...'"),
                    ))
                    continue
            else:
                try:
                    leido = ModuloObjeto.desde_archivo(ruta)
                except (ErrorEnlazador, OSError, UnicodeDecodeError) as exc:
                    errores.append(ErrorCompilacion(
                        etapa="enlazador", linea=primera.linea, columna=primera.columna,
                        mensaje=f"la biblioteca '{nombre}' ({ruta}) no es un .tobj valido: {exc}",
                    ))
                    continue
                modulo = por_nombre_modulo.get(leido.nombre)
                if modulo is None:
                    modulo = leido
                    por_nombre_modulo[leido.nombre] = leido
                    nuevas.append(leido)
            exportados = {s.nombre for s in modulo.exportaciones}
            for firma in firmas:
                if f"FN_{firma.nombre}" not in exportados:
                    errores.append(ErrorCompilacion(
                        etapa="enlazador", linea=firma.linea, columna=firma.columna,
                        mensaje=(f"la biblioteca '{nombre}' ({ruta or modulo.nombre}) no exporta la "
                                 f"funcion '{firma.nombre}'"),
                    ))
        return tuple(nuevas), errores

    @staticmethod
    def _errores_extern_sin_resolver(exc: SimboloNoDefinido, sem: ResultadoSemantico) -> List[ErrorCompilacion]:
        """Traduce cada 'FN_x sin resolver' a un error que nombra la función extern y su línea."""
        errores: List[ErrorCompilacion] = []
        for simbolo in sorted(exc.faltantes):
            if not simbolo.startswith("FN_"):
                continue
            firma = sem.tabla.funciones.get(simbolo[3:])
            if firma is not None and firma.es_externa:
                errores.append(ErrorCompilacion(
                    etapa="enlazador",
                    linea=firma.linea,
                    columna=firma.columna,
                    mensaje=(
                        f"la funcion extern '{firma.nombre}' no la exporta ninguna biblioteca enlazada "
                        f"(enlace el .tobj que la define, p. ej. --enlazar libreria.tobj)"
                    ),
                ))
        if len(errores) != len(exc.faltantes):
            return []   # faltan también símbolos que no son extern: se informa el error original
        return sorted(errores, key=lambda e: (e.linea, e.columna))

    def compilar_texto(
        self,
        fuente: str,
        ruta_origen: Optional[Union[str, Path]] = None,
        emitir_pre: bool = False,
        ruta_salida_pre: Optional[Union[str, Path]] = None,
        ruta_salida_asm: Optional[Union[str, Path]] = None,
        incluir_fpu_en_binario: bool = False,
    ) -> ResultadoCompilacion:
        """Compila un texto SPL (o archivo si `ruta_origen` existe en disco) hasta la imagen enlazada."""
        ruta_str = str(ruta_origen) if ruta_origen is not None else None
        res = ResultadoCompilacion(ok=False, fuente_original=fuente, ruta_fuente=ruta_str)

        # 1. Preprocesador (.spl -> .pre)
        try:
            if ruta_origen is not None and Path(ruta_origen).is_file():
                if emitir_pre:
                    ruta_pre, pre = exportar_archivo_pre(
                        ruta_origen,
                        ruta_salida_pre=ruta_salida_pre,
                        dirs_inclusion=self.dirs_inclusion,
                        definiciones=self.definiciones,
                        usar_cabeceras_pre=self.usar_cabeceras_pre,
                    )
                    res.ruta_pre = ruta_pre
                else:
                    pre = preprocesar_archivo(
                        ruta_origen,
                        dirs_inclusion=self.dirs_inclusion,
                        definiciones=self.definiciones,
                        usar_cabeceras_pre=self.usar_cabeceras_pre,
                    )
            else:
                pre = preprocesar_texto(
                    fuente,
                    dirs_inclusion=self.dirs_inclusion,
                    definiciones=self.definiciones,
                    nombre_archivo=ruta_str or "<stdin>",
                    usar_cabeceras_pre=self.usar_cabeceras_pre,
                )
                if emitir_pre and ruta_salida_pre is not None:
                    p_pre = Path(ruta_salida_pre).resolve()
                    p_pre.parent.mkdir(parents=True, exist_ok=True)
                    contenido_pre = pre.texto + ("" if pre.texto.endswith("\n") or not pre.texto else "\n")
                    p_pre.write_text(contenido_pre, encoding="utf-8")
                    res.ruta_pre = str(p_pre)
        except PreprocesadorError as exc:
            res.errores.append(
                ErrorCompilacion(
                    etapa="preprocesador",
                    linea=getattr(exc, "linea", 0),
                    columna=0,
                    mensaje=str(exc),
                )
            )
            return res

        res.preprocesamiento = pre

        # 2. Analizador Léxico y Sintáctico LALR(1)
        parser = CompiladorParser()
        ast, errores_sintacticos = parser.analizar(pre.texto)
        res.tablas_lexicas = parser.tablas
        res.ast = ast

        for err_lex in parser.errores_lexicos:
            res.errores.append(
                ErrorCompilacion(
                    etapa="lexico",
                    linea=getattr(err_lex, "linea", 0),
                    columna=getattr(err_lex, "columna", 0),
                    mensaje=getattr(err_lex, "mensaje", str(err_lex)),
                )
            )
        for err_sin in errores_sintacticos:
            res.errores.append(
                ErrorCompilacion(
                    etapa="sintactico",
                    linea=err_sin.linea,
                    columna=err_sin.columna,
                    mensaje=err_sin.mensaje,
                )
            )
        if res.errores:
            return res

        # 3. Analizador Semántico
        sem = AnalizadorSemantico(
            tablas_lexicas=parser.tablas,
            exigir_main=self.exigir_main,
        ).analizar(ast)
        res.resultado_semantico = sem
        if self.modo_biblioteca:
            firma_main = sem.tabla.funciones.get("main")
            if firma_main is not None and firma_main.definida:
                sem.errores.append(ErrorSemantico(
                    linea=firma_main.linea,
                    columna=firma_main.columna,
                    mensaje="una biblioteca no define 'main': el punto de entrada lo pone el programa que la enlaza",
                    simbolo="main",
                ))
        if not sem.exito:
            for err_sem in sem.errores:
                res.errores.append(
                    ErrorCompilacion(
                        etapa="semantico",
                        linea=err_sem.linea,
                        columna=err_sem.columna,
                        mensaje=err_sem.mensaje,
                    )
                )
            return res

        # 4. Generador de Código SPL -> Ensamblador Enigma-64
        if self.modo_biblioteca:
            return self._generar_biblioteca(res, ast, sem, parser.tablas, ruta_str, ruta_salida_asm)

        try:
            bibliotecas = self._cargar_bibliotecas()
        except ErrorEnlazador as exc:
            res.errores.append(ErrorCompilacion(etapa="enlazador", linea=0, columna=0,
                                                mensaje=f"{type(exc).__name__}: {exc}"))
            return res
        nombradas, errores_bibl = self._resolver_bibliotecas_nombradas(sem, ruta_str, bibliotecas)
        if errores_bibl:
            res.errores.extend(errores_bibl)
            return res
        bibliotecas = bibliotecas + nombradas
        res.bibliotecas = bibliotecas
        # Si una biblioteca usa new/delete/gc(), el programa reserva e inicializa el montículo
        importados_libs = {s.nombre for m in bibliotecas for s in m.importaciones}
        forzar_heap = bool(importados_libs & {RUTINA_ALLOC, RUTINA_FREE, RUTINA_GC_COLLECT})

        try:
            # Se enlazan los módulos inyectados o, si no hay, los de enigma64/runtime/
            # (ensamblar_programa_completo): RT_CHECK_STACK se emite si y solo si
            # alguno de los que realmente se enlazan la define.
            if self.modulos_runtime_extra:
                verificar_pila = simbolo_exportado_por(self.modulos_runtime_extra, RUTINA_CHECK_STACK)
            else:
                verificar_pila = runtime_disponible_define(RUTINA_CHECK_STACK)
            asm_usuario, rutinas_fpu = generar_programa_completo(
                ast,
                sem,
                parser.tablas,
                modo_acceso=self.modo_acceso,
                verificar_pila=verificar_pila,
                politica_heap=self.politica_heap,
                tam_heap=self.tam_heap,
                forzar_heap=forzar_heap,
            )
            ens = ensamblar_programa_completo(
                asm_usuario,
                rutinas_fpu,
                direccion_base=self.direccion_base,
                modulos_runtime_extra=self.modulos_runtime_extra,
                modulos_usuario=bibliotecas,
            )
        except ErrorGeneracion as exc:
            res.errores.append(
                ErrorCompilacion(
                    etapa="generador",
                    linea=exc.linea,
                    columna=exc.columna,
                    mensaje=exc.mensaje,
                )
            )
            return res
        except Exception as exc:  # ErrorEnsamblador, ErrorEnlazador u otro
            if isinstance(exc, SimboloNoDefinido):
                errores_extern = self._errores_extern_sin_resolver(exc, sem)
                if errores_extern:
                    res.errores.extend(errores_extern)
                    return res
            res.errores.append(
                ErrorCompilacion(
                    etapa="enlazador" if isinstance(exc, ErrorEnlazador) else "ensamblador",
                    linea=0,
                    columna=0,
                    mensaje=f"{type(exc).__name__}: {exc}",
                )
            )
            return res

        res.asm_usuario = ens.asm_usuario
        res.asm_completo = ens.asm_completo
        res.ensamblado = ens
        res.binario_e64 = ens.enlace.binario  # imagen absoluta: .text (programa + FPU) y DATOS en cero
        res.volcado_binario = self._formatear_volcado_compilacion(
            ens, res.binario_e64, incluir_fpu=incluir_fpu_en_binario
        )

        if ruta_salida_asm is not None:
            p_asm = Path(ruta_salida_asm).resolve()
            p_asm.parent.mkdir(parents=True, exist_ok=True)
            p_asm.write_text(ens.asm_completo, encoding="utf-8")

        res.ok = True
        return res

    def _generar_biblioteca(
        self,
        res: ResultadoCompilacion,
        ast: ProgramaAST,
        sem: ResultadoSemantico,
        tablas: Optional[GestorTablasSimbolos],
        ruta_str: Optional[str],
        ruta_salida_asm: Optional[Union[str, Path]],
    ) -> ResultadoCompilacion:
        """Modo biblioteca: genera y ensambla el módulo reubicable, sin enlazarlo."""
        nombre = self.nombre_biblioteca or (Path(ruta_str).stem if ruta_str else "biblioteca")
        exportar = funciones_exportadas(ast)
        try:
            verificar_pila = runtime_disponible_define(RUTINA_CHECK_STACK)
            asm, rutinas_fpu = generar_programa_completo(
                ast,
                sem,
                tablas,
                modo_acceso=self.modo_acceso,
                verificar_pila=verificar_pila,
                modo_biblioteca=True,
            )
            modulo = ensamblar_modulo_biblioteca(asm, nombre, exportar)
        except ErrorGeneracion as exc:
            res.errores.append(ErrorCompilacion(etapa="generador", linea=exc.linea,
                                                columna=exc.columna, mensaje=exc.mensaje))
            return res
        except Exception as exc:  # ErrorEnsamblador u objeto inválido
            res.errores.append(ErrorCompilacion(etapa="ensamblador", linea=0, columna=0,
                                                mensaje=f"{type(exc).__name__}: {exc}"))
            return res

        res.asm_usuario = res.asm_completo = asm
        res.modulo_biblioteca = modulo
        res.volcado_binario = modulo.formatear_binario_bits()
        if ruta_salida_asm is not None:
            p_asm = Path(ruta_salida_asm).resolve()
            p_asm.parent.mkdir(parents=True, exist_ok=True)
            p_asm.write_text(asm, encoding="utf-8")
        res.ok = True
        return res

    @staticmethod
    def guardar_biblioteca(comp: ResultadoCompilacion, ruta_tobj: Union[str, Path]) -> str:
        """Escribe el módulo de una compilación en modo biblioteca como .tobj."""
        if not comp.ok or comp.modulo_biblioteca is None:
            raise ErrorGeneracion("solo se guarda como .tobj una biblioteca compilada sin errores")
        nombre_lib = Path(ruta_tobj).stem
        firmas = []
        if comp.resultado_semantico is not None:
            for fn in comp.resultado_semantico.tabla.funciones.values():
                if fn.definida and not fn.es_intrinseca and not fn.es_anidada:
                    params = ", ".join(f"{t} {n or '_'}" for n, t in fn.parametros)
                    firmas.append(f'  extern "{nombre_lib}" function {fn.retorno} {fn.nombre}({params});')
        encabezado = [
            f"{Path(ruta_tobj).name} - biblioteca SPL precompilada (modulo objeto reubicable de Enigma-64)",
            f"Generada desde {Path(comp.ruta_fuente).name if comp.ruta_fuente else '<texto>'} "
            f"con: python -m spl.compilador <fuente>.spl --compilar-modulo",
            "Para usarla, declare en el programa:",
            *firmas,
            f"y el compilador busca {Path(ruta_tobj).name} solo (carpeta del programa, -L CARPETA o la de "
            f"bibliotecas del proyecto); sin el nombre entre comillas, enlace con --enlazar {Path(ruta_tobj).name}",
        ]
        ruta = guardar_modulo_tobj(comp.modulo_biblioteca, ruta_tobj, encabezado)
        comp.ruta_tobj = ruta
        return ruta

    def compilar_archivo(
        self,
        ruta_archivo: Union[str, Path],
        emitir_pre: bool = False,
        ruta_salida_pre: Optional[Union[str, Path]] = None,
        ruta_salida_asm: Optional[Union[str, Path]] = None,
        incluir_fpu_en_binario: bool = False,
    ) -> ResultadoCompilacion:
        """Lee un archivo .spl en disco y ejecuta todo el pipeline de compilación."""
        p = Path(ruta_archivo)
        if not p.is_file():
            return ResultadoCompilacion(
                ok=False,
                fuente_original="",
                ruta_fuente=str(p),
                errores=[
                    ErrorCompilacion(
                        etapa="preprocesador",
                        linea=0,
                        columna=0,
                        mensaje=f"archivo fuente no encontrado: {p}",
                    )
                ],
            )
        fuente = p.read_text(encoding="utf-8", errors="replace")
        return self.compilar_texto(
            fuente,
            ruta_origen=p,
            emitir_pre=emitir_pre,
            ruta_salida_pre=ruta_salida_pre,
            ruta_salida_asm=ruta_salida_asm,
            incluir_fpu_en_binario=incluir_fpu_en_binario,
        )

    def compilar(
        self,
        fuente_o_ruta: Union[str, Path],
        **kwargs: Any,
    ) -> ResultadoCompilacion:
        """Compila detectando automáticamente si el argumento es una ruta en disco o código fuente."""
        if isinstance(fuente_o_ruta, Path):
            return self.compilar_archivo(fuente_o_ruta, **kwargs)
        if "\n" not in fuente_o_ruta and Path(fuente_o_ruta).is_file():
            return self.compilar_archivo(fuente_o_ruta, **kwargs)
        return self.compilar_texto(fuente_o_ruta, **kwargs)

    @staticmethod
    def _fin_codigo_usuario_en_ensamblado(ens: ResultadoEnsambladoPrograma) -> int:
        """Primera dirección posterior al código de usuario (donde empiezan FPU o runtime si aplican)."""
        if not ens.rutinas_fpu and not ens.rutinas_runtime:
            return ens.direccion_base + len(ens.binario_usuario)
        num_lineas_usr = len(ens.asm_usuario.splitlines())
        for pc, num_linea in sorted(ens.mapa_pc.items()):
            if num_linea > num_lineas_usr:
                return pc
        return ens.direccion_base + len(ens.binario_usuario)

    @staticmethod
    def _limite_codigo_usuario(comp: ResultadoCompilacion) -> int:
        """Primera dirección que ya pertenece a la FPU/runtime enlazados (o fin de código usuario)."""
        if comp.ensamblado is None:
            return comp.direccion_base
        return CompiladorSPL._fin_codigo_usuario_en_ensamblado(comp.ensamblado)

    @staticmethod
    def _formatear_volcado_compilacion(
        ens: ResultadoEnsambladoPrograma,
        binario_e64: BinarioEnigma,
        incluir_fpu: bool = False,
    ) -> str:
        if (ens.rutinas_fpu or ens.rutinas_runtime) and not incluir_fpu:
            # Mostrar el tramo de usuario sin inundar con FPU/runtime salvo que se pida
            fin_usr = CompiladorSPL._fin_codigo_usuario_en_ensamblado(ens)
            tam_usr = fin_usr - ens.direccion_base
            texto = _formatear_imagen_binaria_bits(
                codigo=ens.binario_usuario[:tam_usr],
                datos=b"",
                base_codigo=ens.direccion_base,
                base_datos=ens.direccion_base + tam_usr,
                entry_point=ens.direccion_base,
                origen="CompiladorSPL (imagen enlazada)",
            )
            tam_fpu = len(ens.binario_usuario) - tam_usr
            if tam_fpu > 0:
                etiqueta = "biblioteca FPU IEEE 754" if ens.rutinas_fpu else "rutinas del runtime"
                texto += (
                    f"\n; ... {etiqueta} desde 0x{fin_usr:08X} "
                    f"({tam_fpu} B, use --con-fpu para incluirla)"
                )
            return texto

        return binario_e64.formatear_binario_bits()

    def ejecutar(
        self,
        comp: ResultadoCompilacion,
        paso_a_paso: bool = False,
        incluir_fpu: bool = False,
        max_instrucciones: int = 2_000_000,
        ram: Optional[RAMMemory] = None,
        banco: Optional[BancoRegistros] = None,
        cargador: Optional[CargadorEnigma] = None,
        cpu: Optional[CPU] = None,
        perifericos: Optional[Perifericos] = None,
    ) -> ResultadoEjecucion:
        """
        Carga la imagen enlazada en RAM mediante CargadorEnigma y la ejecuta en
        la CPU Enigma-64, devolviendo el volcado binario real desde RAM, la traza
        paso a paso, la salida de pantalla MMIO (0xFF001010) y los valores
        finales de registros y memoria global.
        """
        if not comp.ok or comp.binario_e64 is None:
            raise ErrorGeneracion("no se puede ejecutar una compilacion con errores")

        ram_hw = ram if ram is not None else RAMMemory()
        banco_hw = banco if banco is not None else BancoRegistros()
        if cpu is not None:
            cpu_hw = cpu
            perif_hw = perifericos if perifericos is not None else getattr(cpu_hw, "perifericos", None)
        else:
            perif_hw = perifericos if perifericos is not None else Perifericos()
            cpu_hw = CPU(ram=ram_hw, banco=banco_hw, perifericos=perif_hw)
        cargador_hw = cargador if cargador is not None else CargadorEnigma(
            ram=ram_hw, banco=banco_hw, cpu=cpu_hw
        )

        cargador_hw.cargar_binario(
            comp.binario_e64,
            direccion_destino=comp.direccion_base,
            configurar_cpu=True,
        )

        # Generar el volcado binario en 0s y 1s directamente desde la RAM cargada
        fin_usuario = self._limite_codigo_usuario(comp)
        tam_usuario_vis = max(0, fin_usuario - comp.direccion_base)
        if incluir_fpu:
            volcado_ram = cargador_hw.formatear_binario_bits(
                tamano_codigo=len(comp.binario_usuario),
                tamano_datos=0,
                leer_desde_ram=True,
            )
        else:
            volcado_ram = cargador_hw.formatear_binario_bits(
                tamano_codigo=tam_usuario_vis,
                tamano_datos=0,
                leer_desde_ram=True,
            )
            tam_fpu = len(comp.binario_usuario) - tam_usuario_vis
            if tam_fpu > 0:
                etiqueta = "biblioteca FPU IEEE 754" if comp.rutinas_fpu else "rutinas del runtime"
                volcado_ram += (
                    f"\n; ... {etiqueta} en RAM desde 0x{fin_usuario:08X} "
                    f"({tam_fpu} B, use --con-fpu para incluirla)"
                )

        traza: List[PasoEjecucionCPU] = []
        n = 0
        while not cpu_hw.detenido:
            if n >= max_instrucciones:
                raise ErrorGeneracion(
                    f"la CPU no alcanzo HLT tras {max_instrucciones} instrucciones"
                )
            pc_actual = banco_hw.pc
            cpu_hw.paso_instruccion()
            n += 1
            if paso_a_paso:
                snap = banco_hw.snapshot()
                regs_snap = snap.get("registros", {})
                nombres_map = {"SP": "R6", "BP": "R7"}
                regs_vals = {
                    r: int(regs_snap.get(nombres_map.get(r, r), {}).get("valor", 0))
                    for r in REGISTROS_TRAZA
                }
                en_fpu = pc_actual >= fin_usuario
                traza.append(
                    PasoEjecucionCPU(
                        numero=n,
                        pc=pc_actual,
                        instruccion=comp.instruccion_en(pc_actual),
                        en_fpu=en_fpu,
                        registros=regs_vals,
                        banderas=dict(snap.get("banderas", {})),
                        detenido=cpu_hw.detenido,
                    )
                )

        snap_final = banco_hw.snapshot()
        regs_final = snap_final.get("registros", {})
        regs_dict = {
            f"R{i}": int(regs_final.get(f"R{i}", {}).get("valor", 0))
            for i in range(8)
        }
        regs_dict["PC"] = banco_hw.pc
        regs_dict["SR"] = banco_hw.sr

        r5_bits = banco_hw.leer(5)
        tipo_ret = comp.tipo_retorno
        if tipo_ret == "void":
            valor_ret: Any = None
        else:
            valor_ret = interpretar_valor(tipo_ret, r5_bits)

        globales_ram: List[Tuple[str, str, int, Any]] = []
        for g in comp.globales:
            if g.tipo.es_escalar and not g.tipo.es_tda:
                dir_abs = comp.direccion_datos + g.desplazamiento
                dato, _ = ram_hw.mem_read(dir_abs, 8)
                val_interp = None if dato is None else interpretar_valor(str(g.tipo), dato)
                globales_ram.append((g.nombre, str(g.tipo), dir_abs, val_interp))

        salida_mmio = ""
        if perif_hw is not None and getattr(perif_hw, "pantalla", None) is not None:
            salida_mmio = perif_hw.pantalla.obtener_texto().strip()

        return ResultadoEjecucion(
            compilacion=comp,
            valor_retorno=valor_ret,
            r5_bits=r5_bits,
            registros_finales=regs_dict,
            banderas_finales=dict(snap_final.get("banderas", {})),
            ciclos=cpu_hw.ciclos,
            instrucciones_ejecutadas=n,
            detenido=cpu_hw.detenido,
            ram=ram_hw,
            cargador=cargador_hw,
            volcado_binario_ram=volcado_ram,
            traza=traza,
            globales_en_ram=globales_ram,
            salida_mmio=salida_mmio,
            perifericos=perif_hw,
        )


__all__ = [
    "CompiladorSPL",
    "ErrorCompilacion",
    "PasoEjecucionCPU",
    "ResultadoCompilacion",
    "ResultadoEjecucion",
]
