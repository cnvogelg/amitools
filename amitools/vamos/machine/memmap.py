from .hwaccess import HWAccess
from amitools.vamos.log import log_mem_map
from amitools.vamos.label import LabelRange
from amitools.vamos.mem import MemoryAlloc


class MemoryMap(object):
    # fixed hardware register/ROM windows as (addr, size) in 64-KiB pages.
    # hi RAM must stay clear of all of them (see HWAccess).
    HW_RANGES = (
        (0xBF0000, 0x10000),  # CIA
        (0xDA0000, 0x50000),  # motherboard probe windows
        (0xDF0000, 0x10000),  # custom chips
        (0xF80000, 0x80000),  # Kickstart ROM window
        (0x10F80000, 0x80000),  # absent-ROM alias (32-bit CPUs)
    )
    # machine68k's Python-side ceiling for the himem block (1 GiB)
    HIRAM_MAX_KIB = 1024 * 1024
    HIRAM_ALIGN = 0x10000

    def __init__(self, machine):
        self.machine = machine
        self.label_mgr = machine.get_label_mgr()
        self.addr_24_bit = machine.get_cpu_name() == "68000"
        self.ram_total = machine.get_ram_total()
        # options
        self.hw_access = None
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
            # optional 32-bit hi RAM block
            if self.machine.has_hiram():
                label = LabelRange(
                    "hi ram",
                    self.machine.get_hiram_base(),
                    self.machine.get_hiram_total(),
                )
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
        # optional hi RAM block
        if not self._validate_hiram():
            return False
        # ok!
        return True

    def _validate_hiram(self):
        """check the optional 32-bit hi RAM block; all errors are config errors"""
        if not self.machine.has_hiram():
            return True
        base = self.machine.get_hiram_base()
        size = self.machine.get_hiram_total()
        # a 24-bit CPU cannot reach the block
        if self.addr_24_bit:
            log_mem_map.error("hi RAM requires a 32-bit CPU (68020 or later)!")
            return False
        # machine68k requires a 64-KiB aligned base
        if base & (self.HIRAM_ALIGN - 1):
            log_mem_map.error("hi RAM base 0x%08x is not 64 KiB aligned!", base)
            return False
        # must not overlap the low RAM region
        if base < self.ram_total:
            log_mem_map.error(
                "hi RAM base 0x%08x overlaps low RAM (0x000000-0x%06x)!",
                base,
                self.ram_total,
            )
            return False
        end = base + size
        # must not overlap a fixed hardware range
        for hw_addr, hw_size in self.HW_RANGES:
            if base < hw_addr + hw_size and hw_addr < end:
                log_mem_map.error(
                    "hi RAM 0x%08x+0x%x overlaps hardware range 0x%08x+0x%x!",
                    base,
                    size,
                    hw_addr,
                    hw_size,
                )
                return False
        # enforce the safe ceiling: 1 GiB, the 32-bit space and the gap to the
        # next fixed hardware range above the base (reject, never clamp)
        ceiling = self.HIRAM_MAX_KIB * 1024
        ceiling = min(ceiling, 0x100000000 - base)
        for hw_addr, _hw_size in self.HW_RANGES:
            if hw_addr >= base:
                ceiling = min(ceiling, hw_addr - base)
        if size > ceiling:
            log_mem_map.error(
                "hi RAM size 0x%x at base 0x%08x exceeds the safe maximum 0x%x!",
                size,
                base,
                ceiling,
            )
            return False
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

    def setup_ram_allocator(self):
        mem = self.machine.get_mem()
        mem_begin = 0x1000
        regions = [(mem_begin, self.ram_total - mem_begin)]
        if self.machine.has_hiram():
            regions.append(
                (self.machine.get_hiram_base(), self.machine.get_hiram_total())
            )
        total = sum(size for _, size in regions)
        log_mem_map.info(
            "setup ram allocator: %d region(s) @%06x +%06x",
            len(regions),
            mem_begin,
            total,
        )
        self.alloc = MemoryAlloc(
            mem, regions=regions, label_mgr=self.label_mgr, alignment=8
        )

    def get_hw_access(self):
        return self.hw_access

    def get_alloc(self):
        return self.alloc
