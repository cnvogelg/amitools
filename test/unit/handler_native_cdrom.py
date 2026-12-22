"""Native CD-ROM handler test: the real AmigaOS 3.2 ``CDFileSystem``.

``L:CDFileSystem`` is a copyrighted AmigaOS binary, so it is not committed in
the clear: it arrives through the repo's encrypted fixture blob and is
extracted into ``test/handler/`` (see ``test/handler/README.md``).  When the
fixture is absent the test skips.

The test builds a minimal ISO9660 image at run time, exposes it as a CD-ROM
through ``scsi.device`` and drives the started 68k handler with genuine
``DosPacket``s: it mounts the volume, locates and examines a file and opens it.

Known limitation
----------------
``ACTION_READ`` does not complete under vamos.  To read a CD block the handler
copies 2048 bytes into a buffer near the top of its task stack; the transfer
overflows the stack and lands on the caller's ``DosPacket``, zeroing
``dp_Link``/``dp_Port``.  The handler replies with that zeroed packet, vamos'
``ReplyPkt`` cannot route it and the caller's reply port is never signalled
(``HandlerError: no reply from native handler``).  The read is marked ``xfail``
so the test documents the limitation and flips to ``xpass`` once fixed.
"""

import os
import struct

import pytest

from amitools.vamos.disk import DiskSession
from amitools.vamos.handler.base import MODE_NEWFILE, HandlerError
from amitools.vamos.handler.native import NativeHandler
from amitools.vamos.lib.dos.Error import ERROR_DISK_WRITE_PROTECTED
from amitools.vamos.libmgr import SetupLibManager
from amitools.vamos.main import wire_handler_transports
from amitools.vamos.machine import Machine, MemoryMap, Runtime
from amitools.vamos.path.vamos import VamosPathManager
from amitools.vamos.schedule import Scheduler

_HANDLER_DIR = os.path.join(os.path.dirname(__file__), "..", "handler")
_CD_FILESYSTEM = os.path.abspath(os.path.join(_HANDLER_DIR, "CDFileSystem"))

# ISO9660 logical block size and the payload of the single test file
_BLOCK = 2048
_FILE_NAME = "HELLO.TXT"
_PAYLOAD = b"hello from a real AmigaOS CD-ROM\n"


def _both16(value):
    """ISO9660 stores 16-bit numbers little- and big-endian side by side"""
    return struct.pack("<H", value) + struct.pack(">H", value)


def _both32(value):
    return struct.pack("<I", value) + struct.pack(">I", value)


def _dir_record(identifier, extent, size, flags):
    """one ISO9660 directory record"""
    fi_len = len(identifier)
    rec_len = 33 + fi_len
    if fi_len % 2 == 0:
        rec_len += 1
    rec = bytearray(rec_len)
    rec[0] = rec_len
    rec[2:10] = _both32(extent)
    rec[10:18] = _both32(size)
    rec[18] = 126  # recording date: 7 years since 1900, month, day
    rec[19] = 1
    rec[20] = 1
    rec[25] = flags  # 0x02 = directory
    rec[28:32] = _both16(1)  # volume sequence number
    rec[32] = fi_len
    rec[33 : 33 + fi_len] = identifier
    return bytes(rec)


