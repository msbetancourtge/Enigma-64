"""
Servicio de la pestana de traduccion CacaoCore-64 -> Enigma-64 (Tarea 27).

Envuelve el traductor LEX del grupo (`spl.traductor`) y lo compone con la RAM,
el cargador y la Unidad de Control de la maquina compartida. El panel recibe
este unico servicio y nunca importa ni el traductor ni el hardware:

  * traducir   fuente CacaoCore -> codigo Enigma-64 (ply.lex de los integrantes
               1, 2 y 4) y ensamblado con `enigma64.ensamblador`;
  * enviar     el binario entra por `CargadorEnigma` en 0x00200000 y los datos
               de `.data` se siembran en RAM con el enlace del Integrante 4;
  * ejecutar   corre la CPU hasta HLT y lee las variables de vuelta en RAM.

Si el traductor no se puede importar (por ejemplo, falta `ply`), el servicio
queda no disponible y el panel lo explica en pantalla.

Autor: Integrante 5 Maicol Sebastian Olarte Ramirez - Interfaz de usuario
"""

from __future__ import annotations

import pathlib
import re
from typing import Any, Dict, List, Optional, Tuple

from .puertos import ServicioBase, ServicioNoDisponible

# ---------------------------------------------------------------------------
# Importacion defensiva del traductor y del ensamblador
# ---------------------------------------------------------------------------

try:
    from spl.traductor import (  # type: ignore
        ProcesadorDirectivasCacao, precargar_datos_en_ram, traducir_texto,
    )
    from spl.traductor.traductor import BASE_CODIGO, BASE_DATOS  # type: ignore
    from ...ensamblador import ensamblar  # type: ignore
    _FALLO_TRADUCTOR = ""
except Exception as exc:  # pragma: no cover - solo si falta el modulo
    traducir_texto = ensamblar = None  # type: ignore
    BASE_CODIGO, BASE_DATOS = 0x00200000, 0x00201000
    _FALLO_TRADUCTOR = f"{type(exc).__name__}: {exc}"

#: Carpeta con los .asm de CacaoCore que trae el traductor.
DIR_EJEMPLOS = pathlib.Path(__file__).resolve().parents[3] / "spl" / "traductor" / "ejemplos"

#: Cada linea emitida por el traductor termina en "; L<n>: <instruccion>".
_ORIGEN = re.compile(r";\s*L(\d+):")

#: Resultados oficiales de la Tarea 10 para los tres algoritmos clasicos,
#: por nombre de archivo: (etiqueta, {variable: valor esperado}).
ESPERADOS: Dict[str, Tuple[str, Dict[str, int]]] = {
    "cacao_euclides": ("MCD(48, 18) = 6", {"a": 6, "b": 6}),
    "cacao_factorial": ("5! = 120", {"fact": 120}),
    "cacao_fibonacci": ("Fibonacci = [0, 1, 1, 2, 3, 5, 8]",
                        {"fib": 0, "fib1": 1, "fib2": 1, "fib3": 2,
                         "fib4": 3, "fib5": 5, "fib6": 8}),
}


def _con_signo(valor: int) -> int:
    return valor - (1 << 64) if valor >> 63 else valor


