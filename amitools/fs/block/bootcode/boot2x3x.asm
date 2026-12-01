; boot2x3x.asm -- clean-room source for boot2x3x.bin
;
; Boot block for AmigaOS 2.x/3.x.  In addition to the 1.x behaviour
; (see boot1x.asm) it first opens "expansion.library", sets a flag in
; the ExpansionBase and closes it again.  This tells the expansion
; subsystem that the disk is being booted from, which the newer ROMs
; expect before the dos.library resident is started.
;
; Return convention (as implemented below):
;   bootable : a0 = dos.library rt_Init, d0 = 0
;   not bootable : d0 = -1, so the ROM skips this volume
;
; This file is a clean-room reimplementation written from the behaviour
; of the shipped blob; it exists so the binary can be rebuilt if needed.
;
; Build a raw 68k binary (no hunk header):
;   vasmm68k_mot -Fbin -o boot2x3x.bin boot2x3x.asm
; or just run ./build.sh

        section code,code

        xdef    _start

_start:
        lea     expansion_name(pc),a1   ; a1 = "expansion.library"
        moveq   #37,d0                  ; d0 = version 37
        jsr     -552(a6)                ; _LVOOpenLibrary(a6)
        tst.l   d0
        beq.s   skip_expansion          ; not available -> continue anyway
        movea.l d0,a1                   ; a1 = ExpansionBase
        bset    #6,34(a1)               ; mark boot in progress (eb_Flags)
        jsr     -414(a6)                ; _LVOCloseLibrary(a6)
skip_expansion:
        lea     dos_name(pc),a1         ; a1 = "dos.library"
        jsr     -96(a6)                 ; _LVOFindResident(a6)
        tst.l   d0
        beq.s   no_dos                  ; not found -> skip volume
        movea.l d0,a0                   ; a0 = Resident
        movea.l 22(a0),a0               ; a0 = Resident.rt_Init
        moveq   #0,d0                   ; d0 = 0 -> boot
        rts
no_dos:
        moveq   #-1,d0                  ; d0 = -1 -> do not boot
        rts
dos_name:
        dc.b    "dos.library",0
expansion_name:
        dc.b    "expansion.library",0
