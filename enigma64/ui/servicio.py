"""
Servicio de la interfaz del SPL de Enigma-64 (sin tkinter).

Corre la cadena completa sobre un texto fuente y prepara lo que muestra cada
pestana de la ventana:

    1. Codigo fuente        el texto que el usuario escribe o abre
    2. Preprocesador        el .pre, el origen de cada linea y las macros
    3. Compilador           a. tokens  b. arbol sintactico  c. semantico  d. .asm
    4. Ensamblador          el codigo reubicable de cada modulo, linea por linea
    5. Enlazador-Cargador   la imagen absoluta, el mapa, la carga en RAM y la ejecucion

Todo el codigo binario se entrega como texto (0 y 1): no se escribe ni se lee
ningun archivo binario.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Sequence, Tuple

import spl.compilador.lexer as modulo_lexer
from enigma64 import CPU, BancoRegistros, CargadorEnigma, RAMMemory
from enigma64.ensamblador import listar_instrucciones
from spl.compilador.ast_nodos import CAMPOS_ANOTACION, EspecificadorTipo, NodoAST, formatear_ast
from spl.compilador.compilador import CompiladorSPL, ResultadoCompilacion, ResultadoEjecucion
from spl.compilador.generador import DIRECCION_BASE_CODIGO
from spl.compilador.lexer import PALABRAS_RESERVADAS, CompiladorLexer
from spl.compilador.parser import CompiladorParser
from spl.enlazador.binario import decodificar
from spl.enlazador.enlace import ResultadoEnlace
from spl.enlazador.objeto import NOMBRE_REUBICACION, ModuloObjeto, texto_permisos

RAIZ = Path(__file__).resolve().parents[2]
DIR_EJEMPLOS = RAIZ / "spl" / "compilador" / "programas_taller02"

#: Programas del Taller 02 que se ofrecen como ejemplo: (nombre del archivo, ruta).
EJEMPLOS: Tuple[Tuple[str, Path], ...] = tuple(
    (ruta.name, ruta) for ruta in sorted(DIR_EJEMPLOS.glob("*.spl"))
)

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
) -> ResultadoPipeline:
    """
    Compila el texto del editor. Si vino de un archivo, sus #include se buscan
    tambien en la carpeta de ese archivo.
    """
    nombre = ruta.name if ruta is not None else "fuente.spl"
    dirs = [str(ruta.parent)] if ruta is not None else None
    compilacion = CompiladorSPL(dirs_inclusion=dirs, direccion_base=direccion_base).compilar_texto(fuente)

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
    """Carga la imagen y la ejecuta hasta HLT guardando la traza paso a paso."""
    compilador = CompiladorSPL(direccion_base=resultado.direccion_base)
    return compilador.ejecutar(
        resultado.compilacion, paso_a_paso=True, max_instrucciones=max_instrucciones
    )


__all__ = [
    "EJEMPLOS",
    "ETAPAS",
    "PATRONES",
    "ErrorEtapa",
    "FilaListado",
    "FilaToken",
    "ListadoModulo",
    "ResultadoCarga",
    "ResultadoPipeline",
    "arbol_anotado",
    "cargar",
    "compilar",
    "ejecutar",
    "filas_mapa",
    "filas_reubicaciones",
    "filas_simbolos",
]
