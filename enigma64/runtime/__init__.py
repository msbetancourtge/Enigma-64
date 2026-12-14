"""
Runtime de Enigma-64 RTE (SPL v3): administrador de memoria dinámica.

Proyecto Final — Integrante 5. Este paquete entrega al compilador SPL los
módulos reubicables del runtime, siguiendo el mismo patrón que la FPU
(`enigma64/fpu/`): el código vive en ensamblador Enigma-64 y se ensambla con
`ensamblar_modulo` para que el enlazador lo ubique detrás del programa.

`spl/compilador/rt_errores.py` (Integrante 4) descubre este paquete y llama a:

  * ``modulo_rt_heap()`` — ``rt_heap.asm``: RT_HEAP_INIT, RT_ALLOC, RT_FREE,
    RT_CHECK_STACK y RT_HEAP_LIBERAR_BLOQUE, con el estado en la reserva
    ``.bss RT_HEAP_ESTADO``.
  * ``modulo_rt_gc()`` — ``rt_gc.asm`` del Integrante 6 cuando exista; mientras
    tanto, un recolector nulo (``RT_GC_COLLECT`` que no libera nada) para que
    RT_ALLOC enlace y, sin espacio, termine en «memoria agotada».

Además ofrece, en Python puro:

  * Las constantes del formato de bloque y del estado (contrato §5 del plan).
  * ``leer_estado_heap`` / ``leer_bloques_heap``: lectura del montículo vivo en
    la RAM del emulador (para el panel RTE de la GUI y para las pruebas).
  * ``ModeloMonticulo``: modelo de referencia del mismo algoritmo, que las
    pruebas contrastan bloque a bloque contra la ejecución en la CPU.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from ..ensamblador import ensamblar_modulo

# ---------------------------------------------------------------------------
# 1. Fuentes ensamblador
# ---------------------------------------------------------------------------

DIRECTORIO_RUNTIME: Path = Path(__file__).resolve().parent
RUTA_RT_HEAP_ASM: Path = DIRECTORIO_RUNTIME / "rt_heap.asm"
RUTA_RT_GC_ASM: Path = DIRECTORIO_RUNTIME / "rt_gc.asm"

CODIGO_RT_HEAP_ASM: str = RUTA_RT_HEAP_ASM.read_text(encoding="utf-8")

CODIGO_RT_GC_NULO_ASM: str = """\
; Recolector nulo (Integrante 5): ocupa el lugar de rt_gc.asm (Integrante 6)
; mientras no exista. RT_GC_COLLECT(R1 = sp, R2 = bp) no libera nada, asi que
; RT_ALLOC, al no encontrar hueco, termina en RT_ERROR(memoria agotada).
RT_GC_COLLECT:
    ADD R5, R0, R0                ; R5 = 0 bytes recuperados
    RET
