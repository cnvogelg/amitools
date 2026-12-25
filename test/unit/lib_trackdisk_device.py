"""``trackdisk.device`` serves floppy images and stays a stub without one.

The device shares its block-command handling with ``scsi.device``; these tests
pin the unit routing, the read-only write protection and the no-floppy stub
behaviour, plus the impl/fd scan.
"""

from types import SimpleNamespace

from amitools.fd import generate_fd, read_lib_fd
from amitools.vamos.disk.backend import EmptyFloppy
from amitools.vamos.dev.trackdisk_device import TDERR_NotSpecified, TrackdiskDevice
from amitools.vamos.dev.scsi_device import (
    CMD_READ,
    CMD_WRITE,
    TD_CHANGENUM,
    TD_CHANGESTATE,
    TDERR_BAD_UNIT_NUM,
    TDERR_WRITE_PROT,
)
from amitools.vamos.libcore import LibImplScanner
from amitools.vamos.libstructs.exec_ import IORequestStruct
from amitools.vamos.machine.mock import MockMemory
from amitools.vamos.mem import MemoryAlloc

IOR_ADDR = 0x1000
DATA_ADDR = 0x2000


class Backend:
    def __init__(self, *, read_only=False, total_blocks=1000):
        self.block_size = 512
        self.total_blocks = total_blocks
        self.cyls = 80
        self.heads = 2
        self.secs = 11
        self.read_only = read_only
        self.read_calls = []
        self.write_calls = []

    def read_blocks(self, block_num, num_blocks=1):
        self.read_calls.append((block_num, num_blocks))
        return b"\x5a" * (num_blocks * self.block_size)

    def write_blocks(self, block_num, data, num_blocks=1):
        self.write_calls.append((block_num, data, num_blocks))


class BackendProvider:
    def __init__(self, backends):
        self.backends = backends

    def get_backend(self, unit):
        return self.backends.get(unit)


def _make_ctx():
    mem = MockMemory(size_kib=64)
    return SimpleNamespace(mem=mem, alloc=MemoryAlloc(mem))


def _run_io(dev, ctx, command, *, offset=0, length=512, data_addr=DATA_ADDR):
    ior = IORequestStruct(ctx.mem, IOR_ADDR)
    ior.command.val = command
    ior.offset.val = offset
    ior.length.val = length
    ior.data.val = data_addr
    dev.BeginIO(ctx, IOR_ADDR)
    return IORequestStruct(ctx.mem, IOR_ADDR)


def trackdisk_device_stub_rejects_io_test():
    # without a floppy provider the device keeps the historical stub behaviour
    dev = TrackdiskDevice()
    ctx = _make_ctx()
    ior = _run_io(dev, ctx, CMD_READ)
    assert ior.error.val == TDERR_NotSpecified
    assert ior.actual.val == 0


def trackdisk_device_routes_open_requests_by_unit_test():
    backend0 = Backend()
    backend1 = Backend()
    dev = TrackdiskDevice(BackendProvider({0: backend0, 1: backend1}))
    ctx = _make_ctx()

    assert dev.open_dev(ctx, IOR_ADDR, 1, 0) == 0
    ior = _run_io(dev, ctx, CMD_READ)
    assert ior.error.val == 0
    assert backend0.read_calls == []
    assert backend1.read_calls == [(0, 1)]

    dev.close_dev(ctx, IOR_ADDR)
    ior = _run_io(dev, ctx, CMD_READ)
    assert ior.error.val == TDERR_BAD_UNIT_NUM


def trackdisk_device_rejects_unknown_unit_test():
    dev = TrackdiskDevice(BackendProvider({0: Backend()}))
    ctx = _make_ctx()
    assert dev.open_dev(ctx, IOR_ADDR, 2, 0) == TDERR_BAD_UNIT_NUM


def trackdisk_device_reports_write_protection_test():
    backend = Backend(read_only=True)
    dev = TrackdiskDevice(BackendProvider({0: backend}))
    ctx = _make_ctx()
    ctx.mem.w_block(DATA_ADDR, b"\xa5" * 512)
    assert dev.open_dev(ctx, IOR_ADDR, 0, 0) == 0

    ior = _run_io(dev, ctx, CMD_WRITE)
    assert ior.error.val == TDERR_WRITE_PROT
    assert backend.write_calls == []


def trackdisk_device_finish_releases_bindings_test():
    ctx = _make_ctx()
    free_before = ctx.alloc.get_free_bytes()
    dev = TrackdiskDevice(BackendProvider({0: Backend()}))
    assert dev.open_dev(ctx, IOR_ADDR, 0, 0) == 0
    assert ctx.alloc.get_free_bytes() < free_before
    dev.finish_lib(ctx)
    assert ctx.alloc.get_free_bytes() == free_before


def trackdisk_device_scans_cleanly_test():
    dev = TrackdiskDevice(BackendProvider({0: Backend()}))
    fd = read_lib_fd("trackdisk.device") or generate_fd("trackdisk.device")
    scan = LibImplScanner().scan("trackdisk.device", dev, fd)
    assert scan.get_error_func_names() == []
    assert "BeginIO" in scan.get_valid_func_names()
    assert "AbortIO" in scan.get_valid_func_names()


class ChangeProvider(BackendProvider):
    """a provider that also answers the disk-change query"""

    def __init__(self, backends, change_num=0):
        super().__init__(backends)
        self.change_num = change_num

    def get_change_num(self, unit):
        return self.change_num


def trackdisk_device_reports_disk_change_test():
    dev = TrackdiskDevice(ChangeProvider({0: Backend()}, change_num=7))
    ctx = _make_ctx()
    assert dev.open_dev(ctx, IOR_ADDR, 0, 0) == 0

    ior = _run_io(dev, ctx, TD_CHANGENUM, length=0, data_addr=0)
    assert ior.error.val == 0
    assert ior.actual.val == 7

    ior = _run_io(dev, ctx, TD_CHANGESTATE, length=0, data_addr=0)
    assert ior.error.val == 0
    assert ior.actual.val == 0  # disk present


def trackdisk_device_empty_disk_reports_no_disk_test():
    dev = TrackdiskDevice(ChangeProvider({0: EmptyFloppy("DF0")}, change_num=3))
    ctx = _make_ctx()
    # opening an empty drive succeeds, like a real drive with no disk
    assert dev.open_dev(ctx, IOR_ADDR, 0, 0) == 0

    ior = _run_io(dev, ctx, CMD_READ)
    assert ior.error.val == TDERR_NotSpecified
    assert ior.actual.val == 0

    ior = _run_io(dev, ctx, CMD_WRITE)
    assert ior.error.val == TDERR_NotSpecified

    ior = _run_io(dev, ctx, TD_CHANGESTATE, length=0, data_addr=0)
    assert ior.error.val == 0
    assert ior.actual.val == 1  # no disk

    ior = _run_io(dev, ctx, TD_CHANGENUM, length=0, data_addr=0)
    assert ior.error.val == 0
    assert ior.actual.val == 3
