from amitools.binfmt.hunk import hunk, hunk_reader
from amitools.vamos.log import log_segload


class OverlayInfo(object):
    """resources needed by the overlay manager of a loaded overlay binary"""

    def __init__(self, alloc, fobj, table=None, hunk_table=None):
        self.alloc = alloc
        self.fobj = fobj
        self.table = table
        self.hunk_table = hunk_table

    def __str__(self):
        table = self.table.addr if self.table else 0
        hunks = self.hunk_table.addr if self.hunk_table else 0
        return "[Overlay:fh=%08x,table=%08x,hunks=%08x]" % (
            self.fobj.get_b_addr(),
            table,
            hunks,
        )

    @staticmethod
    def has_overlay(bin_img):
        hunk_file = getattr(bin_img, "file_data", None)
        return getattr(hunk_file, "overlay_blk", None) is not None

    @staticmethod
    def create(alloc, file_opener, seglist, ami_file, lock=None):
        """setup the overlay manager data of a loaded seglist.

        The binary is opened again via the file opener, so the overlay
        manager can load overlay nodes on demand.
        Returns an OverlayInfo, or None if this overlay type needs no setup.
        Raises ValueError on setup failure."""
        fobj = file_opener.open(ami_file, lock)
        if fobj is None:
            raise ValueError("can't open overlay binary '%s'" % ami_file)
        table = None
        hunk_table = None
        try:
            # read the overlay metadata from the already opened file
            reader = hunk_reader.HunkReader()
            result = reader.read_file_obj(str(ami_file), fobj)
            if result != hunk.RESULT_OK:
                raise ValueError(
                    "can't read overlay metadata for '%s': %s"
                    % (ami_file, reader.error_string)
                )
            overlay = next(
                (
                    hunk_block
                    for hunk_block in reader.hunks
                    if hunk_block["type"] == hunk.HUNK_OVERLAY
                ),
                None,
            )
            if overlay is None:
                raise ValueError("overlay metadata missing for '%s'" % ami_file)
            ov_data = overlay["ov_data"]
            overlay_file_pos = overlay["hunk_file_offset"] + 8 + len(ov_data)

            # position the overlay file at the first overlay node
            if fobj.seek(overlay_file_pos, 0) < 0:
                raise ValueError(
                    "can't seek overlay binary '%s' to %08x"
                    % (ami_file, overlay_file_pos)
                )

            if not overlay.get("ov_std"):
                log_segload.info(
                    "custom overlay manager in '%s', using standard layout setup",
                    ami_file,
                )

            table = alloc.alloc_memory(len(ov_data) + 4, "LoadSegOverlayTable", False)
            if table is None:
                raise ValueError("can't allocate overlay table")
            segments = seglist.get_all_addrs()
            hunk_table = alloc.alloc_memory(
                len(segments) * 4, "LoadSegOverlayHunkTable", False
            )
            if hunk_table is None:
                raise ValueError("can't allocate overlay hunk table")

            mem = alloc.get_mem()
            mem.w_block(table.addr, ov_data)
            mem.w32(table.addr + len(ov_data), 0)
            for index, segment_addr in enumerate(segments):
                mem.w32(hunk_table.addr + index * 4, (segment_addr - 4) >> 2)

            # fill in the data fields of the overlay manager in the first segment
            manager_addr = segments[0]
            mem.w32(manager_addr + 8, fobj.get_b_addr())
            mem.w32(manager_addr + 12, table.addr)
            mem.w32(manager_addr + 16, hunk_table.addr >> 2)
            return OverlayInfo(alloc, fobj, table, hunk_table)
        except Exception:
            if hunk_table is not None:
                alloc.free_memory(hunk_table)
            if table is not None:
                alloc.free_memory(table)
            fobj.close()
            raise

    def free(self):
        if self.fobj is not None:
            self.fobj.close()
            self.fobj = None
        if self.table:
            self.alloc.free_memory(self.table)
            self.table = None
        if self.hunk_table:
            self.alloc.free_memory(self.hunk_table)
            self.hunk_table = None
