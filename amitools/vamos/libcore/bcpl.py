"""Native m68k support for the BCPL calling convention.

BCPL programs do not use ``jsr``/``rts``.  A BCPL routine is called with
``A4`` pointing at it and returns with ``jmp (a6)``; the two registers ``A5``
and ``A6`` hold the call and return trampolines:

    BCPL_jsr (A5)   call a BCPL routine
    BCPL_rts (A6)   return from a BCPL routine

The trampolines are pure register/stack code, so they are hand-assembled into
a machine memory block.  The layout (including the ``+0x10`` multiply and
``+0x12`` divmod entry points) follows AROS ``rom/dos/bcpl.S``.

The individual Global Vector entries are *not* native: they are modeled as
``trap #tid ; jmp (a6)`` stubs bound to Python callables (``BcplSlotPatcher``).
"""

from amitools.vamos.machine.regs import REG_D0, REG_D1, REG_D2

# offsets within the trampoline block
JSR_OFF_MULT = 0x10
JSR_OFF_DIVMOD = 0x12
RTS_OFF = 0x1C
CALL_IN_OFF = 0x28
EXIT_STUB_OFF = 0x36
TRAMP_SIZE = 0x40

# the initial BCPL frame size the call-in passes to the BCPL_jsr prologue.
# AROS ``BCPL_thunk`` uses the same 12 bytes (a1/a3/a4 saved below the frame).
BCPL_FRAME_SIZE = 12

# m68k opcodes used by the trampolines and the slot stubs
OP_RTS = 0x4E75
OP_NOP = 0x4E71
OP_JMP_A6 = 0x4ED6
OP_TRAP_BASE = 0xA000
TRAP_MASK = 0xFFF


def assemble_trampolines(mult_tid, divmod_tid, exit_addr):
    """Assemble the ``BCPL_jsr``/``BCPL_rts`` trampoline block.

    Returns the block as a list of 16-bit words.  ``mult_tid``/``divmod_tid``
    are the trap ids installed at ``BCPL_jsr+0x10``/``+0x12``: the branches at
    those offsets must land on the multiply and divmod helpers.

    The block also holds the process *call-in* (``CALL_IN_OFF``) that enters a
    BCPL ``START`` routine and the *exit stub* (``EXIT_STUB_OFF``) it returns
    to: the stub mirrors the BCPL result from D1 to D0 and jumps to
    ``exit_addr`` (the machine's run-exit trap).
    """
    return [
        # BCPL_jsr (A5) @ +0x00
        0x265F,  # movea.l (a7)+,a3
        0x48F1,
        0x1A00,
        0x08F4,  # movem.l a1/a3-a4,(-$c,a1,d0.l)
        0xD3C0,  # adda.l d0,a1
        0x48D1,
        0x001E,  # movem.l d1-d4,(a1)
        0x4ED4,  # jmp (a4)
        0x6002,  # +0x10 bra.s +0x14  (multiply entry)
        0x6004,  # +0x12 bra.s +0x18  (divmod entry)
        # multiply entry @ +0x14
        OP_TRAP_BASE | (mult_tid & TRAP_MASK),
        OP_RTS,
        # divmod entry @ +0x18
        OP_TRAP_BASE | (divmod_tid & TRAP_MASK),
        OP_RTS,
        # BCPL_rts (A6) @ +0x1C
        0x4CE9,
        0x0A00,
        0xFFF4,  # movem.l (-$c,a1),a1/a3
        0x2869,
        0xFFFC,  # movea.l (-$4,a1),a4
        0x4ED3,  # jmp (a3)
        # BCPL call-in @ +0x28: enter GV[1] with the initial frame
        0x48F1,
        0x1A00,
        0x08F4,  # movem.l a1/a3-a4,(-$c,a1,d0.l)
        0xD3C0,  # adda.l d0,a1
        0x48D1,
        0x001E,  # movem.l d1-d4,(a1)
        0x4ED4,  # jmp (a4)
        # exit stub @ +0x36: reached through BCPL_rts (A3)
        0x2001,  # move.l d1,d0
        0x4EF9,  # jmp (exit_addr).l
        (exit_addr >> 16) & 0xFFFF,
        exit_addr & 0xFFFF,
        OP_NOP,  # pad the block to TRAMP_SIZE
    ]


def _s32(val):
    """reinterpret an unsigned 32-bit register value as signed"""
    val &= 0xFFFFFFFF
    if val & 0x80000000:
        val -= 0x100000000
    return val


def _trunc_div(a, b):
    """C-style integer division (truncate toward zero)"""
    q = abs(a) // abs(b)
    if (a < 0) != (b < 0):
        q = -q
    return q


def make_multiply_trap(cpu):
    """build the multiply helper trap: D1 = D1 * D2.

    AROS ``BCPL_jsr_mult`` calls ``__mulsi3`` (leaving the product in D0) and
    then copies D0 to D1, so the result ends up in *both* D0 and D1.
    """

    def multiply(op, pc):
        a = _s32(cpu.r_reg(REG_D1))
        b = _s32(cpu.r_reg(REG_D2))
        product = (a * b) & 0xFFFFFFFF
        cpu.w_reg(REG_D0, product)
        cpu.w_reg(REG_D1, product)

    return multiply


