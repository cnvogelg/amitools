"""The BCPL runtime library that old AmigaDOS programs reach through the GV.

On AmigaOS 1.x ``dos.library`` not only owns the Global Vector, it also fills
its *positive* slots with the BCPL runtime library (``wrch``, ``writes``,
``writef``, ``rdch``, ...) and its *negative* slots with the BCPL entry points
of the DOS functions (``Open``, ``Read``, ...).  A BCPL program never calls
these directly: it indexes the GV, so ``dos.library`` must provide them.

``vamos`` implements each slot as a Python handler bound with the trap-stub
helper (``BcplSlotPatcher``).  The handlers follow AROS ``rom/dos/bcpl.S``
(``arch/m68k-all/dos/bcpl.S``) -- the only maintained implementation -- for the
register-level convention:

* the first four arguments arrive in ``D1``-``D4`` (BCPL_jsr also stores them
  at ``(A1)``.., where further arguments continue);
* the result is returned in ``D1`` *and* ``D0`` (the native stub mirrors
  D0 -> D1 like AROS ``BRTS``, so code that inspects either register agrees);
* ``A2`` is the Global Vector, ``A6`` the BCPL return trampoline.

Only the slots a program actually calls need a real implementation; the rest
are left unbound (``0``) and would fault if used.
"""

from amitools.vamos.astructs import CSTR, CStringType
from amitools.vamos.libstructs import DosPacketStruct
from amitools.vamos.log import log_bcpl
from amitools.vamos.machine.regs import (
    REG_A0,
    REG_A1,
    REG_A2,
    REG_D0,
    REG_D1,
)

from .args import free_args, read_args, read_item
from .cli import create_proc, execute, run_command
from .date import date_stamp
from .device_proc import device_proc
from .dos_list import add_dos_entry, free_dos_entry, make_dos_entry
from .dos_packet import do_pkt, reply_pkt, send_pkt, wait_pkt
from .error import ERROR_NO_FREE_STORE
from .file_io import (
    close_file,
    create_dir,
    delete_file,
    fgetc,
    fputc,
    input as dos_input,
    is_interactive,
    open_file,
    output as dos_output,
    read_file,
    rename,
    seek,
    select_input,
    select_output,
    set_comment,
    set_protection,
    ungetc,
    write_file,
)
from .lock import (
    current_dir,
    examine,
    exnext,
    info,
    lock as dos_lock,
    parent_dir,
    unlock as dos_unlock,
)
from .path_part import split_name
from .segments import load_seg, unload_seg
from .stdio import io_err

# ---------------------------------------------------------------------------
# GV slot indices (byte offset >> 2), from AROS ``bcpl.inc``.
# ---------------------------------------------------------------------------

# positive slots: BCPL runtime library
GV_EXIT = 0x08 >> 2  # 2  void, code
GV_MULTIPLY = 0x0C >> 2  # 3
GV_DIVIDE = 0x10 >> 2  # 4
GV_MOD = 0x14 >> 2  # 5
GV_SETIO = 0x18 >> 2  # 6
GV_PACKLW = 0x20 >> 2  # 8
GV_UNPACKLW = 0x24 >> 2  # 9
GV_RES2 = 0x28 >> 2  # 10
GV_MAKEGVAREA = 0x34 >> 2  # 13
GV_FINDTASK = 0x38 >> 2  # 14
GV_GETBYTE = 0x3C >> 2  # 15
GV_PUTBYTE = 0x40 >> 2  # 16
GV_LEVEL = 0x44 >> 2  # 17
GV_LONGCALL = 0x48 >> 2  # 18
GV_ALLOCMEM = 0x4C >> 2  # 19
GV_LONGJUMP = 0x50 >> 2  # 20
GV_DOIO = 0x54 >> 2  # 21
GV_SENDIO = 0x58 >> 2  # 22
GV_CREATECO = 0x5C >> 2  # 23
GV_DELETECO = 0x60 >> 2  # 24
GV_CALLCO = 0x64 >> 2  # 25
GV_COWAIT = 0x68 >> 2  # 26
GV_RESUMECO = 0x6C >> 2  # 27
GV_INSTALLSEG = 0x70 >> 2  # 28
GV_GETVEC = 0x74 >> 2  # 29
GV_FREEVEC = 0x78 >> 2  # 30
GV_OPENDEVICE = 0x7C >> 2  # 31
GV_CLOSEDEVICE = 0x80 >> 2  # 32
GV_CREATEPROCBCPL = 0x84 >> 2  # 33
GV_REMPROCESS = 0x88 >> 2  # 34
GV_PARENTDIR = 0x8C >> 2  # 35
GV_SETSIGNALS = 0x90 >> 2  # 36
GV_CLEARSIGNALS = 0x94 >> 2  # 37
GV_DOSALERT = 0x98 >> 2  # 38
GV_FINDROOTNODE = 0x9C >> 2  # 39
GV_READINPUT = 0xA0 >> 2  # 40
GV_TASKWAIT = 0xA4 >> 2  # 41
GV_PUTPKT = 0xA8 >> 2  # 42
GV_WRITEOUTPUT = 0xAC >> 2  # 43
GV_PACKSTRING = 0xB0 >> 2  # 44
GV_UNPACKSTRING = 0xB4 >> 2  # 45
GV_HOLDTASK = 0xB8 >> 2  # 46
GV_DELAY = 0xBC >> 2  # 47
GV_SENDPACKET = 0xC0 >> 2  # 48
GV_RETURNPACKET = 0xC4 >> 2  # 49
GV_OPENWINDOW = 0xC8 >> 2  # 50
GV_SETCURRENTDIR = 0xCC >> 2  # 51
GV_SYSTEMREQUEST = 0xD0 >> 2  # 52
GV_WRITET = 0xD4 >> 2  # 53
GV_RDCH = 0xD8 >> 2  # 54
GV_UNRDCH = 0xDC >> 2  # 55
GV_WRCH = 0xE0 >> 2  # 56
GV_READINPUT_LONG = 0xE4 >> 2  # 57
GV_WRITEOUTPUT_LONG = 0xE8 >> 2  # 58
GV_FINDINPUT = 0xEC >> 2  # 59
GV_FINDOUTPUT = 0xF0 >> 2  # 60
GV_SELECTINPUT = 0xF4 >> 2  # 61
GV_SELECTOUTPUT = 0xF8 >> 2  # 62
GV_ENDREAD = 0xFC >> 2  # 63
GV_ENDWRITE = 0x100 >> 2  # 64
GV_INPUT = 0x104 >> 2  # 65
GV_OUTPUT = 0x108 >> 2  # 66
GV_READN = 0x10C >> 2  # 67
GV_NEWLINE = 0x110 >> 2  # 68
GV_WRITEI = 0x114 >> 2  # 69
GV_WRITEN = 0x118 >> 2  # 70
GV_WRITEHEX = 0x11C >> 2  # 71
GV_WRITEOCT = 0x120 >> 2  # 72
GV_WRITES = 0x124 >> 2  # 73
GV_WRITEF = 0x128 >> 2  # 74
GV_TOUPPER = 0x12C >> 2  # 75
GV_CHARICMP = 0x130 >> 2  # 76
GV_STRICMP = 0x134 >> 2  # 77
GV_RDARGS = 0x138 >> 2  # 78
GV_RDITEM = 0x13C >> 2  # 79
GV_SUBSTRING = 0x140 >> 2  # 80
GV_LOAD = 0x144 >> 2  # 81
GV_UNLOADSEG = 0x148 >> 2  # 82
GV_TIDYUP = 0x150 >> 2  # 84
GV_ADDDEVICE = 0x154 >> 2  # 85
GV_DATESTAMP = 0x158 >> 2  # 86
GV_WAITFORCHAR = 0x15C >> 2  # 87
GV_EXECLIB = 0x160 >> 2  # 88
GV_FINDSEGARRAY = 0x164 >> 2  # 89
GV_DELETEOBJECT = 0x168 >> 2  # 90
GV_RENAME = 0x16C >> 2  # 91
GV_CLOSE = 0x174 >> 2  # 93
GV_GETWORD = 0x178 >> 2  # 94
GV_PUTWORD = 0x17C >> 2  # 95
GV_TASKWAIT_190 = 0x190 >> 2  # 100
GV_EXECUTE = 0x194 >> 2  # 101
GV_DEVICEPROC = 0x198 >> 2  # 102
GV_LIBCALL = 0x19C >> 2  # 103
GV_WRITEERR = 0x1A0 >> 2  # 104
GV_FINDCONSOLEHANDLER = 0x1A4 >> 2  # 105
GV_FINDFILEHANDLER = 0x1A8 >> 2  # 106
GV_EXTRACTDEVICENAME = 0x1AC >> 2  # 107
GV_LOCK = 0x1B0 >> 2  # 108
GV_UNLOCK = 0x1B4 >> 2  # 109
GV_GETLONG = 0x1B8 >> 2  # 110
GV_PUTLONG = 0x1BC >> 2  # 111
GV_OPENDEVINFO = 0x1C0 >> 2  # 112
GV_DUPLOCK = 0x1C4 >> 2  # 113
GV_MAKESYSREQ = 0x1C8 >> 2  # 114
GV_STRCPY = 0x1CC >> 2  # 115
GV_RUNCOMMAND = 0x1E4 >> 2  # 121
GV_LOCK_1EC = 0x1EC >> 2  # 123
GV_FINDDEVINFO = 0x1F0 >> 2  # 124
GV_CREATEDIR = 0x1F4 >> 2  # 125
GV_COMPARETIME = 0x1F8 >> 2  # 126
GV_TIMERIO = 0x1FC >> 2  # 127
GV_SETTIME = 0x200 >> 2  # 128
GV_DOSBASE = 0x204 >> 2  # 129 - value slot
GV_CLIINIT = 0x214 >> 2  # 133
GV_FINDCLI = 0x218 >> 2  # 134

