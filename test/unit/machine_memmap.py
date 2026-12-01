from amitools.vamos.machine import MemoryMap, Machine, HWAccess
from amitools.vamos.cfgcore import ConfigDict


def machine_memmap_parse_config_test():
    machine = Machine()
    mm = MemoryMap(machine)
    old_base = mm.get_old_dos_guard_base()
    cfg = ConfigDict({"hw_access": "ignore", "old_dos_guard": True})
    assert mm.parse_config(cfg)
    assert mm.get_old_dos_guard_base() != old_base
    assert mm.get_hw_access().mode == HWAccess.MODE_IGNORE
    assert mm.get_alloc()


def machine_memmap_rom_test(tmp_path):
    data = bytes((i * 3 + 1) & 0xFF for i in range(512))
    rom_file = tmp_path / "test.rom"
    rom_file.write_bytes(data)
    machine = Machine()
    try:
        mm = MemoryMap(machine)
        cfg = ConfigDict(
            {"hw_access": "emu", "old_dos_guard": False, "rom": str(rom_file)}
        )
        assert mm.parse_config(cfg)
        hw = mm.get_hw_access()
        assert hw.rom == data
        mem = machine.get_mem()
        assert mem.cpu_r32(HWAccess.ROM_BASE) == int.from_bytes(data[0:4], "big")
    finally:
        machine.cleanup()


def machine_memmap_rom_fake_test():
    machine = Machine()
    try:
        mm = MemoryMap(machine)
        cfg = ConfigDict({"hw_access": "emu", "old_dos_guard": False, "rom_fake": True})
        assert mm.parse_config(cfg)
        hw = mm.get_hw_access()
        assert hw.rom is not None
        assert len(hw.rom) == 512 * 1024
        # the fake ROM serves the version field in the ROM window
        mem = machine.get_mem()
        assert mem.cpu_r32(HWAccess.ROM_BASE + 0xC) == 0x00280044
    finally:
        machine.cleanup()


def machine_memmap_rom_beats_fake_test(tmp_path, caplog):
    data = bytes((i * 3 + 1) & 0xFF for i in range(512))
    rom_file = tmp_path / "test.rom"
    rom_file.write_bytes(data)
    machine = Machine()
    try:
        mm = MemoryMap(machine)
        cfg = ConfigDict(
            {
                "hw_access": "emu",
                "old_dos_guard": False,
                "rom": str(rom_file),
                "rom_fake": True,
            }
        )
        assert mm.parse_config(cfg)
        # a real ROM takes precedence over the synthesized one
        assert mm.get_hw_access().rom == data
        assert any("--rom-fake is ignored" in r.message for r in caplog.records)
    finally:
        machine.cleanup()


def machine_memmap_rom_missing_test(tmp_path):
    machine = Machine()
    try:
        mm = MemoryMap(machine)
        cfg = ConfigDict(
            {
                "hw_access": "emu",
                "old_dos_guard": False,
                "rom": str(tmp_path / "missing.rom"),
            }
        )
        assert not mm.parse_config(cfg)
    finally:
        machine.cleanup()


def machine_memmap_cleanup_stops_free_list_mirror_test():
    machine = Machine()
    mm = MemoryMap(machine)
    cfg = ConfigDict({"hw_access": "ignore", "old_dos_guard": False})
    assert mm.parse_config(cfg)
    alloc = mm.get_alloc()
    mem_obj = alloc.alloc_memory(64)
    # what exec.library's AllocatorMemHeader installs
    calls = []
    alloc.change_callback = lambda: calls.append(1)
    mm.cleanup()
    machine.cleanup()
    # a late free, as by a Pool finalizer, must not reach guest memory
    alloc.free_memory(mem_obj)
    assert calls == []
