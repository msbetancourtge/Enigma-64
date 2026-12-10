; ==============================================================================
; rt_heap.asm - Administrador de memoria dinamica de Enigma-64 RTE (SPL v3)
; Proyecto Final - Integrante 5 (Administrador de memoria)
;
; Modulo reubicable: lo ensambla enigma64/runtime/__init__.py con
; ensamblar_modulo() y el compilador lo enlaza detras del programa, igual que
; la FPU. Sus .bss quedan en cero al cargar la imagen.
;
; ------------------------------------------------------------------------------
; BLOQUE DEL MONTICULO (etiquetas de frontera, todo multiplo de 8 B)
;
;   hdr + 0   tamano_util  bytes de payload (multiplo de 8, >= 8)
;   hdr + 8   flags        bit0 ocupado | bits1..2 color GC (0 blanco, 1 gris,
;                          2 negro) | bit3 liberado por RT_FREE / el GC
;   hdr + 16  sig_hdr      siguiente bloque fisico (0 = ultimo bloque)
;   hdr + 24  payload      <- puntero que recibe el programa (ptr = hdr + 24)
;   ptr + tamano_util      pie = tamano_util | ocupado (bit0)
;
;   Bloque minimo: 24 (cabecera) + 8 (payload) + 8 (pie) = 40 B.
;   El bloque siguiente empieza en hdr + 32 + tamano_util; el anterior se
;   obtiene leyendo su pie en hdr - 8 (fusion O(1) hacia atras).
;
; ESTADO GLOBAL: .bss RT_HEAP_ESTADO (120 B, palabras de 8 B)
;   +0   BASE            primer hdr del montículo (0 = sin inicializar)
;   +8   FIN             BASE + tamano (exclusivo)
;   +16  POLITICA        0 = first-fit, 1 = best-fit
;   +24  TOPE            fin del bloque ocupado mas alto alcanzado (crece hacia
;                        arriba); RT_CHECK_STACK falla si SP <= TOPE
;   +32  LISTO           1 tras RT_HEAP_INIT
;   +40  N_ALLOC         reservas exitosas
;   +48  N_FREE          liberaciones exitosas con RT_FREE
;   +56  N_FUSIONES      fusiones de bloques libres vecinos
;   +64  BYTES_OCUPADOS  payload ocupado ahora
;   +72  N_GC            veces que RT_ALLOC invoco a RT_GC_COLLECT
;   +80  VISITAS         bloques recorridos buscando hueco (metrica fit)
;   +88  LIMITE_PILA     SP minimo permitido (0 = 0xEFFF0000, pila de 64 KiB)
;   +96  N_DIVISIONES    bloques partidos al reservar
;   +104 PICO_OCUPADO    maximo historico de BYTES_OCUPADOS
;
; ABI (contrato seccion 5 del plan). Todas las rutinas conservan R1..R4, SP y
; BP; R5 lleva el resultado. Los errores van a RT_ERROR(R1 = codigo, R2 = linea)
; de spl/compilador/rt_errores.py, que imprime por MMIO 0xFF001010 y hace HLT.
;
;   RT_HEAP_INIT(R1 = base, R2 = tamano, R3 = politica,
;                R4 = inicio de raices estaticas (DATOS))       -> R5 = BASE
;   RT_ALLOC(R1 = tamano_bytes, R2 = linea)                    -> R5 = ptr
;   RT_FREE(R1 = ptr, R2 = linea)                              -> R5 = 0
;   RT_CHECK_STACK(R1 = sp, R2 = linea)                        -> R5 = 0
;   RT_HEAP_LIBERAR_BLOQUE(R1 = hdr)  (para el GC)             -> R5 = hdr fusionado
;
; Codigos de error (iguales a spl/compilador/rt_errores.py):
;   1 recursion infinita | 2 choque pila-monticulo | 3 puntero nulo
;   4 doble liberacion   | 5 memoria agotada       | 6 puntero invalido
; ==============================================================================

