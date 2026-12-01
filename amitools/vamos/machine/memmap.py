from .hwaccess import HWAccess
from amitools.vamos.log import log_mem_map
from amitools.vamos.label import LabelRange
from amitools.vamos.mem import MemoryAlloc


class MemoryMap(object):
    def __init__(self, machine):
        self.machine = machine
        self.label_mgr = machine.get_label_mgr()
        self.addr_24_bit = machine.get_cpu_name() == "68000"
        self.ram_total = machine.get_ram_total()
        # options
        self.hw_access = None
        self.dos_guard_base = 0xFF01DD05
        # init
        self._init_base_labels()
        # alloc
        self.alloc = None

    def _init_base_labels(self):
        if self.label_mgr:
            # vbr
            label = LabelRange("vbr", 0, 0x400)
            self.label_mgr.add_label(label)
            # shutdown range
            label = LabelRange("machine", 0x400, 0x800)
            self.label_mgr.add_label(label)

    def parse_config(self, cfg):
        if not cfg:
            return self.validate()
        # setup hw access (optionally with a real or fake Kickstart ROM)
        hw_mode = cfg.hw_access
        rom = getattr(cfg, "rom", None)
        rom_fake = getattr(cfg, "rom_fake", False)
        if not self.setup_hw_access(hw_mode, rom, rom_fake):
            return False
        # old dos guard
        odg = cfg.old_dos_guard
        if odg:
            self.setup_old_dos_guard()
        if not self.validate():
            return False
        self.setup_ram_allocator()
        return True

    def validate(self):
        # too much ram for 24 bit machine
        if self.addr_24_bit and self.ram_total >= 0x1000000:
            log_mem_map.error("Too much RAM allocated for 24 Bit addr bus of machine!")
            return False
        # too much ram if hw access is enabled
        if self.hw_access and self.ram_total >= 0xBF0000:
            log_mem_map.error("Too much RAM allocated with hw access enabled!")
            return False
        # ok!
        log_mem_map.info("dos guard base: @%08x", self.dos_guard_base)
        return True

    def cleanup(self):
        if self.alloc:
            # exec.library mirrors the free list into guest memory until its
            # finish_lib() runs. An embedder that never expunges exec leaves
            # that hook set, and memory freed after the machine is gone (by a
            # Pool finalizer, for one) would then write into freed memory.
            self.alloc.change_callback = None
            self.alloc.dump_orphans()

    def setup_hw_access(self, mode_str, rom_path=None, rom_fake=False):
        rom = None
        if rom_path:
            if rom_fake:
                log_mem_map.warning("--rom-fake is ignored because --rom is set")
            rom = self._load_rom(rom_path)
            if rom is None:
                return False
        elif rom_fake:
            rom = self._make_fake_rom()
        self.hw_access = HWAccess.from_mode_str(self.machine, mode_str, rom)
        if rom is not None and self.hw_access is None:
            log_mem_map.warning(
                "--rom/--rom-fake is ignored with hw access mode 'disable'"
            )
        log_mem_map.info("setup hw access: %s", mode_str)
        return True

    def _make_fake_rom(self):
        """synthesize a Kickstart ROM carrying only version information"""
        from amitools.rom.kickrom import create_fake_rom

        data = create_fake_rom()
        log_mem_map.info("created fake ROM: %d bytes", len(data))
        return data

    def _load_rom(self, rom_path):
        """read a Kickstart ROM image and return its bytes or None on error"""
        from amitools.rom.kickrom import KickRomAccess, Loader

        try:
            data = Loader.load(rom_path)
        except (IOError, OSError, ValueError) as e:
            log_mem_map.error("can't load ROM '%s': %s", rom_path, e)
            return None
        if not data:
            log_mem_map.error("empty ROM image: '%s'", rom_path)
            return None
        access = KickRomAccess(data)
        if not access.is_kick_rom():
            log_mem_map.warning(
                "ROM '%s' is not a recognized Kickstart image: %s",
                rom_path,
                access.detect_kick_rom(),
            )
        log_mem_map.info("loaded ROM '%s': %d bytes", rom_path, len(data))
        return data

    def setup_old_dos_guard(self):
        # create a guard memory for tracking invalid old dos access
        raw_mem = self.machine.get_mem()
        self.dos_guard_base = raw_mem.reserve_special_range()
        if self.label_mgr:
            label = LabelRange("old_dos guard", self.dos_guard_base, 0x10000)
            self.label_mgr.add_label(label)
            log_mem_map.info(label)

    def setup_ram_allocator(self):
        mem = self.machine.get_mem()
        mem_begin = 0x1000
        mem_size = self.ram_total - mem_begin
        log_mem_map.info("setup ram allocator: @%06x +%06x", mem_begin, mem_size)
        self.alloc = MemoryAlloc(mem, mem_begin, mem_size, self.label_mgr, alignment=8)

    def get_old_dos_guard_base(self):
        return self.dos_guard_base

    def get_hw_access(self):
        return self.hw_access

    def get_alloc(self):
        return self.alloc
