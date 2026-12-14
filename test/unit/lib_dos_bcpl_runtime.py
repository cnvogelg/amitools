"""The BCPL runtime library slots (OLD_DOS.md step 6).

``BcplRuntime`` fills the positive GV slots (the BCPL runtime library:
``wrch``, ``writes``, ``writef``, ``rdch``, ``rditem``, ...) and the negative
slots (the BCPL entry points of the DOS functions).  A BCPL program never calls
these directly; it indexes the Global Vector, so ``dos.library`` must provide
them.

These tests drive the slot handlers directly: they set ``D1``-``D4`` / ``A1``
like a BCPL caller and inspect ``D1``, memory and the output handle.  A mock
CPU/memory plus a tiny fake DOS context is enough -- no full ``vamos`` setup.
"""

from types import SimpleNamespace

from amitools.vamos.lib.dos import bcpl_runtime
from amitools.vamos.lib.dos.bcpl import BcplGlobVec
from amitools.vamos.lib.dos.Error import ERROR_NO_FREE_STORE
from amitools.vamos.lib.dos.bcpl_runtime import (
    BcplRuntime,
    GV_CLIINIT,
    GV_CREATEDIR_,
    GV_CREATEPROC,
    GV_CURRENTDIR,
    GV_DATESTAMP_,
    GV_DELETEFILE,
    GV_DOSBASE,
    GV_EXAMINE,
    GV_EXECUTE_,
    GV_EXIT,
    GV_EXNEXT,
    GV_INFO,
    GV_IOERR,
    GV_LOADSEG,
    GV_LOCK_,
    GV_MULTIPLY,
    GV_OPEN,
    GV_RDITEM,
    GV_READ,
    GV_READINPUT,
    GV_REMPROCESS,
    GV_RENAME_,
    GV_SEEK,
    GV_SETCOMMENT,
    GV_SETPROTECTION,
    GV_SYSREQUEST,
    GV_TOBSTR,
    GV_TOUPPER,
    GV_WRITEF,
    GV_WRITE,
)
from amitools.vamos.libstructs import CLIStruct, DosPacketStruct
from amitools.vamos.machine import REG_A1, REG_D0, REG_D1
from amitools.vamos.machine.mock import MockCPU, MockMemory, MockTraps
from amitools.vamos.mem import MemoryAlloc

_DOS_BASE = 0x20000
_EXIT_ADDR = 0x400
_IN_B = 0x10
_OUT_B = 0x30
_IN2_B = 0x18


class _OutFH:
    """an output handle that captures everything written to it"""

    def __init__(self, b_addr):
        self.b_addr = b_addr
        self.data = bytearray()

    def write(self, data):
        self.data.extend(data)
        return len(data)

    def is_interactive(self):
        return False

    @property
    def text(self):
        return bytes(self.data).decode("latin-1")


class _InFH:
    """an input handle backed by a byte string"""

    def __init__(self, b_addr, data=b""):
        self.b_addr = b_addr
        self.data = bytearray(data)
        self.pos = 0
        self.ch = -1
        self.unch = bytearray()
        self.is_nil = False

    def getc(self):
        if self.unch:
            self.ch = self.unch.pop(0)
        elif self.pos < len(self.data):
            self.ch = self.data[self.pos]
            self.pos += 1
        else:
            self.ch = -2
        return self.ch

    def ungetc(self, val):
        # mirror FileHandle.ungetc: -1/0xFFFFFFFF pushes the last char back
        if val == 0xFFFFFFFF:
            val = -1
        if val < 0:
            if self.ch < 0:
                return -1
            val = self.ch
            self.ch = -1
        self.unch.insert(0, val)
        return val

    def read(self, size):
        # mirror FileHandle.read: return raw bytes (empty at EOF)
        out = bytearray()
        while len(out) < size:
            if self.unch:
                out.append(self.unch.pop(0))
            elif self.pos < len(self.data):
                out.append(self.data[self.pos])
                self.pos += 1
            else:
                break
        return bytes(out)

    def is_interactive(self):
        return False


class _FileMgr:
    def __init__(self):
        self.handles = {}
        self.opened = []

    def add(self, fh):
        self.handles[fh.b_addr] = fh

    def get_by_b_addr(self, b_addr, for_writing=None):
        return self.handles.get(b_addr)

    def open(self, lock, name, mode, home_dir=None, console_instance=None):
        fh = _OutFH(0x80 + len(self.opened))
        self.add(fh)
        self.opened.append((name, mode))
        return fh

    def close(self, fh):
        pass


class _Machine:
    """just the machine hook the BCPL Exit slot needs"""

    def __init__(self, exit_addr=_EXIT_ADDR):
        self.exit_addr = exit_addr

    def get_run_exit_addr(self):
        return self.exit_addr


class _ExecLib:
    def __init__(self):
        self.signals = []
        self.set_signal_result = 0

    def signal(self, task, mask):
        self.signals.append((task, mask))

    def set_signal(self, new, mask):
        return self.set_signal_result


