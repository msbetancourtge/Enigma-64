"""
Ensamblador de dos pasadas para la arquitectura Enigma-64 (Noctua Systems).

Soporta mnemónicos oficiales, registros R0..R7 (incluyendo alias RV, SP, BP),
etiquetas de salto, saltos condicionales relativos (JZ, JNZ, etc.), saltos
absolutos (JMP, CALL), literales en decimal y hexadecimal (0x...), y cálculo
automático de direcciones y offsets relativos Big-Endian.

Dos salidas:
  - ensamblar(): bytes absolutos para una dirección base fija.
  - ensamblar_modulo(): ModuloObjeto reubicable (spl.enlazador) con la sección
    .text, los símbolos y las marcas ABS32 (JMP/CALL) y HI16/LO16 (LA) que el
    enlazador resuelve en la dirección de carga que elija.

Pseudoinstrucción LA Rd, simbolo[+N]: carga una dirección de 32 bits con
ADDI Rd, R0, hi · SHL Rd, Rd, 16 · ADDI Rd, Rd, lo (12 bytes).
Directiva .bss NOMBRE, TAMAÑO (solo en ensamblar_modulo): reserva una zona en
cero de TAMAÑO bytes, alineada a 8, cuyo inicio es el símbolo NOMBRE.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Dict, List, Optional, Sequence, Tuple

from .registros import CODIGO_POR_NOMBRE

if TYPE_CHECKING:  # solo para anotaciones: evita el ciclo enigma64 <-> spl
    from spl.enlazador.objeto import ModuloObjeto


class ErrorEnsamblador(Exception):
    """Error durante el análisis sintáctico o ensamblado de Enigma-64."""


REGISTROS_VALIDOS: Dict[str, int] = {
    **CODIGO_POR_NOMBRE,
    "R0": 0, "R1": 1, "R2": 2, "R3": 3,
    "R4": 4, "R5": 5, "R6": 6, "R7": 7,
    "RV": 5, "SP": 6, "BP": 7,
}


def _parse_int(val_str: str) -> int:
    val_str = val_str.strip()
    if val_str.startswith("0x") or val_str.startswith("0X"):
        return int(val_str, 16)
    if val_str.startswith("-0x") or val_str.startswith("-0X"):
        return -int(val_str[1:], 16)
    return int(val_str, 10)


def _parse_reg(reg_str: str) -> int:
    nombre = reg_str.strip().upper()
    if nombre not in REGISTROS_VALIDOS:
        raise ErrorEnsamblador(f"Registro desconocido o no válido: '{reg_str}'")
    return REGISTROS_VALIDOS[nombre]


SALTOS_RELATIVOS = ("JZ", "JNZ", "JC", "JNC", "JN", "JP", "JV", "JNV")
_RE_SIMBOLO_SUMANDO = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*(?:([+-])\s*(\S+))?$")

# (pc, mnemonico, operandos, linea original, numero de linea)
Instruccion = Tuple[int, str, List[str], str, int]


def ensamblar(codigo_asm: str, direccion_base: int = 0x00200000) -> bytes:
    """
    Ensambla una cadena de código fuente en ensamblador de Enigma-64
    y devuelve los bytes binarios correspondientes.
    """
    simbolos, instrucciones_limpias, reservas = _primera_pasada(codigo_asm, direccion_base)
    if reservas:
        raise ErrorEnsamblador(
            f"La directiva .bss (linea {reservas[0][2]}) necesita el enlazador: use ensamblar_modulo()"
        )

    # Segunda pasada: Generar código máquina
    salida = bytearray()
    for pc_inst, mnemonico, ops, _linea_orig, _num_linea in instrucciones_limpias:
        bytes_inst = _ensamblar_instruccion(
            pc_inst, mnemonico, ops, simbolos, direccion_base
        )
        salida.extend(bytes_inst)

    return bytes(salida)


def _primera_pasada(
    codigo_asm: str, direccion_base: int
) -> Tuple[Dict[str, int], List[Instruccion], List[Tuple[str, int, int]]]:
    """
    Recolecta etiquetas y longitudes. Devuelve (simbolos, instrucciones, reservas),
    donde cada reserva .bss es (nombre, tamano, numero de linea).
    """
    simbolos: Dict[str, int] = {}
    instrucciones_limpias: List[Instruccion] = []
    reservas: List[Tuple[str, int, int]] = []
    pc = direccion_base

    for num_linea, linea_orig in enumerate(codigo_asm.splitlines(), 1):
        # Remover comentarios (# o ;)
        linea = re.split(r"[#;]", linea_orig)[0].strip()
        if not linea:
            continue

        # Detectar etiqueta inicial
        while ":" in linea:
            etiqueta, resto = linea.split(":", 1)
            etiqueta = etiqueta.strip()
            if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", etiqueta):
                raise ErrorEnsamblador(
                    f"Nombre de etiqueta inválido '{etiqueta}' en línea {num_linea}"
                )
            if etiqueta in simbolos:
                raise ErrorEnsamblador(
                    f"Etiqueta duplicada '{etiqueta}' en línea {num_linea}"
                )
            simbolos[etiqueta] = pc
            linea = resto.strip()

        if not linea:
            continue

        # Separar mnemónico de operandos
        partes = linea.split(None, 1)
        mnemonico = partes[0].upper()
        ops_str = partes[1] if len(partes) > 1 else ""
        ops = _separar_operandos(ops_str)

        if mnemonico.startswith("."):
            reservas.append(_leer_directiva(mnemonico, ops, num_linea))
            continue

        # Determinar longitud de la instrucción
        longitud = _calcular_longitud(mnemonico, ops, num_linea)
        instrucciones_limpias.append((pc, mnemonico, ops, linea_orig, num_linea))
        pc += longitud

    return simbolos, instrucciones_limpias, reservas


def _separar_operandos(ops_str: str) -> List[str]:
    """Separa operandos por coma respetando corchetes [...]."""
    if not ops_str:
        return []
    tokens = []
    actual = []
    en_corchete = False
    for ch in ops_str:
        if ch == "[":
            en_corchete = True
            actual.append(ch)
        elif ch == "]":
            en_corchete = False
            actual.append(ch)
        elif ch == "," and not en_corchete:
            tokens.append("".join(actual).strip())
            actual = []
        else:
            actual.append(ch)
    if actual:
        tokens.append("".join(actual).strip())
    return tokens


def _leer_directiva(directiva: str, ops: List[str], num_linea: int) -> Tuple[str, int, int]:
    """Única directiva: .bss NOMBRE, TAMANO."""
    if directiva != ".BSS":
        raise ErrorEnsamblador(f"Directiva desconocida '{directiva.lower()}' en línea {num_linea}")
    if len(ops) != 2 or not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", ops[0]):
        raise ErrorEnsamblador(f"Sintaxis: .bss NOMBRE, TAMANO (línea {num_linea})")
    try:
        tamano = _parse_int(ops[1])
    except ValueError:
        raise ErrorEnsamblador(f"Tamaño de .bss inválido '{ops[1]}' en línea {num_linea}") from None
    if tamano < 0:
        raise ErrorEnsamblador(f"Tamaño de .bss negativo en línea {num_linea}")
    return ops[0], tamano, num_linea


def _simbolo_y_sumando(texto: str) -> Tuple[Optional[str], int]:
    """'DATOS+16' -> ('DATOS', 16); 'FADD' -> ('FADD', 0); '0x00300000' -> (None, 0x00300000)."""
    texto = texto.strip()
    m = _RE_SIMBOLO_SUMANDO.match(texto)
    if m is None:
        return None, _parse_int(texto)
    sumando = 0
    if m.group(2):
        sumando = _parse_int(m.group(3))
        if m.group(2) == "-":
            sumando = -sumando
    return m.group(1), sumando


def _calcular_longitud(mnemonico: str, ops: List[str], num_linea: int) -> int:
    if mnemonico.startswith("."):
        return 0  # directiva: no ocupa bytes en .text
    if mnemonico == "LA":
        return 12
    if mnemonico in ("HLT", "RET", "LEAVE", "EI", "DI", "IRET"):
        return 1
    if mnemonico in ("INC", "DEC", "NOT", "PUSH", "POP", "CALLR", "JMPR"):
        return 2
    if mnemonico in ("ADD", "SUB", "MUL", "DIV", "AND", "OR", "XOR", "CMP"):
        return 3
    if mnemonico in (
        "JZ", "JNZ", "JC", "JNC", "JN", "JP", "JV", "JNV"
    ):
        return 3
    if mnemonico in ("ADDI", "SUBI", "SHL", "SHR", "ASR", "LOAD", "STORE", "LDB", "STB", "ENTER"):
        return 4
    if mnemonico in ("JMP", "CALL"):
        return 5
    raise ErrorEnsamblador(f"Mnemónico desconocido: '{mnemonico}' en línea {num_linea}")


def _ensamblar_instruccion(
    pc_inst: int,
    mnemonico: str,
    ops: List[str],
    simbolos: Dict[str, int],
    direccion_base: int,
) -> bytes:
    # Formato NONE (1 byte)
    if mnemonico == "HLT":
        return bytes([0x00])
    if mnemonico == "RET":
        return bytes([0x4C])
    if mnemonico == "LEAVE":
        return bytes([0x50])
    if mnemonico == "EI":
        return bytes([0x51])
    if mnemonico == "DI":
        return bytes([0x52])
    if mnemonico == "IRET":
        return bytes([0x53])

    # Formato UNARY (2 bytes): opcode, (rd << 4)
    if mnemonico in ("INC", "DEC", "NOT"):
        opcodes = {"INC": 0x16, "DEC": 0x17, "NOT": 0x23}
        rd = _parse_reg(ops[0])
        return bytes([opcodes[mnemonico], (rd << 4)])

    # Formato REGISTER (2 bytes): opcode, (rd << 4)
    if mnemonico in ("PUSH", "POP", "CALLR", "JMPR"):
        opcodes = {"PUSH": 0x4D, "POP": 0x4E, "CALLR": 0x4B, "JMPR": 0x49}
        rd = _parse_reg(ops[0])
        return bytes([opcodes[mnemonico], (rd << 4)])

    # Formato RR (3 bytes): opcode, (rd << 4) | rs1, (rs2 << 4)
    if mnemonico in ("ADD", "SUB", "MUL", "DIV", "AND", "OR", "XOR"):
        opcodes = {
            "ADD": 0x10, "SUB": 0x11, "MUL": 0x12, "DIV": 0x13,
            "AND": 0x20, "OR": 0x21, "XOR": 0x22,
        }
        rd = _parse_reg(ops[0])
        rs1 = _parse_reg(ops[1])
        rs2 = _parse_reg(ops[2])
        return bytes([opcodes[mnemonico], (rd << 4) | rs1, (rs2 << 4)])

    if mnemonico == "CMP":
        # CMP rs1, rs2 -> opcode 0x27, (0 << 4) | rs1, (rs2 << 4)
        rs1 = _parse_reg(ops[0])
        rs2 = _parse_reg(ops[1])
        return bytes([0x27, rs1 & 0x0F, (rs2 << 4)])

    # Formato RELATIVE (3 bytes): opcode, rel16 (signed, big endian)
    # pc_siguiente = pc_inst + 3
    # offset = destino - pc_siguiente
    if mnemonico in ("JZ", "JNZ", "JC", "JNC", "JN", "JP", "JV", "JNV"):
        opcodes = {
            "JZ": 0x41, "JNZ": 0x42, "JC": 0x43, "JNC": 0x44,
            "JN": 0x45, "JP": 0x46, "JV": 0x47, "JNV": 0x48,
        }
        destino_str = ops[0].strip()
        if destino_str in simbolos:
            destino = simbolos[destino_str]
        else:
            destino = _parse_int(destino_str)
        pc_siguiente = pc_inst + 3
        offset = destino - pc_siguiente
        if not (-32768 <= offset <= 32767):
            raise ErrorEnsamblador(
                f"Salto relativo fuera de rango 16-bit ({offset}) en {mnemonico} a {destino_str}"
            )
        offset_u16 = offset & 0xFFFF
        return bytes([opcodes[mnemonico], (offset_u16 >> 8) & 0xFF, offset_u16 & 0xFF])

    # Formato IMM (4 bytes): opcode, (rd << 4) | rs1, imm16 (big endian)
    if mnemonico in ("ADDI", "SUBI", "SHL", "SHR", "ASR"):
        opcodes = {
            "ADDI": 0x14, "SUBI": 0x15, "SHL": 0x24, "SHR": 0x25, "ASR": 0x26
        }
        rd = _parse_reg(ops[0])
        rs1 = _parse_reg(ops[1])
        imm_str = ops[2].strip()
        imm = simbolos[imm_str] if imm_str in simbolos else _parse_int(imm_str)
        imm_u16 = imm & 0xFFFF
        return bytes([
            opcodes[mnemonico],
            (rd << 4) | rs1,
            (imm_u16 >> 8) & 0xFF,
            imm_u16 & 0xFF,
        ])

    # Formato MEMORY (4 bytes): opcode, (rd << 4) | rs1, offset16
    # Sintaxis esperada: LOAD Rd, [Rs1 + offset] o STORE Rd, [Rs1 + offset]
    # También soporta [Rs1 - offset] o [Rs1] (offset=0)
    if mnemonico in ("LOAD", "STORE", "LDB", "STB"):
        opcodes = {"LOAD": 0x30, "STORE": 0x31, "LDB": 0x32, "STB": 0x33}
        rd = _parse_reg(ops[0])
        mem_str = ops[1].strip()
        if not (mem_str.startswith("[") and mem_str.endswith("]")):
            raise ErrorEnsamblador(f"Sintaxis de memoria inválida: '{mem_str}'")
        interior = mem_str[1:-1].strip()
        rs1, offset = _parse_mem_interior(interior, simbolos)
        offset_u16 = offset & 0xFFFF
        return bytes([
            opcodes[mnemonico],
            (rd << 4) | rs1,
            (offset_u16 >> 8) & 0xFF,
            offset_u16 & 0xFF,
        ])

    # Formato ENTER (4 bytes): 0x4F, 0x00, imm16
    if mnemonico == "ENTER":
        imm_str = ops[0].strip()
        imm = _parse_int(imm_str)
        imm_u16 = imm & 0xFFFF
        return bytes([0x4F, 0x00, (imm_u16 >> 8) & 0xFF, imm_u16 & 0xFF])

    # Pseudoinstrucción LA (12 bytes): ADDI Rd, R0, hi · SHL Rd, Rd, 16 · ADDI Rd, Rd, lo.
    # hi lleva el ajuste +0x8000 porque ADDI extiende el signo de lo (igual que HI16/LO16).
    if mnemonico == "LA":
        if len(ops) != 2:
            raise ErrorEnsamblador(f"Sintaxis: LA Rd, simbolo[+N] (se recibio '{', '.join(ops)}')")
        simbolo, sumando = _simbolo_y_sumando(ops[1])
        if simbolo is None:
            valor = sumando
        elif simbolo in simbolos:
            valor = simbolos[simbolo] + sumando
        else:
            raise ErrorEnsamblador(f"LA a '{simbolo}', que no esta definido")
        hi = ((valor + 0x8000) >> 16) & 0xFFFF
        lo = valor & 0xFFFF
        rd = ops[0]
        return (
            _ensamblar_instruccion(pc_inst, "ADDI", [rd, "R0", str(hi)], simbolos, direccion_base)
            + _ensamblar_instruccion(pc_inst + 4, "SHL", [rd, rd, "16"], simbolos, direccion_base)
            + _ensamblar_instruccion(pc_inst + 8, "ADDI", [rd, rd, str(lo)], simbolos, direccion_base)
        )

    # Formato ABSOLUTE (5 bytes): opcode, addr32 (4 bytes big endian)
    if mnemonico in ("JMP", "CALL"):
        opcodes = {"JMP": 0x40, "CALL": 0x4A}
        target_str = ops[0].strip()
        if target_str in simbolos:
            addr = simbolos[target_str]
        else:
            addr = _parse_int(target_str)
        addr_u32 = addr & 0xFFFFFFFF
        return bytes([
            opcodes[mnemonico],
            (addr_u32 >> 24) & 0xFF,
            (addr_u32 >> 16) & 0xFF,
            (addr_u32 >> 8) & 0xFF,
            addr_u32 & 0xFF,
        ])

    raise ErrorEnsamblador(f"Instrucción no implementada en el ensamblador: {mnemonico}")


def _parse_mem_interior(interior: str, simbolos: Dict[str, int]) -> Tuple[int, int]:
    # Formatos posibles: R1, R1 + 8, R1 - 8, R1 + 0x10
    if "+" in interior:
        base_part, off_part = interior.split("+", 1)
        rs1 = _parse_reg(base_part)
        off_str = off_part.strip()
        off = simbolos[off_str] if off_str in simbolos else _parse_int(off_str)
        return rs1, off
    elif "-" in interior:
        base_part, off_part = interior.split("-", 1)
        rs1 = _parse_reg(base_part)
        off_str = off_part.strip()
        off = -(simbolos[off_str] if off_str in simbolos else _parse_int(off_str))
        return rs1, off
    else:
        rs1 = _parse_reg(interior)
        return rs1, 0


def listar_instrucciones(codigo_asm: str) -> List[Tuple[int, int, int]]:
    """
    (offset dentro de .text, longitud en bytes, numero de linea) de cada instruccion
    del codigo, contando desde 0 como ensamblar_modulo. Sirve para mostrar el
    codigo reubicable junto a la linea del .asm que lo produjo.
    """
    _simbolos, instrucciones, _reservas = _primera_pasada(codigo_asm, 0)
    return [
        (pc, _calcular_longitud(mnemonico, ops, num_linea), num_linea)
        for pc, mnemonico, ops, _linea, num_linea in instrucciones
    ]


def _desplazamiento_de_memoria(operando: str) -> str:
    """'[R1 + 8]' -> '8'; '[R1 - x]' -> 'x'; '[R1]' -> ''."""
    interior = operando.strip()[1:-1]
    for signo in ("+", "-"):
        if signo in interior:
            return interior.split(signo, 1)[1].strip()
    return ""


def ensamblar_modulo(
    codigo_asm: str,
    nombre: str = "programa",
    exportar: Sequence[str] = (),
    entrada: Optional[str] = "SPL_INICIO",
    bss_globales: bool = True,
) -> "ModuloObjeto":
    """
    Ensambla `codigo_asm` como un módulo objeto reubicable para el enlazador.

    - Las direcciones se cuentan desde 0 (offsets dentro de .text).
    - Cada etiqueta es un símbolo local; las de `exportar` son globales.
    - Un nombre que el código usa y no define es una importación (otro módulo lo define).
    - JMP/CALL a un símbolo llevan una marca ABS32; LA lleva el par HI16/LO16.
    - Los saltos condicionales son relativos al PC: no se reubican, pero su
      destino debe estar en el mismo módulo.
    - Cada `.bss NOMBRE, TAMANO` reserva una zona en cero en la sección .bss y
      exporta NOMBRE; con bss_globales=False queda local (una biblioteca .tobj
      tiene su propio DATOS sin chocar con el del programa que la enlaza).
    """
    from spl.enlazador.objeto import (
        LIGADURA_GLOBAL,
        LIGADURA_LOCAL,
        PERM_EJECUCION,
        PERM_ESCRITURA,
        PERM_LECTURA,
        REUB_ABS32,
        REUB_HI16,
        REUB_LO16,
        SECCION_INDEFINIDA,
        SECCION_VACIA,
        SIMBOLO_DATO,
        MarcaReubicacion,
        ModuloObjeto,
        SeccionObjeto,
        SimboloObjeto,
    )

    simbolos, instrucciones, reservas = _primera_pasada(codigo_asm, 0)
    nombres_bss = {r[0] for r in reservas}
    for nombre_exp in exportar:
        if nombre_exp not in simbolos and nombre_exp not in nombres_bss:
            raise ErrorEnsamblador(f"Se exporta '{nombre_exp}', que el modulo '{nombre}' no define")

    # Reservas .bss: cada una alineada a 8 dentro de una sola sección
    offsets_bss: Dict[str, int] = {}
    tam_bss = 0
    for nombre_res, tamano, num_linea in reservas:
        if nombre_res in simbolos or nombre_res in offsets_bss:
            raise ErrorEnsamblador(f"Simbolo duplicado '{nombre_res}' en la línea {num_linea}")
        offsets_bss[nombre_res] = tam_bss
        tam_bss += (tamano + 7) & ~7

    nombres: List[str] = list(simbolos) + list(offsets_bss)

    def indice(simbolo: str) -> int:
        if simbolo not in nombres:
            nombres.append(simbolo)  # importación
        return nombres.index(simbolo)

    marcas: List[MarcaReubicacion] = []
    salida = bytearray()
    for pc, mnemonico, ops, _linea_orig, num_linea in instrucciones:
        if mnemonico in ("JMP", "CALL"):
            simbolo, sumando = _simbolo_y_sumando(ops[0])
            if simbolo is not None:
                marcas.append(MarcaReubicacion(0, pc + 1, REUB_ABS32, indice(simbolo), sumando))
                ops = ["0"]
        elif mnemonico == "LA" and len(ops) == 2:
            simbolo, sumando = _simbolo_y_sumando(ops[1])
            if simbolo is not None:
                i = indice(simbolo)
                marcas.append(MarcaReubicacion(0, pc + 2, REUB_HI16, i, sumando))
                marcas.append(MarcaReubicacion(0, pc + 10, REUB_LO16, i, sumando))
                ops = [ops[0], "0"]
        elif mnemonico in SALTOS_RELATIVOS:
            destino = ops[0].strip() if ops else ""
            if _RE_SIMBOLO_SUMANDO.match(destino) and destino not in simbolos:
                raise ErrorEnsamblador(
                    f"{mnemonico} a '{destino}' (línea {num_linea}): un salto condicional es relativo "
                    f"al PC y su destino debe estar en el mismo modulo"
                )
        elif mnemonico in ("ADDI", "SUBI", "SHL", "SHR", "ASR") and len(ops) == 3 and ops[2].strip() in simbolos:
            raise ErrorEnsamblador(
                f"Etiqueta '{ops[2].strip()}' como inmediato (línea {num_linea}): no se puede reubicar "
                f"en 16 bits; use LA"
            )
        elif mnemonico in ("LOAD", "STORE", "LDB", "STB") and len(ops) == 2 and (
            _desplazamiento_de_memoria(ops[1]) in simbolos
        ):
            raise ErrorEnsamblador(
                f"Etiqueta como desplazamiento de memoria (línea {num_linea}): no se puede reubicar; use LA"
            )
        salida.extend(_ensamblar_instruccion(pc, mnemonico, ops, simbolos, 0))

    secciones = [SeccionObjeto(".text", bytes(salida), PERM_LECTURA | PERM_EJECUCION)]
    if reservas:
        secciones.append(
            SeccionObjeto(".bss", b"", PERM_LECTURA | PERM_ESCRITURA, 8, SECCION_VACIA, tam_bss)
        )

    def simbolo_objeto(n: str) -> SimboloObjeto:
        if n in simbolos:
            return SimboloObjeto(n, 0, simbolos[n], LIGADURA_GLOBAL if n in exportar else LIGADURA_LOCAL)
        if n in offsets_bss:
            ligadura_bss = LIGADURA_GLOBAL if bss_globales or n in exportar else LIGADURA_LOCAL
            return SimboloObjeto(n, 1, offsets_bss[n], ligadura_bss, SIMBOLO_DATO)
        return SimboloObjeto(n, SECCION_INDEFINIDA, 0, LIGADURA_GLOBAL)

    modulo = ModuloObjeto(
        nombre,
        secciones,
        [simbolo_objeto(n) for n in nombres],
        marcas,
        entrada=(0, simbolos[entrada]) if entrada is not None and entrada in simbolos else None,
    )
    modulo.validar()
    return modulo
