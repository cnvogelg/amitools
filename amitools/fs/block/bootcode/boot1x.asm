; boot1x.asm -- clean-room source for boot1x.bin
;
; Minimal boot block for AmigaOS 1.x.  The Kickstart ROM loads the boot
; block to a fixed low address and jumps to its first instruction with
; a6 = ExecBase.  The stub looks up the "dos.library" resident and hands
; the ROM its rt_Init entry point so the volume can be mounted.
;
; Return convention (as implemented below):
;   bootable : a0 = dos.library rt_Init, d0 = 0
;   not bootable : d0 = -1, so the ROM skips this volume
;
; This file is a clean-room reimplementation written from the behaviour
; of the shipped blob; it exists so the binary can be rebuilt if needed.
;
; Build a raw 68k binary (no hunk header):
;   vasmm68k_mot -Fbin -o boot1x.bin boot1x.asm
; or just run ./build.sh

        section code,code

        xdef    _start

_start:
        lea     dos_name(pc),a1         ; a1 = "dos.library"
        jsr     -96(a6)                 ; _LVOFindResident(a6)
        tst.l   d0
        beq.s   no_dos                  ; not found -> skip volume
        movea.l d0,a0                   ; a0 = Resident
        movea.l 22(a0),a0               ; a0 = Resident.rt_Init
        moveq   #0,d0                   ; d0 = 0 -> boot
done:
        rts
no_dos:
        moveq   #-1,d0                  ; d0 = -1 -> do not boot
        bra.s   done
dos_name:
        dc.b    "dos.library",0
