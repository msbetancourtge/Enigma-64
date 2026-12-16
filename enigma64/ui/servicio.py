"""
Servicio de la interfaz del SPL de Enigma-64 (sin tkinter).

Corre la cadena completa sobre un texto fuente y prepara lo que muestra cada
pestana de la ventana:

    1. Codigo fuente        el texto que el usuario escribe o abre
    2. Preprocesador        el .pre, el origen de cada linea y las macros
    3. Compilador           a. tokens  b. arbol sintactico  c. semantico  d. .asm
    4. Ensamblador          el codigo reubicable de cada modulo, linea por linea
    5. Enlazador-Cargador   la imagen absoluta, el mapa, la carga en RAM y la ejecucion
    6. Entorno de Ejecucion la misma ejecucion, con historial de pila y DISPLAY

Todo el codigo binario se entrega como texto (0 y 1): no se escribe ni se lee
ningun archivo binario.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Sequence, Tuple

import spl.compilador.lexer as modulo_lexer
from enigma64 import CPU, BancoRegistros, CargadorEnigma, Perifericos, RAMMemory
from enigma64.cargador import STACK_START, STACK_END
from enigma64.ensamblador import listar_instrucciones
from enigma64.runtime import (
    SIMBOLO_ESTADO_HEAP,
    BloqueHeap,
    leer_bloques_heap,
    leer_estado_heap,
    verificar_invariantes,
)
from spl.compilador.ast_nodos import CAMPOS_ANOTACION, EspecificadorTipo, NodoAST, formatear_ast
from spl.compilador.compilador import (
    CompiladorSPL,
    PasoEjecucionCPU,
    ResultadoCompilacion,
    ResultadoEjecucion,
)
from spl.compilador.generador import (
    DIRECCION_BASE_CODIGO,
    ErrorGeneracion,
    REGISTROS_TRAZA,
    SIMBOLO_DISPLAY,
    interpretar_valor,
)
from spl.compilador.rt_errores import TAMANO_HEAP_DEFECTO
from spl.compilador.lexer import PALABRAS_RESERVADAS, CompiladorLexer
from spl.compilador.parser import CompiladorParser
from spl.enlazador.binario import decodificar
from spl.enlazador.enlace import ResultadoEnlace
from spl.enlazador.objeto import NOMBRE_REUBICACION, ModuloObjeto, texto_permisos

RAIZ = Path(__file__).resolve().parents[2]
DIR_EJEMPLOS = RAIZ / "spl" / "compilador" / "programas_taller02"
DIR_EJEMPLOS_RTE = RAIZ / "spl" / "compilador" / "programas_proyecto"

#: Programas del Taller 02 que se ofrecen como ejemplo: (nombre del archivo, ruta).
EJEMPLOS: Tuple[Tuple[str, Path], ...] = tuple(
    (ruta.name, ruta) for ruta in sorted(DIR_EJEMPLOS.glob("*.spl"))
)


def ejemplos_rte() -> Tuple[Tuple[str, Path], ...]:
    """Escenarios del Proyecto Final RTE disponibles en programas_proyecto/."""
    if not DIR_EJEMPLOS_RTE.is_dir():
        return ()
    return tuple((ruta.name, ruta) for ruta in sorted(DIR_EJEMPLOS_RTE.glob("*.spl")))


EJEMPLOS_FUENTE = EJEMPLOS + ejemplos_rte()

#: Etapas en el orden de la cadena, con el nombre que ve el usuario.
ETAPAS: Tuple[Tuple[str, str], ...] = (
    ("preprocesador", "Preprocesador"),
    ("lexico", "Lexico"),
    ("sintactico", "Sintactico"),
    ("semantico", "Semantico"),
    ("generador", "Generador"),
    ("ensamblador", "Ensamblador"),
    ("enlazador", "Enlazador"),
)

_CATEGORIAS: Dict[int, str] = {
    valor: nombre[len("CAT_"):]
    for nombre, valor in vars(modulo_lexer).items()
    if nombre.startswith("CAT_") and isinstance(valor, int)
}


def _patrones_del_lexer() -> Dict[str, str]:
    """Expresion regular de cada regla t_ del lexer (cadena o funcion de ply.lex)."""
    patrones: Dict[str, str] = {}
    for nombre in dir(CompiladorLexer):
        if not nombre.startswith("t_") or nombre in ("t_ignore", "t_error"):
            continue
        regla = getattr(CompiladorLexer, nombre)
        if isinstance(regla, str):
            patrones[nombre[2:]] = regla
        elif callable(regla):
            patrones[nombre[2:]] = getattr(regla, "regex", None) or (regla.__doc__ or "").strip()
    return patrones


PATRONES: Dict[str, str] = _patrones_del_lexer()


# ---------------------------------------------------------------------------
# Datos de cada pestana
# ---------------------------------------------------------------------------

@dataclass
class ErrorEtapa:
    """Error de una etapa, con su linea en el .pre y su origen en el fuente."""

    etapa: str
    linea: int
    columna: int
    mensaje: str
    origen: str

    def texto(self) -> str:
        donde = f" en {self.origen}" if self.origen else ""
        columna = f", columna {self.columna}" if self.columna else ""
        # El preprocesador informa lineas del fuente; las demas etapas, del .pre
        archivo = "" if self.etapa == "preprocesador" else " .pre"
        linea = f"linea{archivo} {self.linea}{columna}" if self.linea else "sin linea"
        return f"[{self.etapa.upper()}] {linea}{donde}: {self.mensaje}"


@dataclass
class FilaToken:
    linea: int
    columna: int
    lexema: str
    token: str
    categoria: str
    patron: str
    origen: str


@dataclass
class FilaListado:
    """Una linea del .asm con el codigo reubicable que produjo."""

    numero_linea: int
    fuente: str
    offset: Optional[int]          # offset dentro de .text (None: directiva)
    crudo: bytes
    campos: str
    marcas: List[str] = field(default_factory=list)

    @property
    def bits(self) -> str:
        return " ".join(f"{b:08b}" for b in self.crudo)


@dataclass
class ListadoModulo:
    """Modulo objeto que el ensamblador entrega al enlazador, mapeado a su fuente."""

    nombre: str
    modulo: ModuloObjeto
    filas: List[FilaListado]

    @property
    def informe(self) -> str:
        return self.modulo.informe()


@dataclass
class ResultadoPipeline:
    """Todo lo que muestra la ventana tras compilar un texto fuente."""

    fuente: str
    nombre: str
    direccion_base: int
    compilacion: ResultadoCompilacion
    errores: List[ErrorEtapa]
    lineas_pre: List[Tuple[int, str, str]]                 # (linea, origen, texto)
    macros: List[Tuple[str, str, str]]                     # (nombre, parametros, cuerpo)
    incluidos: List[str]
    tokens: List[FilaToken]
    errores_lexicos: List[str]
    tablas_simbolos: str
    arbol: str
    arbol_anotado: str
    informe_semantico: str
    asm: str
    listados: List[ListadoModulo]
    modo_acceso: str = "enlaces"
    politica_heap: str = "first-fit"
    tam_heap: int = TAMANO_HEAP_DEFECTO

    @property
    def ok(self) -> bool:
        return self.compilacion.ok

    @property
    def etapa_fallida(self) -> Optional[str]:
        return self.errores[0].etapa if self.errores else None

    @property
    def enlace(self) -> Optional[ResultadoEnlace]:
        return self.compilacion.enlace

    def estado_de(self, etapa: str) -> str:
        """'ok', 'error' o 'pendiente' (no se llego a esa etapa)."""
        orden = [clave for clave, _ in ETAPAS]
        if self.ok:
            return "ok"
        fallida = orden.index(self.etapa_fallida)
        posicion = orden.index(etapa)
        if posicion < fallida:
            return "ok"
        return "error" if posicion == fallida else "pendiente"


@dataclass
class ResultadoCarga:
    """La imagen absoluta depositada en RAM por el cargador."""

    base: int
    fin: int
    entrada: int
    direccion_datos: int
    verificada: bool
    volcado_ram: str

    @property
    def tamano(self) -> int:
        return self.fin - self.base


# ---------------------------------------------------------------------------
# Compilacion
# ---------------------------------------------------------------------------

def compilar(
    fuente: str,
    direccion_base: int = DIRECCION_BASE_CODIGO,
    ruta: Optional[Path] = None,
    modo_acceso: str = "enlaces",
    politica_heap: str = "first-fit",
    tam_heap: int = TAMANO_HEAP_DEFECTO,
) -> ResultadoPipeline:
    """
    Compila el texto del editor. Si vino de un archivo, sus #include se buscan
    tambien en la carpeta de ese archivo.
    """
    nombre = ruta.name if ruta is not None else "fuente.spl"
    dirs = [str(ruta.parent)] if ruta is not None else None
    compilacion = CompiladorSPL(
        dirs_inclusion=dirs,
        direccion_base=direccion_base,
        modo_acceso=modo_acceso,
        politica_heap=politica_heap,
        tam_heap=tam_heap,
    ).compilar_texto(fuente)

    pre = compilacion.preprocesamiento
    mapa = pre.mapa_lineas if pre is not None else []

    def origen(linea: int) -> str:
        if 1 <= linea <= len(mapa):
            archivo, linea_fuente = mapa[linea - 1]
            return f"{_nombre_archivo(archivo, nombre)}:{linea_fuente}"
        return ""

    errores = [
        ErrorEtapa(e.etapa, e.linea, e.columna, e.mensaje,
                   origen(e.linea) if e.etapa != "preprocesador" else "")
        for e in compilacion.errores
    ]

    lineas_pre, macros, incluidos = [], [], []
    tokens, errores_lexicos = [], []
    arbol = ""
    if pre is not None:
        lineas_pre = [(i, origen(i), texto) for i, texto in enumerate(pre.texto.splitlines(), 1)]
        macros = [
            (nombre_macro,
             f"({', '.join(macro.params)})" if getattr(macro, "params", None) else "",
             getattr(macro, "cuerpo", None) or str(macro))
            for nombre_macro, macro in pre.macros.items()
        ]
        for archivo, _linea in mapa:
            visto = _nombre_archivo(archivo, nombre)
            if visto != nombre and visto not in incluidos:
                incluidos.append(visto)
        tokens, errores_lexicos = _tokens(pre.texto, origen)
        # El AST de la compilacion ya trae las anotaciones del semantico: la vista
        # sintactica muestra lo que entrega el parser, asi que se analiza de nuevo.
        ast_sintactico, _errores = CompiladorParser().analizar(pre.texto)
        arbol = formatear_ast(ast_sintactico)

    ast = compilacion.ast
    sem = compilacion.resultado_semantico
    ens = compilacion.ensamblado
    listados: List[ListadoModulo] = []
    if ens is not None:
        from enigma64.fpu import CODIGO_FPU_ASM
        from enigma64.runtime import CODIGO_RT_HEAP_ASM, codigo_rt_gc_asm
        from spl.compilador.rt_errores import CODIGO_RT_ERRORES_ASM

        fuentes = {
            "programa": ens.asm_usuario,
            "fpu": CODIGO_FPU_ASM,
            # Runtime RTE enlazado detras del programa (Integrantes 4, 5 y 6)
            "rt_heap": CODIGO_RT_HEAP_ASM,
            "rt_gc": codigo_rt_gc_asm(),
            "rt_errores": CODIGO_RT_ERRORES_ASM,
        }
        # Un modulo inyectado sin fuente conocida (p. ej. un sustituto de pruebas) no se lista
        listados = [_listado(m.nombre, fuentes[m.nombre], m) for m in ens.modulos if m.nombre in fuentes]

    return ResultadoPipeline(
        fuente=fuente,
        nombre=nombre,
        direccion_base=direccion_base,
        compilacion=compilacion,
        errores=errores,
        lineas_pre=lineas_pre,
        macros=macros,
        incluidos=incluidos,
        tokens=tokens,
        errores_lexicos=errores_lexicos,
        tablas_simbolos=compilacion.tablas_lexicas.generar_volcado_texto() if compilacion.tablas_lexicas else "",
        arbol=arbol,
        arbol_anotado=arbol_anotado(ast) if ast is not None and sem is not None else "",
        informe_semantico=sem.tabla.generar_informe() if sem is not None else "",
        asm=compilacion.asm_usuario,
        listados=listados,
        modo_acceso=modo_acceso,
        politica_heap=politica_heap,
        tam_heap=tam_heap,
    )


def _nombre_archivo(archivo: Optional[str], nombre_fuente: str) -> str:
    if not archivo or archivo == "<stdin>":
        return nombre_fuente
    return Path(archivo).name


def _tokens(texto_pre: str, origen) -> Tuple[List[FilaToken], List[str]]:
    """Tokens que reconoce el lexer en el .pre, con la regla (patron) que los produjo."""
    lexer = CompiladorLexer()
    tokens, errores = lexer.tokenizar(texto_pre)
    filas = []
    for tok in tokens:
        lexema = str(tok.value)
        filas.append(FilaToken(
            linea=tok.lineno,
            columna=getattr(tok, "columna", 0),
            lexema=lexema,
            token=tok.type,
            categoria=_CATEGORIAS.get(getattr(tok, "categoria_codigo", None), ""),
            patron=_patron(tok.type, lexema),
            origen=origen(tok.lineno),
        ))
    return filas, [str(e) for e in errores]


def _patron(tipo: str, lexema: str) -> str:
    if tipo in PATRONES:
        return PATRONES[tipo]
    if lexema.lower() in PALABRAS_RESERVADAS:
        return f"palabra reservada '{lexema}' (regla ID: {PATRONES.get('ID', '')})"
    return ""


# ---------------------------------------------------------------------------
# Arbol anotado por el analizador semantico
# ---------------------------------------------------------------------------

def _hijos_con_campo(nodo: NodoAST) -> Iterator[Tuple[str, NodoAST]]:
    for campo in fields(nodo):
        if campo.name in CAMPOS_ANOTACION:
            continue
        valor = getattr(nodo, campo.name)
        if isinstance(valor, NodoAST):
            yield campo.name, valor
        elif isinstance(valor, list):
            for i, elemento in enumerate(valor):
                if isinstance(elemento, NodoAST):
                    yield f"{campo.name}[{i}]", elemento


def _etiqueta(nodo: NodoAST) -> str:
    if isinstance(nodo, EspecificadorTipo):
        return f"EspecificadorTipo '{nodo}'"
    partes = []
    for campo in fields(nodo):
        if campo.name in CAMPOS_ANOTACION or campo.name == "simbolo_idx":
            continue
        valor = getattr(nodo, campo.name)
        if isinstance(valor, (NodoAST, list)) or valor is None or valor is False:
            continue
        partes.append(f"{campo.name}={valor!r}")
    nombre = type(nodo).__name__
    return f"{nombre}({', '.join(partes)})" if partes else nombre


def arbol_anotado(raiz: NodoAST) -> str:
    """El arbol con el tipo que el semantico infirio en cada nodo (': tipo')."""
    lineas: List[str] = []

    def recorrer(nodo: NodoAST, prefijo: str, etiqueta: str, ultimo: bool, es_raiz: bool) -> None:
        tipo = getattr(nodo, "tipo_inferido", None)
        anotacion = f"  : {tipo}" if tipo else ""
        texto = f"{etiqueta}: {_etiqueta(nodo)}" if etiqueta else _etiqueta(nodo)
        rama = "" if es_raiz else ("└─ " if ultimo else "├─ ")
        lineas.append(f"{prefijo}{rama}{texto}{anotacion}")
        hijos = list(_hijos_con_campo(nodo))
        siguiente = prefijo if es_raiz else prefijo + ("   " if ultimo else "│  ")
        for i, (campo, hijo) in enumerate(hijos):
            recorrer(hijo, siguiente, campo, i == len(hijos) - 1, False)

    recorrer(raiz, "", "", True, True)
    return "\n".join(lineas)


# ---------------------------------------------------------------------------
# Ensamblador: codigo reubicable mapeado a su fuente
# ---------------------------------------------------------------------------

_RE_ETIQUETA = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*:")


def _listado(nombre: str, codigo_asm: str, modulo: ModuloObjeto) -> ListadoModulo:
    texto = modulo.seccion(".text").contenido
    indice_text = modulo.indice_seccion(".text")
    marcas = sorted(
        (m for m in modulo.reubicaciones if m.seccion == indice_text), key=lambda m: m.offset
    )
    etiquetas = {s.nombre: s.valor for s in modulo.simbolos if s.seccion == indice_text}
    instrucciones = {num: (off, lon) for off, lon, num in listar_instrucciones(codigo_asm)}

    filas: List[FilaListado] = []
    for numero, linea in enumerate(codigo_asm.splitlines(), 1):
        limpia = re.split(r"[;#]", linea)[0].strip()
        if not limpia:
            continue
        if numero in instrucciones:
            offset, longitud = instrucciones[numero]
            campos, posicion = [], offset
            while posicion < offset + longitud:
                instruccion = decodificar(texto, posicion)
                campos.append(instruccion.texto_campos())
                posicion += instruccion.longitud
            marcas_linea = [
                f"{NOMBRE_REUBICACION[m.tipo]} {modulo.simbolos[m.simbolo].nombre}"
                f"{'' if m.sumando == 0 else f'{m.sumando:+d}'} en .text+0x{m.offset:04X}"
                for m in marcas if offset <= m.offset < offset + longitud
            ]
            filas.append(FilaListado(numero, limpia, offset, texto[offset:offset + longitud],
                                     "  ·  ".join(campos), marcas_linea))
            continue
        etiqueta = _RE_ETIQUETA.match(limpia)
        if etiqueta and etiqueta.group(1) in etiquetas:
            filas.append(FilaListado(numero, limpia, etiquetas[etiqueta.group(1)], b"",
                                     "etiqueta (simbolo del modulo)"))
        elif limpia.lower().startswith(".bss"):
            filas.append(FilaListado(numero, limpia, None, b"",
                                     "reserva en .bss (sin bytes: la llena con ceros el enlazador)"))
    return ListadoModulo(nombre, modulo, filas)


# ---------------------------------------------------------------------------
# Enlazador-Cargador
# ---------------------------------------------------------------------------

def filas_mapa(enlace: ResultadoEnlace) -> List[Tuple[str, ...]]:
    return [
        (f"0x{u.direccion:08X}", f"0x{u.direccion + u.tamano:08X}", str(u.tamano),
         texto_permisos(u.permisos), u.seccion, u.modulo)
        for u in enlace.mapa
    ]


def filas_simbolos(enlace: ResultadoEnlace) -> List[Tuple[str, ...]]:
    return [
        (nombre, f"0x{direccion:08X}", enlace.origen_simbolos.get(nombre, ""))
        for nombre, direccion in sorted(enlace.simbolos.items(), key=lambda par: par[1])
    ]


def filas_reubicaciones(enlace: ResultadoEnlace) -> List[Tuple[str, ...]]:
    return [
        (f"0x{r.direccion_campo:08X}", f"{r.seccion} de {r.modulo} + 0x{r.offset:04X}", r.nombre_tipo,
         r.simbolo, f"0x{r.direccion_simbolo:08X}", f"{r.sumando:+d}",
         " ".join(f"{b:08b}" for b in r.valor))
        for r in enlace.detalle_reubicaciones
    ]


def cargar(resultado: ResultadoPipeline) -> ResultadoCarga:
    """Deposita la imagen absoluta en una RAM nueva y comprueba lo que quedo escrito."""
    binario = resultado.compilacion.binario_e64
    ram, banco = RAMMemory(), BancoRegistros()
    cargador = CargadorEnigma(ram=ram, banco=banco, cpu=CPU(ram=ram, banco=banco))
    cargador.cargar_binario(binario, configurar_cpu=True)
    imagen = bytes(binario.bytes_completos())
    base = binario.direccion_base
    leidos = bytes(
        ram.mem_read(base + i, 1, check_alignment=False)[0] or 0 for i in range(len(imagen))
    )
    volcado = cargador.formatear_binario_bits(
        tamano_codigo=binario.tamano_codigo, tamano_datos=binario.tamano_datos, leer_desde_ram=True
    )
    return ResultadoCarga(
        base=base,
        fin=base + len(imagen),
        entrada=binario.entry_point,
        direccion_datos=resultado.compilacion.direccion_datos,
        verificada=leidos == imagen,
        volcado_ram=volcado,
    )


def ejecutar(resultado: ResultadoPipeline, max_instrucciones: int = 2_000_000) -> ResultadoEjecucion:
    """Ejecuta el binario ya enlazado por la misma vía que F10."""
    sesion = iniciar_sesion(resultado)
    volcado = sesion.cargador.formatear_binario_bits(
        tamano_codigo=sesion._fin_usuario - resultado.direccion_base,
        tamano_datos=0, leer_desde_ram=True,
    )
    while not sesion.detenido:
        if sesion.instrucciones_ejecutadas >= max_instrucciones:
            raise ErrorGeneracion(f"la CPU no alcanzo HLT tras {max_instrucciones} instrucciones")
        sesion.paso()
    estado = sesion.estado_actual()
    estado.volcado_binario_ram = volcado
    return estado


class SesionCPU:
    """Sesion interactiva de la CPU Enigma-64 para ejecutar instruccion por instruccion."""

    def __init__(self, resultado: ResultadoPipeline) -> None:
        if not resultado.ok or resultado.compilacion.binario_e64 is None:
            raise ValueError("No se puede iniciar la CPU con un programa con errores.")
        self.resultado = resultado
        self.compilacion = resultado.compilacion
        self.ram = RAMMemory()
        self.banco = BancoRegistros()
        self.perifericos = Perifericos()
        self.cpu = CPU(ram=self.ram, banco=self.banco, perifericos=self.perifericos)
        self.cargador = CargadorEnigma(ram=self.ram, banco=self.banco, cpu=self.cpu)
        self.cargador.cargar_binario(
            self.compilacion.binario_e64,
            direccion_destino=self.compilacion.direccion_base,
            configurar_cpu=True,
        )
        self._fin_usuario = CompiladorSPL._limite_codigo_usuario(self.compilacion)
        self.pila = HistorialPila(self.compilacion)
        # El mapa y el ensamblador son constantes durante toda la sesión.
        lineas = self.compilacion.asm_completo.splitlines()
        self._instrucciones = {
            pc: lineas[i - 1].split(";", 1)[0].strip()
            for pc, i in self.compilacion.mapa_pc.items() if 1 <= i <= len(lineas)
        }
        self.traza: List[PasoEjecucionCPU] = []
        self.instrucciones_ejecutadas: int = 0

    @property
    def detenido(self) -> bool:
        return self.cpu.detenido

    @property
    def salida_estandar(self) -> str:
        return self.perifericos.pantalla.obtener_texto().rstrip()

    def paso(self) -> Optional[PasoEjecucionCPU]:
        """Ejecuta exactamente una instruccion de la CPU y la agrega a la traza."""
        if self.cpu.detenido:
            return None
        pc_actual = self.banco.pc
        self.cpu.paso_instruccion()
        self.instrucciones_ejecutadas += 1
        snap = self.banco.snapshot()
        regs_snap = snap.get("registros", {})
        nombres_map = {"SP": "R6", "BP": "R7"}
        regs_vals = {
            r: int(regs_snap.get(nombres_map.get(r, r), {}).get("valor", 0))
            for r in REGISTROS_TRAZA
        }
        registro_paso = PasoEjecucionCPU(
            numero=self.instrucciones_ejecutadas,
            pc=pc_actual,
            instruccion=self._instrucciones.get(pc_actual, "?"),
            en_fpu=pc_actual >= self._fin_usuario,
            registros=regs_vals,
            banderas=dict(snap.get("banderas", {})),
            detenido=self.cpu.detenido,
        )
        self.traza.append(registro_paso)
        self.pila.observar(registro_paso, self.ram)
        return registro_paso

    def estado_actual(self) -> ResultadoEjecucion:
        """Instantanea compatible con ResultadoEjecucion del estado actual de la CPU."""
        snap = self.banco.snapshot()
        regs_snap = snap.get("registros", {})
        regs_dict = {
            f"R{i}": int(regs_snap.get(f"R{i}", {}).get("valor", 0))
            for i in range(8)
        }
        regs_dict["PC"] = self.banco.pc
        regs_dict["SR"] = self.banco.sr
        r5_bits = self.banco.leer(5)
        tipo_ret = self.compilacion.tipo_retorno
        valor_ret = None if tipo_ret == "void" else interpretar_valor(tipo_ret, r5_bits)

        globales_ram = []
        for g in self.compilacion.globales:
            if g.tipo.es_escalar and not g.tipo.es_tda:
                dir_abs = self.compilacion.direccion_datos + g.desplazamiento
                dato, _ = self.ram.mem_read(dir_abs, 8)
                val_interp = None if dato is None else interpretar_valor(str(g.tipo), dato)
                globales_ram.append((g.nombre, str(g.tipo), dir_abs, val_interp))

        return EjecucionUI(
            historial=self.pila.hasta_ahora(),
            politica_heap=self.resultado.politica_heap,
            compilacion=self.compilacion,
            valor_retorno=valor_ret,
            r5_bits=r5_bits,
            registros_finales=regs_dict,
            banderas_finales=dict(snap.get("banderas", {})),
            ciclos=self.cpu.ciclos,
            instrucciones_ejecutadas=self.instrucciones_ejecutadas,
            detenido=self.cpu.detenido,
            ram=self.ram,
            cargador=self.cargador,
            volcado_binario_ram="",
            traza=list(self.traza),
            globales_en_ram=globales_ram,
            salida_mmio=self.salida_estandar,
            perifericos=self.perifericos,
        )


def iniciar_sesion(resultado: ResultadoPipeline) -> SesionCPU:
    """Crea una sesion paso a paso lista para ejecutar desde la primera instruccion."""
    return SesionCPU(resultado)


# ---------------------------------------------------------------------------
# Inspeccion del Entorno de Ejecucion (RTE): Pila, Monticulo, GC y MMIO
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class MarcoPila:
    """Un registro de activacion leido desde la RAM de Enigma-64."""

    bp: int
    enlace_control: int
    dir_retorno: int
    enlace_acceso: int
    funcion: str = "Marco"
    nivel: int = 0
    locales: int = 0
    respaldo: int = 0
    adicionales: int = 0
    anterior: Optional[MarcoPila] = field(default=None, repr=False, compare=False)


@dataclass(frozen=True)
class FotoPila:
    """Sólo los marcos vivos en el paso indicado. Las fotos comparten sus antecesores."""

    paso: int
    evento: str
    sp: int
    bp: int
    cima: Optional[MarcoPila]
    profundidad: int
    display: Tuple[Tuple[int, int], ...]

    def marcos(self) -> Iterator[MarcoPila]:
        marco = self.cima
        while marco is not None:
            yield marco
            marco = marco.anterior


@dataclass
class EjecucionUI(ResultadoEjecucion):
    historial: Tuple[FotoPila, ...] = ()
    politica_heap: str = "first-fit"


@dataclass
class ResumenRTE:
    """Foto del Entorno de Ejecucion (pila, display, monticulo con GC tricolor y MMIO)."""

    modo_acceso: str
    politica_heap: str
    tam_heap: int
    sp: int
    bp: int
    sp_minimo: int
    marcos_pila: List[MarcoPila]
    display: List[Tuple[int, int]]
    heap_activo: bool
    estado_heap: Dict[str, int]
    bloques_heap: List[BloqueHeap]
    invariantes_heap: List[str]
    salida_mmio: str
    instrucciones: int
    ciclos: int
    historial: Tuple[FotoPila, ...] = ()

    @property
    def conteo_colores(self) -> Dict[str, int]:
        conteo = {"blanco": 0, "gris": 0, "negro": 0, "libre": 0}
        for b in self.bloques_heap:
            if not b.ocupado:
                conteo["libre"] += 1
            else:
                conteo[b.nombre_color] = conteo.get(b.nombre_color, 0) + 1
        return conteo


def _leer_palabra_segura(ram: RAMMemory, direccion: int) -> Optional[int]:
    if direccion <= 0 or (direccion & 7) != 0:
        return None
    try:
        val, _ = ram.mem_read(direccion, 8)
        return None if val is None else int(val)
    except Exception:
        return None


def _direcciones_display(comp: ResultadoCompilacion) -> Tuple[int, ...]:
    # Mismo límite que .bss DISPLAY del generador. El índice 0 está reservado.
    if not comp.enlace or SIMBOLO_DISPLAY not in comp.enlace.simbolos or not comp.resultado_semantico:
        return ()
    firmas = comp.resultado_semantico.tabla.todas_las_funciones()
    niveles = max((f.profundidad for f in firmas), default=1)
    base = comp.enlace.simbolos[SIMBOLO_DISPLAY]
    return tuple(base + 8 * nivel for nivel in range(1, niveles + 1))


def _leer_display(direcciones: Tuple[int, ...], ram: RAMMemory) -> Tuple[Tuple[int, int], ...]:
    return tuple((nivel, _leer_palabra_segura(ram, direccion) or 0)
                 for nivel, direccion in enumerate(direcciones, start=1))


def _leer_marco(ram: RAMMemory, bp: int, **datos) -> Optional[MarcoPila]:
    if not STACK_START <= bp <= STACK_END - 24 or bp % 8:
        return None
    control, retorno, acceso = (_leer_palabra_segura(ram, bp + k) for k in (0, 8, 16))
    if None in (control, retorno, acceso) or not bp < control <= STACK_END:
        return None
    return MarcoPila(bp, control, retorno, acceso, **datos)


class HistorialPila:
    """Observa ENTER, LEAVE y escrituras del DISPLAY mientras la RAM sigue vigente."""

    def __init__(self, comp: ResultadoCompilacion) -> None:
        firmas = {f"FN_{f.etiqueta}": f for f in comp.resultado_semantico.tabla.todas_las_funciones()}
        # Las etiquetas FN_ son locales al módulo, no aparecen en la tabla global del enlace.
        self.funciones = {
            comp.direccion_base + s.valor: firmas[s.nombre]
            for s in comp.ensamblado.modulos[0].simbolos if s.nombre in firmas
        }
        self.cima: Optional[MarcoPila] = None
        self.profundidad = 0
        self.direcciones = _direcciones_display(comp)
        self.display = tuple((nivel, 0) for nivel in range(1, len(self.direcciones) + 1))
        self.fotos: List[FotoPila] = []
        self.ultimo: Optional[PasoEjecucionCPU] = None

    def _foto(self, paso: PasoEjecucionCPU, evento: str) -> FotoPila:
        return FotoPila(paso.numero, evento, paso.registros["SP"], paso.registros["BP"],
                        self.cima, self.profundidad, self.display)

    def observar(self, paso: PasoEjecucionCPU, ram: RAMMemory) -> None:
        self.ultimo = paso
        ins = paso.instruccion
        bp, sp = paso.registros["BP"], paso.registros["SP"]
        evento = ""
        if paso.detenido:
            evento = "Fin · HLT"
        elif paso.en_fpu:
            return
        elif not self.fotos and bp == sp == STACK_END:
            evento = "Pila inicializada"
        elif paso.pc in self.funciones and ins.startswith("ENTER "):
            f = self.funciones[paso.pc]
            marco = _leer_marco(
                ram, bp, funcion=f.nombre, nivel=f.profundidad, locales=f.tam_locales,
                respaldo=bp - sp - f.tam_locales, adicionales=max(0, f.aridad - 4) * 8,
                anterior=self.cima,
            )
            if marco is not None:
                self.cima = marco
                self.profundidad += 1
                evento = f"ENTER · {marco.funcion}"
        elif ins == "LEAVE" and self.cima:
            evento = f"LEAVE · {self.cima.funcion}"
            self.cima = self.cima.anterior
            self.profundidad -= 1
        elif self.display and ins.startswith("STORE "):
            actual = _leer_display(self.direcciones, ram)
            if actual != self.display:
                nivel = next(n for (n, a), (_, b) in zip(actual, self.display) if a != b)
                self.display = actual
                evento = f"DISPLAY[{nivel}] " + ("actualizado" if actual[nivel - 1][1] == bp else "restaurado")
        elif ins.startswith("CALL FN_") or ins == "RET":
            evento = ins
        if evento:
            self.fotos.append(self._foto(paso, evento))

    def hasta_ahora(self) -> Tuple[FotoPila, ...]:
        # F10 permite detenerse también entre dos eventos sin alterar el historial.
        fotos = tuple(self.fotos)
        if self.ultimo and (not fotos or fotos[-1].paso != self.ultimo.numero):
            return fotos + (self._foto(self.ultimo, self.ultimo.instruccion),)
        return fotos


def inspeccionar_rte(
    ejecucion: ResultadoEjecucion,
    *,
    modo_acceso: Optional[str] = None,
    politica_heap: Optional[str] = None,
    tam_heap: Optional[int] = None,
) -> ResumenRTE:
    """Extrae el estado de pila, DISPLAY, monticulo tricolor y pantalla MMIO."""
    comp = ejecucion.compilacion
    simbolos = dict(comp.enlace.simbolos) if comp.enlace is not None else {}

    sp = int(ejecucion.registros_finales.get("R6", 0))
    bp = int(ejecucion.registros_finales.get("R7", 0))
    # Las primeras instrucciones construyen SP por fragmentos (1, 65536, ...).
    sp_min = min((p.registros["SP"] for p in ejecucion.traza
                  if STACK_START <= p.registros["SP"] <= STACK_END), default=STACK_END)
    historial = ejecucion.historial if isinstance(ejecucion, EjecucionUI) else ()
    if historial:
        actual = historial[-1]
        marcos = list(actual.marcos())
        display = list(actual.display)
    else:
        # Resultados procedentes de la CLI sólo disponen de la RAM final.
        marcos = []
        cursor = bp
        while (marco := _leer_marco(ejecucion.ram, cursor)) is not None:
            marcos.append(marco)
            cursor = marco.enlace_control
        display = list(_leer_display(_direcciones_display(comp), ejecucion.ram))

    # Estado del monticulo y bloques con color tricolor del GC
    heap_activo = False
    estado_heap: Dict[str, int] = {}
    bloques: List[BloqueHeap] = []
    invariantes: List[str] = []
    if SIMBOLO_ESTADO_HEAP in simbolos:
        dir_est = simbolos[SIMBOLO_ESTADO_HEAP]
        est = leer_estado_heap(ejecucion.ram, dir_est)
        if est.get("base", 0) != 0 and est.get("fin", 0) > est.get("base", 0):
            heap_activo = True
            estado_heap = est
            bloques = leer_bloques_heap(ejecucion.ram, dir_est)
            invariantes = verificar_invariantes(bloques, est["base"], est["fin"])

    modo = modo_acceso or ("display" if SIMBOLO_DISPLAY in simbolos else "enlaces")
    politica_est = (
        "best-fit" if estado_heap.get("politica") == 1 else "first-fit"
    ) if heap_activo else "first-fit"
    politica = politica_heap or (ejecucion.politica_heap if isinstance(ejecucion, EjecucionUI) else politica_est)
    tam = tam_heap if tam_heap is not None else (
        (estado_heap["fin"] - estado_heap["base"]) if heap_activo else TAMANO_HEAP_DEFECTO
    )

    return ResumenRTE(
        modo_acceso=modo,
        politica_heap=politica,
        tam_heap=tam,
        sp=sp,
        bp=bp,
        sp_minimo=sp_min,
        marcos_pila=marcos,
        display=display,
        heap_activo=heap_activo,
        estado_heap=estado_heap,
        bloques_heap=bloques,
        invariantes_heap=invariantes,
        salida_mmio=ejecucion.salida_mmio,
        instrucciones=ejecucion.instrucciones_ejecutadas,
        ciclos=ejecucion.ciclos,
        historial=historial,
    )


__all__ = [
    "DIR_EJEMPLOS_RTE",
    "EJEMPLOS",
    "EJEMPLOS_FUENTE",
    "FotoPila",
    "ETAPAS",
    "PATRONES",
    "ErrorEtapa",
    "FilaListado",
    "FilaToken",
    "ListadoModulo",
    "MarcoPila",
    "ResultadoCarga",
    "ResultadoPipeline",
    "ResumenRTE",
    "SesionCPU",
    "arbol_anotado",
    "cargar",
    "compilar",
    "ejecutar",
    "ejemplos_rte",
    "filas_mapa",
    "filas_reubicaciones",
    "filas_simbolos",
    "iniciar_sesion",
    "inspeccionar_rte",
]
