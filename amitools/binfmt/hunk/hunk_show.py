from . import hunk
from . import hunk_disassembler
from ...util.hex_dump import print_hex


class HunkShow:
    def __init__(
        self,
        hunk_file,
        show_relocs=False,
        show_debug=False,
        disassemble=False,
        disassemble_start=0,
        hexdump=False,
        brief=False,
        cpu="68000",
    ):
        self.hunk_file = hunk_file

        # clone file refs
        self.header = hunk_file.header
        self.segments = hunk_file.segments
        self.overlay = hunk_file.overlay
        self.overlay_headers = hunk_file.overlay_headers
        self.overlay_segments = hunk_file.overlay_segments
        self.libs = hunk_file.libs
        self.units = hunk_file.units

        self.show_relocs = show_relocs
        self.show_debug = show_debug
        self.disassemble = disassemble
        self.disassemble_start = disassemble_start
        self.cpu = cpu
        self.hexdump = hexdump
        self.brief = brief

    def show_segments(self):
        hunk_type = self.hunk_file.type
        if hunk_type == hunk.TYPE_LOADSEG:
            self.show_loadseg_segments()
        elif hunk_type == hunk.TYPE_UNIT:
            self.show_unit_segments()
        elif hunk_type == hunk.TYPE_LIB:
            self.show_lib_segments()

    def show_lib_segments(self):
        for lib in self.libs:
            print("Library #%d" % lib["lib_no"])
            for unit in lib["units"]:
                self.print_unit(unit["unit_no"], unit["name"])
                for segment in unit["segments"]:
                    self.show_segment(segment, unit["segments"])

    def show_unit_segments(self):
        for unit in self.units:
            self.print_unit(unit["unit_no"], unit["name"])
            for segment in unit["segments"]:
                self.show_segment(segment, unit["segments"])

    def show_loadseg_segments(self):
        # header + segments
        if not self.brief:
            self.print_header(self.header)
        for segment in self.segments:
            self.show_segment(segment, self.segments)

        # overlay
        if self.overlay is not None:
            self.show_overlay_info()
            num_ov = len(self.overlay_headers)
            for o in range(num_ov):
                print("Overlay node #%d" % o)
                if not self.brief:
                    self.print_header(self.overlay_headers[o])
                for segment in self.overlay_segments[o]:
                    self.show_segment(segment, self.overlay_segments[o])

    def show_overlay_info(self):
        overlay_type = "standard" if self.overlay.get("ov_std") else "custom"
        size = (self.overlay.get("ov_size", 0) + 1) * 4
        print("Overlay: %s manager, table size=%d bytes" % (overlay_type, size))

        table = self.overlay.get("ov_table")
        if table is None:
            print("\tOverlay table format is manager-specific")
            return

        if "tree_size" in table:
            print(
                "\tOverlay table: tree size=%d, references=%d"
                % (table["tree_size"], len(table["references"]))
            )
            for slot, value in enumerate(table["tree_slots"]):
                is_terminator = slot == len(table["tree_slots"]) - 1
                label = "terminator" if is_terminator else "tree pointer #%d" % slot
                print("\t\t%-18s %08x" % (label, value))
            if not self.overlay.get("ov_std"):
                print("\t\tReference records decoded by their 8-longword layout")
        for ref_no, ref in enumerate(table["references"]):
            print(
                "\tReference #%d: file offset=%08x, reserved=%08x/%08x, "
                "level=%d, ordinate=%d, initial hunk=%d, symbol hunk=%d, "
                "symbol offset=%08x"
                % (
                    ref_no,
                    ref["file_position"],
                    ref["reserved"][0],
                    ref["reserved"][1],
                    ref["level"],
                    ref["ordinate"],
                    ref["initial_hunk"],
                    ref["symbol_hunk"],
                    ref["symbol_offset"],
                )
            )
        if "error" in table:
            print("\tOverlay table parse warning: %s" % table["error"])

    def show_segment(self, hunk_block, seg_list):
        main = hunk_block[0]

        # unit hunks are named
        name = ""
        if "name" in hunk_block[0]:
            name = "'%s'" % main["name"]

        type_name = main["type_name"].replace("HUNK_", "")
        size = main["size"]
        hunk_no = main["hunk_no"]
        if "data_file_offset" in main:
            data_file_offset = main["data_file_offset"]
        else:
            data_file_offset = None
        hunk_file_offset = main["hunk_file_offset"]
        if "alloc_size" in main:
            alloc_size = main["alloc_size"]
        else:
            alloc_size = None

        if "alloc_type" in main:
            alloc_type = main["alloc_type"]
        else:
            alloc_type = None

        self.print_segment_header(
            hunk_no,
            type_name,
            size,
            name,
            data_file_offset,
            hunk_file_offset,
            alloc_size,
            alloc_type,
        )
        if self.hexdump and "data" in main:
            print_hex(main["data"], indent=8)

        for extra in hunk_block[1:]:
            self.show_extra_hunk(extra)

        # index hunk info is embedded if its in a lib
        if "index_hunk" in main:
            self.show_index_info(main["index_hunk"])

        if (
            main["type"] == hunk.HUNK_CODE
            and self.disassemble
            and len(main["data"]) > 0
        ):
            disas = hunk_disassembler.HunkDisassembler(cpu=self.cpu)
            print()
            disas.show_disassembly(hunk_block, seg_list, self.disassemble_start)
            print()

    def show_index_info(self, info):
        # references from index
        if "refs" in info:
            self.print_extra("refs", "#%d" % len(info["refs"]))
            if not self.brief:
                for ref in info["refs"]:
                    self.print_symbol(-1, ref["name"], "(%d bits)" % ref["bits"])
        # defines from index
        if "defs" in info:
            self.print_extra("defs", "#%d" % len(info["defs"]))
            if not self.brief:
                for d in info["defs"]:
                    self.print_symbol(d["value"], d["name"], "(type %d)" % d["type"])

    def show_extra_hunk(self, hunk_block):
        hunk_type = hunk_block["type"]
        if hunk_type in hunk.reloc_hunks:
            type_name = hunk_block["type_name"].replace("HUNK_", "").lower()
            self.print_extra("reloc", "%s #%d" % (type_name, len(hunk_block["reloc"])))
            if not self.brief:
                self.show_reloc_hunk(hunk_block)

        elif hunk_type == hunk.HUNK_DEBUG:
            self.print_extra(
                "debug",
                "%s  offset=%08x"
                % (hunk_block["debug_type"], hunk_block["debug_offset"]),
            )
            if not self.brief:
                self.show_debug_hunk(hunk_block)

        elif hunk_type == hunk.HUNK_SYMBOL:
            self.print_extra("symbol", "#%d" % (len(hunk_block["symbols"])))
            if not self.brief:
                self.show_symbol_hunk(hunk_block)

        elif hunk_type == hunk.HUNK_EXT:
            self.print_extra(
                "ext",
                "def #%d  ref #%d  common #%d"
                % (
                    len(hunk_block["ext_def"]),
                    len(hunk_block["ext_ref"]),
                    len(hunk_block["ext_common"]),
                ),
            )
            if not self.brief:
                self.show_ext_hunk(hunk_block)

        else:
            self.print_extra("extra", "%s" % hunk_block["type_name"])

    def show_reloc_hunk(self, hunk_block):
        reloc = hunk_block["reloc"]
        for hunk_num in reloc:
            offsets = reloc[hunk_num]
            if self.show_relocs:
                for offset in offsets:
                    self.print_symbol(offset, "Segment #%d" % hunk_num, "")
            else:
                self.print_extra_sub(
                    "To Segment #%d: %4d entries" % (hunk_num, len(offsets))
                )

    def show_debug_hunk(self, hunk_block):
        debug_type = hunk_block["debug_type"]
        if debug_type == "LINE":
            self.print_extra_sub("line for '%s'" % hunk_block["src_file"])
            if self.show_debug:
                for src_off in hunk_block["src_map"]:
                    addr = src_off[1]
                    line = src_off[0]
                    self.print_symbol(addr, "line %d" % line, "")
        else:
            if self.show_debug:
                print_hex(hunk_block["data"], indent=8)

    def show_symbol_hunk(self, hunk_block):
        for symbol in hunk_block["symbols"]:
            self.print_symbol(symbol[1], symbol[0], "")

    def show_ext_hunk(self, hunk_block):
        # definition
        for ext in hunk_block["ext_def"]:
            tname = ext["type_name"].replace("EXT_", "").lower()
            self.print_symbol(ext["def"], ext["name"], tname)
        # references
        for ext in hunk_block["ext_ref"]:
            refs = ext["refs"]
            tname = ext["type_name"].replace("EXT_", "").lower()
            for ref in refs:
                self.print_symbol(ref, ext["name"], tname)

        # common_base
        for ext in hunk_block["ext_common"]:
            tname = ext["type_name"].replace("EXT_", "").lower()
            self.print_symbol(ext["common_size"], ext["name"], tname)

    # ----- printing -----

    def print_header(self, hdr):
        print(
            "\t      header (segments: first=%d, last=%d, table size=%d)"
            % (hdr["first_hunk"], hdr["last_hunk"], hdr["table_size"])
        )

    def print_extra(self, type_name, info):
        print("\t\t%8s  %s" % (type_name, info))

    def print_extra_sub(self, text):
        print("\t\t\t%s" % text)

    def print_segment_header(
        self,
        hunk_no,
        type_name,
        size,
        name,
        data_file_offset,
        hunk_file_offset,
        alloc_size,
        alloc_type,
    ):
        extra = ""
        if alloc_size is not None:
            if alloc_type:
                extra += "alloc size (%s) %08x " % (alloc_type, alloc_size)
            else:
                extra += "alloc size %08x  " % alloc_size
        extra += "file header @%08x" % hunk_file_offset
        if data_file_offset is not None:
            extra += "  data @%08x" % data_file_offset
        print(
            "\t#%03d  %-5s  size %08x  %s  %s" % (hunk_no, type_name, size, extra, name)
        )

    def print_symbol(self, addr, name, extra):
        if addr == -1:
            a = "xxxxxxxx"
        else:
            a = "%08x" % addr
        print("\t\t\t%s  %-32s  %s" % (a, name, extra))

    def print_unit(self, no, name):
        print("  #%03d  UNIT  %s" % (no, name))
