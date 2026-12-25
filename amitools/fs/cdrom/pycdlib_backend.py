"""Optional ``pycdlib`` backend for the CD-ROM reader.

The built-in :mod:`~amitools.fs.cdrom.iso9660_volume` reader is the default and
has no dependency. This module is the alternative backend selected with
``?backend=pycdlib``; it uses the third-party ``pycdlib`` package when it is
installed (``amitools[cdrom]`` or ``pip install pycdlib``). It is never a hard
dependency: importing it without ``pycdlib`` raises a clear error.

``pycdlib`` does not know the Amiga ``AS`` System Use entry, and it aborts on a
SUSP entry it cannot parse. It also decides whether a record has Rock Ridge from
the signature of the *first* entry in the System Use Area, so a record whose
area starts with ``AS`` would silently lose its Rock Ridge attributes. Two small
wrappers installed once (see :func:`_install_shim`) fix both without changing
pycdlib: the unknown entries are stripped before pycdlib's Rock Ridge parser
runs, and the Amiga ``AS`` protection/comment is decoded separately and handed
back to the node adapter.
"""

import calendar
import struct

from . import rockridge
from .iso9660_volume import DEFAULT_VOLUME_NAME, DOS_TYPE_ISO

# the SUSP entries pycdlib knows how to parse; anything else is stripped from
# the System Use Area so it cannot abort pycdlib (the Amiga ``AS`` in particular)
_PYCDLIB_SUSP = frozenset(
    (
        b"SP",
        b"RR",
        b"CE",
        b"PX",
        b"PD",
        b"ST",
        b"ER",
        b"ES",
        b"PN",
        b"SL",
        b"NM",
        b"CL",
        b"PL",
        b"RE",
        b"TF",
        b"SF",
        b"AL",
    )
)

# the size of an ISO9660 Extended Attribute Record: the bytes a Rock Ridge
# System Use Area skips when the volume declares XA
_XA_LEN = 14

# the shim is installed once per process
_shim_installed = False

# while a volume is being opened, this dict collects the Amiga ``AS`` info of
# the records pycdlib parses; it is keyed by a record's content identity
_as_collector = None


def _import_pycdlib():
    """import ``pycdlib`` or raise a clear error explaining the extra"""
    try:
        import pycdlib
    except ImportError:
        raise ImportError(
            "the pycdlib CD-ROM backend needs the optional 'pycdlib' package; "
            "install it with 'pip install amitools[cdrom]' or 'pip install pycdlib'"
        ) from None
    return pycdlib


# ----- the Amiga ``AS`` shim ------------------------------------------------


def _sua_offset(record):
    """the offset of a directory record's System Use Area"""
    fi = record[32]
    off = 33 + fi
    # the System Use Area is padded to an even offset
    if fi % 2 == 0:
        off += 1
    return off


def _record_key(record):
    """a record's content identity: extent, size and ISO identifier"""
    extent = struct.unpack_from("<I", record, 2)[0]
    size = struct.unpack_from("<I", record, 10)[0]
    fi = record[32]
    ident = bytes(record[33 : 33 + fi])
    return (extent, size, ident)


def _as_only(data, skip):
    """extract just the Amiga ``AS`` entries from a System Use Area"""
    out = bytearray()
    pos = skip
    n = len(data)
    while pos + 4 <= n:
        length = data[pos + 2]
        if length < 4 or pos + length > n:
            break
        if data[pos : pos + 2] == rockridge.AS:
            out += data[pos : pos + length]
        pos += length
    return bytes(out)


def _strip_unknown(data, skip):
    """drop the SUSP entries pycdlib does not know (e.g. the Amiga ``AS``)

    ``skip`` bytes at the start (an XA record) are kept as they are.
    """
    out = bytearray(data[:skip])
    pos = skip
    n = len(data)
    changed = False
    while pos + 4 <= n:
        length = data[pos + 2]
        if length < 4 or pos + length > n:
            # a malformed tail or a single pad byte: keep it
            out += data[pos:]
            break
        if data[pos : pos + 2] in _PYCDLIB_SUSP:
            out += data[pos : pos + length]
        else:
            changed = True
        pos += length
    if not changed:
        return data
    return bytes(out)


