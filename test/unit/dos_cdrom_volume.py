"""End-to-end: a CD-ROM image mounted as a volume driven through dos.library.

A volume whose source is a ``.iso`` file is backed by the ``cdrom`` handler.
This test mounts an ISO9660 image through :func:`main` and runs dos.library
operations from a real DOS process, so the whole chain

    dos.library -> lock/file manager -> handler manager -> CdromHandler
        -> amitools.fs.cdrom

is exercised. It also checks that the read-only volume refuses writes.
"""

from cdrom_iso import build_iso, iso_file

from amitools.vamos.astructs import CSTR
from amitools.vamos.handler import MODE_NEWFILE, CdromHandler
from amitools.vamos.lib.dos.Error import DOSTRUE
from amitools.vamos.libstructs import FileInfoBlockStruct
from amitools.vamos.machine.regs import REG_D1, REG_D2
from amitools.vamos.main import main
from amitools.vamos.mode import BaseMode
from amitools.vamos.task import DosProcess

DATA = b"hello cdrom"


def make_iso(path, name="TESTCD"):
    """build a small ISO9660 image with one file and return its path"""
    entries = [iso_file("Hello.txt", DATA, protect=0x7717, comment="from the CD")]
    return build_iso(str(path), entries, volume_id=name, rr=True)


def run_mode(proc):
    def gen_task_list(mode_ctx):
        dos_ctx = mode_ctx.dos_ctx
        return [
            DosProcess(
                dos_ctx.machine,
                dos_ctx.alloc,
                "cdrom",
                func=lambda task: proc(dos_ctx, task),
            )
        ]

    return BaseMode("cdrom", gen_task_list)


def dos_cdrom_volume_e2e_test(tmp_path):
    image = make_iso(tmp_path / "disc.iso")

    def proc(ctx, task):
        # the volume is served by the cdrom handler over the image file
        assert isinstance(ctx.handler_mgr.get_handler("CD0"), CdromHandler)

        dos_lib = ctx.dos_lib
        cpu = ctx.cpu
        mem = ctx.mem
        alloc = ctx.alloc

        # Lock() resolves the name through the handler chain
        name = alloc.alloc_cstr("CD0:Hello.txt")
        cpu.w_reg(REG_D1, name.addr)
        cpu.w_reg(REG_D2, 0xFFFFFFFF)  # exclusive
        lock_b = dos_lib.Lock(
            ctx, CSTR(cpu=cpu, reg=REG_D1, mem=mem), cpu.r_reg(REG_D2)
        )
        alloc.free_cstr(name)
        assert lock_b != 0

        # Examine() fills a FileInfoBlock from the cdrom handler
        fib_mem = alloc.alloc_astruct(FileInfoBlockStruct, label="FIB")
        cpu.w_reg(REG_D1, lock_b)
        cpu.w_reg(REG_D2, fib_mem.addr)
        assert dos_lib.Examine(ctx, cpu.r_reg(REG_D1), cpu.r_reg(REG_D2)) == DOSTRUE
        fib = FileInfoBlockStruct(mem, fib_mem.addr)
        assert mem.r_cstr(fib.fib_FileName.addr) == "Hello.txt"
        assert fib.fib_Size.val == len(DATA)
        alloc.free_struct(fib_mem)

        # OpenFromLock() + Read() read the data back through the handler
        cpu.w_reg(REG_D1, lock_b)
        fh_b = dos_lib.OpenFromLock(ctx, cpu.r_reg(REG_D1))
        assert fh_b != 0
        buf = alloc.alloc_memory(len(DATA), label="buf")
        assert dos_lib.Read(ctx, fh_b, buf.addr, len(DATA)) == len(DATA)
        assert bytes(mem.r_block(buf.addr, len(DATA))) == DATA
        alloc.free_memory(buf)
        assert dos_lib.Close(ctx, fh_b) == DOSTRUE

        # the CD-ROM is read-only: a new file cannot be opened
        name = alloc.alloc_cstr("CD0:new.txt")
        fh_b = dos_lib.Open(ctx, name.addr, MODE_NEWFILE)
        alloc.free_cstr(name)
        assert fh_b == 0
        return 0

    args = [
        "--vols-base-dir",
        str(tmp_path / "volumes"),
        "--cdrom",
        image,
    ]
    assert main(
        cfg_files=[],
        args=args,
        mode=run_mode(proc),
        single_return_code=False,
    ) == [0]


def dos_cdrom_volume_named_e2e_test(tmp_path):
    image = make_iso(tmp_path / "disc.iso")

    def proc(ctx, task):
        assert isinstance(ctx.handler_mgr.get_handler("DATA"), CdromHandler)
        return 0

    args = [
        "--vols-base-dir",
        str(tmp_path / "volumes"),
        "--cdrom",
        image + "?name=DATA",
    ]
    assert main(
        cfg_files=[],
        args=args,
        mode=run_mode(proc),
        single_return_code=False,
    ) == [0]
