; rt_gc.asm - Recolector conservador tricolor marcar-y-barrer (Integrante 6)
; ABI: RT_GC_COLLECT(R1=SP, R2=BP) -> R5=bytes utiles liberados.
; Conserva R1..R4, SP y BP. R5 es el resultado.
; Los roots estáticos son [DATOS, HEAP); la pila activa se escanea hasta
; 0xF0000000. Solo las direcciones dentro del payload de bloques ocupados
; cuentan como referencias (se admiten punteros interiores).

RT_GC_COLLECT:
    PUSH R1
    PUSH R2
    PUSH R3
    PUSH R4
    PUSH R5
    ADD R3, SP, R0
    LA R4, RTG_META
    STORE R3, [R4 + 0]           ; límite inferior de raíces de pila
    STORE R0, [R4 + 8]           ; cabeza de cola
    STORE R0, [R4 + 16]          ; cola de cola
    STORE R0, [R4 + 24]          ; bytes liberados
    STORE R0, [R4 + 32]          ; bloques liberados
    STORE R0, [R4 + 88]          ; sin desbordamiento de cola

    ; Blanquear los ocupados. Validación de bloque antes de tocar el heap.
    LA R4, RT_HEAP_ESTADO
    LOAD R3, [R4 + 32]
    CMP R3, R0
    JZ RTG_EMPTY_RETURN
    LOAD R2, [R4 + 0]
    CMP R2, R0
    JZ RTG_EMPTY_RETURN
RTG_WHITE_LOOP:
    CMP R2, R0
    JZ RTG_ROOTS_STATIC
    LOAD R3, [R2 + 8]
    SHL R5, R3, 63
    CMP R5, R0
    JZ RTG_WHITE_NEXT
    ADDI R4, R0, -7
    AND R3, R3, R4
    STORE R3, [R2 + 8]
RTG_WHITE_NEXT:
    LOAD R2, [R2 + 16]
    JMP RTG_WHITE_LOOP

    ; Raíces estáticas del programa: DATOS hasta el primer byte de HEAP.
RTG_ROOTS_STATIC:
    LA R4, RT_HEAP_ESTADO
    LOAD R1, [R4 + 112]          ; DATOS, suministrado por RT_HEAP_INIT(R4)
    LOAD R2, [R4 + 0]            ; BASE del montículo: límite estático exclusivo
    CMP R1, R2
    JN RTG_STATIC_LOOP
    JMP RTG_ROOTS_STACK
RTG_STATIC_LOOP:
    CMP R1, R2
    JN RTG_STATIC_WORD
    JMP RTG_ROOTS_STACK
RTG_STATIC_WORD:
    LOAD R3, [R1 + 0]
    PUSH R1
    ADD R1, R3, R0
    CALL RTG_CONSIDER
    POP R1
    ADDI R1, R1, 8
    LA R4, RT_HEAP_ESTADO
    LOAD R2, [R4 + 0]
    CMP R1, R2
    JN RTG_STATIC_LOOP

    ; Palabras de pila activas hasta el tope exclusivo.
RTG_ROOTS_STACK:
    LA R4, RTG_META
    LOAD R1, [R4 + 0]
    ADDI R2, R0, 0x0F00
    SHL R2, R2, 16
    SHL R2, R2, 4             ; R2 = 0xF0000000
RTG_STACK_LOOP:
    CMP R1, R2
    JN RTG_STACK_WORD
    JMP RTG_DRAIN
RTG_STACK_WORD:
    LOAD R3, [R1 + 0]
    PUSH R1
    ADD R1, R3, R0
    CALL RTG_CONSIDER
    POP R1
    ADDI R1, R1, 8
    JMP RTG_STACK_LOOP

    ; Grey queue: each block is enqueued only when changed from white to grey.
RTG_DRAIN:
    LA R4, RTG_META
    LOAD R1, [R4 + 8]
    LOAD R2, [R4 + 16]
    LOAD R3, [R4 + 88]
    CMP R3, R0
    JNZ RTG_QUEUE_ABORT
    CMP R1, R2
    JN RTG_POP_GREY
    JMP RTG_SWEEP_BEGIN
RTG_POP_GREY:
    LA R3, RTG_QUEUE
    ADD R3, R3, R1
    LOAD R5, [R3 + 0]
    ADDI R1, R1, 8
    STORE R1, [R4 + 8]
    STORE R5, [R4 + 48]          ; bloque actual
    ADDI R1, R5, 24
    LOAD R2, [R5 + 0]
    ADD R2, R1, R2               ; fin payload
RTG_SCAN_OBJECT:
    CMP R1, R2
    JN RTG_SCAN_WORD
    JMP RTG_BLACKEN
RTG_SCAN_WORD:
    LOAD R3, [R1 + 0]
    PUSH R1
    ADD R1, R3, R0
    CALL RTG_CONSIDER
    POP R1
    ADDI R1, R1, 8
    LA R4, RTG_META
    LOAD R5, [R4 + 48]
    ADDI R2, R5, 24
    LOAD R3, [R5 + 0]
    ADD R2, R2, R3
    JMP RTG_SCAN_OBJECT