def _install_shim():
    """make pycdlib tolerate (and read) the Amiga ``AS`` System Use entry"""
    global _shim_installed
    if _shim_installed:
        return
    from pycdlib import dr
    from pycdlib import rockridge as pycdlib_rr

    orig_dr_parse = dr.DirectoryRecord.parse

    def dr_parse(self, vd, record, parent, xa=False):
        try:
            skip = _XA_LEN if xa else 0
            as_bytes = _as_only(record, _sua_offset(record) + skip)
        except (IndexError, struct.error):
            as_bytes = b""
        if as_bytes and _as_collector is not None:
            info = rockridge.parse_system_use(as_bytes)
            if info.amiga_protect is not None or info.amiga_comment is not None:
                _as_collector[_record_key(record)] = info
        return orig_dr_parse(self, vd, record, parent, xa)

    orig_rr_parse = pycdlib_rr.RockRidge.parse

    def rr_parse(
        self, record, is_first_dir_record_of_root, bytes_to_skip, continuation, dr_name
    ):
        cleaned = _strip_unknown(record, bytes_to_skip)
        return orig_rr_parse(
            self,
            cleaned,
            is_first_dir_record_of_root,
            bytes_to_skip,
            continuation,
            dr_name,
        )

    dr.DirectoryRecord.parse = dr_parse
    pycdlib_rr.RockRidge.parse = rr_parse
    _shim_installed = True


# ----- the block device as a seekable file object ---------------------------