# negative slots: BCPL entry points of the DOS functions
GV_SYSREQUEST = -0x84 >> 2  # -33
GV_TOCSTR = -0x80 >> 2  # -32
GV_TOBSTR = -0x7C >> 2  # -31
GV_EXECUTE_ = -0x6C >> 2  # -27
GV_ISINTERACTIVE = -0x68 >> 2  # -26
GV_DATESTAMP_ = -0x64 >> 2  # -25
GV_SETPROTECTION = -0x60 >> 2  # -24
GV_SETCOMMENT = -0x5C >> 2  # -23
GV_NOREQLOADSEG = -0x54 >> 2  # -21
GV_CLEARVEC = -0x50 >> 2  # -20
GV_LOADSEG = -0x4C >> 2  # -19
GV_CREATEPROC = -0x48 >> 2  # -18
GV_IOERR = -0x44 >> 2  # -17
GV_CURRENTDIR = -0x40 >> 2  # -16
GV_CREATEDIR_ = -0x3C >> 2  # -15
GV_INFO = -0x38 >> 2  # -14
GV_EXNEXT = -0x34 >> 2  # -13
GV_EXAMINE = -0x30 >> 2  # -12
GV_LOCK_ = -0x2C >> 2  # -11
GV_RENAME_ = -0x28 >> 2  # -10
GV_DELETEFILE = -0x24 >> 2  # -9
GV_SEEK = -0x20 >> 2  # -8
GV_WRITE = -0x18 >> 2  # -6
GV_READ = -0x0C >> 2  # -3
GV_COPYVEC = -0x08 >> 2  # -2
GV_OPEN = -0x04 >> 2  # -1


def _s32(val):
    val &= 0xFFFFFFFF
    if val & 0x80000000:
        val -= 0x100000000
    return val


def _bstr(mem, addr):
    """read a BCPL string (length byte, then the chars) from ``addr``."""
    n = mem.r8(addr)
    return bytes(mem.r_block(addr + 1, n))


def _cstr_at(mem, addr):
    """bind a :class:`CSTR` to an existing NUL-terminated address

    A ``CSTR(mem, ref_addr=...)`` does not build its reference for an unbound
    pointer (``get_ref`` sees the cached address and returns ``None``), so bind
    the string type explicitly instead.
    """
    cstr = CSTR(mem)
    cstr.set_ref(CStringType._bind(mem, addr))
    return cstr