RTG_BLACKEN:
    LA R4, RTG_META
    LOAD R5, [R4 + 48]
    LOAD R3, [R5 + 8]
    ADDI R4, R0, -7
    AND R3, R3, R4
    ADDI R4, R0, 5              ; ocupado + color negro
    OR R3, R3, R4
    STORE R3, [R5 + 8]
    JMP RTG_DRAIN

    ; Sweep; after coalescing continue at the merged header's sig_hdr.
RTG_SWEEP_BEGIN:
    LA R4, RT_HEAP_ESTADO
    LOAD R2, [R4 + 0]
RTG_SWEEP_LOOP:
    CMP R2, R0
    JZ RTG_FINISH
    LOAD R3, [R2 + 8]
    SHL R5, R3, 63
    CMP R5, R0
    JZ RTG_SWEEP_NEXT
    SHR R5, R3, 1
    SHL R5, R5, 62
    SHR R5, R5, 62
    CMP R5, R0
    JNZ RTG_SWEEP_NEXT
    LOAD R1, [R2 + 0]
    LA R4, RT_HEAP_ESTADO
    LOAD R3, [R4 + 64]
    SUB R3, R3, R1
    STORE R3, [R4 + 64]
    LA R4, RTG_META
    LOAD R3, [R4 + 24]
    ADD R3, R3, R1
    STORE R3, [R4 + 24]
    LOAD R3, [R4 + 32]
    ADDI R3, R3, 1
    STORE R3, [R4 + 32]
    ADD R1, R2, R0
    CALL RT_HEAP_LIBERAR_BLOQUE
    LOAD R2, [R5 + 16]
    JMP RTG_SWEEP_LOOP
RTG_SWEEP_NEXT:
    LOAD R2, [R2 + 16]
    JMP RTG_SWEEP_LOOP

RTG_QUEUE_ABORT:
    ; Si algún estado anómalo excede la cola, conservar el heap intacto.
    ADD R5, R0, R0
    JMP RTG_RETURN

RTG_FINISH:
    LA R4, RTG_META
    LOAD R3, [R4 + 32]
    STORE R3, [R4 + 64]          ; bloques reclamados (telemetría local)
    LOAD R3, [R4 + 24]
    STORE R3, [R4 + 72]          ; bytes útiles recuperados
    LOAD R3, [R4 + 80]
    ADDI R3, R3, 1
    STORE R3, [R4 + 80]          ; colecciones completas
    ADD R5, R0, R0
    LOAD R5, [R4 + 24]
RTG_RETURN:
    ; Restaurar R1..R4 y el marco del llamador; R5 conserva el resultado.
    STORE R5, [SP + 0]
    POP R5
    POP R4
    POP R3
    POP R2
    POP R1
    RET
RTG_EMPTY_RETURN:
    ADD R5, R0, R0
    JMP RTG_RETURN

    ; Considerar R1 como candidato; preservar R1..R4.
RTG_CONSIDER:
    PUSH R1
    PUSH R2
    PUSH R3
    PUSH R4
    ADD R2, R1, R0
    LA R4, RT_HEAP_ESTADO
    LOAD R3, [R4 + 0]
    CMP R3, R0
    JZ RTG_CONSIDER_DONE
RTG_LOOKUP:
    CMP R3, R0
    JZ RTG_CONSIDER_DONE
    LOAD R4, [R3 + 8]
    SHL R5, R4, 63
    CMP R5, R0
    JZ RTG_LOOKUP_NEXT
    ADDI R4, R3, 24
    CMP R2, R4
    JN RTG_LOOKUP_NEXT
    LOAD R1, [R3 + 0]
    ADD R1, R4, R1
    CMP R2, R1
    JN RTG_FOUND
RTG_LOOKUP_NEXT:
    LOAD R3, [R3 + 16]
    JMP RTG_LOOKUP
RTG_FOUND:
    ; Encolar solo si el color es blanco.
    LOAD R4, [R3 + 8]
    SHR R5, R4, 1
    SHL R5, R5, 62
    SHR R5, R5, 62
    CMP R5, R0
    JNZ RTG_CONSIDER_DONE
    ADDI R4, R0, 3              ; ocupado + color gris
    STORE R4, [R3 + 8]
    LA R4, RTG_META
    LOAD R1, [R4 + 16]
    ADDI R2, R0, 0x4000
    CMP R1, R2
    JN RTG_ENQUEUE
    ADDI R1, R0, 1
    STORE R1, [R4 + 88]
    JMP RTG_CONSIDER_DONE
RTG_ENQUEUE:
    LA R2, RTG_QUEUE
    ADD R2, R2, R1
    STORE R3, [R2 + 0]
    ADDI R1, R1, 8
    STORE R1, [R4 + 16]
RTG_CONSIDER_DONE:
    POP R4
    POP R3
    POP R2
    POP R1
    RET

.bss RTG_QUEUE, 16384
.bss RTG_META, 96
