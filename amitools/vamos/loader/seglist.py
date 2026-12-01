from amitools.vamos.label import LabelRange, LabelSegment


def _s32(val):
    """interpret a 32-bit value as signed"""
    if val & 0x80000000:
        return val - 0x100000000
    return val


class BcplTable(object):
    """The decoded BCPL Global Vector init table of one segment.

    ``gv_size`` is the slot count stored in the table (a validity marker; the
    public GV has ``GV_SLOTS`` positive slots) and ``entries`` is the list of
    ``(gv_index, func_addr)`` pairs the runtime binder installs.  The table
    layout is described in ``vibe/OLD_DOS.md`` (step 3) and RKRM DOS §11.5.4.
    """

    def __init__(self, gv_size, entries):
        self.gv_size = gv_size
        self.entries = entries

    def __repr__(self):
        return "[BcplTable:gv_size=%d,entries=%r]" % (self.gv_size, self.entries)


def decode_bcpl_table(mem, addr, size):
    """Decode the BCPL Global Vector init table of one segment.

    ``addr``/``size`` describe the segment's hunk data.  A BCPL segment stores
    the table at the end of its data::

        addr + (off-1)*4   long   GV size
        addr + (off-2)*4   long   function offset  \\
        addr + (off-3)*4   long   GV index          | repeated pairs
        ...
        addr + (off-N)*4   long   0 (terminator)

    where ``off`` is the first longword of the data (a longword offset).  Return
    a :class:`BcplTable`, or ``None`` when the segment does not look like BCPL:
    a C/assembler segment has ``off == 0`` (the C shells) or an implausible
    offset (an instruction, far larger than the segment).
    """
    if size < 16:
        return None
    off = mem.r32(addr)
    # the offset must address a table inside the segment; the smallest possible
    # table is the size longword plus one (func, index) pair plus a terminator
    if off < 4 or off * 4 > size:
        return None
    gv_size = mem.r32(addr + (off - 1) * 4)
    if gv_size == 0:
        return None
    entries = []
    pos = off - 2
    while True:
        if pos < 0:
            # walked past the start of the data without finding a terminator
            return None
        func_off = mem.r32(addr + pos * 4)
        if func_off == 0:
            break
        if pos < 1:
            return None
        if func_off >= size:
            return None
        index = _s32(mem.r32(addr + (pos - 1) * 4))
        if index == 0:
            return None
        entries.append((index, addr + func_off))
        pos -= 2
    return BcplTable(gv_size, entries)


class Segment:
    def __init__(self, seg_list):
        self.seg_list = seg_list
        self.addr = seg_list.addr + 4
        self.size = seg_list.get_size() - 8

    def __repr__(self):
        return "[Segment:addr=%06x,size=%06x]" % (self.addr, self.size)

    def get_addr(self):
        return self.addr

    def get_size(self):
        return self.size

    def get_end(self):
        return self.addr + self.size

    def get_next(self):
        baddr = self.seg_list.get_next_baddr()
        if baddr != 0:
            seg_list = SegList(self.seg_list.alloc, baddr)
            return Segment(seg_list)

    def get_bcpl_table(self):
        """decode this segment's BCPL GV init table, or return ``None``"""
        return decode_bcpl_table(self.seg_list.mem, self.addr, self.size)

    def is_bcpl(self):
        """does this segment look like a BCPL program?"""
        return self.get_bcpl_table() is not None


class SegmentIter:
    def __init__(self, seg):
        self.seg = seg

    def __iter__(self):
        return self

    def __next__(self):
        seg = self.seg
        if seg is None:
            raise StopIteration
        self.seg = self.seg.get_next()
        return seg


class SegList:
    def __init__(self, alloc, baddr):
        self.alloc = alloc
        self.mem = alloc.get_mem()
        self.baddr = baddr
        self.addr = baddr << 2

    def __repr__(self):
        return "[SegList:baddr=%06x,addr=%06x,size=%06x]" % (
            self.baddr,
            self.addr,
            self.get_size(),
        )

    def __iter__(self):
        return SegmentIter(self.get_segment())

    def get_baddr(self):
        return self.baddr

    def get_size(self):
        return self.mem.r32(self.addr - 4)

    def get_next_baddr(self):
        return self.mem.r32(self.addr)

    def get_segment(self):
        return Segment(self)

    def get_start_pc(self):
        return self.addr + 4

    def is_bcpl(self):
        """does any segment of this seglist look like a BCPL program?

        A BCPL ``C:`` command is a two-segment seglist whose first segment is
        the shared BCPL runtime (not BCPL itself); the program segment carries
        the ``GV[1]`` entry, so it is enough for one segment to match.
        """
        for seg in self:
            if seg.is_bcpl():
                return True
        return False

    def get_all_segments(self):
        res = []
        seg = self.get_segment()
        while seg:
            res.append(seg)
            seg = seg.get_next()
        return res

    def get_all_addrs(self):
        res = []
        seg = self.get_segment()
        while seg:
            res.append(seg.get_addr())
            seg = seg.get_next()
        return res

    def get_all_sizes(self):
        res = []
        seg = self.get_segment()
        while seg:
            res.append(seg.get_size())
            seg = seg.get_next()
        return res

    @staticmethod
    def alloc(alloc, sizes, labels=None, bin_img_segs=None):
        mem = alloc.get_mem()
        last_addr = 0
        first_addr = 0
        for i in range(len(sizes)):
            size = sizes[i]
            size = (size + 3) & ~3
            seg_size = size + 8  # add next segment pointer and size field

            # alloc mem
            seg_mem = alloc.alloc_memory(seg_size)
            seg_addr = seg_mem.addr

            # create label
            if alloc.label_mgr and labels:
                name = labels[i]
                # add a segment label if bin img segment available
                if bin_img_segs:
                    bin_img_seg = bin_img_segs[i]
                    label = LabelSegment(name, seg_addr, seg_size, bin_img_seg)
                else:
                    label = LabelRange(name, seg_addr, seg_size)
                seg_mem.label = label
                alloc.label_mgr.add_label(label)

            # store size
            mem.w32(seg_addr, seg_size)
            # link last to me
            if last_addr != 0:
                mem.w32(last_addr + 4, (seg_addr + 4) >> 2)
            last_addr = seg_addr
            if i == 0:
                first_addr = seg_addr

        # terminate link
        mem.w32(seg_addr + 4, 0)

        # seglist start baddr
        baddr = (first_addr + 4) >> 2
        return SegList(alloc, baddr)

    def free(self):
        addr = self.addr
        while addr != 0:
            next_baddr = self.mem.r32(addr)
            mem_addr = addr - 4
            mem_obj = self.alloc.get_memory(mem_addr)
            assert mem_obj
            self.alloc.free_memory(mem_obj)
            addr = next_baddr << 2
