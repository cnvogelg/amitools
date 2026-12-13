from amitools.vamos.machine import MemoryMap, Machine, HWAccess
from amitools.vamos.cfgcore import ConfigDict


def machine_memmap_parse_config_test():
    machine = Machine()
    mm = MemoryMap(machine)
    cfg = ConfigDict({"hw_access": "ignore"})
    assert mm.parse_config(cfg)
    assert mm.get_hw_access().mode == HWAccess.MODE_IGNORE
    assert mm.get_alloc()


def machine_memmap_rom_test(tmp_path):
    data = bytes((i * 3 + 1) & 0xFF for i in range(512))
    rom_file = tmp_path / "test.rom"
    rom_file.write_bytes(data)
    machine = Machine()
    try:
        mm = MemoryMap(machine)
        cfg = ConfigDict({"hw_access": "emu", "rom": str(rom_file)})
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
        cfg = ConfigDict({"hw_access": "emu", "rom_fake": True})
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
                "rom": str(tmp_path / "missing.rom"),
            }
        )
        assert not mm.parse_config(cfg)
    finally:
        machine.cleanup()


def machine_memmap_cleanup_stops_free_list_mirror_test():
    machine = Machine()
    mm = MemoryMap(machine)
    cfg = ConfigDict({"hw_access": "ignore"})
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


# --- hi RAM ---


class _FakeMachine:
    """minimal Machine surface used to drive MemoryMap.validate() directly"""

    def __init__(self, cpu_name="68020", ram_total=0x100000, hiram=None):
        self.cpu_name = cpu_name
        self.ram_total = ram_total
        self.hiram = hiram

    def get_cpu_name(self):
        return self.cpu_name

    def get_ram_total(self):
        return self.ram_total

    def has_hiram(self):
        return self.hiram is not None

    def get_hiram_base(self):
        return self.hiram[0] if self.hiram else 0

    def get_hiram_total(self):
        return self.hiram[1] if self.hiram else 0

    def get_label_mgr(self):
        return None

    def get_mem(self):
        return None


def machine_memmap_hiram_regions_test():
    machine = Machine.from_name(
        "68020", 1024, use_labels=True, hiram_size=64, hiram_base=0x40000000
    )
    try:
        mm = MemoryMap(machine)
        cfg = ConfigDict({"hw_access": "ignore"})
        assert mm.parse_config(cfg)
        alloc = mm.get_alloc()
        assert alloc.regions == [
            (0x1000, 1024 * 1024 - 0x1000),
            (0x40000000, 64 * 1024),
        ]
        names = [lbl.name for lbl in machine.get_label_mgr().get_all_labels()]
        assert "hi ram" in names
        # fill low RAM, then the next allocation spills into hi RAM
        low = 1024 * 1024 - 0x1000
        assert alloc.alloc_mem(low) == 0x1000
        assert alloc.alloc_mem(0x1000) == 0x40000000
    finally:
        machine.cleanup()


def machine_memmap_hiram_validate_default_test():
    mm = MemoryMap(_FakeMachine(hiram=(0x40000000, 0x10000)))
    assert mm.validate()
    # exactly 1 GiB at the default base is allowed
    mm = MemoryMap(_FakeMachine(hiram=(0x40000000, 1024 * 1024 * 1024)))
    assert mm.validate()


def machine_memmap_hiram_24bit_test(caplog):
    mm = MemoryMap(_FakeMachine(cpu_name="68000", hiram=(0x40000000, 0x10000)))
    assert not mm.validate()
    assert any("32-bit CPU" in r.message for r in caplog.records)


def machine_memmap_hiram_bad_align_test():
    mm = MemoryMap(_FakeMachine(hiram=(0x40001000, 0x10000)))
    assert not mm.validate()


def machine_memmap_hiram_low_overlap_test():
    mm = MemoryMap(_FakeMachine(ram_total=0x800000, hiram=(0x400000, 0x10000)))
    assert not mm.validate()


def machine_memmap_hiram_hw_range_test(caplog):
    # every fixed hardware window must be rejected
    for base in (0xBF0000, 0xDA0000, 0xDF0000, 0xF80000, 0x10F80000):
        mm = MemoryMap(_FakeMachine(hiram=(base, 0x10000)))
        assert not mm.validate(), hex(base)
    assert any("hardware range" in r.message for r in caplog.records)


def machine_memmap_hiram_size_cap_test():
    # above 1 GiB is rejected, never clamped
    mm = MemoryMap(_FakeMachine(hiram=(0x40000000, 1024 * 1024 * 1024 + 0x10000)))
    assert not mm.validate()
    # a base near the top of the address space caps the size too
    mm = MemoryMap(_FakeMachine(hiram=(0xFFFE0000, 0x40000)))
    assert not mm.validate()


def machine_memmap_hiram_off_test():
    mm = MemoryMap(_FakeMachine())
    assert mm.validate()