class _Dos:
    def __init__(self, file_mgr, mem=None, alloc=None):
        self.file_mgr = file_mgr
        self.io_err = 0
        self.mem = mem
        self.alloc = alloc
        # the book-keeping read_args()/free_args() expect
        self.mem_allocs = {}
        self.rdargs = {}
        self.lib_struct = SimpleNamespace(dl_Root=SimpleNamespace(aptr=0x4000))

    def setioerr(self, ctx, err):
        self.io_err = err

    def SetIoErr(self, ctx, err):
        self.io_err = err & 0xFFFFFFFF

    def IoErr(self, ctx):
        return self.io_err

    def get_callee_pc(self, ctx):
        return 0

    def _alloc_mem(self, name, size):
        obj = self.alloc.alloc_memory(size, label=name)
        self.mem_allocs[obj.addr] = obj
        return obj.addr

    def _free_mem(self, addr):
        obj = self.mem_allocs.pop(addr)
        self.alloc.free_memory(obj)

    def Input(self, ctx):
        return ctx.process.proc.pr_CIS.aptr >> 2

    def Output(self, ctx):
        return ctx.process.proc.pr_COS.aptr >> 2

    def get_current_dir(self, ctx):
        return 0x2000

    def get_home_dir(self, ctx):
        return 0x2000


class _ProcStruct:
    def __init__(self):
        self.pr_CIS = SimpleNamespace(aptr=0, bptr=0)
        self.pr_COS = SimpleNamespace(aptr=0, bptr=0)
        self.pr_MsgPort = SimpleNamespace(addr=0x8000)
        self.pr_CLI = SimpleNamespace(aptr=0, ref=None)


class _Process:
    def __init__(self, file_mgr):
        self.file_mgr = file_mgr
        self.proc = _ProcStruct()
        self.ucli = None

    def set_input(self, fh):
        self.proc.pr_CIS.aptr = fh.b_addr << 2 if fh else 0
        self.proc.pr_CIS.bptr = fh.b_addr if fh else 0

    def set_output(self, fh):
        self.proc.pr_COS.aptr = fh.b_addr << 2 if fh else 0
        self.proc.pr_COS.bptr = fh.b_addr if fh else 0

    def get_input(self):
        return self.file_mgr.get_by_b_addr(self.proc.pr_CIS.aptr >> 2)

    def get_output(self):
        return self.file_mgr.get_by_b_addr(self.proc.pr_COS.aptr >> 2)

    def get_current_dir(self):
        return 0x2000


class _Harness:
    """a ``BcplRuntime`` wired to mock memory and a tiny fake DOS context"""

    def __init__(self, size_kib=64, stdin=b""):
        self.mem = MockMemory(size_kib=size_kib)
        self.alloc = MemoryAlloc(self.mem)
        self.cpu = MockCPU()
        self.traps = MockTraps()
        self.gv = BcplGlobVec(self.alloc, self.traps, self.cpu)
        self.gv.setup(_DOS_BASE, _EXIT_ADDR)
        self.file_mgr = _FileMgr()
        self.out = _OutFH(_OUT_B)
        self.inn = _InFH(_IN_B, stdin)
        self.inn2 = _InFH(_IN2_B)
        for fh in (self.out, self.inn, self.inn2):
            self.file_mgr.add(fh)
        self.exec_lib = _ExecLib()
        self.machine = _Machine()
        self.process = _Process(self.file_mgr)
        self.process.set_input(self.inn)
        self.process.set_output(self.out)
        self.dos = _Dos(self.file_mgr, self.mem, self.alloc)
        self.ctx = SimpleNamespace(
            cpu=self.cpu,
            mem=self.mem,
            process=self.process,
            exec_lib=self.exec_lib,
            alloc=self.alloc,
            machine=self.machine,
            dos_lib=SimpleNamespace(file_mgr=self.file_mgr),
        )
        self.rt = BcplRuntime(self.ctx, self.dos, self.gv)
        self.frame_mem = self.alloc.alloc_memory(128, label="frame")
        self.frame_addr = self.frame_mem.addr
        self.cpu.w_reg(REG_A1, self.frame_addr)
        self._objs = []

    def close(self):
        self.gv.free()

    # ----- register helpers -----

    def frame(self, *args):
        """set up a BCPL argument frame: D1-D4 and A1[4..]"""
        for i, val in enumerate(args):
            val &= 0xFFFFFFFF
            if i < 4:
                self.cpu.w_reg(REG_D1 + i, val)
            else:
                self.mem.w32(self.frame_addr + i * 4, val)

    def ret(self):
        return self.cpu.r_reg(REG_D1)

    def d0(self):
        return self.cpu.r_reg(REG_D0)

    def bstr(self, text):
        """allocate a BSTR and return its BPTR"""
        obj = self.alloc.alloc_memory(len(text) + 2, label="bstr")
        self.mem.w_bstr(obj.addr, text)
        self._objs.append(obj)
        return obj.addr >> 2

    def make_cli(self, name, prompt=None, setname=None, cmdname=None, cmdfile=None):
        cli = self.alloc.alloc_astruct(CLIStruct, label=name)
        for field, text in (
            ("cli_Prompt", prompt),
            ("cli_SetName", setname),
            ("cli_CommandName", cmdname),
            ("cli_CommandFile", cmdfile),
        ):
            if text is not None:
                obj = self.alloc.alloc_memory(64, label=field)
                self.mem.w_bstr(obj.addr, text)
                setattr(getattr(cli, field), "aptr", obj.addr)
        return cli


# ----- setup / slot binding -----