def _make_iso(path, payload=_PAYLOAD):
    """write a minimal, single-file ISO9660 image and return its path

    Layout: block 16 the primary volume descriptor, 17 the terminator, 18/19
    the little/big-endian path tables, 20 the root directory and 21 the file
    data.  No Rock Ridge or Joliet extensions are needed to locate a plain
    ``NAME.EXT;1`` entry.
    """
    root_extent = 20
    file_extent = 21
    total_blocks = 22

    # path table: the single root directory record
    path_table = bytearray()
    path_table += bytes([1, 0])  # name length 1, extent 0
    path_table += struct.pack("<I", root_extent)
    path_table += struct.pack("<H", 1)  # parent directory number
    path_table += b"\x00"  # root directory name

    pvd = bytearray(_BLOCK)
    pvd[0] = 1  # primary volume descriptor
    pvd[1:6] = b"CD001"
    pvd[6] = 1  # version
    pvd[8:40] = b" " * 32  # system identifier
    vol = b"TESTCD"
    pvd[40 : 40 + len(vol)] = vol
    pvd[40 + len(vol) : 72] = b" " * (32 - len(vol))  # volume identifier
    pvd[80:88] = _both32(total_blocks)
    pvd[120:124] = _both16(1)  # volume set size
    pvd[124:128] = _both16(1)  # volume sequence number
    pvd[128:132] = _both16(_BLOCK)  # logical block size
    pvd[132:140] = _both32(len(path_table))  # path table size
    pvd[140:144] = struct.pack("<I", 18)  # little-endian path table
    pvd[148:152] = struct.pack(">I", 19)  # big-endian path table
    root_rec = _dir_record(b"\x00", root_extent, _BLOCK, 2)
    pvd[156 : 156 + len(root_rec)] = root_rec
    pvd[881] = 1  # file structure version

    term = bytearray(_BLOCK)
    term[0] = 255  # volume descriptor set terminator
    term[1:6] = b"CD001"
    term[6] = 1

    root = bytearray(_BLOCK)
    fname = ("%s;1" % _FILE_NAME).encode("ascii")
    pos = 0
    for rec in (
        _dir_record(b"\x00", root_extent, _BLOCK, 2),  # "."
        _dir_record(b"\x01", root_extent, _BLOCK, 2),  # ".."
        _dir_record(fname, file_extent, len(payload), 0),
    ):
        root[pos : pos + len(rec)] = rec
        pos += len(rec)

    image = bytearray(total_blocks * _BLOCK)

    def put(block, data):
        image[block * _BLOCK : block * _BLOCK + len(data)] = data

    put(16, pvd)
    put(17, term)
    put(18, path_table)
    put(19, path_table)
    put(20, root)
    put(21, payload)
    with open(path, "wb") as fh:
        fh.write(image)
    return path


def _make_slm(tmp_path):
    machine = Machine.from_name("68020", use_labels=True)
    assert machine is not None
    mem_map = MemoryMap(machine)
    mem_map.setup_ram_allocator()
    runtime = Runtime(machine)
    scheduler = Scheduler(machine)
    path_mgr = VamosPathManager(vols_base_dir=str(tmp_path / "volumes"))
    assert path_mgr.setup()
    slm = SetupLibManager(machine, mem_map, runtime.run, scheduler, path_mgr)
    slm.setup()
    return machine, scheduler, slm


def handler_native_cdrom_test(tmp_path):
    if not os.path.exists(_CD_FILESYSTEM):
        pytest.skip("handler fixture not available: %s" % _CD_FILESYSTEM)

    iso = _make_iso(str(tmp_path / "disc.iso"))

    machine, scheduler, slm = _make_slm(tmp_path)

    # the ISO image is a read-only CD-ROM exposed through scsi.device
    disk_session = DiskSession([iso + "?name=CD0"], read_only=True)
    disk_session.open()
    # report a CD-ROM device type on SCSI INQUIRY (ScsiDevice)
    disk_session.get_backend(0).iso_info = {"volume": "TESTCD"}
    slm.disk_session = disk_session
    disk_session.install_devices(slm)

    handler = NativeHandler("CD0", {"binary": _CD_FILESYSTEM, "device": "CD0"})
    slm.handler_mgr.register("CD0", handler)
    wire_handler_transports(slm, slm.handler_mgr, machine, scheduler, disk_session)

    # opening the base libs starts the 68k handler task and does the handshake
    slm.open_base_libs()
    try:
        assert handler.handler_port != 0
        entry = slm.dos_impl.dos_list.get_entry_by_name("CD0")
        assert entry is not None
        assert entry.struct.dol_Task.aptr == handler.handler_port

        # locate the file and read its FileInfoBlock through the handler
        lock = handler.locate_object(_FILE_NAME)
        assert lock is not None
        fib = handler.examine_object(lock)
        assert fib.name == _FILE_NAME
        assert not fib.is_dir
        assert fib.size == len(_PAYLOAD)
        handler.free_lock(lock)

        # open the file for reading
        fh = handler.find_input(_FILE_NAME)
        assert fh is not None

        # the volume is read-only: creating a file is refused
        with pytest.raises(HandlerError) as exc:
            handler.find_output("NEW.TXT", MODE_NEWFILE)
        assert exc.value.code == ERROR_DISK_WRITE_PROTECTED

        # see the module docstring: the read reply is lost because the handler
        # overwrites the packet, so this is expected to fail for now
        try:
            data = handler.read(fh, len(_PAYLOAD))
        except HandlerError:
            pytest.xfail("ACTION_READ reply is lost (handler overwrites the packet)")
        assert data == _PAYLOAD
    finally:
        # a failed read leaves the handler task wedged; only shut it down when
        # it is still healthy (the transport would otherwise wait forever)
        try:
            slm.close_base_libs()
            slm.cleanup()
        except HandlerError:
            pass
        disk_session.close()