def make_divmod_trap(cpu):
    """build the divmod helper trap: D1 = D1 / D2, D2 = D1 % D2.

    AROS ``BCPL_jsr_divmod`` runs ``__modsi3`` (D0 = remainder), saves it in
    D2, then runs ``__divsi3`` (D0 = quotient) and copies D0 to D1.  So the
    quotient is in D0 *and* D1, the remainder in D2.
    """

    def divmod(op, pc):
        a = _s32(cpu.r_reg(REG_D1))
        b = _s32(cpu.r_reg(REG_D2))
        if b == 0:
            # the real CPU would raise a divide-by-zero exception; leave the
            # registers alone rather than raising a Python error
            return
        q = _trunc_div(a, b)
        rem = (a - q * b) & 0xFFFFFFFF
        q &= 0xFFFFFFFF
        cpu.w_reg(REG_D0, q)
        cpu.w_reg(REG_D1, q)
        cpu.w_reg(REG_D2, rem)

    return divmod


class BcplTrampolines(object):
    """A machine memory block holding ``BCPL_jsr`` and ``BCPL_rts``.

    The block is allocated once and owned by the caller (``DosLibrary``); the
    addresses are published in ``dl_A5`` / ``dl_A6``.  The multiply and divmod
    helpers are installed as traps bound to ``cpu``.

    ``exit_addr`` is the machine's run-exit trap; the call-in's exit stub jumps
    there after mirroring the BCPL result (D1) to D0.
    """

    def __init__(self, alloc, traps, cpu, exit_addr, mult_func=None, divmod_func=None):
        self.alloc = alloc
        self.traps = traps
        self.cpu = cpu
        self.exit_addr = exit_addr
        self.mem_obj = None
        self.jsr_addr = None
        self.rts_addr = None
        self.call_in_addr = None
        self.exit_stub_addr = None
        self.mult_tid = None
        self.divmod_tid = None
        self._setup(mult_func, divmod_func)

    def _setup(self, mult_func, divmod_func):
        if mult_func is None:
            mult_func = make_multiply_trap(self.cpu)
        if divmod_func is None:
            divmod_func = make_divmod_trap(self.cpu)
        self.mult_tid = self.traps.alloc(mult_func)
        if self.mult_tid < 0:
            raise RuntimeError("no more traps available!")
        self.divmod_tid = self.traps.alloc(divmod_func)
        if self.divmod_tid < 0:
            raise RuntimeError("no more traps available!")
        words = assemble_trampolines(self.mult_tid, self.divmod_tid, self.exit_addr)
        self.mem_obj = self.alloc.alloc_memory(TRAMP_SIZE, label="BCPL(Trampolines)")
        self.jsr_addr = self.mem_obj.addr
        self.rts_addr = self.jsr_addr + RTS_OFF
        self.call_in_addr = self.jsr_addr + CALL_IN_OFF
        self.exit_stub_addr = self.jsr_addr + EXIT_STUB_OFF
        mem = self.alloc.mem
        for i, word in enumerate(words):
            mem.w16(self.jsr_addr + i * 2, word)

    def free(self):
        if self.mult_tid is not None:
            self.traps.free(self.mult_tid)
            self.mult_tid = None
        if self.divmod_tid is not None:
            self.traps.free(self.divmod_tid)
            self.divmod_tid = None
        if self.mem_obj is not None:
            self.alloc.free_memory(self.mem_obj)
            self.mem_obj = None
        self.jsr_addr = None
        self.rts_addr = None
        self.call_in_addr = None
        self.exit_stub_addr = None


class BcplSlotPatcher(object):
    """Bind Global Vector slots to Python callables.

    Every bound slot gets a 4-byte stub::

        trap #tid        ; enter Python
        jmp  (a6)        ; BCPL return (through BCPL_rts) after Python ran

    and the GV entry is pointed at the stub.  This mirrors ``LibPatcherMultiTrap``
    but writes BCPL return stubs and indexes the GV instead of a library jump
    table.
    """

    def __init__(self, alloc, traps, gv_base, num_slots):
        self.alloc = alloc
        self.traps = traps
        self.gv_base = gv_base
        self.num_slots = num_slots
        self.mem_obj = None
        self.stub_base = None
        self.tids = []
        self._used = 0

    def _setup_block(self):
        self.mem_obj = self.alloc.alloc_memory(
            self.num_slots * 4, label="BCPL(GVStubs)"
        )
        self.stub_base = self.mem_obj.addr

    def bind(self, index, func):
        """bind GV slot ``index`` (may be negative) to ``func(op, pc)``"""
        if self.mem_obj is None:
            self._setup_block()
        if self._used >= self.num_slots:
            raise RuntimeError("BCPL GV stub block exhausted")
        tid = self.traps.alloc(func)
        if tid < 0:
            raise RuntimeError("no more traps available!")
        stub = self.stub_base + self._used * 4
        self._used += 1
        mem = self.alloc.mem
        mem.w16(stub, OP_TRAP_BASE | (tid & TRAP_MASK))
        mem.w16(stub + 2, OP_JMP_A6)
        mem.w32(self.gv_base + index * 4, stub)
        self.tids.append(tid)
        return stub

    def free(self):
        for tid in self.tids:
            self.traps.free(tid)
        self.tids = []
        if self.mem_obj is not None:
            self.alloc.free_memory(self.mem_obj)
            self.mem_obj = None
        self.stub_base = None
        self._used = 0
