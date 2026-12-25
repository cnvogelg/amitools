"""Build small ISO9660 images in memory for the cdrom reader tests.

The builder covers what the reader has to handle: the Primary Volume
Descriptor, a directory tree, the Rock Ridge extensions (``SP``/``PX``/``NM``)
and the Amiga ``AS`` entry (protection and comment). It is not a general ISO
writer, only a test fixture.

Usage::

    entries = [
        iso_file("HELLO.TXT", b"hi", comment="a note", protect=0x1234),
        iso_dir("SUB", [iso_file("A.TXT", b"a")]),
    ]
    build_iso("disc.iso", entries, volume_id="TESTCD", rr=True)
"""

import struct


def _both16(value):
    return struct.pack("<H", value) + struct.pack(">H", value)


def _both32(value):
    return struct.pack("<I", value) + struct.pack(">I", value)


def _date7(date):
    y, mo, d, h, mi, s = date
    return bytes([y - 1900, mo, d, h, mi, s, 0])


# --- system use entries -------------------------------------------------


def _su_sp():
    # SP: signature, length 7, version 1, check bytes 0xBE 0xEF, skip 0
    return b"SP\x07\x01\xbe\xef\x00"


def _su_px(mode, nlink=1, uid=0, gid=0):
    payload = _both32(mode) + _both32(nlink) + _both32(uid) + _both32(gid)
    return b"PX" + bytes([4 + len(payload)]) + b"\x01" + payload


def _su_nm(name):
    raw = name.encode("latin-1")
    return b"NM" + bytes([5 + len(raw)]) + b"\x01" + b"\x00" + raw


def _su_as_protect(mask):
    user = (mask >> 24) & 0xFF
    zero = (mask >> 16) & 0xFF
    multi = (mask >> 8) & 0xFF
    prot = mask & 0xFF
    payload = bytes([0x01, user, zero, multi, prot])
    return b"AS" + bytes([4 + len(payload)]) + b"\x01" + payload


def _su_as_comment(text):
    raw = text.encode("latin-1")
    payload = bytes([0x02, len(raw)]) + raw
    return b"AS" + bytes([4 + len(payload)]) + b"\x01" + payload


# --- the entry tree -----------------------------------------------------


class IsoEntry:
    def __init__(
        self,
        name,
        data=None,
        is_dir=False,
        children=None,
        comment=None,
        protect=None,
        iso_name=None,
        date=(2020, 11, 24, 12, 0, 0),
    ):
        self.name = name
        self.data = data or b""
        self.is_dir = is_dir
        self.children = children or []
        self.comment = comment
        self.protect = protect
        self.iso_name = iso_name
        self.date = date
        # filled while building
        self.extent = 0
        self.size = 0
        self.data_size = 0
        self.parent = None

    @property
    def identifier(self):
        if self.iso_name is not None:
            return self.iso_name.encode("latin-1")
        base = self.name.upper()
        if self.is_dir:
            return base.encode("latin-1")
        return (base + ";1").encode("latin-1")


def iso_file(name, data, **kwargs):
    return IsoEntry(name, data=data, is_dir=False, **kwargs)


def iso_dir(name, children=None, **kwargs):
    return IsoEntry(name, is_dir=True, children=children or [], **kwargs)


# --- record building ----------------------------------------------------


def _record(identifier, extent, size, flags, system_use, date):
    fi_len = len(identifier)
    su_off = 33 + fi_len
    if fi_len % 2 == 0:
        su_off += 1
    rec = bytearray(su_off + len(system_use))
    rec[0] = 0  # length, set below
    rec[2:10] = _both32(extent)
    rec[10:18] = _both32(size)
    rec[18:25] = _date7(date)
    rec[25] = flags
    rec[28:32] = _both16(1)
    rec[32] = fi_len
    rec[33 : 33 + fi_len] = identifier
    rec[su_off : su_off + len(system_use)] = system_use
    if len(rec) % 2 == 1:
        rec.append(0)
    rec[0] = len(rec)
    return bytes(rec)


def _su_for(entry, rr, is_dot=False, is_root=False):
    su = bytearray()
    if rr:
        # a valid Rock Ridge ISO carries a PX entry in *every* record,
        # including the dot/dotdot ones; the SP entry opens the root's dot
        if is_root and is_dot:
            su += _su_sp()
        mode = 0o755 if entry.is_dir else 0o644
        su += _su_px(mode)
        if not is_dot:
            su += _su_nm(entry.name)
    if entry.protect is not None:
        su += _su_as_protect(entry.protect)
    if entry.comment:
        su += _su_as_comment(entry.comment)
    return bytes(su)


def _record_len(identifier, su):
    fi_len = len(identifier)
    length = 33 + fi_len + (1 if fi_len % 2 == 0 else 0) + len(su)
    if length % 2 == 1:
        length += 1
    return length


def _collect_dirs(root):
    """BFS order: the root first, then every directory"""
    dirs = []
    queue = [root]
    while queue:
        d = queue.pop(0)
        dirs.append(d)
        for c in d.children:
            if c.is_dir:
                c.parent = d
                queue.append(c)
            else:
                c.parent = d
    return dirs