; ------------------------------------------------------------------------------
; RT_HEAP_INIT(R1 = base, R2 = tamano, R3 = politica, R4 = DATOS) -> R5 = base
; Deja un unico bloque libre que ocupa todo el montículo y pone en cero las
; metricas. El tamano se trunca a multiplo de 8; si no cabe un bloque minimo
; (40 B) el montículo queda vacio y toda reserva termina en memoria agotada.
; ------------------------------------------------------------------------------
RT_HEAP_INIT:
    PUSH R1
    PUSH R2
    PUSH R3
    PUSH R4
    LA R4, RT_HEAP_ESTADO
    SHR R2, R2, 3                 ; tamano &= ~7
    SHL R2, R2, 3
    STORE R1, [R4 + 0]            ; BASE
    ADD R5, R1, R2
    STORE R5, [R4 + 8]            ; FIN = BASE + tamano
    STORE R3, [R4 + 16]           ; POLITICA
    LOAD R3, [SP + 0]             ; recuperar R4 recibido (DATOS)
    STORE R3, [R4 + 112]          ; raíz estática inicial
    STORE R1, [R4 + 24]           ; TOPE = BASE (nada ocupado todavia)
    ADDI R5, R0, 1
    STORE R5, [R4 + 32]           ; LISTO = 1
    STORE R0, [R4 + 40]           ; metricas en cero
    STORE R0, [R4 + 48]
    STORE R0, [R4 + 56]
    STORE R0, [R4 + 64]
    STORE R0, [R4 + 72]
    STORE R0, [R4 + 80]
    STORE R0, [R4 + 96]
    STORE R0, [R4 + 104]
    ADDI R5, R0, 40               ; ¿cabe un bloque minimo?
    CMP R2, R5
    JN RTH_INIT_VACIO
    SUBI R2, R2, 32               ; tamano_util = tamano - 24 - 8
    STORE R2, [R1 + 0]
    STORE R0, [R1 + 8]            ; libre, blanco
    STORE R0, [R1 + 16]           ; unico bloque: sin siguiente
    ADD R5, R1, R2
    STORE R2, [R5 + 24]           ; pie = tamano_util | 0
    JMP RTH_INIT_FIN
RTH_INIT_VACIO:
    STORE R0, [R4 + 0]            ; BASE = 0: no hay bloques que recorrer
RTH_INIT_FIN:
    ADD R5, R1, R0
    POP R4
    POP R3
    POP R2
    POP R1
    RET

; ------------------------------------------------------------------------------
; RTH_BUSCAR(R1 = n, multiplo de 8) -> R5 = hdr del hueco elegido o 0
; first-fit: el primer bloque libre con tamano >= n (orden de direcciones).
; best-fit : el bloque libre mas pequeno con tamano >= n (se detiene si es exacto).
; Suma a VISITAS los bloques recorridos. Conserva R1..R4.
; ------------------------------------------------------------------------------
RTH_BUSCAR:
    PUSH R2
    PUSH R3
    PUSH R4
    PUSH R0                       ; [SP + 0] = visitas de esta busqueda
    LA R4, RT_HEAP_ESTADO
    LOAD R2, [R4 + 0]             ; hdr = BASE
    ADD R5, R0, R0                ; elegido = 0
    LOAD R3, [R4 + 16]
    SUBI R3, R3, 1
    CMP R3, R0
    JZ RTH_BF_BUCLE               ; POLITICA == 1 -> best-fit
RTH_FF_BUCLE:
    CMP R2, R0
    JZ RTH_BUSCAR_FIN
    LOAD R3, [SP + 0]
    ADDI R3, R3, 1
    STORE R3, [SP + 0]
    LOAD R3, [R2 + 8]
    SHL R3, R3, 63                ; bit0 (ocupado) al bit 63
    CMP R3, R0
    JNZ RTH_FF_SIG
    LOAD R3, [R2 + 0]
    CMP R3, R1
    JN RTH_FF_SIG                 ; tamano < n
    ADD R5, R2, R0                ; primer hueco que alcanza
    JMP RTH_BUSCAR_FIN