class AdaptadorTraduccion(ServicioBase):
    """
    Servicio compuesto: traductor LEX + cargador + RAM + CPU.

    Igual que el de algoritmos, junta varios modulos para que el panel siga
    recibiendo un solo servicio.
    """

    nombre = "Traductor CacaoCore-64 -> Enigma-64"
    modulo = "spl.traductor"

    def __init__(self, memoria: Optional[Any] = None,
                 cargador: Optional[Any] = None,
                 cpu: Optional[Any] = None) -> None:
        self.memoria = memoria
        self.cargador = cargador
        self.cpu = cpu

        motivo = _FALLO_TRADUCTOR
        if not motivo:
            faltan = [
                nombre for nombre, servicio in (("memoria", memoria), ("cargador", cargador))
                if servicio is None or not servicio.disponible
            ]
            if faltan:
                motivo = f"faltan los modulos: {', '.join(faltan)}"
        super().__init__(disponible=not motivo, motivo=motivo)

    # -- fuentes ------------------------------------------------------------

    def ejemplos(self) -> List[Dict[str, Any]]:
        """
        Los .asm de CacaoCore que trae el traductor, con los tres algoritmos
        clasicos primero. Se omiten las salidas ya traducidas (`*_enigma.asm`).
        """
        if not DIR_EJEMPLOS.is_dir():
            return []
        rutas = [r for r in DIR_EJEMPLOS.glob("*.asm") if not r.stem.endswith("_enigma")]
        rutas.sort(key=lambda r: (r.stem not in ESPERADOS, r.stem))
        return [
            {"clave": r.stem, "nombre": r.name, "ruta": str(r),
             "esperado": ESPERADOS.get(r.stem, (None, {}))[0]}
            for r in rutas
        ]

    def leer_archivo(self, ruta: str) -> str:
        return pathlib.Path(ruta).read_text(encoding="utf-8")

    # -- traduccion ---------------------------------------------------------

    def traducir(self, fuente: str) -> Dict[str, Any]:
        """
        Traduce y ensambla. Nunca lanza por un programa mal escrito: los
        errores vuelven en el diccionario para que el panel los pinte.
        """
        self.exigir()
        resultado = traducir_texto(fuente)
        lineas = resultado.codigo.splitlines()

        # linea de Enigma-64 (1-based) -> linea de CacaoCore que la origino
        correspondencia: Dict[int, int] = {}
        for numero, linea in enumerate(lineas, start=1):
            coincidencia = _ORIGEN.search(linea)
            if coincidencia:
                correspondencia[numero] = int(coincidencia.group(1))

        binario: Optional[bytes] = None
        error_ensamblado = ""
        if resultado.ok:
            try:
                binario = bytes(ensamblar(resultado.codigo, direccion_base=BASE_CODIGO))
            except Exception as exc:
                error_ensamblado = f"{type(exc).__name__}: {exc}"
            if binario is not None and BASE_CODIGO + len(binario) > BASE_DATOS:
                error_ensamblado = (f"el codigo ({len(binario)} bytes) se solapa con "
                                    f".data en 0x{BASE_DATOS:08X}")
                binario = None

        return {
            "fuente": fuente,
            "codigo": resultado.codigo,
            "errores": list(resultado.errores),
            "avisos": list(resultado.avisos),
            "variables": dict(resultado.variables),
            "registros": list(resultado.tabla.filas()),
            "acc_observable": resultado.acc_observable,
            "correspondencia": correspondencia,
            "binario": binario,
            "error_ensamblado": error_ensamblado,
            "ok": resultado.ok and binario is not None,
            "base_codigo": BASE_CODIGO,
            "base_datos": BASE_DATOS,
        }

    # -- carga --------------------------------------------------------------

    def enviar_a_ram(self, traduccion: Dict[str, Any]) -> Dict[str, Any]:
        """
        Deposita el binario con `CargadorEnigma` en 0x00200000 (PC y SP quedan
        configurados) y siembra los valores iniciales de `.data`.
        """
        self.exigir()
        if not traduccion.get("ok"):
            raise ValueError("la traduccion tiene errores; no se puede cargar")
        informe = self.cargador.cargar_bytes(
            traduccion["binario"], destino=BASE_CODIGO,
            punto_entrada=BASE_CODIGO, configurar_cpu=True,
        )
        mapa = ProcesadorDirectivasCacao(base_datos=BASE_DATOS).procesar(traduccion["fuente"])
        informe["bytes_datos"] = precargar_datos_en_ram(
            self.memoria.ram, mapa, cargador=self.cargador.cargador)
        return informe

    # -- ejecucion ----------------------------------------------------------

    @property
    def puede_ejecutar(self) -> bool:
        return self.cpu is not None and self.cpu.disponible

    def ejecutar(self, max_ciclos: int = 1_000_000) -> Dict[str, Any]:
        if not self.puede_ejecutar:
            raise ServicioNoDisponible(
                "Ejecutar el programa traducido necesita la Unidad de Control "
                "(enigma64/cpu.py, Integrante 3)."
            )
        return self.cpu.ejecutar(max_ciclos)

    def leer_variables(self, traduccion: Dict[str, Any]) -> List[Tuple[str, int, Optional[int]]]:
        """(nombre, direccion, valor con signo) de cada variable de `.data`."""
        self.exigir()
        filas = []
        for nombre, direccion in traduccion["variables"].items():
            valor, _estado = self.memoria.leer(direccion, 8)
            filas.append((nombre, direccion, None if valor is None else _con_signo(valor)))
        return filas

    def verificar(self, clave: str, traduccion: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """
        Contrasta las variables en RAM con el resultado oficial de la Tarea 10.
        None si el programa no es uno de los tres algoritmos clasicos.
        """
        if clave not in ESPERADOS:
            return None
        etiqueta, esperados = ESPERADOS[clave]
        leidos = {nombre: valor for nombre, _d, valor in self.leer_variables(traduccion)}
        obtenidos = {nombre: leidos.get(nombre) for nombre in esperados}
        return {"ok": obtenidos == esperados, "etiqueta": etiqueta,
                "esperado": dict(esperados), "obtenido": obtenidos}


# ===========================================================================
# Taller 02: Compilador SPL -> Enigma-64 (generador de expresiones, Integrante 5)
# ===========================================================================
#
# Segundo servicio del mismo modulo. Compone el compilador SPL (lexer, parser,
# semantico y generador de expresiones) con la RAM, el cargador, el banco y la
# Unidad de Control compartidos, para que el panel pueda:
#
#   * compilar   declaraciones + expresion SPL -> .asm comentado + binario 0/1;
#   * cargar     el binario por CargadorEnigma en 0x00200000 y sembrar las
#                globales en DATOS (la direccion que fijo el enlazador);
#   * avanzar    instruccion por instruccion (traza de R1..R5, SP, BP y ZNCV),
#                con la opcion de atravesar cada CALL de la FPU en un solo paso;
#   * ejecutar   hasta HLT y leer R5 (RV) interpretado segun el tipo SPL.

import math

try:
    from spl.compilador.generador import (  # type: ignore
        CompilacionExpresion, compilar_expresion_spl, formatear_binario,
        interpretar_valor, paso_desde_instantanea, valores_iniciales,
    )
    _FALLO_COMPILADOR = ""
except Exception as exc:  # pragma: no cover - solo si falta ply o el compilador
    compilar_expresion_spl = None  # type: ignore
    _FALLO_COMPILADOR = f"{type(exc).__name__}: {exc}"


#: Programas de demostracion: (clave, nombre, declaraciones, expresion, esperado).
EJEMPLOS_SPL: Tuple[Dict[str, Any], ...] = (
    {"clave": "aritmetica_entera", "nombre": "Aritmetica entera de 64 bits",
     "declaraciones": "int a = 20;\nint b = -6;",
     "expresion": "a * b + a / b - a % b", "esperado": -125},
    {"clave": "bits_y_modulo", "nombre": "Operadores de bits y modulo",
     "declaraciones": "int x = 0x5A;",
     "expresion": "(x & 0x0F) << 4 | x % 7", "esperado": 166},
    {"clave": "flotante_mixto", "nombre": "IEEE 754 con coercion int -> float",
     "declaraciones": "float g = 4.0;\nint k = 3;",
     "expresion": "g * 2.5 + k", "esperado": 13.0},
    {"clave": "newton_raiz", "nombre": "Un paso de Newton-Raphson para raiz de 2",
     "declaraciones": "float x = 2.0;\nfloat r = 1.5;",
     "expresion": "(r + x / r) / 2.0", "esperado": (1.5 + 2.0 / 1.5) / 2.0},
    {"clave": "comparacion_logica", "nombre": "Comparaciones int/float y &&",
     "declaraciones": "int n = 7;\nfloat t = 0.5;",
     "expresion": "n % 2 == 1 && t < 1.0", "esperado": 1},
    {"clave": "cortocircuito", "nombre": "Cortocircuito: b != 0 protege a / b",
     "declaraciones": "int a = 10;\nint b = 0;",
     "expresion": "b != 0 && a / b > 1", "esperado": 0},
    {"clave": "constantes_sizeof", "nombre": "const y sizeof resueltos en compilacion",
     "declaraciones": "const int N = 10;\nint v[N];",
     "expresion": "sizeof(v) / sizeof(int) == N", "esperado": 1},
)


class AdaptadorCompiladorSPL(ServicioBase):
    """
    Servicio compuesto: compilador SPL + cargador + RAM + banco + CPU.

    Guarda la ultima compilacion cargada para traducir cada PC de la traza a
    su instruccion del .asm y saber si esta dentro de la biblioteca FPU.
    """

    nombre = "Compilador SPL (expresiones, ALU y FPU)"
    modulo = "spl.compilador.generador"

    def __init__(self, memoria: Optional[Any] = None, cargador: Optional[Any] = None,
                 cpu: Optional[Any] = None, registros: Optional[Any] = None) -> None:
        self.memoria = memoria
        self.cargador = cargador
        self.cpu = cpu
        self.registros = registros
        self.cargada: Optional["CompilacionExpresion"] = None
        self.pasos = 0

        motivo = _FALLO_COMPILADOR
        if not motivo:
            faltan = [
                nombre for nombre, servicio in (("memoria", memoria), ("cargador", cargador),
                                                ("registros", registros))
                if servicio is None or not servicio.disponible
            ]
            if faltan:
                motivo = f"faltan los modulos: {', '.join(faltan)}"
        super().__init__(disponible=not motivo, motivo=motivo)

    # -- fuentes ------------------------------------------------------------

    def ejemplos(self) -> List[Dict[str, Any]]:
        return [dict(e) for e in EJEMPLOS_SPL]

    def ejemplo(self, clave: str) -> Optional[Dict[str, Any]]:
        return next((dict(e) for e in EJEMPLOS_SPL if e["clave"] == clave), None)

    # -- compilacion --------------------------------------------------------

    def compilar(self, expresion: str, declaraciones: str = "") -> "CompilacionExpresion":
        """Nunca lanza por un programa mal escrito: los errores vienen en .errores."""
        self.exigir()
        return compilar_expresion_spl(expresion, declaraciones)

    def binario_en_bits(self, comp: "CompilacionExpresion", incluir_fpu: bool = False) -> str:
        return formatear_binario(comp, incluir_fpu=incluir_fpu)

    # -- carga --------------------------------------------------------------

    def enviar_a_ram(self, comp: "CompilacionExpresion",
                     valores: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Reinicia la CPU, carga el binario con CargadorEnigma en 0x00200000 (PC
        configurado) y escribe cada global en su direccion de la base de datos.
        """
        self.exigir()
        if not comp.ok or comp.binario is None:
            raise ValueError("la compilacion tiene errores; no se puede cargar")
        sembrado = valores_iniciales(comp, valores)
        if self.cpu is not None and self.cpu.disponible:
            self.cpu.reiniciar()
        informe = self.cargador.cargar_bytes(
            comp.binario, destino=comp.direccion_base,
            punto_entrada=comp.direccion_base, configurar_cpu=True,
        )
        for direccion, bits in sembrado.items():
            self.memoria.escribir(direccion, bits, 8)
        self.cargada = comp
        self.pasos = 0
        informe = dict(informe)
        informe["globales_sembradas"] = len(sembrado)
        return informe

    # -- ejecucion ----------------------------------------------------------

    @property
    def puede_ejecutar(self) -> bool:
        return self.cpu is not None and self.cpu.disponible

    def _exigir_cpu(self) -> None:
        if not self.puede_ejecutar:
            raise ServicioNoDisponible(
                "Ejecutar el programa compilado necesita la Unidad de Control "
                "(enigma64/cpu.py, Integrante 3)."
            )
        if self.cargada is None:
            raise ValueError("primero compile y cargue un programa en RAM")

    @property
    def detenido(self) -> bool:
        return bool(self.puede_ejecutar and self.cpu.estado()["detenido"])

    def paso(self):
        """Ejecuta UNA instruccion (sus 5 fases) y devuelve el PasoTraza resultante."""
        self._exigir_cpu()
        pc = self.registros.leer_nombre("PC")
        estado = self.cpu.paso_instruccion()
        self.pasos += 1
        return paso_desde_instantanea(self.cargada, self.pasos, pc,
                                      self.registros.instantanea(), estado["detenido"])

    def paso_fuente(self, max_instrucciones: int = 200_000):
        """
        Avanza hasta volver al codigo del usuario: un CALL a la FPU se atraviesa
        completo. Devuelve (primer PasoTraza del usuario, instrucciones de FPU ocultas).
        """
        primero = self.paso()
        ocultas = 0
        while not primero.detenido:
            pc = self.registros.leer_nombre("PC")
            if pc < self.cargada.fin_usuario:
                break
            ultimo = self.paso()
            ocultas += 1
            if ultimo.detenido or ocultas >= max_instrucciones:
                break
        # El estado que importa es el de regreso de la subrutina
        if ocultas:
            final = paso_desde_instantanea(self.cargada, self.pasos, primero.pc,
                                           self.registros.instantanea(), self.detenido)
            return final, ocultas
        return primero, 0

    def ejecutar(self, max_ciclos: int = 20_000_000) -> Dict[str, Any]:
        self._exigir_cpu()
        return self.cpu.ejecutar(max_ciclos)

    def pc_actual(self) -> int:
        return self.registros.leer_nombre("PC")

    def linea_asm(self, direccion: int) -> Optional[int]:
        """Linea (base 1) del .asm cargado que corresponde a una direccion."""
        if self.cargada is None:
            return None
        return self.cargada.mapa_pc.get(direccion)

    def resultado(self) -> Dict[str, Any]:
        """R5 (RV) interpretado segun el tipo de la expresion cargada."""
        self.exigir()
        bits = self.registros.leer_nombre("R5")
        tipo = self.cargada.tipo if self.cargada is not None else "int"
        return {"tipo": tipo, "bits": bits, "hex": f"0x{bits:016X}",
                "valor": interpretar_valor(tipo, bits)}

    def leer_globales(self) -> List[Tuple[str, str, int, Any]]:
        """(nombre, tipo, direccion, valor interpretado) de cada global en RAM."""
        self.exigir()
        if self.cargada is None:
            return []
        filas = []
        for g in self.cargada.globales:
            valor, _estado = self.memoria.leer(g.direccion, 8)
            filas.append((g.nombre, g.tipo, g.direccion,
                          None if valor is None else interpretar_valor(g.tipo, valor)))
        return filas

    def verificar(self, clave: Optional[str], obtenido: Any) -> Optional[Dict[str, Any]]:
        """Contrasta el resultado con el esperado del ejemplo; None si no es un ejemplo."""
        ejemplo = self.ejemplo(clave) if clave else None
        if ejemplo is None:
            return None
        esperado = ejemplo["esperado"]
        if isinstance(esperado, float):
            ok = isinstance(obtenido, float) and math.isclose(obtenido, esperado, rel_tol=1e-15)
        else:
            ok = obtenido == esperado
        return {"ok": ok, "esperado": esperado, "obtenido": obtenido, "nombre": ejemplo["nombre"]}