def bcpl_runtime_setup_binds_handlers_test():
    h = _Harness()
    try:
        assert h.gv.get_slot(GV_WRITEF) == 0
        h.rt.setup()
        for index in (GV_WRITEF, GV_TOUPPER, GV_TOBSTR, GV_CLIINIT, GV_RDITEM):
            assert h.gv.get_slot(index) != 0
        # the readinput slot (which the 1.3 Type calls) is bound too
        assert h.gv.get_slot(GV_READINPUT) != 0
        # a runtime slot with no handler stays unbound
        assert h.gv.get_slot(GV_MULTIPLY) == 0
        # the DOSBase value slot is untouched by setup()
        assert h.gv.get_slot(GV_DOSBASE) == _DOS_BASE
    finally:
        h.close()


# ----- pure character/string helpers -----


def bcpl_runtime_toupper_charicmp_test():
    h = _Harness()
    try:
        h.frame(ord("a"))
        h.rt._toupper()
        assert h.ret() == ord("A")
        h.frame(ord("Z"))
        h.rt._toupper()
        assert h.ret() == ord("Z")

        h.frame(ord("a"), ord("A"))
        h.rt._charicmp()
        assert h.ret() == 0
        h.frame(ord("a"), ord("b"))
        h.rt._charicmp()
        assert h.ret() == 0xFFFFFFFF  # -1
    finally:
        h.close()


def bcpl_runtime_stricmp_test():
    h = _Harness()
    try:
        h.frame(h.bstr("Hello"), h.bstr("hello"))
        h.rt._stricmp()
        assert h.ret() == 0

        h.frame(h.bstr("abc"), h.bstr("abd"))
        h.rt._stricmp()
        assert h.ret() == 0xFFFFFFFF  # -1

        h.frame(h.bstr("abc"), h.bstr("ab"))
        h.rt._stricmp()
        assert h.ret() == 1
    finally:
        h.close()


def bcpl_runtime_clearvec_copyvec_test():
    h = _Harness()
    try:
        buf = h.alloc.alloc_memory(32, label="vec")
        h.mem.clear_block(buf.addr, 32, 0xFF)
        h.frame(buf.addr >> 2, 2)
        h.rt._clearvec()
        for i in range(3):
            assert h.mem.r32(buf.addr + i * 4) == 0
        assert h.mem.r32(buf.addr + 12) == 0xFFFFFFFF

        # a negative length is a no-op
        h.mem.w32(buf.addr, 0x1234)
        h.frame(buf.addr >> 2, 0xFFFFFFFF)
        h.rt._clearvec()
        assert h.mem.r32(buf.addr) == 0x1234

        src = h.alloc.alloc_memory(32, label="src")
        dst = h.alloc.alloc_memory(32, label="dst")
        h.mem.clear_block(dst.addr, 32, 0)
        for i in range(4):
            h.mem.w32(src.addr + i * 4, 0xA0 + i)
        h.frame(src.addr >> 2, dst.addr >> 2, 3)
        h.rt._copyvec()
        for i in range(4):
            assert h.mem.r32(dst.addr + i * 4) == 0xA0 + i
    finally:
        h.close()


def bcpl_runtime_get_put_long_test():
    h = _Harness()
    try:
        buf = h.alloc.alloc_memory(16, label="buf")
        h.mem.w32(buf.addr + 4, 0xCAFEBABE)
        h.frame(buf.addr >> 2, 4)
        h.rt._getlong()
        assert h.ret() == 0xCAFEBABE

        h.mem.w32(buf.addr + 8, 0xDEAD)
        h.frame(buf.addr >> 2, 8, 0x11223344)
        h.rt._putlong()
        assert h.ret() == 0xDEAD
        assert h.mem.r32(buf.addr + 8) == 0x11223344
    finally:
        h.close()


def bcpl_runtime_get_put_word_test():
    h = _Harness()
    try:
        buf = h.alloc.alloc_memory(16, label="buf")
        h.mem.w16(buf.addr + 6, 0xBEEF)
        h.frame(buf.addr >> 2, 3)
        h.rt._getword()
        assert h.ret() == 0xBEEF

        h.mem.w16(buf.addr + 6, 0xDEAD)
        h.frame(buf.addr >> 2, 3, 0x1234)
        h.rt._putword()
        assert h.mem.r16(buf.addr + 6) == 0x1234
    finally:
        h.close()


def bcpl_runtime_tocstr_test():
    h = _Harness()
    try:
        bptr = h.bstr("Hi")
        addr = bptr << 2
        h.frame(bptr)
        h.rt._tocstr()
        assert h.ret() == addr + 1
        assert h.mem.r_cstr(addr + 1) == "Hi"
    finally:
        h.close()


def bcpl_runtime_tobstr_test():
    h = _Harness()
    try:
        src = h.alloc.alloc_memory(16, label="cstr")
        h.mem.w_cstr(src.addr, "Hello")
        dst = h.alloc.alloc_memory(16, label="bstr")
        h.frame(src.addr, dst.addr >> 2)
        h.rt._tobstr()
        assert h.mem.r_bstr(dst.addr) == "Hello"
    finally:
        h.close()


def bcpl_runtime_strcpy_test():
    h = _Harness()
    try:
        src = h.bstr("Copy")
        dst = h.alloc.alloc_memory(16, label="dst")
        h.frame(src, dst.addr >> 2)
        h.rt._strcpy()
        assert h.mem.r_bstr(dst.addr) == "Copy"
    finally:
        h.close()


# ----- output primitives -----


