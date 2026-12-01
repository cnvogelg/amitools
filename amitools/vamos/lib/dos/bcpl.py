"""The BCPL Global Vector owned by ``dos.library``.

On AmigaOS 1.x ``dos.library`` builds a *system* Global Vector (GV) and
publishes it, together with the two BCPL trampolines, in
``DosLibraryStruct.dl_GV`` / ``dl_A5`` / ``dl_A6``.  Old BCPL programs index
this vector directly (``A2``) to reach DOS and the BCPL runtime.

``vamos`` builds the GV unconditionally in ``DosLibrary.setup_lib()`` -- the
same thing AROS ``PatchDOS`` does -- and frees it in ``finish_lib()``.  A
program that does not use BCPL simply never looks at it.

The GV geometry and slot map follow AROS ``rom/dos/bcpl.h`` / ``bcpl.inc``,
except that the positive area is enlarged beyond AROS's 135 slots (see below).
"""

from amitools.vamos.libcore.bcpl import BcplSlotPatcher, BcplTrampolines

# GV geometry, in bytes.  AROS ``bcpl.h`` defines a 0xb0-byte negative area
# and a 0x21c-byte (135-slot) positive area; the real AmigaDOS 1.x public
# Global Vector is documented as 150 slots (RKRM DOS §11.5.4, "public GV").
#
# A BCPL program may additionally use *private* globals beyond the public
# area: its segment stores the total slot count it needs in the GV size field
# (e.g. C:Type uses slots 155-158 and declares 158).  On AmigaDOS every BCPL
# process gets its own GV sized for its segments; vamos keeps a single shared
# GV, so it must be large enough for every program.  Give it headroom beyond
# both the public 150 and the largest 1.3 program so the private slots never
# spill into the GV stub block allocated right after it.
GV_NEG_SIZE = 0xB0
GV_POS_SIZE = 0x400
GV_SIZE = GV_NEG_SIZE + GV_POS_SIZE
# number of negative slots (below the GV base)
GV_NEG_SLOTS = GV_NEG_SIZE >> 2  # 44
# number of positive slots, stored in GV[0] (public 150 + program headroom)
GV_SLOTS = GV_POS_SIZE >> 2  # 256
# total number of slots (negative + positive), for the stub block
GV_TOTAL_SLOTS = GV_SLOTS + GV_NEG_SLOTS  # 300

# Positive slot indices.  The AROS byte offset is noted for cross-reference.
GV_START = 0x04 >> 2  # 1  - START routine
GV_EXIT = 0x08 >> 2  # 2  - Exit
GV_MULTIPLY = 0x0C >> 2  # 3
GV_DIVIDE = 0x10 >> 2  # 4
GV_MOD = 0x14 >> 2  # 5
GV_DOSBASE = 0x204 >> 2  # 129 - value slot, not a function
GV_INTUITIONBASE = 0x170 >> 2  # 92  - value slot, not a function
GV_CLIINIT = 0x214 >> 2  # 133 - CliInit routine (the BCPL shell calls it)


class BcplGlobVec(object):
    """The ``dos.library`` system Global Vector and its trampolines.

    ``setup()`` allocates the GV and the trampolines and returns the GV base
    (the value for ``dl_GV`` / ``A2``); ``free()`` releases everything.  GV
    function slots are installed with ``bind_slot()``.
    """

    def __init__(self, alloc, traps, cpu):
        self.alloc = alloc
        self.traps = traps
        self.cpu = cpu
        self.mem_obj = None
        self.gv_base = None
        self.trampolines = None
        self.slot_patcher = None

    def setup(self, dos_base, exit_addr):
        mem = self.alloc.mem
        self.mem_obj = self.alloc.alloc_memory(GV_SIZE, label="BCPL(GlobVec)")
        self.gv_base = self.mem_obj.addr + GV_NEG_SIZE
        # the allocator does not hand out zeroed memory: clear the whole vector
        # so an unbound slot reads as 0 instead of recycled garbage (the real
        # dos.library builds its GV from a fully populated template)
        mem.clear_block(self.mem_obj.addr, GV_SIZE, 0)
        # GV[0] holds the number of positive slots
        mem.w32(self.gv_base, GV_SLOTS)
        # DOSBase is a value slot, not a function
        mem.w32(self.gv_base + GV_DOSBASE * 4, dos_base)
        # the native BCPL_jsr / BCPL_rts trampolines plus the process call-in
        self.trampolines = BcplTrampolines(self.alloc, self.traps, self.cpu, exit_addr)
        # the GV slot trap helper (used from later steps on)
        self.slot_patcher = BcplSlotPatcher(
            self.alloc, self.traps, self.gv_base, GV_TOTAL_SLOTS
        )
        return self.gv_base

    @property
    def jsr_addr(self):
        return self.trampolines.jsr_addr if self.trampolines else None

    @property
    def rts_addr(self):
        return self.trampolines.rts_addr if self.trampolines else None

    @property
    def call_in_addr(self):
        return self.trampolines.call_in_addr if self.trampolines else None

    @property
    def exit_stub_addr(self):
        return self.trampolines.exit_stub_addr if self.trampolines else None

    def get_slot(self, index):
        """the value bound to GV slot ``index`` (may be negative), or 0"""
        return self.alloc.mem.r32(self.gv_base + index * 4)

    def set_slot(self, index, val):
        """store a raw value in GV slot ``index`` (may be negative)"""
        self.alloc.mem.w32(self.gv_base + index * 4, val & 0xFFFFFFFF)

    def get_start(self):
        """the address bound to the ``START`` slot (``GV[1]``), or 0"""
        return self.get_slot(GV_START)

    def bind_slot(self, index, func):
        """bind GV slot ``index`` (may be negative) to a Python callable"""
        return self.slot_patcher.bind(index, func)

    def _valid_slot(self, index):
        """is ``index`` a slot this Global Vector can hold?"""
        return -GV_NEG_SLOTS <= index < GV_SLOTS and index != 0

    def install_segments(self, seglist):
        """Run the BCPL runtime binder over ``seglist``.

        Walk every segment, decode its Global Vector init table and write the
        entries into the GV.  Return ``True`` when the ``START`` slot
        (``GV[1]``) was bound, i.e. the seglist is a runnable BCPL process;
        a non-BCPL segment (or a seglist without one) leaves the GV alone.
        """
        mem = self.alloc.mem
        bound_start = False
        for seg in seglist:
            table = seg.get_bcpl_table()
            if table is None:
                continue
            for index, func_addr in table.entries:
                if not self._valid_slot(index):
                    continue
                mem.w32(self.gv_base + index * 4, func_addr)
                if index == GV_START:
                    bound_start = True
        return bound_start

    def free(self):
        if self.slot_patcher is not None:
            self.slot_patcher.free()
            self.slot_patcher = None
        if self.trampolines is not None:
            self.trampolines.free()
            self.trampolines = None
        if self.mem_obj is not None:
            self.alloc.free_memory(self.mem_obj)
            self.mem_obj = None
        self.gv_base = None
