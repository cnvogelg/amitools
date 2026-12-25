"""One ISO9660 directory record (a directory entry) and its System Use Area."""

import calendar
import struct

from . import rockridge


def _read_both16(data, off):
    return struct.unpack_from("<H", data, off)[0]


def _read_both32(data, off):
    return struct.unpack_from("<I", data, off)[0]


class ISO9660Record:
    """a single ISO9660 directory record

    The record holds the fixed directory-entry fields plus the raw System Use
    Area. :meth:`parse_rr` decodes the Rock Ridge / Amiga entries in that area.
    """

    # file-flag bits
    FLAG_HIDDEN = 0x01
    FLAG_DIR = 0x02
    FLAG_ASSOCIATED = 0x04
    FLAG_MULTI_EXTENT = 0x80

    def __init__(self, data):
        self.rec_len = data[0]
        self.ext_attr_len = data[1]
        self.extent = _read_both32(data, 2)
        self.size = _read_both32(data, 10)
        self.recording_date = bytes(data[18:25])
        self.flags = data[25]
        self.file_unit_size = data[26]
        self.interleave_gap = data[27]
        self.volume_seq = _read_both16(data, 28)
        fi_len = data[32]
        self.identifier = bytes(data[33 : 33 + fi_len])
        su_off = 33 + fi_len
        # the System Use Area is padded to an even offset
        if fi_len % 2 == 0:
            su_off += 1
        self.system_use = bytes(data[su_off : self.rec_len])
        self.rr = None

    def __repr__(self):
        return "<ISO9660Record '%s' ext=%d size=%d flags=%02x>" % (
            self.get_name(),
            self.extent,
            self.size,
            self.flags,
        )

    def parse_rr(self, skip=0, read_area=None):
        """decode the System Use Area (Rock Ridge + Amiga ``AS``)"""
        self.rr = rockridge.parse_system_use(
            self.system_use, skip=skip, read_area=read_area
        )
        return self.rr

    # ----- identity -----

    def is_special(self):
        """the ``.`` (0x00) and ``..`` (0x01) self/parent records"""
        return self.identifier in (b"\x00", b"\x01")

    def is_dir(self):
        return bool(self.flags & self.FLAG_DIR)

    def is_hidden(self):
        return bool(self.flags & self.FLAG_HIDDEN)

    def is_associated(self):
        return bool(self.flags & self.FLAG_ASSOCIATED)

    def is_multi_extent(self):
        return bool(self.flags & self.FLAG_MULTI_EXTENT)

    def is_relocated(self):
        """a Rock Ridge ``RE`` record: a placeholder for a relocated directory"""
        return self.rr is not None and self.rr.relocated

    def get_extent(self):
        """the block the record's data starts at (after a Rock Ridge ``CL``)"""
        if self.rr is not None and self.rr.child_link is not None:
            return self.rr.child_link
        return self.extent

    def get_size(self):
        # a Rock Ridge sparse file (``SF``) is reported as empty, as in cdfs
        if self.rr is not None and self.rr.sparse:
            return 0
        return self.size

    def get_name(self):
        """the entry name: the Rock Ridge ``NM`` name, else the ISO name

        A ``;version`` suffix is stripped at the first ``;`` (the "goddam VMS
        guys" rule every CDFS uses).
        """
        if self.rr is not None and self.rr.name is not None:
            return self.rr.name
        if self.identifier == b"\x00":
            return "."
        if self.identifier == b"\x01":
            return ".."
        name = self.identifier.split(b";", 1)[0]
        return name.decode("latin-1")

    # ----- metadata -----

    def get_protect(self):
        """the AmigaDOS protection mask (Amiga ``AS`` > Rock Ridge ``PX``)"""
        if self.rr is not None:
            prot = self.rr.get_protect()
            if prot is not None:
                return prot
        return rockridge.DEFAULT_PROTECT

    def get_comment(self):
        if self.rr is not None and self.rr.amiga_comment is not None:
            return self.rr.amiga_comment
        return ""

    def get_owner(self):
        """the Rock Ridge ``PX`` owner as ``(uid, gid)`` (0/0 when absent)"""
        if self.rr is not None and self.rr.uid is not None:
            return self.rr.uid, self.rr.gid
        return 0, 0

    def get_date(self):
        """the recording time as seconds since the Unix epoch (0 if invalid)"""
        d = self.recording_date
        if len(d) < 7:
            return 0
        year = d[0] + 1900
        month, day = d[1], d[2]
        hour, minute, second = d[3], d[4], d[5]
        if not (1 <= month <= 12 and 1 <= day <= 31):
            return 0
        try:
            secs = calendar.timegm((year, month, day, hour, minute, second, 0, 0, 0))
        except (ValueError, OverflowError):
            return 0
        # the last byte is the GMT offset in 15-minute units (signed)
        offset = d[6]
        if offset > 127:
            offset -= 256
        return secs - offset * 900