def bcpl_runtime_write_base_test():
    h = _Harness()
    try:
        h.rt._write_base(42, 0, 10, True)
        assert h.out.text == "42"
        h.out.data.clear()

        h.rt._write_base(42, 5, 10, True)
        assert h.out.text == "   42"
        h.out.data.clear()

        h.rt._write_base(-7, 0, 10, True)
        assert h.out.text == "-7"
        h.out.data.clear()

        h.rt._write_base(0xAB, 2, 16, False)
        assert h.out.text == "AB"
        h.out.data.clear()

        h.rt._write_base(8, 3, 8, False)
        assert h.out.text == "010"
    finally:
        h.close()


def bcpl_runtime_writef_test():
    h = _Harness()
    try:
        h.frame(h.bstr("Hello %S!\n"), h.bstr("World"))
        h.rt._writef()
        assert h.out.text == "Hello World!\n"
        h.out.data.clear()

        # %I takes a width digit; the number is signed
        h.frame(h.bstr("%I5"), 0xFFFFFFD6)  # -42
        h.rt._writef()
        assert h.out.text == "  -42"
        h.out.data.clear()

        # %X (with width), %C and a literal %% plus literal text
        h.frame(h.bstr("[%X2]%C%%"), 0xAB, ord("Z"))
        h.rt._writef()
        assert h.out.text == "[AB]Z%"
        h.out.data.clear()

        # %T pads a BSTR to the given width
        h.frame(h.bstr("%T3."), h.bstr("ab"))
        h.rt._writef()
        assert h.out.text == "ab ."
    finally:
        h.close()


def bcpl_runtime_write_slots_test():
    h = _Harness()
    try:
        h.frame(ord("A"))
        h.rt._wrch_slot()
        assert h.out.text == "A"
        h.out.data.clear()

        h.frame(h.bstr("ab"), 4)
        h.rt._writet_slot()
        assert h.out.text == "ab  "
        h.out.data.clear()

        h.frame(-42)
        h.rt._writen()
        assert h.out.text == "-42"
        h.out.data.clear()

        h.frame(-42, 5)
        h.rt._writei()
        assert h.out.text == "  -42"
        h.out.data.clear()

        h.frame(0xAB, 2)
        h.rt._writehex()
        assert h.out.text == "AB"
        h.out.data.clear()

        h.frame(8, 3)
        h.rt._writeoct()
        assert h.out.text == "010"
        h.out.data.clear()

        h.frame(h.bstr("hi"))
        h.rt._writes()
        assert h.out.text == "hi"
        h.out.data.clear()

        h.rt._newline()
        assert h.out.text == "\n"
    finally:
        h.close()


# ----- I/O slots -----


def bcpl_runtime_input_output_rdch_test():
    h = _Harness(stdin=b"Xy")
    try:
        h.rt._input()
        assert h.ret() == _IN_B
        h.rt._output()
        assert h.ret() == _OUT_B

        h.rt._rdch()
        assert h.ret() == ord("X")
        h.rt._rdch()
        assert h.ret() == ord("y")
        h.rt._rdch()  # EOF is reported as -1
        assert h.ret() == 0xFFFFFFFF

        h.frame(ord("Z"))
        h.rt._wrch_slot()
        assert h.out.text == "Z"
    finally:
        h.close()


def bcpl_runtime_unrdch_test():
    h = _Harness(stdin=b"A")
    try:
        h.rt._rdch()
        assert h.ret() == ord("A")
        h.rt._unrdch()
        h.rt._rdch()
        assert h.ret() == ord("A")
    finally:
        h.close()


def bcpl_runtime_readn_test():
    h = _Harness(stdin=b"  -42 ")
    try:
        h.rt._readn()
        assert h.ret() == 0xFFFFFFD6  # -42
        assert h.dos.io_err == 0
    finally:
        h.close()


def bcpl_runtime_readn_no_number_test():
    h = _Harness(stdin=b"abc")
    try:
        h.rt._readn()
        assert h.ret() == 0
        assert h.dos.io_err == 0xFFFFFFFF
        # the non-digit char is pushed back for the next read
        h.rt._rdch()
        assert h.ret() == ord("a")
    finally:
        h.close()


def bcpl_runtime_readinput_test():
    h = _Harness(stdin=b"hello world\n")
    try:
        buf = h.alloc.alloc_memory(64, label="readinput")

        # readinput(&buf, bytelength) reads up to bytelength bytes and
        # returns the count
        h.frame(buf.addr, 5)
        h.rt._readinput()
        assert h.ret() == 5
        assert bytes(h.mem.r_block(buf.addr, 5)) == b"hello"

        # a second call continues where the first stopped
        h.frame(buf.addr, 64)
        h.rt._readinput()
        assert h.ret() == 7
        assert bytes(h.mem.r_block(buf.addr, 7)) == b" world\n"

        # at end of file Read() returns 0
        h.frame(buf.addr, 64)
        h.rt._readinput()
        assert h.ret() == 0
    finally:
        h.close()


def bcpl_runtime_readinput_select_input_test():
    """``readinput`` reads the *current* input, not the original one."""
    h = _Harness(stdin=b"one")
    try:
        h.inn2.data = bytearray(b"two")
        buf = h.alloc.alloc_memory(64, label="readinput")
        # SelectInput(inn2): the BCPL slot follows pr_CIS
        h.frame(_IN2_B)
        h.rt._selectinput()
        assert h.ret() == _IN_B

        h.frame(buf.addr, 8)
        h.rt._readinput()
        assert h.ret() == 3
        assert bytes(h.mem.r_block(buf.addr, 3)) == b"two"
    finally:
        h.close()