RTH_FF_SIG:
    LOAD R2, [R2 + 16]
    JMP RTH_FF_BUCLE
RTH_BF_BUCLE:
    CMP R2, R0
    JZ RTH_BUSCAR_FIN
    LOAD R3, [SP + 0]
    ADDI R3, R3, 1
    STORE R3, [SP + 0]
    LOAD R3, [R2 + 8]
    SHL R3, R3, 63
    CMP R3, R0
    JNZ RTH_BF_SIG
    LOAD R3, [R2 + 0]
    CMP R3, R1
    JN RTH_BF_SIG                 ; tamano < n
    CMP R5, R0
    JZ RTH_BF_TOMAR               ; primer candidato
    LOAD R4, [R5 + 0]             ; tamano del mejor hasta ahora
    CMP R3, R4
    JN RTH_BF_TOMAR               ; este es mas ajustado
    JMP RTH_BF_SIG
RTH_BF_TOMAR:
    ADD R5, R2, R0
    CMP R3, R1
    JZ RTH_BUSCAR_FIN             ; ajuste exacto: no hay uno mejor
RTH_BF_SIG:
    LOAD R2, [R2 + 16]
    JMP RTH_BF_BUCLE
RTH_BUSCAR_FIN:
    LA R4, RT_HEAP_ESTADO
    POP R3                        ; visitas
    LOAD R2, [R4 + 80]
    ADD R2, R2, R3
    STORE R2, [R4 + 80]
    POP R4
    POP R3
    POP R2
    RET

; ------------------------------------------------------------------------------
; RT_ALLOC(R1 = tamano_bytes, R2 = linea) -> R5 = ptr al payload (en cero)
; 1. Redondea n a multiplo de 8 (minimo 8).
; 2. Busca un hueco con la politica activa; si no hay, llama a
;    RT_GC_COLLECT(R1 = SP, R2 = BP) y busca otra vez; si sigue sin haber,
;    RT_ERROR(5 memoria agotada, linea).
; 3. Parte el hueco si el sobrante alcanza para un bloque minimo (40 B).
; 4. Marca ocupado (cabecera y pie), sube TOPE y comprueba el choque con la pila.
; 5. Pone el payload en cero (los campos ref nacen en null).
; ------------------------------------------------------------------------------
RT_ALLOC:
    PUSH R1                       ; [SP + 24]
    PUSH R2                       ; [SP + 16] linea
    PUSH R3                       ; [SP + 8]
    PUSH R4                       ; [SP + 0]
    LA R4, RT_HEAP_ESTADO
    LOAD R3, [R4 + 32]
    CMP R3, R0
    JZ RTH_ALLOC_OOM              ; montículo sin inicializar
    CMP R1, R0
    JP RTH_ALLOC_POSITIVO
    ADDI R1, R0, 8                ; tamano <= 0 -> una palabra
RTH_ALLOC_POSITIVO:
    ADDI R1, R1, 7                ; n = (n + 7) & ~7
    SHR R1, R1, 3
    SHL R1, R1, 3
    CALL RTH_BUSCAR
    CMP R5, R0
    JNZ RTH_ALLOC_COLOCAR
    ; --- sin hueco: recolectar basura y reintentar una vez ---
    LOAD R3, [R4 + 72]
    ADDI R3, R3, 1
    STORE R3, [R4 + 72]           ; N_GC++
    PUSH R1                       ; el recolector puede usar R1..R5
    ADD R1, SP, R0                ; R1 = SP actual (raices de pila)
    ADD R2, BP, R0                ; R2 = BP actual
    CALL RT_GC_COLLECT
    POP R1
    CALL RTH_BUSCAR
    CMP R5, R0
    JZ RTH_ALLOC_OOM
    LA R4, RT_HEAP_ESTADO
