import fnmatch
import struct

from . import kickrom
from . import remusfile
import amitools.util.data_dir as DataDir
from amitools.binfmt.bin_image import (
    BinImage,
    Segment,
    Relocations,
    Reloc,
    BIN_IMAGE_RELOC_BCPL32,
    BIN_IMAGE_TYPE_HUNK,
    SEGMENT_TYPE_CODE,
)


class RomSplitter:
    def __init__(self, split_data_path=None):
        # get data file path
        if split_data_path is None:
            split_data_path = DataDir.ensure_data_sub_dir("splitdata")
        # setup remus file set
        self.rfs = remusfile.RemusFileSet()
        self.rfs.load(split_data_path)
        # state
        self.chk_sum = None
        self.rom_data = None
        self.remus_rom = None

    def list_roms(self, out, query=None, show_entries=False):
        roms = self.rfs.get_roms()
        for rom in roms:
            if query is None or fnmatch.fnmatch(rom.name, query):
                self.remus_rom = rom
                self.print_rom(out, show_entries)

    def find_rom(self, rom_path, rom_key_file=None):
        """load ROM and try to find a matching dat file.
        Returns True if ROM was matched"""
        self.rom_data = kickrom.Loader.load(rom_path, rom_key_file)
        # get check sum
        kh = kickrom.KickRomAccess(self.rom_data)
        if kh.is_kick_rom():
            self.chk_sum = kh.read_check_sum()
        else:
            self.chk_sum = kh.calc_check_sum()
        # search rom in Remus data base
        self.remus_rom = self.rfs.find_rom(self.rom_data, self.chk_sum)
        return self.remus_rom

    def print_rom(self, out, show_entries=False):
        rom = self.remus_rom
        out(
            "rom @%08x  +%08x  sum=%08x@%08x  %s"
            % (rom.base_addr, rom.size, rom.chk_sum, rom.sum_off, rom.name)
        )
        if show_entries:
            for module in rom.modules:
                self.print_entry(out, module)

    def print_entry(self, out, entry):
        out(
            "    @%08x  +%08x  =%08x  (r:%5d,f:%2d,p:%2d)  sum=%08x  %s"
            % (
                entry.offset,
                entry.size,
                entry.offset + entry.size,
                len(entry.extra.relocs),
                len(entry.extra.fixes),
                len(entry.extra.patches),
                entry.extra.chk_sum,
                entry.name,
            )
        )

    def print_entries(self, out, entries):
        for e in entries:
            self.print_entry(out, e)

    def get_all_entries(self):
        return self.remus_rom.modules

    def query_entries(self, query_str):
        res = []
        for e in self.remus_rom.modules:
            if fnmatch.fnmatch(e.name, query_str):
                res.append(e)
        return res

    def extract_entry(self, entry, fixes=True, patches=False):
        """return data, relocs, brelocs"""
        data = self.rom_data[entry.offset : entry.offset + entry.size]
        extra = entry.extra
        relocs = extra.relocs
        brelocs = extra.brelocs
        entry_addr = self.remus_rom.base_addr + entry.offset
        data = self._clean_relocs(data, relocs, entry_addr)
        data = self._clean_bcpl_relocs(data, brelocs, entry_addr)
        if fixes and len(extra.fixes) > 0:
            self._apply_patches(data, extra.fixes)
        if patches and len(extra.patches) > 0:
            self._apply_patches(data, extra.patches)
        return data, relocs, brelocs

    def _apply_patches(self, data, patches):
        for off, val in patches:
            struct.pack_into(">I", data, off, val)

    def _clean_relocs(self, data, relocs, base_addr):
        if type(data) is not bytearray:
            data = bytearray(data)
        for off in relocs:
            addr = struct.unpack_from(">I", data, off)[0]
            if addr < base_addr:
                raise ValueError(
                    "Invalid relocatable address: %08x base=%08x" % (addr, base_addr)
                )
            addr -= base_addr
            struct.pack_into(">I", data, off, addr)
        return data

    def _clean_bcpl_relocs(self, data, brelocs, base_addr):
        """clean old-style BCPL relocs.

        The stored value is a word address (absolute_address >> 2), so the
        module's word base address has to be subtracted to get a relocatable
        value.
        """
        if type(data) is not bytearray:
            data = bytearray(data)
        base_word = base_addr >> 2
        for off in brelocs:
            val = struct.unpack_from(">I", data, off)[0]
            if val < base_word:
                raise ValueError(
                    "Invalid BCPL relocatable address: %08x base_word=%08x"
                    % (val, base_word)
                )
            val -= base_word
            struct.pack_into(">I", data, off, val)
        return data

    def extract_bin_img(self, entry, fixes=True, patches=False):
        data, relocs, brelocs = self.extract_entry(entry, fixes, patches)
        # create a bin image
        bi = BinImage(BIN_IMAGE_TYPE_HUNK)
        seg = Segment(SEGMENT_TYPE_CODE, len(data), data)
        bi.add_segment(seg)
        # create reloc for target segment
        if relocs or brelocs:
            rl = Relocations(seg)
            # add offsets
            for o in relocs:
                r = Reloc(o)
                rl.add_reloc(r)
            # add BCPL relocs
            for o in brelocs:
                r = Reloc(o, BIN_IMAGE_RELOC_BCPL32)
                rl.add_reloc(r)
            seg.add_reloc(seg, rl)
        # return final binary image
        return bi

    def get_footer_word(self):
        """Return the ROM-specific word at size-0x10 of a 256 KiB ROM.

        For 256 KiB ROMs the footer signature starts at size-0x0e, so the word
        at size-0x10 is not part of the standard footer. It is ROM-specific
        (0xffc0 in Kickstart 34.5, 0x0000 in older 1.x ROMs) and cannot be
        derived from the modules, so it is recorded to allow a byte-exact
        rebuild. Returns None for other ROM sizes.
        """
        if self.remus_rom is None or self.rom_data is None:
            return None
        if self.remus_rom.size != 256 * 1024:
            return None
        off = self.remus_rom.size - 0x10
        return struct.unpack_from(">H", self.rom_data, off)[0]

    def write_index_file(self, idx_path):
        with open(idx_path, "w") as fh:
            word = self.get_footer_word()
            if word is not None:
                fh.write("# amitools: footer_word=%04x\n" % word)
            for e in self.remus_rom.modules:
                fh.write(e.name + "\n")
