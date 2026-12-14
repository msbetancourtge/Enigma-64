from enigma64.runtime.modelo_gc import BloqueInstantanea, verificar_recoleccion


def bloque(hdr, palabras=(), tamano=8, ocupado=True):
    return BloqueInstantanea(hdr, tamano, ocupado, tuple(palabras))


def test_reclama_ciclo_inalcanzable_y_preserva_cadena_alcanzable():
    # payload starts at hdr + 24
    a, b, c, d, e = [bloque(0x1000 + 40 * i) for i in range(5)]
    a = bloque(a.cabecera, (b.inicio_payload,))
    b = bloque(b.cabecera, (a.inicio_payload,))
    d = bloque(d.cabecera, (e.inicio_payload,))
    resultado = verificar_recoleccion([a, b, c, d, e], [d.inicio_payload])
    assert resultado.supervivientes == {d.cabecera, e.cabecera}
    assert resultado.reclamables == {a.cabecera, b.cabecera, c.cabecera}
    assert resultado.bytes_utiles_reclamables == 24


def test_preserva_referencia_intermedia_y_conservador_falso_positivo():
    a, b = bloque(0x2000, tamano=16), bloque(0x2028)
    raiz_intermedia = a.inicio_payload + 9
    resultado = verificar_recoleccion([a, b], [raiz_intermedia])
    assert resultado.supervivientes == {a.cabecera}
    assert resultado.reclamables == {b.cabecera}


def test_ignora_punteros_a_bloque_libre_y_limite_final():
    vivo = bloque(0x3000)
    libre = bloque(0x3028, ocupado=False)
    resultado = verificar_recoleccion([vivo, libre], [libre.inicio_payload, vivo.fin_payload])
    assert resultado.supervivientes == set()
    assert resultado.reclamables == {vivo.cabecera}


def test_ciclo_con_raiz_se_conserva_y_segunda_coleccion_es_idempotente():
    a, b = bloque(0x4000), bloque(0x4028)
    a = bloque(a.cabecera, (b.inicio_payload,))
    b = bloque(b.cabecera, (a.inicio_payload,))
    primero = verificar_recoleccion([a, b], [a.inicio_payload])
    segundo = verificar_recoleccion([a, b], [a.inicio_payload])
    assert primero.reclamables == segundo.reclamables == set()
    assert primero.supervivientes == segundo.supervivientes == {a.cabecera, b.cabecera}