RTH_ALLOC_COLOCAR:
    ; R5 = hdr elegido, R1 = n, R4 = estado
    LOAD R3, [R5 + 0]
    SUB R3, R3, R1                ; sobrante = tamano - n
    ADDI R2, R0, 40
    CMP R3, R2
    JN RTH_ALLOC_MARCAR           ; no cabe otro bloque: se entrega entero
    ADD R2, R5, R1
    ADDI R2, R2, 32               ; R2 = hdr del resto = hdr + 32 + n
    SUBI R3, R3, 32               ; R3 = tamano_util del resto
    STORE R3, [R2 + 0]
    STORE R0, [R2 + 8]            ; resto libre, blanco
    LOAD R4, [R5 + 16]
    STORE R4, [R2 + 16]           ; resto.sig = hdr.sig
    ADD R4, R2, R3
    STORE R3, [R4 + 24]           ; pie del resto (libre)
    STORE R1, [R5 + 0]            ; hdr.tamano = n
    STORE R2, [R5 + 16]           ; hdr.sig = resto
    LA R4, RT_HEAP_ESTADO
    LOAD R3, [R4 + 96]
    ADDI R3, R3, 1
    STORE R3, [R4 + 96]           ; N_DIVISIONES++
RTH_ALLOC_MARCAR:
    ADDI R3, R0, 1
    STORE R3, [R5 + 8]            ; flags = ocupado, blanco
    LOAD R2, [R5 + 0]             ; R2 = tamano final del bloque
    ADD R3, R5, R2
    ADDI R1, R2, 1
    STORE R1, [R3 + 24]           ; pie = tamano | 1
    ADDI R3, R3, 32               ; R3 = fin del bloque
    LOAD R1, [R4 + 24]
    CMP R1, R3
    JP RTH_ALLOC_TOPE_OK          ; TOPE > fin
    STORE R3, [R4 + 24]           ; TOPE = fin
RTH_ALLOC_TOPE_OK:
    LOAD R1, [R4 + 24]
    CMP SP, R1
    JP RTH_ALLOC_SIN_CHOQUE       ; SP > TOPE
    ADDI R1, R0, 2                ; choque pila-monticulo
    LOAD R2, [SP + 16]
    JMP RT_ERROR
RTH_ALLOC_SIN_CHOQUE:
    LOAD R1, [R4 + 40]
    ADDI R1, R1, 1
    STORE R1, [R4 + 40]           ; N_ALLOC++
    LOAD R1, [R4 + 64]
    ADD R1, R1, R2
    STORE R1, [R4 + 64]           ; BYTES_OCUPADOS += tamano
    LOAD R3, [R4 + 104]
    CMP R3, R1
    JP RTH_ALLOC_PICO_OK
    STORE R1, [R4 + 104]          ; PICO_OCUPADO = max(...)
RTH_ALLOC_PICO_OK:
    ADDI R1, R5, 24               ; R1 = ptr
    ADD R3, R1, R2                ; R3 = fin del payload
RTH_ALLOC_CERO:
    CMP R1, R3
    JZ RTH_ALLOC_FIN
    STORE R0, [R1 + 0]
    ADDI R1, R1, 8
    JMP RTH_ALLOC_CERO
RTH_ALLOC_FIN:
    ADDI R5, R5, 24               ; R5 = ptr = hdr + 24
    POP R4
    POP R3
    POP R2
    POP R1
    RET
RTH_ALLOC_OOM:
    ADDI R1, R0, 5                ; memoria agotada
    LOAD R2, [SP + 16]
    JMP RT_ERROR