"""

# ---------------------------------------------------------------------------
# 2. Contrato: rutinas, códigos de error y políticas
# ---------------------------------------------------------------------------

RUTINA_HEAP_INIT: str = "RT_HEAP_INIT"
RUTINA_ALLOC: str = "RT_ALLOC"
RUTINA_FREE: str = "RT_FREE"
RUTINA_CHECK_STACK: str = "RT_CHECK_STACK"
RUTINA_LIBERAR_BLOQUE: str = "RT_HEAP_LIBERAR_BLOQUE"
RUTINA_GC_COLLECT: str = "RT_GC_COLLECT"
SIMBOLO_ESTADO_HEAP: str = "RT_HEAP_ESTADO"

RUTINAS_RT_HEAP_EXPORTADAS: Tuple[str, ...] = (
    RUTINA_HEAP_INIT,
    RUTINA_ALLOC,
    RUTINA_FREE,
    RUTINA_CHECK_STACK,
    RUTINA_LIBERAR_BLOQUE,
)

# Copia de spl/compilador/rt_errores.py (este paquete no importa spl para no
# crear un ciclo enigma64 <-> spl; una prueba exige que coincidan).
ERR_RECURSION: int = 1
ERR_CHOQUE: int = 2
ERR_NULL: int = 3
ERR_DOUBLE_FREE: int = 4
ERR_OOM: int = 5
ERR_PTR_INVALIDO: int = 6

POLITICA_FIRST_FIT: int = 0
POLITICA_BEST_FIT: int = 1
POLITICAS: Dict[str, int] = {"first-fit": POLITICA_FIRST_FIT, "best-fit": POLITICA_BEST_FIT}

# ---------------------------------------------------------------------------
# 3. Formato del bloque (etiquetas de frontera) y del estado
# ---------------------------------------------------------------------------

PALABRA: int = 8
TAM_CABECERA: int = 24          # tamano_util | flags | sig_hdr
TAM_PIE: int = 8                # tamano_util | ocupado
SOBRECARGA_BLOQUE: int = TAM_CABECERA + TAM_PIE
TAM_BLOQUE_MINIMO: int = SOBRECARGA_BLOQUE + PALABRA   # 40 B

OFF_HDR_TAMANO: int = 0
OFF_HDR_FLAGS: int = 8
OFF_HDR_SIG: int = 16

FLAG_OCUPADO: int = 0x1
MASCARA_COLOR: int = 0x6        # bits 1..2
DESPL_COLOR: int = 1
FLAG_LIBERADO: int = 0x8
COLOR_BLANCO, COLOR_GRIS, COLOR_NEGRO = 0, 1, 2
NOMBRES_COLOR: Dict[int, str] = {COLOR_BLANCO: "blanco", COLOR_GRIS: "gris", COLOR_NEGRO: "negro"}

# Campos de RT_HEAP_ESTADO (offset en bytes)
OFF_EST_BASE: int = 0
OFF_EST_FIN: int = 8
OFF_EST_POLITICA: int = 16
OFF_EST_TOPE: int = 24
OFF_EST_LISTO: int = 32
OFF_EST_N_ALLOC: int = 40
OFF_EST_N_FREE: int = 48
OFF_EST_N_FUSIONES: int = 56
OFF_EST_BYTES_OCUPADOS: int = 64
OFF_EST_N_GC: int = 72
OFF_EST_VISITAS: int = 80
OFF_EST_LIMITE_PILA: int = 88
OFF_EST_N_DIVISIONES: int = 96
OFF_EST_PICO_OCUPADO: int = 104
OFF_EST_RAICES_ESTATICAS: int = 112
TAM_ESTADO_HEAP: int = 120

CAMPOS_ESTADO: Dict[str, int] = {
    "base": OFF_EST_BASE,
    "fin": OFF_EST_FIN,
    "politica": OFF_EST_POLITICA,
    "tope": OFF_EST_TOPE,
    "listo": OFF_EST_LISTO,
    "n_alloc": OFF_EST_N_ALLOC,
    "n_free": OFF_EST_N_FREE,
    "n_fusiones": OFF_EST_N_FUSIONES,
    "bytes_ocupados": OFF_EST_BYTES_OCUPADOS,
    "n_gc": OFF_EST_N_GC,
    "visitas": OFF_EST_VISITAS,
    "limite_pila": OFF_EST_LIMITE_PILA,
    "n_divisiones": OFF_EST_N_DIVISIONES,
    "pico_ocupado": OFF_EST_PICO_OCUPADO,
    "raices_estaticas": OFF_EST_RAICES_ESTATICAS,
}

PILA_INICIAL: int = 0xF0000000
TAM_PILA_MAXIMA: int = 64 * 1024
LIMITE_PILA_DEFECTO: int = PILA_INICIAL - TAM_PILA_MAXIMA   # 0xEFFF0000


# ---------------------------------------------------------------------------
# 4. Módulos reubicables para el enlazador
# ---------------------------------------------------------------------------

def modulo_rt_heap():
    """rt_heap.asm como ModuloObjeto reubicable (exporta el ABI y RT_HEAP_ESTADO)."""
    return ensamblar_modulo(
        CODIGO_RT_HEAP_ASM, "rt_heap", exportar=RUTINAS_RT_HEAP_EXPORTADAS, entrada=None
    )


def rt_gc_disponible() -> bool:
    """True si el recolector real del Integrante 6 (rt_gc.asm) ya está en el paquete."""
    return RUTA_RT_GC_ASM.is_file()


def codigo_rt_gc_asm() -> str:
    """Fuente del recolector que se enlazará: rt_gc.asm o el recolector nulo."""
    if rt_gc_disponible():
        return RUTA_RT_GC_ASM.read_text(encoding="utf-8")
    return CODIGO_RT_GC_NULO_ASM


def modulo_rt_gc():
    """RT_GC_COLLECT como ModuloObjeto: el de rt_gc.asm o el recolector nulo."""
    return ensamblar_modulo(
        codigo_rt_gc_asm(), "rt_gc", exportar=(RUTINA_GC_COLLECT,), entrada=None
    )


# rt_errores.py lee este atributo para mostrar el ensamblador enlazado.
CODIGO_RT_GC_ASM: str = codigo_rt_gc_asm()


# ---------------------------------------------------------------------------
# 5. Lectura del montículo vivo en la RAM del emulador
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class BloqueHeap:
    """Un bloque del montículo tal como está en memoria."""

    hdr: int
    tamano: int
    flags: int
    sig: int
    pie: int

    @property
    def ptr(self) -> int:
        return self.hdr + TAM_CABECERA

    @property
    def fin(self) -> int:
        return self.hdr + SOBRECARGA_BLOQUE + self.tamano

    @property
    def ocupado(self) -> bool:
        return bool(self.flags & FLAG_OCUPADO)

    @property
    def color(self) -> int:
        return (self.flags & MASCARA_COLOR) >> DESPL_COLOR

    @property
    def nombre_color(self) -> str:
        return NOMBRES_COLOR.get(self.color, f"color{self.color}")

    @property
    def liberado(self) -> bool:
        return bool(self.flags & FLAG_LIBERADO)

    @property
    def pie_consistente(self) -> bool:
        return self.pie == (self.tamano | (FLAG_OCUPADO if self.ocupado else 0))


def _leer_palabra(ram, direccion: int) -> int:
    valor, _estado = ram.mem_read(direccion, 8, check_alignment=True)
    return int(valor or 0)


def leer_estado_heap(ram, direccion_estado: int) -> Dict[str, int]:
    """Campos de RT_HEAP_ESTADO leídos de la RAM (`direccion_estado` = símbolo enlazado)."""
    return {nombre: _leer_palabra(ram, direccion_estado + off) for nombre, off in CAMPOS_ESTADO.items()}


def leer_bloques_heap(ram, direccion_estado: int, max_bloques: int = 100_000) -> List[BloqueHeap]:
    """Recorre la lista física de bloques (sig_hdr) desde BASE."""
    bloques: List[BloqueHeap] = []
    hdr = _leer_palabra(ram, direccion_estado + OFF_EST_BASE)
    while hdr != 0:
        if len(bloques) >= max_bloques:
            raise RuntimeError("lista de bloques del montículo sin fin (¿cabecera corrupta?)")
        tamano = _leer_palabra(ram, hdr + OFF_HDR_TAMANO)
        bloques.append(
            BloqueHeap(
                hdr=hdr,
                tamano=tamano,
                flags=_leer_palabra(ram, hdr + OFF_HDR_FLAGS),
                sig=_leer_palabra(ram, hdr + OFF_HDR_SIG),
                pie=_leer_palabra(ram, hdr + TAM_CABECERA + tamano),
            )
        )
        hdr = bloques[-1].sig
    return bloques


def verificar_invariantes(bloques: List[BloqueHeap], base: int, fin: int) -> List[str]:
    """
    Invariantes del montículo; devuelve la lista de violaciones (vacía si está sano):
    bloques contiguos que cubren [base, fin), tamaños múltiplo de 8, pie coherente
    con la cabecera y ningún par de bloques libres vecinos (fusión inmediata).
    """
    errores: List[str] = []
    esperado = base
    for i, b in enumerate(bloques):
        if b.hdr != esperado:
            errores.append(f"bloque {i} en 0x{b.hdr:X}, se esperaba 0x{esperado:X}")
        if b.tamano % PALABRA != 0 or b.tamano < PALABRA:
            errores.append(f"bloque {i} con tamano {b.tamano}")
        if not b.pie_consistente:
            errores.append(f"bloque {i}: pie 0x{b.pie:X} no coincide con la cabecera")
        if i > 0 and not b.ocupado and not bloques[i - 1].ocupado:
            errores.append(f"bloques {i - 1} y {i} libres y vecinos sin fusionar")
        sig_esperado = b.fin if b.fin < fin else 0
        if b.sig != sig_esperado:
            errores.append(f"bloque {i}: sig 0x{b.sig:X}, se esperaba 0x{sig_esperado:X}")
        esperado = b.fin
    if bloques and esperado != fin:
        errores.append(f"los bloques terminan en 0x{esperado:X}, el montículo en 0x{fin:X}")
    return errores


# ---------------------------------------------------------------------------
# 6. Modelo de referencia en Python (mismo algoritmo que rt_heap.asm)
# ---------------------------------------------------------------------------

class ErrorModeloHeap(Exception):
    """Error en tiempo de ejecución que el runtime reportaría con RT_ERROR."""

    def __init__(self, codigo: int, mensaje: str) -> None:
        super().__init__(mensaje)
        self.codigo = codigo


@dataclass
class _BloqueModelo:
    hdr: int
    tamano: int
    ocupado: bool


@dataclass
class ModeloMonticulo:
    """
    Modelo de referencia del administrador: lista de bloques en orden de
    direcciones con cabecera de 24 B y pie de 8 B, first-fit o best-fit,
    división si el sobrante alcanza un bloque mínimo y fusión inmediata.
    Las pruebas comparan sus direcciones y su lista de bloques con la CPU.
    """

    base: int
    tamano_total: int
    politica: int = POLITICA_FIRST_FIT
    bloques: List[_BloqueModelo] = field(default_factory=list)
    visitas: int = 0
    n_fusiones: int = 0
    n_divisiones: int = 0

    def __post_init__(self) -> None:
        self.tamano_total -= self.tamano_total % PALABRA
        self.fin = self.base + self.tamano_total
        self.bloques = []
        if self.tamano_total >= TAM_BLOQUE_MINIMO:
            self.bloques.append(_BloqueModelo(self.base, self.tamano_total - SOBRECARGA_BLOQUE, False))

    @staticmethod
    def redondear(n: int) -> int:
        n = PALABRA if n <= 0 else n
        return (n + PALABRA - 1) // PALABRA * PALABRA

    def _buscar(self, n: int) -> Optional[int]:
        elegido: Optional[int] = None
        for i, b in enumerate(self.bloques):
            self.visitas += 1
            if b.ocupado or b.tamano < n:
                continue
            if self.politica != POLITICA_BEST_FIT:
                return i
            if elegido is None or b.tamano < self.bloques[elegido].tamano:
                elegido = i
                if b.tamano == n:
                    return i
        return elegido

    def reservar(self, n: int) -> int:
        """Devuelve el puntero al payload (hdr + 24) o lanza ERR_OOM."""
        n = self.redondear(n)
        i = self._buscar(n)
        if i is None:
            raise ErrorModeloHeap(ERR_OOM, "memoria agotada")
        b = self.bloques[i]
        sobrante = b.tamano - n
        if sobrante >= TAM_BLOQUE_MINIMO:
            resto = _BloqueModelo(b.hdr + SOBRECARGA_BLOQUE + n, sobrante - SOBRECARGA_BLOQUE, False)
            b.tamano = n
            self.bloques.insert(i + 1, resto)
            self.n_divisiones += 1
        b.ocupado = True
        return b.hdr + TAM_CABECERA

    def liberar(self, ptr: int) -> None:
        if ptr == 0:
            raise ErrorModeloHeap(ERR_NULL, "puntero nulo")
        hdr = ptr - TAM_CABECERA
        if not self.bloques or ptr % PALABRA != 0 or hdr < self.base:
            raise ErrorModeloHeap(ERR_PTR_INVALIDO, "puntero invalido")
        for i, b in enumerate(self.bloques):
            fin = b.hdr + SOBRECARGA_BLOQUE + b.tamano
            if b.hdr == hdr or b.hdr < hdr < fin:
                if not b.ocupado:
                    raise ErrorModeloHeap(ERR_DOUBLE_FREE, "doble liberacion")
                if b.hdr != hdr:
                    raise ErrorModeloHeap(ERR_PTR_INVALIDO, "puntero invalido")
                self._liberar_indice(i)
                return
        raise ErrorModeloHeap(ERR_PTR_INVALIDO, "puntero invalido")

    def _liberar_indice(self, i: int) -> None:
        b = self.bloques[i]
        b.ocupado = False
        if i + 1 < len(self.bloques) and not self.bloques[i + 1].ocupado:
            b.tamano += SOBRECARGA_BLOQUE + self.bloques.pop(i + 1).tamano
            self.n_fusiones += 1
        if i > 0 and not self.bloques[i - 1].ocupado:
            self.bloques[i - 1].tamano += SOBRECARGA_BLOQUE + self.bloques.pop(i).tamano
            self.n_fusiones += 1

    def lista(self) -> List[Tuple[int, int, bool]]:
        """(hdr, tamano_util, ocupado) de cada bloque, en orden de direcciones."""
        return [(b.hdr, b.tamano, b.ocupado) for b in self.bloques]

    @property
    def bytes_ocupados(self) -> int:
        return sum(b.tamano for b in self.bloques if b.ocupado)

    @property
    def bytes_libres(self) -> int:
        return sum(b.tamano for b in self.bloques if not b.ocupado)

    @property
    def mayor_hueco(self) -> int:
        return max((b.tamano for b in self.bloques if not b.ocupado), default=0)


__all__ = [
    "CODIGO_RT_HEAP_ASM",
    "CODIGO_RT_GC_ASM",
    "CODIGO_RT_GC_NULO_ASM",
    "RUTA_RT_HEAP_ASM",
    "RUTA_RT_GC_ASM",
    "RUTINA_HEAP_INIT",
    "RUTINA_ALLOC",
    "RUTINA_FREE",
    "RUTINA_CHECK_STACK",
    "RUTINA_LIBERAR_BLOQUE",
    "RUTINA_GC_COLLECT",
    "RUTINAS_RT_HEAP_EXPORTADAS",
    "SIMBOLO_ESTADO_HEAP",
    "ERR_RECURSION",
    "ERR_CHOQUE",
    "ERR_NULL",
    "ERR_DOUBLE_FREE",
    "ERR_OOM",
    "ERR_PTR_INVALIDO",
    "POLITICA_FIRST_FIT",
    "POLITICA_BEST_FIT",
    "POLITICAS",
    "TAM_CABECERA",
    "TAM_PIE",
    "SOBRECARGA_BLOQUE",
    "TAM_BLOQUE_MINIMO",
    "FLAG_OCUPADO",
    "FLAG_LIBERADO",
    "MASCARA_COLOR",
    "CAMPOS_ESTADO",
    "TAM_ESTADO_HEAP",
    "OFF_EST_RAICES_ESTATICAS",
    "LIMITE_PILA_DEFECTO",
    "TAM_PILA_MAXIMA",
    "BloqueHeap",
    "ModeloMonticulo",
    "ErrorModeloHeap",
    "modulo_rt_heap",
    "modulo_rt_gc",
    "rt_gc_disponible",
    "codigo_rt_gc_asm",
    "leer_estado_heap",
    "leer_bloques_heap",
    "verificar_invariantes",
]
