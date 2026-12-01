"""Native BCPL handler startup (OLD_DOS.md step 9).

A 1.x handler mounted with ``dol_GlobVec`` 0 (the BCPL default) is not sent its
startup packet with ``PutMsg``: the OS enters ``GV[1]`` through the BCPL call-in
with the startup ``DosPacket`` in ``D1`` (AROS ``BCPL_RunHandler``). The manager
picks the path from the mount's ``globvec`` value (``-1``/``-2`` C,
``0``/``-3``/``>0`` BCPL).

``l/Ram-Handler`` is the self-contained target: it opens no device and
publishes its ``RAM:`` device node, so it starts and serves packets with no
extra fixtures. The copyrighted binary is extracted locally (see
``test/bcpl/README.md``), so the tests skip when it is absent.
"""

import os

import pytest

from amitools.vamos.handler.native import NativeHandler
from amitools.vamos.handler.native.blkdev import resolve_blkdev
from amitools.vamos.handler.native.manager import build_native_manager
from amitools.vamos.libmgr import SetupLibManager
from amitools.vamos.main import wire_handler_transports
from amitools.vamos.machine import Machine, MemoryMap, Runtime
from amitools.vamos.path.vamos import VamosPathManager
from amitools.vamos.schedule import Scheduler

_BCPL_DIR = os.path.join(os.path.dirname(__file__), "..", "bcpl")
_RAM = os.path.abspath(os.path.join(_BCPL_DIR, "Ram-Handler-1.3"))


def _require_ram():
    if not os.path.exists(_RAM):
        pytest.skip("BCPL handler fixture not available: %s" % _RAM)


def _make_slm(tmp_path):
    machine = Machine.from_name("68000", use_labels=True)
    assert machine is not None
    mem_map = MemoryMap(machine)
    mem_map.setup_ram_allocator()
    runtime = Runtime(machine)
    scheduler = Scheduler(machine)
    path_mgr = VamosPathManager(vols_base_dir=str(tmp_path / "volumes"))
    assert path_mgr.setup()
    slm = SetupLibManager(
        machine, mem_map, runtime.run, scheduler, path_mgr, display_backend="null"
    )
    slm.setup()
    return machine, scheduler, slm


def _mount(slm, machine, scheduler, name, binary, globvec):
    handler = NativeHandler(name, {"binary": binary, "globvec": globvec})
    slm.handler_mgr.register(name, handler)
    wire_handler_transports(slm, slm.handler_mgr, machine, scheduler, None)
    return handler


def handler_native_bcpl_start_test(tmp_path):
    """``l/Ram-Handler`` (``GlobVec = 0``) starts through the BCPL call-in."""
    _require_ram()
    machine, scheduler, slm = _make_slm(tmp_path)
    handler = _mount(slm, machine, scheduler, "RAM", _RAM, globvec=0)

    slm.open_base_libs()
    # the handler published its device node and blocked on ``taskwait``
    assert handler.handler_port != 0
    entry = slm.dos_impl.dos_list.get_device_by_name("RAM")
    assert entry is not None
    assert entry.struct.dol_Task.aptr == handler.handler_port

    # the manager entered it through the BCPL call-in, not the C entry
    mgr = slm.handler_mgr.native_mgr
    assert mgr is not None
    started = mgr.started
    assert len(started) == 1
    program = started[0].program
    assert program.is_bcpl is True
    assert program.bcpl_entry != 0

    # a 1.x BCPL handler replies ERROR_OBJECT_IN_USE to ACTION_DIE (it keeps
    # its volume); the manager forces the teardown so shutdown stays clean
    slm.close_base_libs()
    slm.cleanup()
    assert mgr.started == []
    # the forced teardown cannot run the handler's own cleanup, so its two
    # internal ``getvec`` buffers (its DOS list copy and disk buffer) survive
    leftovers = sorted(size for _, size in slm.alloc.get_orphans())
    assert leftovers == [56, 184]


def handler_native_bcpl_globvec_sign_test(tmp_path):
    """only the BCPL ``globvec`` values (``0``/``-3``/``>0``) select the BCPL path."""
    _require_ram()
    machine, _scheduler, slm = _make_slm(tmp_path)
    slm.open_base_libs()

    mgr = build_native_manager(
        machine, slm.alloc, slm.scheduler, slm.seg_loader, slm.exec_impl, slm.dos_impl
    )

    def program_for(globvec):
        handler = NativeHandler("RAM", {"binary": _RAM, "globvec": globvec})
        spec = resolve_blkdev(None, handler.config, handler.name)
        program = mgr._load_program(handler, spec)
        try:
            return program.is_bcpl
        finally:
            program.free()

    assert program_for(0) is True
    assert program_for(-3) is True
    assert program_for(-1) is False

    slm.close_base_libs()
    slm.cleanup()