; ------------------------------------------------------------------------------
; RT_FREE(R1 = ptr, R2 = linea) -> R5 = 0
; Recorre los bloques desde BASE para validar el puntero antes de tocar nada:
;   ptr == 0                                   -> 3 puntero nulo
;   ptr desalineado, fuera del montículo o en
;   medio de un bloque ocupado                 -> 6 puntero invalido
;   bloque ya libre (o absorbido por una fusion)-> 4 doble liberacion
; Si es valido descuenta las metricas y llama a RT_HEAP_LIBERAR_BLOQUE.
; ------------------------------------------------------------------------------
RT_FREE:
    PUSH R1                       ; [SP + 24]
    PUSH R2                       ; [SP + 16] linea
    PUSH R3
    PUSH R4
    CMP R1, R0
    JZ RTH_FREE_NULO
    LA R4, RT_HEAP_ESTADO
    LOAD R3, [R4 + 0]
    CMP R3, R0
    JZ RTH_FREE_INVALIDO          ; montículo vacio o sin inicializar
    SHL R5, R1, 61                ; ptr & 7
    CMP R5, R0
    JNZ RTH_FREE_INVALIDO
    SUBI R1, R1, 24               ; R1 = hdr candidato
    CMP R1, R3
    JN RTH_FREE_INVALIDO          ; antes de BASE
    ADD R2, R3, R0                ; R2 = bloque actual
RTH_FREE_RECORRER:
    CMP R2, R0
    JZ RTH_FREE_INVALIDO          ; mas alla del ultimo bloque
    CMP R2, R1
    JZ RTH_FREE_ENCONTRADO
    LOAD R3, [R2 + 0]
    ADD R3, R3, R2
    ADDI R3, R3, 32               ; R3 = fin del bloque actual
    CMP R1, R3
    JN RTH_FREE_DENTRO            ; el hdr cae dentro del bloque actual
    LOAD R2, [R2 + 16]
    JMP RTH_FREE_RECORRER
RTH_FREE_DENTRO:
    LOAD R3, [R2 + 8]
    SHL R3, R3, 63
    CMP R3, R0
    JZ RTH_FREE_DOBLE             ; cae en un hueco libre: ya se libero y se fusiono
    JMP RTH_FREE_INVALIDO         ; cae en medio de un bloque vivo
RTH_FREE_ENCONTRADO:
    LOAD R3, [R2 + 8]
    SHL R3, R3, 63
    CMP R3, R0
    JZ RTH_FREE_DOBLE
    LOAD R3, [R4 + 48]
    ADDI R3, R3, 1
    STORE R3, [R4 + 48]           ; N_FREE++
    LOAD R3, [R4 + 64]
    LOAD R5, [R2 + 0]
    SUB R3, R3, R5
    STORE R3, [R4 + 64]           ; BYTES_OCUPADOS -= tamano
    ADD R1, R2, R0
    CALL RT_HEAP_LIBERAR_BLOQUE
    ADD R5, R0, R0
    POP R4
    POP R3
    POP R2
    POP R1
    RET
RTH_FREE_NULO:
    ADDI R1, R0, 3                ; puntero nulo
    LOAD R2, [SP + 16]
    JMP RT_ERROR
RTH_FREE_DOBLE:
    ADDI R1, R0, 4                ; doble liberacion
    LOAD R2, [SP + 16]
    JMP RT_ERROR
RTH_FREE_INVALIDO:
    ADDI R1, R0, 6                ; puntero invalido
    LOAD R2, [SP + 16]
    JMP RT_ERROR

; ------------------------------------------------------------------------------
; RT_HEAP_LIBERAR_BLOQUE(R1 = hdr de un bloque ocupado) -> R5 = hdr resultante
; Marca el bloque libre (flags = liberado) y lo fusiona de inmediato con el
; siguiente y con el anterior si estan libres (etiquetas de frontera).
; No valida ni toca BYTES_OCUPADOS: es la operacion que usa el barrido del GC.
; ------------------------------------------------------------------------------
RT_HEAP_LIBERAR_BLOQUE:
    PUSH R1
    PUSH R2
    PUSH R3
    PUSH R4
    LA R4, RT_HEAP_ESTADO
    ADDI R3, R0, 8
    STORE R3, [R1 + 8]            ; flags = liberado (libre, blanco)
    LOAD R2, [R1 + 0]
    ADD R3, R1, R2
    STORE R2, [R3 + 24]           ; pie = tamano | 0
    ; --- fusion hacia adelante ---
    LOAD R2, [R1 + 16]            ; R2 = siguiente
    CMP R2, R0
    JZ RTH_LB_ATRAS
    LOAD R3, [R2 + 8]
    SHL R3, R3, 63
    CMP R3, R0
    JNZ RTH_LB_ATRAS              ; siguiente ocupado
    LOAD R3, [R2 + 0]
    ADDI R3, R3, 32
    LOAD R5, [R1 + 0]
    ADD R3, R3, R5                ; tamano = t1 + 32 + t2
    STORE R3, [R1 + 0]
    LOAD R5, [R2 + 16]
    STORE R5, [R1 + 16]           ; sig = siguiente.sig
    ADD R5, R1, R3
    STORE R3, [R5 + 24]           ; pie del bloque fusionado
    LOAD R5, [R4 + 56]
    ADDI R5, R5, 1
    STORE R5, [R4 + 56]           ; N_FUSIONES++