def bcpl_runtime_rditem_test():
    h = _Harness(stdin=b"hello world\n")
    try:
        buf = h.alloc.alloc_memory(256, label="item")

        h.frame(buf.addr >> 2, 64)
        h.rt._rditem()
        assert h.ret() == 1  # ITEM_UNQUOTED
        assert h.mem.r_bstr(buf.addr) == "hello"

        h.frame(buf.addr >> 2, 64)
        h.rt._rditem()
        assert h.ret() == 1
        assert h.mem.r_bstr(buf.addr) == "world"

        # the trailing newline yields an empty item (end of line)
        h.frame(buf.addr >> 2, 64)
        h.rt._rditem()
        assert h.ret() == 0  # ITEM_NOTHING
        assert h.mem.r_bstr(buf.addr) == ""
    finally:
        h.close()


def bcpl_runtime_rdargs_test():
    # the 1.3 ``c/Echo`` template: a leading empty positional field, a switch
    # and two keywords.  The empty field is the "string to echo".
    h = _Harness(stdin=b"hello\n")
    try:
        template = h.bstr(",NOLINE/S,FIRST/K,LEN/K")
        vec = h.alloc.alloc_memory(64, label="rdargs vec")
        vec_addr = vec.addr
        h.frame(template, vec_addr >> 2, 15)
        h.rt._rdargs()
        # 4 fields + one string: the vector tail holds "hello"
        assert h.ret() == 6
        assert h.dos.io_err == 0
        # the positional result is rewritten to a BSTR in the vector tail
        bptr = h.mem.r32(vec_addr)
        assert bptr << 2 == vec_addr + 4 * 4
        assert h.mem.r_bstr(bptr << 2) == "hello"
        # switch / absent keywords keep their (zero) array slot
        assert h.mem.r32(vec_addr + 4) == 0
        assert h.mem.r32(vec_addr + 8) == 0
        assert h.mem.r32(vec_addr + 12) == 0
        assert h.dos.mem_allocs == {}
    finally:
        h.close()


def bcpl_runtime_rdargs_keywords_test():
    # NOLINE/FIRST/LEN are set: the switch bit is all ones and the two
    # keywords become BSTRs in the tail.
    h = _Harness(stdin=b"hello NOLINE FIRST=7 LEN=5\n")
    try:
        template = h.bstr(",NOLINE/S,FIRST/K,LEN/K")
        vec = h.alloc.alloc_memory(64, label="rdargs vec")
        vec_addr = vec.addr
        h.frame(template, vec_addr >> 2, 15)
        h.rt._rdargs()
        assert h.ret() == 8
        assert h.mem.r_bstr(h.mem.r32(vec_addr) << 2) == "hello"
        assert h.mem.r32(vec_addr + 4) == 0xFFFFFFFF
        assert h.mem.r_bstr(h.mem.r32(vec_addr + 8) << 2) == "7"
        assert h.mem.r_bstr(h.mem.r32(vec_addr + 12) << 2) == "5"
    finally:
        h.close()


def bcpl_runtime_rdargs_number_slot_test():
    # a /N field is a non-string result: it keeps the pointer read_args()
    # produced and is not copied into the vector tail.
    h = _Harness(stdin=b"hello 42\n")
    try:
        template = h.bstr(",NUM/N")
        vec = h.alloc.alloc_memory(64, label="rdargs vec")
        vec_addr = vec.addr
        h.frame(template, vec_addr >> 2, 15)
        h.rt._rdargs()
        # only the "hello" field is converted: 2 fields + one string
        assert h.ret() == 4
        assert h.mem.r_bstr(h.mem.r32(vec_addr) << 2) == "hello"
        num_ptr = h.mem.r32(vec_addr + 4)
        assert num_ptr != 0
        assert h.mem.r32(num_ptr) == 42
    finally:
        h.close()


def bcpl_runtime_rdargs_no_space_test():
    # no room for the string tail -> free the RDArgs and report no store
    h = _Harness(stdin=b"hello\n")
    try:
        template = h.bstr(",NOLINE/S,FIRST/K,LEN/K")
        vec = h.alloc.alloc_memory(64, label="rdargs vec")
        vec_addr = vec.addr
        # upb == number of fields: the tail would start at the last slot
        h.frame(template, vec_addr >> 2, 4)
        h.rt._rdargs()
        assert h.ret() == 0
        assert h.dos.io_err == ERROR_NO_FREE_STORE
        assert h.dos.rdargs == {}
        assert h.dos.mem_allocs == {}
    finally:
        h.close()


def bcpl_runtime_select_end_test():
    h = _Harness()
    try:
        # switching the input returns the previous handle
        h.frame(_IN2_B)
        h.rt._selectinput()
        assert h.ret() == _IN_B
        assert h.process.proc.pr_CIS.aptr >> 2 == _IN2_B

        h.frame(_OUT_B)
        h.rt._selectoutput()
        assert h.ret() == _OUT_B

        h.rt._endread()
        assert h.process.proc.pr_CIS.aptr == 0

        h.rt._endwrite()
        assert h.process.proc.pr_COS.aptr == 0
    finally:
        h.close()


