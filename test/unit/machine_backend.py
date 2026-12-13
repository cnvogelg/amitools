import pytest

from amitools.vamos.machine import (
    Backend,
    Machine68kBackend,
    RMachine68kBackend,
)
from amitools.vamos.machine.backend import DEFAULT_HIRAM_BASE


def machine_backend_default_test():
    back = Backend.get_default()
    assert back is not None
    mach = back.create_machine()
    assert mach is not None


def machine_backend_machine68k_test():
    back = Machine68kBackend()
    mach = back.create_machine()
    assert type(mach).__name__ == "Machine"


def machine_backend_machine68k_from_cfg_test():
    cfg = {"name": "machine68k"}
    back = Backend.from_cfg(cfg)
    mach = back.create_machine()
    assert type(mach).__name__ == "Machine"


def machine_backend_rmachine68k_test(rmachine68k_server):
    port = rmachine68k_server
    back = RMachine68kBackend(host="localhost", port=port)
    mach = back.create_machine()
    assert type(mach).__name__ == "RMachine68k"


def machine_backend_rmachine68k_from_cfg_test(rmachine68k_server):
    port = rmachine68k_server
    cfg = {"name": "rmachine68k", "host": "localhost", "port": str(port)}
    back = Backend.from_cfg(cfg)
    mach = back.create_machine()
    assert type(mach).__name__ == "RMachine68k"


# ----- hi RAM -----


def machine_backend_hiram_off_test():
    mach = Machine68kBackend().create_machine("68000", 1024)
    try:
        assert not mach.mem.has_himem()
    finally:
        mach.cleanup()


def machine_backend_machine68k_off_uses_2arg_test(monkeypatch):
    # with hi RAM off the backend only passes the minimal two arguments
    import machine68k

    calls = []
    real = machine68k.Machine

    def spy(*args, **kwargs):
        calls.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(machine68k, "Machine", spy)
    mach = Machine68kBackend().create_machine("68000", 1024)
    try:
        assert len(calls) == 1
        assert len(calls[0]) == 2
    finally:
        mach.cleanup()


def machine_backend_hiram_support_check_test():
    import types

    from amitools.vamos.machine.backend import _has_hiram_support

    assert _has_hiram_support(types.SimpleNamespace(HIMEM_DEFAULT_BASE=0x01000000))
    assert not _has_hiram_support(types.SimpleNamespace())


def machine_backend_machine68k_rejects_no_hiram_test(monkeypatch):
    # a machine68k without the himem API (before 0.5.3) is refused
    from amitools.vamos.machine import backend as backend_mod

    monkeypatch.setattr(backend_mod, "_has_hiram_support", lambda binding: False)
    mach = Machine68kBackend().create_machine("68000", 1024)
    assert mach is None


def machine_backend_rmachine68k_rejects_no_hiram_test(monkeypatch):
    # an rmachine68k without the himem API (before 0.2.0) is refused
    pytest.importorskip("rmachine68k")
    from amitools.vamos.machine import backend as backend_mod

    monkeypatch.setattr(backend_mod, "_has_hiram_support", lambda binding: False)
    back = RMachine68kBackend(host="localhost", port=1)
    assert back.create_machine("68000", 1024) is None


def machine_backend_hiram_test():
    mach = Machine68kBackend().create_machine("68020", 1024, 64, DEFAULT_HIRAM_BASE)
    try:
        mem = mach.mem
        assert mem.has_himem()
        assert mem.get_himem_base() == DEFAULT_HIRAM_BASE
        assert mem.get_himem_size_kib() == 64
        assert mem.get_himem_size_bytes() == 64 * 1024
        # RAM-only and CPU access paths both reach the hi RAM block
        mem.w32(DEFAULT_HIRAM_BASE, 0xCAFEBABE)
        assert mem.r32(DEFAULT_HIRAM_BASE) == 0xCAFEBABE
        assert mem.cpu_r32(DEFAULT_HIRAM_BASE) == 0xCAFEBABE
    finally:
        mach.cleanup()


def machine_backend_hiram_custom_base_test():
    base = 0x50000000
    mach = Machine68kBackend().create_machine("68020", 1024, 64, base)
    try:
        assert mach.mem.get_himem_base() == base
    finally:
        mach.cleanup()


def machine_backend_hiram_requires_32bit_test():
    with pytest.raises(ValueError):
        Machine68kBackend().create_machine("68000", 1024, 64, DEFAULT_HIRAM_BASE)


def machine_backend_rmachine68k_hiram_test(rmachine68k_server):
    rmachine68k = pytest.importorskip("rmachine68k")
    # 0.2.0 re-exports the himem default base; older versions do not
    if not hasattr(rmachine68k, "HIMEM_DEFAULT_BASE"):
        pytest.skip("rmachine68k < 0.2.0 has no hi RAM support")
    port = rmachine68k_server
    back = RMachine68kBackend(host="localhost", port=port)
    mach = back.create_machine("68020", 1024, 64, DEFAULT_HIRAM_BASE)
    try:
        assert mach.mem.has_himem()
        assert mach.mem.get_himem_base() == DEFAULT_HIRAM_BASE
        assert mach.mem.get_himem_size_kib() == 64
    finally:
        mach.cleanup()