RTH_LB_ATRAS:
    ; --- fusion hacia atras (pie del anterior en hdr - 8) ---
    LOAD R2, [R4 + 0]
    CMP R1, R2
    JZ RTH_LB_FIN                 ; es el primer bloque
    LOAD R3, [R1 - 8]             ; pie anterior = tamano | ocupado
    SHL R5, R3, 63
    CMP R5, R0
    JNZ RTH_LB_FIN                ; anterior ocupado
    SUB R2, R1, R3
    SUBI R2, R2, 32               ; R2 = hdr anterior = hdr - 32 - tamano_ant
    LOAD R5, [R1 + 0]
    ADDI R5, R5, 32
    ADD R5, R5, R3                ; tamano = t_ant + 32 + t
    STORE R5, [R2 + 0]
    LOAD R3, [R1 + 16]
    STORE R3, [R2 + 16]           ; anterior.sig = hdr.sig
    ADDI R3, R0, 8
    STORE R3, [R2 + 8]            ; flags = liberado
    ADD R3, R2, R5
    STORE R5, [R3 + 24]           ; pie del bloque fusionado
    LOAD R5, [R4 + 56]
    ADDI R5, R5, 1
    STORE R5, [R4 + 56]           ; N_FUSIONES++
    ADD R1, R2, R0
RTH_LB_FIN:
    ADD R5, R1, R0
    POP R4
    POP R3
    POP R2
    POP R1
    RET

; ------------------------------------------------------------------------------
; RT_CHECK_STACK(R1 = sp, R2 = linea) -> R5 = 0
; Lo llama cada prologo (Integrante 3). Detecta, en este orden:
;   sp <= TOPE del montículo          -> 2 choque pila-monticulo
;   sp <  LIMITE_PILA (64 KiB)        -> 1 recursion infinita
; Sin montículo TOPE vale 0 y solo actua el limite de pila.
; ------------------------------------------------------------------------------
RT_CHECK_STACK:
    PUSH R3
    PUSH R4
    LA R4, RT_HEAP_ESTADO
    LOAD R3, [R4 + 24]            ; TOPE
    CMP R1, R3
    JP RTH_CS_SIN_CHOQUE          ; sp > TOPE
    ADDI R1, R0, 2                ; choque pila-monticulo
    JMP RT_ERROR
RTH_CS_SIN_CHOQUE:
    LOAD R3, [R4 + 88]            ; LIMITE_PILA
    CMP R3, R0
    JNZ RTH_CS_LIMITE
    ADDI R3, R0, 0x0EFF           ; por omision 0xF0000000 - 64 KiB = 0xEFFF0000
    SHL R3, R3, 4
    ADDI R3, R3, 0xF
    SHL R3, R3, 16
    STORE R3, [R4 + 88]
RTH_CS_LIMITE:
    CMP R1, R3
    JN RTH_CS_RECURSION           ; sp < limite
    ADD R5, R0, R0
    POP R4
    POP R3
    RET
RTH_CS_RECURSION:
    ADDI R1, R0, 1                ; recursion infinita
    JMP RT_ERROR

.bss RT_HEAP_ESTADO, 120