def bcpl_runtime_findinput_findoutput_test():
    h = _Harness()
    try:
        h.frame(h.bstr("file"))
        h.rt._findinput()
        assert h.ret() == 0x80
        assert h.file_mgr.opened[-1] == ("file", "rb+")

        h.frame(h.bstr("out"))
        h.rt._findoutput()
        assert h.ret() == 0x81
        assert h.file_mgr.opened[-1] == ("out", "wb+")
    finally:
        h.close()


# ----- misc DOS/runtime slots -----


def bcpl_runtime_findtask_findrootnode_test():
    h = _Harness()
    try:
        h.rt._findtask()
        assert h.ret() == 0x8000
        h.rt._findrootnode()
        assert h.ret() == 0x1000
    finally:
        h.close()


def bcpl_runtime_res2_test():
    h = _Harness()
    try:
        h.frame(1, 0x1234)
        h.rt._res2()
        assert h.ret() == 0x1234
        assert h.dos.io_err == 0x1234

        # a zero flag leaves IoErr alone and just returns it
        h.frame(0, 0x9999)
        h.rt._res2()
        assert h.ret() == 0x1234
        assert h.dos.io_err == 0x1234
    finally:
        h.close()


def bcpl_runtime_signals_test():
    h = _Harness()
    try:
        port = h.alloc.alloc_memory(0x20, label="port")
        task = 0x1234
        h.mem.w32(port.addr + 0x10, task)
        h.frame(port.addr, 1)
        h.rt._setsignals()
        assert h.exec_lib.signals == [(task, 0x1000)]

        h.exec_lib.set_signal_result = 0x1000
        h.frame(1)
        h.rt._clearsignals()
        assert h.ret() == 0xFFFFFFFF
    finally:
        h.close()


def bcpl_runtime_sendpacket_test(monkeypatch):
    h = _Harness()
    calls = []

    def fake_do_pkt(dos, ctx, port, action, *args):
        calls.append((port, action, args))
        return 0x99

    monkeypatch.setattr(bcpl_runtime, "do_pkt", fake_do_pkt)
    try:
        # D1 dummy, D2 port, D3 action, then Arg1..Arg7 at A1[5..11]
        h.frame(0, 0x40, 7, 0, 0, 1, 2, 3, 4, 5, 6, 7)
        h.rt._sendpacket()
        assert h.ret() == 0x99
        assert calls == [(0x40, 7, (1, 2, 3, 4, 5, 6, 7))]

        # a NULL port returns 0 without dispatching a packet
        calls.clear()
        h.frame(0, 0, 7)
        h.rt._sendpacket()
        assert h.ret() == 0
        assert calls == []
    finally:
        h.close()


# ----- CliInit (the 1.3 shell's startup packet) -----


def bcpl_runtime_cliinit_streams_test():
    h = _Harness()
    try:
        old = h.make_cli(
            "old",
            prompt="OLD>",
            setname="SYS:",
            cmdname="shell",
            cmdfile="startup",
        )
        new = h.make_cli("new", prompt="", setname="", cmdname="", cmdfile="")
        h.process.ucli = SimpleNamespace(cli=old)
        h.process.proc.pr_CLI.ref = new
        h.process.proc.pr_CLI.aptr = new.addr
        h.process.proc.pr_CIS.bptr = _IN_B
        h.process.proc.pr_COS.bptr = _OUT_B

        packet = h.alloc.alloc_astruct(DosPacketStruct, label="pkt")
        packet.dp_Arg2.val = 0  # fall back to pr_CIS
        packet.dp_Arg3.val = 0  # fall back to pr_COS
        packet.dp_Arg4.val = 0x50  # explicit current input
        h.frame(packet.addr >> 2)
        h.rt._cliinit()

        assert h.ret() == 0
        assert new.cli_StandardInput.aptr == _IN_B << 2
        assert new.cli_CurrentInput.aptr == 0x50 << 2
        assert new.cli_StandardOutput.aptr == _OUT_B << 2
        assert new.cli_CurrentOutput.aptr == _OUT_B << 2
        # the prompt/name buffers are seeded from the process CLI
        assert h.mem.r_bstr(new.cli_Prompt.aptr) == "OLD>"
        assert h.mem.r_bstr(new.cli_SetName.aptr) == "SYS:"
        assert h.mem.r_bstr(new.cli_CommandName.aptr) == "shell"
        assert h.mem.r_bstr(new.cli_CommandFile.aptr) == "startup"
    finally:
        h.close()


def bcpl_runtime_cliinit_packet_streams_test():
    h = _Harness()
    try:
        new = h.make_cli("new", prompt="", setname="", cmdname="", cmdfile="")
        h.process.proc.pr_CLI.ref = new
        h.process.proc.pr_CIS.bptr = _IN_B
        h.process.proc.pr_COS.bptr = _OUT_B

        packet = h.alloc.alloc_astruct(DosPacketStruct, label="pkt")
        packet.dp_Arg2.val = 0x60
        packet.dp_Arg3.val = 0x64
        packet.dp_Arg4.val = 0
        h.frame(packet.addr >> 2)
        h.rt._cliinit()

        assert h.ret() == 0
        assert new.cli_StandardInput.aptr == 0x60 << 2
        # no current input in the packet -> fall back to standard input
        assert new.cli_CurrentInput.aptr == 0x60 << 2
        assert new.cli_StandardOutput.aptr == 0x64 << 2
        assert new.cli_CurrentOutput.aptr == 0x64 << 2
    finally:
        h.close()