class _BlkDevFile:
    """present a :class:`~amitools.fs.blkdev.block_device` as a read-only file

    ``pycdlib`` wants a seekable binary file object; the CD-ROM is a block
    device, so this adapts one to the other. Reads are served block by block.
    """

    def __init__(self, blkdev):
        self.blkdev = blkdev
        self.mode = "rb"
        self.name = getattr(blkdev, "path", None) or "<cdrom>"
        self._block_bytes = blkdev.block_bytes
        self._size = blkdev.num_blocks * self._block_bytes
        self._pos = 0

    def close(self):
        # the handler owns the block device; pycdlib does not manage this fp
        pass

    def readable(self):
        return True

    def writable(self):
        return False

    def seekable(self):
        return True

    def tell(self):
        return self._pos

    def seek(self, offset, whence=0):
        if whence == 0:
            new_pos = offset
        elif whence == 1:
            new_pos = self._pos + offset
        elif whence == 2:
            new_pos = self._size + offset
        else:
            raise ValueError("invalid whence: %r" % whence)
        if new_pos < 0:
            raise OSError("negative seek position")
        self._pos = new_pos
        return new_pos

    def read(self, size=-1):
        if size is None or size < 0:
            size = self._size - self._pos
        size = min(size, self._size - self._pos)
        if size <= 0:
            return b""
        bs = self._block_bytes
        start = self._pos // bs
        end = min((self._pos + size + bs - 1) // bs, self.blkdev.num_blocks)
        data = self.blkdev.read_block(start, end - start)
        within = self._pos - start * bs
        out = bytes(data[within : within + size])
        self._pos += len(out)
        return out


# ----- the pycdlib-backed reader --------------------------------------------


def _px_record(rr):
    """the ``PX`` entry of a Rock Ridge object (inline or in a continuation)"""
    px = rr.dr_entries.px_record
    if px is not None:
        return px
    if rr.ce_entries is not None:
        return rr.ce_entries.px_record
    return None


def _is_sparse(rr):
    """is this Rock Ridge entry a sparse file (``SF``)?"""
    if rr.dr_entries.sf_record is not None:
        return True
    return rr.ce_entries is not None and rr.ce_entries.sf_record is not None


def _iter_children(record, use_rr):
    """the children pycdlib itself would list (Rock Ridge relocation aware)"""
    try:
        from pycdlib.pycdlib import _yield_children
    except ImportError:  # pragma: no cover - a future pycdlib
        return list(record.children)
    return list(_yield_children(record, use_rr))


class _PyCdlibNode:
    """a directory or file node of a :class:`_PyCdlibVolume`"""

    def __init__(self, volume, record, parent):
        self.volume = volume
        self.record = record
        self.parent = parent
        self._entries = None

    def __repr__(self):
        return "<pycdlib %s '%s' ext=%d size=%d>" % (
            "dir" if self.is_dir() else "file",
            self.get_name(),
            self.get_extent(),
            self.get_size(),
        )

    # ----- identity -----

    def is_dir(self):
        return self.record.is_dir()

    def is_file(self):
        return self.record.is_file()

    def get_name(self):
        if self.parent is None:
            return self.volume.get_volume_name()
        rr = self.record.rock_ridge
        if rr is not None:
            raw = rr.name()
        else:
            raw = self.record.file_identifier()
        # strip a ';version' suffix like every CDFS does
        return raw.split(b";", 1)[0].decode("latin-1")

    def get_extent(self):
        return self.record.extent_location()

    def get_size(self):
        if self.record.is_file():
            rr = self.record.rock_ridge
            if rr is not None and _is_sparse(rr):
                return 0
        return self.record.data_length

    # ----- metadata -----

    def _amiga_as(self):
        return self.volume.amiga_as.get(_record_key_of(self.record))

    def get_protect(self):
        info = self._amiga_as()
        if info is not None and info.amiga_protect is not None:
            return info.amiga_protect
        rr = self.record.rock_ridge
        if rr is not None:
            px = _px_record(rr)
            if px is not None:
                return rockridge.posix_mode_to_protect(px.posix_file_mode)
        return rockridge.DEFAULT_PROTECT

    def get_comment(self):
        info = self._amiga_as()
        if info is not None and info.amiga_comment is not None:
            return info.amiga_comment
        return ""

    def get_owner(self):
        rr = self.record.rock_ridge
        if rr is not None:
            px = _px_record(rr)
            if px is not None:
                return px.posix_user_id, px.posix_group_id
        return 0, 0

    def get_date(self):
        d = self.record.date
        year = d.years_since_1900 + 1900
        month, day = d.month, d.day_of_month
        if not (1 <= month <= 12 and 1 <= day <= 31):
            return 0
        try:
            secs = calendar.timegm(
                (year, month, day, d.hour, d.minute, d.second, 0, 0, 0)
            )
        except (ValueError, OverflowError):
            return 0
        return secs - d.gmtoffset * 900

    # ----- children / data -----

    def get_entries(self):
        """the directory's entries (excluding ``.``/``..`` and hidden records)"""
        if self._entries is None:
            entries = []
            # follow Rock Ridge relocation unconditionally: pycdlib reports
            # has_rock_ridge() False for an ISO without an ER entry even when
            # the individual records carry Rock Ridge
            for child in _iter_children(self.record, True):
                if child.is_dot() or child.is_dotdot():
                    continue
                # skip hidden (bit 0) and associated (bit 2) records, as cdfs
                if child.file_flags & 0x01 or child.file_flags & 0x04:
                    continue
                entries.append(_PyCdlibNode(self.volume, child, self))
            self._entries = entries
        return self._entries

    def get_entry(self, name):
        lo = name.lower()
        for entry in self.get_entries():
            if entry.get_name().lower() == lo:
                return entry
        return None

    def get_entries_sorted_by_name(self):
        return sorted(self.get_entries(), key=lambda e: e.get_name().lower())

    def get_file_data(self):
        return self.read()

    def read(self, offset=0, size=None):
        inode = self.record.inode
        if inode is None:
            return b""
        from pycdlib import pycdlibio

        with pycdlibio.PyCdlibIO(inode, self.volume.block_size) as fobj:
            data = fobj.read()
        if offset or size is not None:
            if size is None or size < 0:
                return data[offset:]
            return data[offset : offset + size]
        return data


def _record_key_of(record):
    """the identity of a parsed pycdlib record (matches :func:`_record_key`)"""
    return (record.orig_extent_loc, record.data_length, bytes(record.file_ident))


class _PyCdlibVolume:
    """the ``pycdlib``-backed read-only CD-ROM volume"""

    def __init__(self, blkdev):
        self.blkdev = blkdev
        self.block_size = blkdev.block_bytes
        self.iso = None
        self.fobj = None
        self.volume_id = DEFAULT_VOLUME_NAME
        self.root_dir = None
        self.has_rock_ridge = False
        self.amiga_as = {}
        self.valid = False

    def __str__(self):
        return "PyCdlibVolume('%s')" % self.volume_id

    def open(self):
        global _as_collector
        pycdlib = _import_pycdlib()
        _install_shim()
        self.fobj = _BlkDevFile(self.blkdev)
        self.iso = pycdlib.PyCdlib()
        _as_collector = {}
        try:
            self.iso.open_fp(self.fobj)
        finally:
            self.amiga_as = _as_collector or {}
            _as_collector = None
        self.has_rock_ridge = bool(self.iso.has_rock_ridge())
        self.volume_id = self._parse_volume_id()
        root = self.iso.pvd.root_directory_record()
        self.root_dir = _PyCdlibNode(self, root, None)
        self.valid = True
        return self

    def close(self):
        # the handler owns the block device; just drop the pycdlib view
        if self.iso is not None:
            self.iso.close()
            self.iso = None
        self.fobj = None
        self.root_dir = None
        self.amiga_as = {}
        self.valid = False

    def _parse_volume_id(self):
        raw = bytes(self.iso.pvd.volume_identifier)
        raw = raw.split(b"\x00", 1)[0].rstrip(b" ")
        if not raw:
            return DEFAULT_VOLUME_NAME
        return raw.decode("latin-1")

    # ----- volume info -----

    def get_volume_name(self):
        return self.volume_id

    def get_dos_type(self):
        return DOS_TYPE_ISO

    def get_root_dir(self):
        return self.root_dir

    def get_total_blocks(self):
        size = getattr(self.iso.pvd, "space_size", 0)
        return size or self.blkdev.num_blocks

    def get_used_blocks(self):
        total = 0
        bs = self.block_size
        stack = [self.root_dir]
        seen = set()
        while stack:
            node = stack.pop()
            if not node.is_dir():
                total += (node.get_size() + bs - 1) // bs
                continue
            extent = node.get_extent()
            if extent in seen:
                continue
            seen.add(extent)
            for entry in node.get_entries():
                if entry.is_dir():
                    stack.append(entry)
                else:
                    total += (entry.get_size() + bs - 1) // bs
        return total

    # ----- path lookup -----

    def get_path_name(self, path):
        node = self.root_dir
        for comp in path.split("/"):
            if comp in ("", "."):
                continue
            if comp == "..":
                if node.parent is not None:
                    node = node.parent
                continue
            if not node.is_dir():
                return None
            node = node.get_entry(comp)
            if node is None:
                return None
        return node

    def get_dir_path_name(self, path):
        node = self.get_path_name(path)
        if node is not None and node.is_dir():
            return node
        return None

    def get_file_path_name(self, path):
        node = self.get_path_name(path)
        if node is not None and node.is_file():
            return node
        return None


def open_pycdlib_volume(blkdev):
    """open a CD-ROM volume with the optional ``pycdlib`` backend"""
    return _PyCdlibVolume(blkdev).open()