class BcplRuntime(object):
    """Binds the BCPL runtime library slots of the system GV.

    ``ctx`` is the dos.library context, ``dos`` the ``DosLibrary`` and ``gv``
    the ``BcplGlobVec``.  ``setup()`` installs the handlers; ``free()`` is a
    no-op because the slots live in the GV the ``BcplGlobVec`` owns.
    """

    def __init__(self, ctx, dos, gv):
        self.ctx = ctx
        self.dos = dos
        self.gv = gv
        self.cpu = ctx.cpu
        self.mem = ctx.mem
        # lazily built LVO -> exec.library stub method map for execLib (GV[88])
        self._exec_funcs = None

    # ----- register helpers -----

    def _arg(self, n):
        """argument ``n`` (0-based) of the current BCPL call.

        The first four live in D1-D4, the rest at ``(A1 + 4*n)``.
        """
        if n < 4:
            return self.cpu.r_reg(REG_D1 + n) & 0xFFFFFFFF
        a1 = self.cpu.r_reg(REG_A1)
        return self.mem.r32(a1 + n * 4)

    def _sarg(self, n):
        return _s32(self._arg(n))

    def _ret(self, val):
        # the BCPL ABI returns in D1; the native stub mirrors D0 -> D1, so a
        # faithful Python slot leaves the same value in D0 as well (step 8)
        val &= 0xFFFFFFFF
        self.cpu.w_reg(REG_D1, val)
        self.cpu.w_reg(REG_D0, val)

    def _gv(self, index):
        return self.mem.r32(self.gv.gv_base + index * 4)

    def _set_gv(self, index, val):
        self.mem.w32(self.gv.gv_base + index * 4, val & 0xFFFFFFFF)

    # ----- setup -----

    def setup(self):
        handlers = self._handlers()
        for index, handler in handlers.items():
            self.gv.bind_slot(index, self._make_slot(index, handler))
        return self

    def _make_slot(self, index, handler):
        def slot(op, pc):
            handler()

        return slot

    def _handlers(self):
        """map GV index -> zero-argument handler method."""
        return {
            GV_RES2: self._res2,
            GV_EXIT: self._exit_bcpl,
            GV_REMPROCESS: self._exit_bcpl,
            GV_FINDTASK: self._findtask,
            GV_FINDROOTNODE: self._findrootnode,
            GV_SETSIGNALS: self._setsignals,
            GV_CLEARSIGNALS: self._clearsignals,
            GV_SENDPACKET: self._sendpacket,
            GV_SETCURRENTDIR: self._setcurrentdir,
            GV_WRITET: self._writet_slot,
            GV_RDCH: self._rdch,
            GV_UNRDCH: self._unrdch,
            GV_WRCH: self._wrch_slot,
            GV_READINPUT: self._readinput,
            GV_FINDINPUT: self._findinput,
            GV_FINDOUTPUT: self._findoutput,
            GV_SELECTINPUT: self._selectinput,
            GV_SELECTOUTPUT: self._selectoutput,
            GV_ENDREAD: self._endread,
            GV_ENDWRITE: self._endwrite,
            GV_INPUT: self._input,
            GV_OUTPUT: self._output,
            GV_READN: self._readn,
            GV_NEWLINE: self._newline,
            GV_WRITEI: self._writei,
            GV_WRITEN: self._writen,
            GV_WRITEHEX: self._writehex,
            GV_WRITEOCT: self._writeoct,
            GV_WRITES: self._writes,
            GV_WRITEF: self._writef,
            GV_RDARGS: self._rdargs,
            GV_RDITEM: self._rditem,
            GV_LOAD: self._load,
            GV_UNLOADSEG: self._unloadseg,
            GV_CLOSE: self._close,
            GV_EXECLIB: self._execlib,
            GV_EXECUTE: self._execute,
            GV_DEVICEPROC: self._deviceproc,
            GV_LOCK: self._lock,
            GV_UNLOCK: self._unlock,
            GV_RUNCOMMAND: self._runcommand,
            GV_STRCPY: self._strcpy,
            GV_TOUPPER: self._toupper,
            GV_CHARICMP: self._charicmp,
            GV_ISINTERACTIVE: self._isinteractive,
            GV_STRICMP: self._stricmp,
            GV_CLEARVEC: self._clearvec,
            GV_COPYVEC: self._copyvec,
            GV_GETLONG: self._getlong,
            GV_PUTLONG: self._putlong,
            GV_GETWORD: self._getword,
            GV_PUTWORD: self._putword,
            GV_TOCSTR: self._tocstr,
            GV_TOBSTR: self._tobstr,
            GV_CLIINIT: self._cliinit,
            # IO request and packet runtime (used by the 1.3 handlers)
            GV_SETIO: self._setio,
            GV_DOIO: self._doio,
            GV_SENDIO: self._sendio,
            GV_GETVEC: self._getvec,
            GV_FREEVEC: self._freevec,
            GV_OPENDEVICE: self._opendevice,
            GV_CLOSEDEVICE: self._closedevice,
            GV_PARENTDIR: self._parentdir,
            GV_TASKWAIT: self._taskwait,
            GV_PUTPKT: self._putpkt,
            GV_RETURNPACKET: self._returnpacket,
            GV_ADDDEVICE: self._adddevice,
            GV_DATESTAMP: self._datestamp,
            GV_EXTRACTDEVICENAME: self._extractdevicename,
            # negative slots: the BCPL entry points of the DOS functions
            GV_SYSREQUEST: self._sysrequest,
            GV_EXECUTE_: self._execute_dos,
            GV_DATESTAMP_: self._datestamp_dos,
            GV_SETPROTECTION: self._setprotection_dos,
            GV_SETCOMMENT: self._setcomment_dos,
            GV_NOREQLOADSEG: self._loadseg_dos,
            GV_LOADSEG: self._loadseg_dos,
            GV_CREATEPROC: self._createproc_dos,
            GV_IOERR: self._ioerr_dos,
            GV_CURRENTDIR: self._currentdir_dos,
            GV_CREATEDIR_: self._createdir_dos,
            GV_INFO: self._info_dos,
            GV_EXNEXT: self._exnext_dos,
            GV_EXAMINE: self._examine_dos,
            GV_LOCK_: self._lock_dos,
            GV_RENAME_: self._rename_dos,
            GV_DELETEFILE: self._deletefile_dos,
            GV_SEEK: self._seek_dos,
            GV_WRITE: self._write_dos,
            GV_READ: self._read_dos,
            GV_OPEN: self._open_dos,
        }

    # ----- runtime library slots -----

    def _exit_bcpl(self):
        # BCPL ``Exit`` / ``remProcess`` (AROS maps remProcess to BCPL Exit):
        # terminate the running BCPL process.  AROS rewinds SP to pr_ReturnAddr
        # and returns through it; vamos enters the machine's run-exit trap with
        # the code from D1, which is exactly where the call-in's exit stub
        # (A3) ends up.
        code = self.cpu.r_reg(REG_D1) & 0xFFFFFFFF
        self.cpu.w_reg(REG_D0, code)
        exit_addr = self.ctx.machine.get_run_exit_addr()
        log_bcpl.info("Exit: pc -> %08x code=%d", exit_addr, _s32(code))
        self.cpu.w_pc(exit_addr)

    def _findtask(self):
        # AROS: Exec/FindTask(NULL) then +92 to point at &pr_MsgPort
        proc = self.ctx.process
        if proc is None:
            self._ret(0)
        else:
            self._ret(proc.proc.pr_MsgPort.addr)

    def _findrootnode(self):
        # AROS: *(DOSBase + dl_Root), returned as a BPTR
        self._ret(self.dos.lib_struct.dl_Root.aptr >> 2)

    def _stricmp(self):
        # AROS: case-insensitive compare of two BSTRs, returns <0/0/>0
        s1 = _bstr(self.mem, self._arg(0) << 2)
        s2 = _bstr(self.mem, self._arg(1) << 2)
        n1, n2 = len(s1), len(s2)
        i = 0
        while n1 > 0 and n2 > 0:
            c1 = s1[i] | 0x20 if 0x41 <= s1[i] <= 0x5A else s1[i]
            c2 = s2[i] | 0x20 if 0x41 <= s2[i] <= 0x5A else s2[i]
            d = c1 - c2
            if d != 0:
                self._ret(_s32(d))
                return
            n1 -= 1
            n2 -= 1
            i += 1
        if n1 == n2:
            self._ret(0)
        elif n1 == 0:
            self._ret(-1)
        else:
            self._ret(1)

    def _clearvec(self):
        # AROS: clear (length + 1) longs at the BPTR buffer; length < 0 is a
        # no-op.  The extra long is cleared "by design".
        buff = self._arg(0) << 2
        n = self._sarg(1)
        if n < 0:
            return
        for i in range(n + 1):
            self.mem.w32(buff + i * 4, 0)

    def _copyvec(self):
        # AROS: copy (n + 1) longs from BPTR src to BPTR dst
        src = self._arg(0) << 2
        dst = self._arg(1) << 2
        n = self._sarg(2)
        if n < 0:
            return
        for i in range(n + 1):
            self.mem.w32(dst + i * 4, self.mem.r32(src + i * 4))

    def _getlong(self):
        # AROS: read a long at (offset << 2) + base
        addr = (self._arg(0) << 2) + self._arg(1)
        self._ret(self.mem.r32(addr))

    def _putlong(self):
        # AROS: write a long at (offset << 2) + base, return the old value
        addr = (self._arg(0) << 2) + self._arg(1)
        old = self.mem.r32(addr)
        self.mem.w32(addr, self._arg(2))
        self._ret(old)

    def _getword(self):
        # AROS: read a word at (base << 2) + word * 2, zero-extended
        addr = (self._arg(0) << 2) + self._arg(1) * 2
        self._ret(self.mem.r16(addr))

    def _putword(self):
        # AROS: write a word at (base << 2) + word * 2
        addr = (self._arg(0) << 2) + self._arg(1) * 2
        self.mem.w16(addr, self._arg(2) & 0xFFFF)

    def _tocstr(self):
        # AROS: convert a BSTR in place to a NUL-terminated C string and
        # return the address of the first char
        bptr = self._arg(0)
        addr = bptr << 2
        n = self.mem.r8(addr)
        data = bytes(self.mem.r_block(addr + 1, n)) if n else b""
        self.mem.w_block(addr + 1, data + b"\x00")
        self._ret(addr + 1)

    def _tobstr(self):
        # AROS: copy a C string (D1) into a BSTR buffer (D2)
        src = self._arg(0)
        dst = self._arg(1) << 2
        data = self.mem.r_cbytes(src) if src else b""
        data = data[:255]
        self.mem.w8(dst, len(data))
        self.mem.w_block(dst + 1, data)

    def _cliinit(self):
        # AROS internal_CliInitAny: the 1.3 shell calls this (through the
        # ``dp_Type`` of its startup packet) to fill the stream fields of the
        # CLI it just built.  The packet names the standard input/output and
        # the current input; a zero falls back to the process's own streams.
        proc = self.ctx.process
        if proc is None:
            self._ret(0)
            return
        cis = cos = cas = 0
        dp_bptr = self._arg(0)
        if dp_bptr:
            dp = DosPacketStruct(self.mem, dp_bptr << 2)
            cis = dp.dp_Arg2.val
            cos = dp.dp_Arg3.val
            cas = dp.dp_Arg4.val
        if cis == 0:
            cis = proc.proc.pr_CIS.bptr
        if cos == 0:
            cos = proc.proc.pr_COS.bptr
        cli = proc.proc.pr_CLI.ref
        if cli is not None:
            cli.cli_StandardInput.aptr = cis << 2
            cli.cli_CurrentInput.aptr = (cas or cis) << 2
            cli.cli_StandardOutput.aptr = cos << 2
            cli.cli_CurrentOutput.aptr = cos << 2
            # The shell builds its own CLI on its stack with empty
            # prompt/name buffers and installs it as pr_CLI before calling
            # here.  AROS seeds the new CLI from the old one (SetPrompt /
            # SetCurrentDirName); do the same from our process CLI.
            old = getattr(proc, "ucli", None)
            if old is not None and old.cli.addr != cli.addr:
                for field in (
                    "cli_Prompt",
                    "cli_SetName",
                    "cli_CommandName",
                    "cli_CommandFile",
                ):
                    src = getattr(old.cli, field)
                    dst = getattr(cli, field)
                    if dst.aptr and src.aptr:
                        self.mem.w_bstr(dst.aptr, src.ref.get() or "")
        # AROS CliInitNewcli() returns 0 for a plain CLI_NEWCLI/CLI_RUN start
        self._ret(0)

    # ----- BCPL string helpers -----

    def _bstr_to_cstr(self, bptr):
        """convert the BSTR at ``bptr`` in place and return the char address.

        AROS ``bstr_to_cstr``: the length byte is overwritten by a NUL after
        the characters, so the result is a C string starting one byte in.
        """
        addr = (bptr << 2) & 0xFFFFFFFF
        n = self.mem.r8(addr)
        data = bytes(self.mem.r_block(addr + 1, n)) if n else b""
        self.mem.w_block(addr + 1, data + b"\x00")
        return addr + 1

    # ----- BCPL output primitives -----

    def _wrch(self, ch):
        if ch < 0x20 or ch > 0x7E:
            log_bcpl.info("wrch: %02x", ch & 0xFF)
        fh = dos_output(self.dos, self.ctx)
        if fh:
            fputc(self.dos, self.ctx, fh, ch & 0xFF)

    def _writet(self, bptr, width):
        data = _bstr(self.mem, (bptr << 2) & 0xFFFFFFFF)
        for c in data:
            self._wrch(c)
            width -= 1
        while width > 0:
            self._wrch(0x20)
            width -= 1

    def _write_base(self, number, width, base, canneg):
        """AROS ``BCPL_write_base``: right-justified number in ``base``."""
        number = _s32(number)
        neg = False
        if canneg and number < 0:
            neg = True
            number = -number
            width -= 1
        digits = []
        while True:
            digits.append(number % base)
            number //= base
            width -= 1
            if number == 0:
                break
        pad_char = 0x20 if base == 10 else 0x30
        while width > 0:
            self._wrch(pad_char)
            width -= 1
        if neg:
            self._wrch(0x2D)  # '-'
        for d in reversed(digits):
            self._wrch(d + 0x30 if d < 10 else d - 10 + 0x41)

    def _de36(self, ch):
        """AROS ``BCPL_writef_de36``: a digit char to 0..35 (0 if invalid)."""
        if 0x30 <= ch <= 0x39:
            return ch - 0x30
        c = ch & ~0x20
        if 0x41 <= c <= 0x5A:
            return c - 0x41 + 10
        return 0

    # ----- DOS/runtime slots -----

    def _res2(self):
        # Res2(is_set_flag, result_code): set IoErr and/or return it
        if self._arg(0):
            self.dos.SetIoErr(self.ctx, self._sarg(1))
        self._ret(self.dos.IoErr(self.ctx))

    def _setsignals(self):
        # setSignals(&MsgPort, mask): signal the port's task
        port = self._arg(0)
        mask = ((self._arg(1) << 8) << 4) & 0xF000
        task = self.mem.r32(port + 0x10) if port else 0  # mp_SigTask
        if task:
            self.ctx.exec_lib.signal(task, mask)

    def _clearsignals(self):
        # clearSignals(mask): SetSignal(0, mask), TRUE if any bit was set
        mask = ((self._arg(0) << 8) << 4) & 0xF000
        old = self.ctx.exec_lib.set_signal(0, mask)
        self._ret(0xFFFFFFFF if (old & mask) else 0)

    def _sendpacket(self):
        # sendPacket(dummy, MsgPort, Type, dummy, dummy, Arg1..Arg7)
        port = self._arg(1)
        action = self._arg(2)
        if port == 0:
            self._ret(0)
            return
        args = [self._sarg(5 + i) for i in range(7)]
        self._ret(do_pkt(self.dos, self.ctx, port, action, *args))

    def _setcurrentdir(self):
        # setCurrentDir(set_flag, new_lock) -> old current dir BPTR
        if self._arg(0):
            current_dir(self.dos, self.ctx, self._arg(1))
        self._ret(self.ctx.process.get_current_dir() >> 2)

    def _writet_slot(self):
        self._writet(self._arg(0), self._sarg(1))

    def _wrch_slot(self):
        self._wrch(self._arg(0))

    def _rdch(self):
        fh = dos_input(self.dos, self.ctx)
        val = fgetc(self.dos, self.ctx, fh)
        log_bcpl.info("rdch: fh=%s -> %d", fh, val)
        self._ret(val)

    def _unrdch(self):
        fh = dos_input(self.dos, self.ctx)
        ungetc(self.dos, self.ctx, fh, 0xFFFFFFFF)

    def _findinput(self):
        name_ptr = self._bstr_to_cstr(self._arg(0))
        self._ret(open_file(self.dos, self.ctx, name_ptr, 1005))

    def _findoutput(self):
        name_ptr = self._bstr_to_cstr(self._arg(0))
        self._ret(open_file(self.dos, self.ctx, name_ptr, 1006))

    def _selectinput(self):
        arg = self._arg(0)
        res = select_input(self.dos, self.ctx, arg)
        log_bcpl.info("selectinput(%08x) -> %08x", arg, res)
        self._ret(res)

    def _selectoutput(self):
        arg = self._arg(0)
        res = select_output(self.dos, self.ctx, arg)
        log_bcpl.info("selectoutput(%08x) -> %08x", arg, res)
        self._ret(res)

    def _endread(self):
        fh = dos_input(self.dos, self.ctx)
        close_file(self.dos, self.ctx, fh)
        select_input(self.dos, self.ctx, 0)

    def _endwrite(self):
        fh = dos_output(self.dos, self.ctx)
        close_file(self.dos, self.ctx, fh)
        select_output(self.dos, self.ctx, 0)

    def _input(self):
        self._ret(dos_input(self.dos, self.ctx))

    def _output(self):
        self._ret(dos_output(self.dos, self.ctx))

    def _readn(self):
        # readn(): read a decimal number, skipping leading whitespace
        fh = dos_input(self.dos, self.ctx)
        val = 0
        neg = False
        got = False

        def nextc():
            return fgetc(self.dos, self.ctx, fh) & 0xFF

        c = nextc()
        while c in (0x20, 0x09, 0x0A):
            c = nextc()
        if c == 0x2B:  # '+'
            got = True
            c = nextc()
        elif c == 0x2D:  # '-'
            neg = True
            got = True
            c = nextc()
        while 0x30 <= c <= 0x39:
            val = val * 10 + (c - 0x30)
            got = True
            c = nextc()
        ungetc(self.dos, self.ctx, fh, 0xFFFFFFFF)
        self.dos.SetIoErr(self.ctx, 0 if got else -1)
        self._ret(_s32(-val if neg else val))

    def _readinput(self):
        # readinput(&buf, bytelength): read up to bytelength bytes from the
        # current input into the byte buffer and return the count (AROS
        # BCPL_readinput: DOS/Input() then DOS/Read()).  The caller passes a
        # byte address, not a BSTR (AROS ``&buf``), so it goes through
        # unchanged.  A 1.x program (e.g. the 1.3 ``Type``) uses this to read
        # a line from the console.
        buf = self._arg(0)
        length = self._sarg(1)
        fh = dos_input(self.dos, self.ctx)
        n = read_file(self.dos, self.ctx, fh, buf, length)
        log_bcpl.info("readinput: buf=%08x len=%d -> %d", buf, length, n)
        self._ret(n)

    def _newline(self):
        self._wrch(0x0A)

    def _writei(self):
        self._write_base(self._sarg(0), self._sarg(1), 10, True)

    def _writen(self):
        self._write_base(self._sarg(0), 0, 10, True)

    def _writehex(self):
        self._write_base(self._arg(0), self._sarg(1), 16, False)

    def _writeoct(self):
        self._write_base(self._arg(0), self._sarg(1), 8, False)

    def _writes(self):
        self._writet(self._arg(0), 0)

    def _writef(self):
        # writef(@format, arg1, ...): see AROS ``BCPL_writef``
        fmt_ptr = self._arg(0)
        if fmt_ptr == 0:
            return
        fmt = _bstr(self.mem, (fmt_ptr << 2) & 0xFFFFFFFF)
        arg_index = 1
        i = 0
        n = len(fmt)
        while i < n:
            c = fmt[i]
            if c != 0x25:  # '%'
                self._wrch(c)
                i += 1
                continue
            i += 1
            if i >= n:
                break
            d = fmt[i]
            if d == 0x25:  # '%%'
                self._wrch(0x25)
                i += 1
                continue
            d &= ~0x20  # to upper
            if d == 0x53:  # 'S'
                self._writet(self._arg(arg_index), 0)
                arg_index += 1
            elif d == 0x54:  # 'T'
                i += 1
                arg = self._arg(arg_index)
                arg_index += 1
                width = self._de36(fmt[i]) if i < n else 0
                self._writet(arg, width)
            elif d == 0x43:  # 'C'
                self._wrch(self._arg(arg_index))
                arg_index += 1
            elif d == 0x4F:  # 'O'
                i += 1
                width = self._de36(fmt[i]) if i < n else 0
                self._write_base(self._arg(arg_index), width, 8, False)
                arg_index += 1
            elif d == 0x58:  # 'X'
                i += 1
                width = self._de36(fmt[i]) if i < n else 0
                self._write_base(self._arg(arg_index), width, 16, False)
                arg_index += 1
            elif d == 0x49:  # 'I'
                i += 1
                width = self._de36(fmt[i]) if i < n else 0
                self._write_base(self._sarg(arg_index), width, 10, True)
                arg_index += 1
            elif d == 0x4E:  # 'N'
                self._write_base(self._sarg(arg_index), 0, 10, True)
                arg_index += 1
            else:
                self._wrch(d)
            i += 1

    def _rdargs(self):
        # rdargs(@template, vec, upb): BCPL ``ReadArgs`` (AROS BCPL_ReadArgs).
        # Parse the BSTR template through the DOS ``ReadArgs`` and then copy
        # the C string results into BCPL strings placed in the unused tail of
        # the caller's vector.  Return the number of vector units used, or 0.
        bstr_addr = (self._arg(0) << 2) & 0xFFFFFFFF
        n = self.mem.r8(bstr_addr)
        data = bytes(self.mem.r_block(bstr_addr + 1, n)) if n else b""
        template = data.decode("latin-1")
        bvec = self._arg(1)
        upb = self._sarg(2)
        vec_addr = (bvec << 2) & 0xFFFFFFFF

        # BCPL wants the vector cleared before parsing
        for i in range(upb):
            self.mem.w32(vec_addr + i * 4, 0)

        # ReadArgs() reads a C string; the BSTR may be followed by other data,
        # so copy it into a scratch buffer instead of converting in place.
        mem_obj = self.ctx.alloc.alloc_memory(
            len(data) + 1, label="BCPL(rdargs template)"
        )
        try:
            self.ctx.mem.w_block(mem_obj.addr, data + b"\x00")
            rd = read_args(self.dos, self.ctx, mem_obj.addr, vec_addr, 0)
        finally:
            self.ctx.alloc.free_memory(mem_obj)
        if rd == 0:
            self._ret(0)
            return

        # Walk the template fields; a field with a /N, /S or /T flag carries a
        # non-string result and is left untouched, every other non-zero result
        # is converted into a BSTR in the vector tail (AROS BCPL_ReadArgs).
        nargs = template.count(",") + 1
        svec = nargs
        seen_key = False
        seen_enough = False
        arg = 0
        i = 0
        n = len(template)
        while True:
            at_end = i >= n
            c = None if at_end else template[i]
            if at_end or c == ",":
                if not seen_enough:
                    ptr = self.mem.r32(vec_addr + arg * 4)
                    if ptr != 0:
                        cstr = self.mem.r_cstr(ptr)
                        length = len(cstr)
                        memsize = (length + 1 + 3) & ~3
                        if memsize > (upb - svec) * 4:
                            free_args(self.dos, self.ctx, rd)
                            self.dos.SetIoErr(self.ctx, ERROR_NO_FREE_STORE)
                            self._ret(0)
                            return
                        bstr = vec_addr + svec * 4
                        self.mem.w8(bstr, length)
                        self.mem.w_block(bstr + 1, cstr.encode("latin-1"))
                        self.mem.w32(vec_addr + arg * 4, (bvec + svec) & 0xFFFFFFFF)
                        svec += memsize >> 2
                if at_end:
                    break
                arg += 1
                seen_key = False
                i += 1
                continue
            if not seen_key and c == "/":
                seen_key = True
                seen_enough = False
            elif seen_key and not seen_enough and c.upper() in ("N", "S", "T"):
                seen_enough = True
            i += 1

        free_args(self.dos, self.ctx, rd)
        self.dos.SetIoErr(self.ctx, 0)
        self._ret(svec)

    def _rditem(self):
        # rditem(@buf, maxlongs): ReadItem into buf+1, then set the BSTR length.
        # The shell tests the result: 0 means "nothing / end of file", a
        # negative value is an error, positive is a valid item.
        buf = (self._arg(0) << 2) & 0xFFFFFFFF
        maxlongs = self._sarg(1)
        self.mem.w8(buf + 1, 0)
        res = read_item(self.dos, self.ctx, buf + 1, (maxlongs << 2) - 1, 0)
        length = 0
        while length < 255 and self.mem.r8(buf + 1 + length):
            length += 1
        self.mem.w8(buf, length)
        log_bcpl.info(
            "rditem: buf=%08x maxlongs=%d -> res=%d len=%d", buf, maxlongs, res, length
        )
        self._ret(res)

    def _load(self):
        name_ptr = self._bstr_to_cstr(self._arg(0))
        self._ret(load_seg(self.dos, self.ctx, name_ptr))

    def _unloadseg(self):
        unload_seg(self.dos, self.ctx, self._arg(0))

    def _close(self):
        self._ret(close_file(self.dos, self.ctx, self._arg(0)))

    def _exec_func(self, lvo):
        """look up the ``exec.library`` stub method for a (negative) LVO.

        ``execLib`` is AROS' generic Exec thunk (``bcpl.S``): it loads
        ``d0/d1/a0-a2`` from the BCPL frame and calls ``SysBase[LVOffset]``.
        ``vamos`` implements ``exec.library`` in Python, so resolve the LVO to
        the generated stub method of the exec vlib instead of running the
        in-memory jump table.  Returns ``None`` for an unknown LVO.
        """
        if self._exec_funcs is None:
            funcs = {}
            exec_impl = getattr(self.ctx, "exec_lib", None)
            lib_mgr = getattr(exec_impl, "lib_mgr", None)
            vlib = lib_mgr.get_vlib_by_name("exec.library") if lib_mgr else None
            if vlib is not None:
                tab = vlib.get_stub().get_func_tab()
                for fd_func in vlib.get_fd().get_funcs():
                    funcs[fd_func.get_bias()] = tab[fd_func.get_index()]
            self._exec_funcs = funcs
        return self._exec_funcs.get(lvo)

    def _execlib(self):
        # execLib(LVOffset, d0, d1, a0, a1, a2): the AROS thunk reads the six
        # Exec arguments from the BCPL frame (A1+4..A1+20) and calls
        # SysBase[LVOffset] with them.  Only the Exec functions a program
        # actually reaches need to be implemented by exec.library.
        lvo = self._sarg(0)
        # AROS preserves a0-a3 across the thunk (and only returns in d0/d1)
        saved = [self.cpu.r_reg(r) for r in (REG_A0, REG_A1, REG_A2)]
        a1 = saved[1]
        for i, reg in enumerate((REG_D0, REG_D1, REG_A0, REG_A1, REG_A2)):
            self.cpu.w_reg(reg, self.mem.r32(a1 + 4 + i * 4))
        func = self._exec_func(lvo)
        if func is None:
            log_bcpl.warning("BCPL execLib: unsupported Exec LVO %d", lvo)
            result = 0
        else:
            func()
            result = self.cpu.r_reg(REG_D0)
        for reg, val in zip((REG_A0, REG_A1, REG_A2), saved):
            self.cpu.w_reg(reg, val)
        self._ret(result)

    def _execute(self):
        cmd = self._bstr_to_cstr(self._arg(0))
        self._ret(
            self.dos.Execute(
                self.ctx, self.mem.r_cstr(cmd), self._sarg(1), self._sarg(2)
            )
        )

    def _deviceproc(self):
        name_ptr = self._bstr_to_cstr(self._arg(0))
        self._ret(device_proc(self.dos, self.ctx, self.mem.r_cstr(name_ptr)))

    def _lock(self):
        name_ptr = self._bstr_to_cstr(self._arg(0))
        self._ret(dos_lock(self.dos, self.ctx, self.mem.r_cstr(name_ptr), 0xFFFFFFFE))

    def _unlock(self):
        dos_unlock(self.dos, self.ctx, self._arg(0))

    def _runcommand(self):
        seg = self._sarg(0)
        stack = (self._sarg(1) + 1) * 4
        args = (self._arg(2) << 2) & 0xFFFFFFFF
        self._ret(run_command(self.dos, self.ctx, seg, stack, args, self._arg(3)))

    def _strcpy(self):
        src = (self._arg(0) << 2) & 0xFFFFFFFF
        dst = (self._arg(1) << 2) & 0xFFFFFFFF
        n = self.mem.r8(src)
        self.mem.w_block(dst, bytes(self.mem.r_block(src, n + 1)))

    def _toupper(self):
        c = self._arg(0) & 0xFF
        if 0x61 <= c <= 0x7A:
            c &= ~0x20
        self._ret(c)

    def _charicmp(self):
        c1 = self._arg(0) & 0xFF
        c2 = self._arg(1) & 0xFF
        if 0x61 <= c1 <= 0x7A:
            c1 &= ~0x20
        if 0x61 <= c2 <= 0x7A:
            c2 &= ~0x20
        self._ret(_s32(c1 - c2))

    def _isinteractive(self):
        self._ret(is_interactive(self.dos, self.ctx, self._arg(0)))

    # ----- IO request and packet slots -----
    #
    # AROS implements these in ``bcpl.S`` on top of the exec device functions
    # and the DOS packet calls.  They are what the 1.3 handlers (Newcon, Aux,
    # Port, Ram) use to drive their block/console devices and to wait for the
    # next ``DosPacket``.

    def _setio(self):
        # setIO(@IOStdReq, command, &data, len, offset): fill the IOStdReq
        io = (self._arg(0) << 2) & 0xFFFFFFFF
        self.mem.w16(io + 28, self._arg(1) & 0xFFFF)  # io_Command
        self.mem.w32(io + 40, (self._arg(2) << 2) & 0xFFFFFFFF)  # io_Data
        self.mem.w32(io + 36, self._arg(3))  # io_Length
        self.mem.w32(io + 44, self._arg(4))  # io_Offset (5th arg, at A1[4])

    def _doio(self):
        # doIO(@IORequest): Exec/DoIO, result sign-extended from a byte
        io = (self._arg(0) << 2) & 0xFFFFFFFF
        self._ret(_s32(self.ctx.exec_lib.DoIO(self.ctx, io)))

    def _sendio(self):
        # sendIO(@IORequest): Exec/SendIO
        io = (self._arg(0) << 2) & 0xFFFFFFFF
        self.ctx.exec_lib.SendIO(self.ctx, io)

    def _getvec(self):
        # getvec(lw_length): Exec/AllocVec((len + 1) * 4) -> BPTR, 0 on failure
        n = self._sarg(0)
        mem_obj = self.ctx.alloc.alloc_memory(
            (n + 1) * 4, label="BCPL(getvec)", except_on_failure=False
        )
        if mem_obj is None:
            self.dos.SetIoErr(self.ctx, ERROR_NO_FREE_STORE)
            self._ret(0)
        else:
            self._ret(mem_obj.addr >> 2)

    def _freevec(self):
        # freevec(@vec): Exec/FreeVec
        mem_obj = self.ctx.alloc.get_memory((self._arg(0) << 2) & 0xFFFFFFFF)
        if mem_obj is not None:
            self.ctx.alloc.free_memory(mem_obj)

    def _opendevice(self):
        # openDevice(@IORequest, @name, unit, flags): Exec/OpenDevice.
        # The reply port is the process's ``pr_MsgPort``; the BSTR name is read
        # as a C string (AROS points at the BSTR chars, but we must not assume
        # the BSTR is NUL-terminated, so copy it into a scratch buffer).
        io = (self._arg(0) << 2) & 0xFFFFFFFF
        proc = self.ctx.process
        if proc is not None:
            self.mem.w32(io + 14, proc.proc.pr_MsgPort.addr)  # io_ReplyPort
        name = _bstr(self.mem, (self._arg(1) << 2) & 0xFFFFFFFF)
        mem_obj = self.ctx.alloc.alloc_memory(
            len(name) + 1, label="BCPL(openDevice name)"
        )
        try:
            self.ctx.mem.w_block(mem_obj.addr, name + b"\x00")
            res = self.ctx.exec_lib.OpenDevice(
                self.ctx,
                _cstr_at(self.mem, mem_obj.addr),
                self._arg(2),
                io,
                self._arg(3),
            )
        finally:
            self.ctx.alloc.free_memory(mem_obj)
        # Exec/OpenDevice returns 0 on success; the BCPL caller wants TRUE
        self._ret(0xFFFFFFFF if res == 0 else 0)

    def _closedevice(self):
        # closeDevice(@IORequest): Exec/CloseDevice
        io = (self._arg(0) << 2) & 0xFFFFFFFF
        self.ctx.exec_lib.CloseDevice(self.ctx, io)

    def _parentdir(self):
        # ParentDir(@FileLock) -> @FileLock (AROS ``BCPL_DOS ParentDir``)
        self._ret(parent_dir(self.dos, self.ctx, self._arg(0)))

    def _taskwait(self):
        # taskwait(): wait on the process port, return the packet BPTR
        pkt = wait_pkt(self.dos, self.ctx)
        self._ret((pkt >> 2) & 0xFFFFFFFF)

    def _putpkt(self):
        # putPkt(@DosPacket): SendPkt to dp_Port, reply to pr_MsgPort, DOSTRUE
        dp_bptr = self._arg(0)
        if dp_bptr == 0:
            self._ret(0xFFFFFFFF)
            return
        dp = DosPacketStruct(self.mem, dp_bptr << 2)
        port = dp.port.aptr
        proc = self.ctx.process
        reply = proc.proc.pr_MsgPort.addr if proc is not None else 0
        send_pkt(self.dos, self.ctx, dp.addr, port, reply)
        self._ret(0xFFFFFFFF)

    def _returnpacket(self):
        # returnPacket(@DosPacket, res1, res2): DOS/ReplyPkt (a NULL is ignored)
        dp_bptr = self._arg(0)
        if dp_bptr == 0:
            return
        dp = DosPacketStruct(self.mem, dp_bptr << 2)
        reply_pkt(self.dos, self.ctx, dp, self._sarg(1), self._sarg(2))

    def _adddevice(self):
        # addDevice(@name): MakeDosEntry(DLT_DEVICE) + AddDosEntry
        name = _bstr(self.mem, (self._arg(0) << 2) & 0xFFFFFFFF)
        mem_obj = self.ctx.alloc.alloc_memory(
            len(name) + 1, label="BCPL(addDevice name)"
        )
        try:
            self.ctx.mem.w_block(mem_obj.addr, name + b"\x00")
            entry = make_dos_entry(self.dos, self.ctx, mem_obj.addr, 0)
        finally:
            self.ctx.alloc.free_memory(mem_obj)
        if entry == 0:
            self._ret(0)
            return
        if not add_dos_entry(self.dos, self.ctx, entry):
            free_dos_entry(self.dos, self.ctx, entry)
            self._ret(0)
            return
        self._ret((entry >> 2) & 0xFFFFFFFF)

    def _datestamp(self):
        # datestamp(@DateStamp): DOS/DateStamp -> BPTR
        ds = date_stamp(self.dos, self.ctx, (self._arg(0) << 2) & 0xFFFFFFFF)
        self._ret((ds >> 2) & 0xFFFFFFFF)

    def _extractdevicename(self):
        # extractDeviceName(@buf, separator, @name, oldpos): SplitName the
        # (BSTR) name into a BSTR buffer, return the new position + 1.
        buf = (self._arg(0) << 2) & 0xFFFFFFFF
        separator = self._arg(1)
        name = _bstr(self.mem, (self._arg(2) << 2) & 0xFFFFFFFF).decode("latin-1")
        oldpos = self._sarg(3) - 1
        # SplitName writes a C string one byte into the BSTR buffer; the length
        # byte is fixed up afterwards (AROS copies the name to A1[4] to keep it
        # intact, we pass the decoded string so nothing is clobbered)
        pos = split_name(self.dos, self.ctx, name, separator, buf + 1, oldpos, 30)
        length = 0
        while length < 255 and self.mem.r8(buf + 1 + length):
            length += 1
        self.mem.w8(buf, length)
        self._ret((pos + 1) & 0xFFFFFFFF)

    # ----- negative DOS slots (BCPL entry points of the DOS functions) -----
    #
    # AROS fills the negative GV slots with the DOS functions (``BCPL_DOS``).
    # The BCPL caller passes BSTRs where DOS wants C strings, so the string
    # arguments are converted in place first.  The result is normalized by
    # ``_ret`` (D1 mirrored to D0).

    def _sysrequest(self):
        # AROS ``sysRequest`` is a stub: it does nothing and reports FALSE.
        self._ret(0)

    def _open_dos(self):
        name = self._bstr_to_cstr(self._arg(0))
        self._ret(open_file(self.dos, self.ctx, name, self._sarg(1)))

    def _read_dos(self):
        self._ret(
            read_file(self.dos, self.ctx, self._arg(0), self._arg(1), self._sarg(2))
        )

    def _write_dos(self):
        self._ret(
            write_file(self.dos, self.ctx, self._arg(0), self._arg(1), self._sarg(2))
        )

    def _seek_dos(self):
        self._ret(seek(self.dos, self.ctx, self._arg(0), self._sarg(1), self._sarg(2)))

    def _deletefile_dos(self):
        name = self._bstr_to_cstr(self._arg(0))
        self._ret(delete_file(self.dos, self.ctx, self.mem.r_cstr(name)))

    def _rename_dos(self):
        old = self._bstr_to_cstr(self._arg(0))
        new = self._bstr_to_cstr(self._arg(1))
        self._ret(
            rename(self.dos, self.ctx, self.mem.r_cstr(old), self.mem.r_cstr(new))
        )

    def _lock_dos(self):
        name = self._bstr_to_cstr(self._arg(0))
        self._ret(dos_lock(self.dos, self.ctx, self.mem.r_cstr(name), self._sarg(1)))

    def _examine_dos(self):
        self._ret(examine(self.dos, self.ctx, self._arg(0), self._arg(1)))

    def _exnext_dos(self):
        self._ret(exnext(self.dos, self.ctx, self._arg(0), self._arg(1)))

    def _info_dos(self):
        self._ret(info(self.dos, self.ctx, self._arg(0), self._arg(1)))

    def _createdir_dos(self):
        name = self._bstr_to_cstr(self._arg(0))
        self._ret(create_dir(self.dos, self.ctx, self.mem.r_cstr(name)))

    def _currentdir_dos(self):
        self._ret(current_dir(self.dos, self.ctx, self._arg(0)))

    def _ioerr_dos(self):
        self._ret(io_err(self.dos, self.ctx))

    def _createproc_dos(self):
        name = self._bstr_to_cstr(self._arg(0))
        self._ret(
            create_proc(
                self.dos,
                self.ctx,
                self.mem.r_cstr(name),
                self._sarg(1),
                self._arg(2),
                self._sarg(3),
            )
        )

    def _loadseg_dos(self):
        name = self._bstr_to_cstr(self._arg(0))
        self._ret(load_seg(self.dos, self.ctx, name))

    def _setcomment_dos(self):
        name = self._bstr_to_cstr(self._arg(0))
        comment = self._bstr_to_cstr(self._arg(1))
        self._ret(
            set_comment(
                self.dos, self.ctx, self.mem.r_cstr(name), self.mem.r_cstr(comment)
            )
        )

    def _setprotection_dos(self):
        name = self._bstr_to_cstr(self._arg(0))
        self._ret(
            set_protection(self.dos, self.ctx, self.mem.r_cstr(name), self._sarg(1))
        )

    def _datestamp_dos(self):
        self._ret(date_stamp(self.dos, self.ctx, self._arg(0)))

    def _execute_dos(self):
        cmd = self._bstr_to_cstr(self._arg(0))
        self._ret(
            execute(
                self.dos, self.ctx, self.mem.r_cstr(cmd), self._sarg(1), self._sarg(2)
            )
        )