# ----- negative DOS slots (step 8) -----


def bcpl_runtime_negative_slots_bound_test():
    # setup() binds the BCPL entry points of the DOS functions in the
    # negative GV slots.
    h = _Harness()
    try:
        h.rt.setup()
        for index in (
            GV_SYSREQUEST,
            GV_EXECUTE_,
            GV_DATESTAMP_,
            GV_SETPROTECTION,
            GV_SETCOMMENT,
            GV_LOADSEG,
            GV_CREATEPROC,
            GV_IOERR,
            GV_CURRENTDIR,
            GV_CREATEDIR_,
            GV_INFO,
            GV_EXNEXT,
            GV_EXAMINE,
            GV_LOCK_,
            GV_RENAME_,
            GV_DELETEFILE,
            GV_SEEK,
            GV_WRITE,
            GV_READ,
            GV_OPEN,
        ):
            assert h.gv.get_slot(index) != 0
    finally:
        h.close()


def bcpl_runtime_negative_fileio_test(monkeypatch):
    h = _Harness()
    calls = []

    def fake_open(dos, ctx, name_ptr, mode):
        calls.append(("open", ctx.mem.r_cstr(name_ptr), mode))
        return 0x99

    def fake_read(dos, ctx, fh_b_addr, buf_ptr, size):
        calls.append(("read", fh_b_addr, buf_ptr, size))
        return 5

    def fake_write(dos, ctx, fh_b_addr, buf_ptr, size):
        calls.append(("write", fh_b_addr, buf_ptr, size))
        return size

    def fake_seek(dos, ctx, fh_b_addr, pos, mode):
        calls.append(("seek", fh_b_addr, pos, mode))
        return 0x1234

    monkeypatch.setattr(bcpl_runtime, "open_file", fake_open)
    monkeypatch.setattr(bcpl_runtime, "read_file", fake_read)
    monkeypatch.setattr(bcpl_runtime, "write_file", fake_write)
    monkeypatch.setattr(bcpl_runtime, "seek", fake_seek)
    try:
        # &name is a BSTR that is converted in place to a C string
        h.frame(h.bstr("SYS:file"), 1005)
        h.rt._open_dos()
        assert calls[-1] == ("open", "SYS:file", 1005)
        # the result is mirrored into D0 and D1
        assert h.ret() == 0x99
        assert h.d0() == 0x99

        h.frame(0x55, 0x1000, 128)
        h.rt._read_dos()
        assert calls[-1] == ("read", 0x55, 0x1000, 128)
        assert h.ret() == 5
        assert h.d0() == 5

        h.frame(0x55, 0x2000, 64)
        h.rt._write_dos()
        assert calls[-1] == ("write", 0x55, 0x2000, 64)
        assert h.ret() == 64
        assert h.d0() == 64

        h.frame(0x55, 0xFFFFFFFF, 0)  # pos = -1, mode = BEGINNING
        h.rt._seek_dos()
        assert calls[-1] == ("seek", 0x55, -1, 0)
        assert h.ret() == 0x1234
        assert h.d0() == 0x1234
    finally:
        h.close()


def bcpl_runtime_negative_lock_name_test(monkeypatch):
    h = _Harness()
    calls = []

    def rec(name, result):
        def f(dos, ctx, *args):
            calls.append((name,) + args)
            return result

        return f

    monkeypatch.setattr(bcpl_runtime, "dos_lock", rec("lock", 0x40))
    monkeypatch.setattr(bcpl_runtime, "current_dir", rec("currentdir", 0x50))
    monkeypatch.setattr(bcpl_runtime, "examine", rec("examine", 1))
    monkeypatch.setattr(bcpl_runtime, "exnext", rec("exnext", 1))
    monkeypatch.setattr(bcpl_runtime, "info", rec("info", 1))
    monkeypatch.setattr(bcpl_runtime, "create_dir", rec("createdir", 1))
    monkeypatch.setattr(bcpl_runtime, "delete_file", rec("deletefile", 1))
    monkeypatch.setattr(bcpl_runtime, "rename", rec("rename", 1))
    monkeypatch.setattr(bcpl_runtime, "set_comment", rec("setcomment", 1))
    monkeypatch.setattr(bcpl_runtime, "set_protection", rec("setprot", 1))
    try:
        h.frame(h.bstr("dir"), 0xFFFFFFFE)
        h.rt._lock_dos()
        assert calls[-1] == ("lock", "dir", -2)
        assert h.ret() == 0x40
        assert h.d0() == 0x40

        h.frame(0x40)
        h.rt._currentdir_dos()
        assert calls[-1] == ("currentdir", 0x40)
        assert h.ret() == 0x50

        h.frame(0x40, 0x1000)
        h.rt._examine_dos()
        assert calls[-1] == ("examine", 0x40, 0x1000)
        h.frame(0x40, 0x1000)
        h.rt._exnext_dos()
        assert calls[-1] == ("exnext", 0x40, 0x1000)
        h.frame(0x40, 0x2000)
        h.rt._info_dos()
        assert calls[-1] == ("info", 0x40, 0x2000)

        h.frame(h.bstr("new"))
        h.rt._createdir_dos()
        assert calls[-1] == ("createdir", "new")
        h.frame(h.bstr("gone"))
        h.rt._deletefile_dos()
        assert calls[-1] == ("deletefile", "gone")
        h.frame(h.bstr("a"), h.bstr("b"))
        h.rt._rename_dos()
        assert calls[-1] == ("rename", "a", "b")
        h.frame(h.bstr("a"), h.bstr("cmt"))
        h.rt._setcomment_dos()
        assert calls[-1] == ("setcomment", "a", "cmt")
        h.frame(h.bstr("a"), 0xF)
        h.rt._setprotection_dos()
        assert calls[-1] == ("setprot", "a", 15)
    finally:
        h.close()