def _collect_files(root):
    files = []
    queue = [root]
    while queue:
        d = queue.pop(0)
        for c in d.children:
            if c.is_dir:
                queue.append(c)
            else:
                files.append(c)
    return files


def build_iso(
    path, entries, volume_id="TESTCD", rr=False, date=(2020, 11, 24, 12, 0, 0)
):
    """write a minimal ISO9660 image and return its path"""
    bs = 2048
    root = iso_dir("ROOT", entries)

    # 1. compute each directory's data size (record lengths only)
    dirs = _collect_dirs(root)
    for d in dirs:
        size = _record_len(b"\x00", _su_for(d, rr, is_dot=True, is_root=(d is root)))
        size += _record_len(b"\x01", _su_for(d, rr, is_dot=True))
        for c in d.children:
            su = _su_for(c, rr)
            size += _record_len(c.identifier, su)
        d.data_size = size

    # 2. allocate directory extents from block 20
    start = 20
    for d in dirs:
        d.extent = start
        start += (d.data_size + bs - 1) // bs

    # 3. allocate file extents
    for f in _collect_files(root):
        f.size = len(f.data)
        f.extent = start
        start += (f.size + bs - 1) // bs

    total_blocks = max(start, 22)

    # 4. build each directory's data
    dir_blocks = {}
    for d in dirs:
        recs = bytearray()
        recs += _record(
            b"\x00",
            d.extent,
            d.data_size,
            0x02,
            _su_for(d, rr, is_dot=True, is_root=(d is root)),
            date,
        )
        parent = d.parent if d.parent is not None else d
        recs += _record(
            b"\x01",
            parent.extent,
            parent.data_size,
            0x02,
            _su_for(d, rr, is_dot=True),
            date,
        )
        for c in d.children:
            flags = 0x02 if c.is_dir else 0x00
            size = c.data_size if c.is_dir else c.size
            recs += _record(c.identifier, c.extent, size, flags, _su_for(c, rr), c.date)
        dir_blocks[d.extent] = bytes(recs)

    # 5. path tables (root + every directory), little- and big-endian
    def path_table(big_endian):
        out = bytearray()
        for i, d in enumerate(dirs):
            name = b"\x00" if d is root else d.name.upper().encode("latin-1")
            parent = (dirs.index(d.parent) + 1) if d.parent is not None else 1
            if big_endian:
                out += bytes([len(name), 0]) + struct.pack(">I", d.extent)
                out += struct.pack(">H", parent)
            else:
                out += bytes([len(name), 0]) + struct.pack("<I", d.extent)
                out += struct.pack("<H", parent)
            out += name
            if len(name) % 2 == 1:
                out += b"\x00"
        return bytes(out)

    l_path = path_table(False)
    m_path = path_table(True)
    path_table_blocks = (len(l_path) + bs - 1) // bs

    # place the path tables right after the terminator (blocks 18/19...)
    l_path_block = 18
    m_path_block = l_path_block + path_table_blocks
    # the directories were allocated from block 20; make sure the path tables
    # fit before them
    assert m_path_block + path_table_blocks <= 20, "path tables overlap directories"

    # 6. the Primary Volume Descriptor
    root_su = _su_for(root, rr, is_dot=True, is_root=True) if rr else b""
    root_rec = _record(b"\x00", root.extent, root.data_size, 0x02, root_su, date)

    pvd = bytearray(bs)
    pvd[0] = 1
    pvd[1:6] = b"CD001"
    pvd[6] = 1
    pvd[8:40] = b" " * 32
    vol = volume_id.encode("latin-1")[:32]
    pvd[40 : 40 + len(vol)] = vol
    pvd[40 + len(vol) : 72] = b" " * (32 - len(vol))
    pvd[80:88] = _both32(total_blocks)
    pvd[120:124] = _both16(1)
    pvd[124:128] = _both16(1)
    pvd[128:132] = _both16(bs)
    pvd[132:140] = _both32(len(l_path))
    pvd[140:144] = struct.pack("<I", l_path_block)
    pvd[148:152] = struct.pack(">I", m_path_block)
    pvd[156 : 156 + len(root_rec)] = root_rec
    pvd[881] = 1

    term = bytearray(bs)
    term[0] = 255
    term[1:6] = b"CD001"
    term[6] = 1

    image = bytearray(total_blocks * bs)

    def put(block, data):
        image[block * bs : block * bs + len(data)] = data

    put(16, pvd)
    put(17, term)
    put(l_path_block, l_path)
    put(m_path_block, m_path)
    for block, data in dir_blocks.items():
        put(block, data)
    for f in _collect_files(root):
        put(f.extent, f.data)

    with open(path, "wb") as fh:
        fh.write(image)
    return path


def make_iso_blkdev(path):
    """open a built ISO as a 2048-byte block device (read-only)"""
    from amitools.fs.blkdev.blkdev_factory import BlkDevFactory

    return BlkDevFactory().open(str(path), read_only=True)