def bcpl_runtime_negative_misc_test(monkeypatch):
    h = _Harness()
    calls = []

    def rec(name, result):
        def f(dos, ctx, *args):
            calls.append((name,) + args)
            return result

        return f

    def fake_loadseg(dos, ctx, name_ptr):
        calls.append(("loadseg", ctx.mem.r_cstr(name_ptr)))
        return 0x70

    monkeypatch.setattr(bcpl_runtime, "date_stamp", rec("datestamp", 0x3000))
    monkeypatch.setattr(bcpl_runtime, "execute", rec("execute", 1))
    monkeypatch.setattr(bcpl_runtime, "io_err", rec("ioerr", 0x77))
    monkeypatch.setattr(bcpl_runtime, "create_proc", rec("createproc", 0x60))
    monkeypatch.setattr(bcpl_runtime, "load_seg", fake_loadseg)
    try:
        # sysRequest is a dummy that reports FALSE
        h.rt._sysrequest()
        assert h.ret() == 0
        assert h.d0() == 0

        h.frame(0x2000)
        h.rt._datestamp_dos()
        assert calls[-1] == ("datestamp", 0x2000)
        assert h.ret() == 0x3000
        assert h.d0() == 0x3000

        h.frame(h.bstr("SYS:cmd"), 0x10, 0x20)
        h.rt._execute_dos()
        assert calls[-1] == ("execute", "SYS:cmd", 0x10, 0x20)

        h.rt._ioerr_dos()
        assert calls[-1] == ("ioerr",)
        assert h.ret() == 0x77

        h.frame(h.bstr("proc"), 5, 0x80, 4096)
        h.rt._createproc_dos()
        assert calls[-1] == ("createproc", "proc", 5, 0x80, 4096)

        h.frame(h.bstr("SYS:prog"))
        h.rt._loadseg_dos()
        assert calls[-1] == ("loadseg", "SYS:prog")
        assert h.ret() == 0x70
    finally:
        h.close()


# ----- IO request / packet slots (step 9) -----


def bcpl_runtime_setio_test():
    h = _Harness()
    try:
        io = h.alloc.alloc_memory(64, label="io")
        data = h.alloc.alloc_memory(16, label="data")
        # setIO(@IOStdReq, command, &data, len, offset)
        h.frame(io.addr >> 2, 3, data.addr >> 2, 512, 7)
        h.rt._setio()
        assert h.mem.r16(io.addr + 28) == 3  # io_Command
        assert h.mem.r32(io.addr + 40) == data.addr  # io_Data (BPTR)
        assert h.mem.r32(io.addr + 36) == 512  # io_Length
        assert h.mem.r32(io.addr + 44) == 7  # io_Offset (5th arg)
    finally:
        h.close()


def bcpl_runtime_getvec_freevec_test():
    h = _Harness()
    try:
        h.frame(3)
        h.rt._getvec()
        bptr = h.ret()
        assert bptr != 0
        addr = bptr << 2
        assert h.alloc.get_memory(addr) is not None
        h.frame(bptr)
        h.rt._freevec()
        assert h.alloc.get_memory(addr) is None
    finally:
        h.close()


def bcpl_runtime_extract_device_name_test():
    h = _Harness()
    try:
        buf = h.alloc.alloc_memory(64, label="devbuf")
        # extractDeviceName(@buf, separator, @name, oldpos)
        h.frame(buf.addr >> 2, ord(":"), h.bstr("RAM:foo/bar"), 1)
        h.rt._extractdevicename()
        # SplitName returns the position after the separator, plus one
        assert h.ret() == 5
        # the buffer is a BSTR again: length byte, then the device name
        assert h.mem.r8(buf.addr) == 3
        assert h.mem.r_cstr(buf.addr + 1) == "RAM"
    finally:
        h.close()


# ----- process termination (Exit / remProcess) -----


def bcpl_runtime_exit_test():
    """GV[2] (Exit) and GV[34] (remProcess) end the run with D1 as the code.

    AROS maps remProcess to BCPL Exit; the handler mirrors D1 into D0 and
    enters the machine's run-exit trap, which is where the call-in's exit stub
    (A3) lands as well.  So a BCPL shell that leaves through remProcess ends
    with the same code it would have returned normally.
    """
    h = _Harness()
    try:
        h.rt.setup()
        assert h.gv.get_slot(GV_EXIT) != 0
        assert h.gv.get_slot(GV_REMPROCESS) != 0

        # Exit with a small positive code
        h.frame(0x80)
        h.rt._exit_bcpl()
        assert h.d0() == 0x80
        assert h.cpu.r_pc() == _EXIT_ADDR

        # a negative code is passed through unchanged (two's complement)
        h.frame(0xFFFFFFF6)  # -10
        h.rt._exit_bcpl()
        assert h.d0() == 0xFFFFFFF6
        assert h.cpu.r_pc() == _EXIT_ADDR
    finally:
        h.close()
