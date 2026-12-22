"""SUSP / Rock Ridge (RRIP) System Use parsing, including the Amiga ``AS`` entry.

Every ISO9660 directory record ends with a *System Use Area* (SUA). SUSP
(IEEE P1281) and Rock Ridge (IEEE P1282) put a chain of small entries there;
the Amiga CD extension adds one more entry, signature ``AS``, which carries the
AmigaDOS protection bits and the file comment.

An entry is ``signature`` (2 bytes) + ``length`` (1 byte) + ``version`` (1 byte)
+ payload. The parser walks the chain, collects the entries the reader cares
about into a :class:`RockRidgeInfo` and follows a ``CE`` (continuation area)
entry when it is given a way to read more blocks.

Reference: AROS ``rom/filesys/cdfs/iso9660.c`` (the CDVDFS lineage). The
AmigaOS ``CDFileSystem`` is a proprietary descendant of the same code.
"""

import struct

# --- entry signatures (the first two bytes of an entry) ---
RR = b"RR"
PX = b"PX"
PN = b"PN"
SL = b"SL"
NM = b"NM"
CL = b"CL"
PL = b"PL"
RE = b"RE"
TF = b"TF"
SF = b"SF"
SP = b"SP"
ST = b"ST"
CE = b"CE"
ER = b"ER"
# the Amiga extension
AS = b"AS"

# --- the Amiga ``AS`` entry ---
AS_VERSION = 1
# flags in the AS entry's first payload byte
RR_AS_PROTECTION = 1 << 0
RR_AS_COMMENT = 1 << 1
RR_AS_COMMENT_CONTINUE = 1 << 2

# --- the ``NM`` (alternate name) entry ---
NM_CONTINUE = 1 << 0
NM_CURRENT = 1 << 1
NM_PARENT = 1 << 2

# --- the ``SL`` (symbolic link) entry ---
SL_CONTINUE = 1 << 0
SL_CURRENT = 1 << 1
SL_PARENT = 1 << 2
SL_ROOT = 1 << 3
SL_VOLROOT = 1 << 4
SL_HOST = 1 << 5

# the smallest length a well-formed entry can have
MIN_ENTRY_LEN = 4

# POSIX mode bits used to derive the AmigaDOS protection mask
S_IXOTH = 0o001
S_IWOTH = 0o002
S_IROTH = 0o004
S_IXGRP = 0o010
S_IWGRP = 0o020
S_IRGRP = 0o040
S_IXUSR = 0o100
S_IWUSR = 0o200
S_IRUSR = 0o400

# AmigaDOS protection bits (active-low owner bits, active-high group/other)
FIBF_DELETE = 1
FIBF_EXECUTE = 2
FIBF_WRITE = 4
FIBF_READ = 8
FIBF_ARCHIVE = 16
FIBF_GRP_DELETE = 1 << 8
FIBF_GRP_EXECUTE = 1 << 9
FIBF_GRP_WRITE = 1 << 10
FIBF_GRP_READ = 1 << 11
FIBF_OTR_DELETE = 1 << 12
FIBF_OTR_EXECUTE = 1 << 13
FIBF_OTR_WRITE = 1 << 14
FIBF_OTR_READ = 1 << 15

# the protection the AROS cdfs (and thus CDFileSystem) reports when neither an
# ``AS`` nor a ``PX`` entry is present: everything but read is withheld
DEFAULT_PROTECT = (
    FIBF_DELETE
    | FIBF_EXECUTE
    | FIBF_WRITE
    | FIBF_GRP_DELETE
    | FIBF_GRP_EXECUTE
    | FIBF_GRP_WRITE
    | FIBF_OTR_DELETE
    | FIBF_OTR_EXECUTE
    | FIBF_OTR_WRITE
    | FIBF_ARCHIVE
)


def _read_both32(data, off):
    """an ISO both-endian 32-bit number (little-endian first)"""
    return struct.unpack_from("<I", data, off)[0]


def posix_mode_to_protect(mode):
    """map a Rock Ridge POSIX ``st_mode`` to an AmigaDOS protection mask

    The owner bits are active low (a set bit means the right is *withheld*), the
    group and other bits are active high. A missing write bit also withholds
    delete, matching the AROS cdfs mapping.
    """
    prot = 0
    if mode & S_IXOTH:
        prot |= FIBF_OTR_EXECUTE
    if mode & S_IWOTH:
        prot |= FIBF_OTR_WRITE | FIBF_OTR_DELETE
    if mode & S_IROTH:
        prot |= FIBF_OTR_READ
    if mode & S_IXGRP:
        prot |= FIBF_GRP_EXECUTE
    if mode & S_IWGRP:
        prot |= FIBF_GRP_WRITE | FIBF_GRP_DELETE
    if mode & S_IRGRP:
        prot |= FIBF_GRP_READ
    if not mode & S_IXUSR:
        prot |= FIBF_EXECUTE
    if not mode & S_IWUSR:
        prot |= FIBF_WRITE | FIBF_DELETE
    if not mode & S_IRUSR:
        prot |= FIBF_READ
    return prot


class RockRidgeInfo:
    """the Rock Ridge / Amiga attributes collected from one System Use Area"""

    def __init__(self):
        # an ``NM`` alternate name (the real, possibly mixed-case, name)
        self.name = None
        self.name_continues = False
        # a ``CL`` child link: the extent the directory record really points at
        self.child_link = None
        # a ``PL`` parent link: the extent of the real parent directory
        self.parent_link = None
        # a ``RE`` relocated-directory entry: this record is a placeholder
        self.relocated = False
        # a ``ST`` stop entry: parsing stopped early
        self.stopped = False
        # ``PX`` POSIX attributes
        self.mode = None
        self.nlink = None
        self.uid = None
        self.gid = None
        # ``SL`` symbolic link target (already joined from its components)
        self.symlink = None
        # ``SF`` sparse-file marker: the reader does not support it
        self.sparse = False
        # the Amiga ``AS`` entry
        self.amiga_protect = None
        self.amiga_comment = None
        # whether any Rock Ridge entry was seen at all
        self.has_rr = False

    def get_name(self):
        """the alternate name, or ``None`` when no ``NM`` entry was present"""
        return self.name

    def get_protect(self):
        """the AmigaDOS protection mask, or ``None`` when none was stored

        The Amiga ``AS`` protection wins over the Rock Ridge ``PX`` mode.
        """
        if self.amiga_protect is not None:
            return self.amiga_protect
        if self.mode is not None:
            return posix_mode_to_protect(self.mode)
        return None


def iter_entries(data, skip=0):
    """yield ``(signature, version, payload)`` for the entries in ``data``

    ``skip`` bytes at the start of the area are ignored (the SUSP ``SP`` entry's
    skip count). Parsing stops at the first malformed entry.
    """
    pos = skip
    n = len(data)
    while pos + MIN_ENTRY_LEN <= n:
        sig = bytes(data[pos : pos + 2])
        length = data[pos + 2]
        if length < MIN_ENTRY_LEN or pos + length > n:
            break
        version = data[pos + 3]
        payload = bytes(data[pos + 4 : pos + length])
        yield sig, version, payload
        pos += length


def _parse_sl(payload):
    """join the components of an ``SL`` (symbolic link) entry"""
    if not payload:
        return ""
    # payload[0] is the flags byte
    parts = []
    pos = 1
    n = len(payload)
    while pos + 2 <= n:
        comp_flags = payload[pos]
        comp_len = payload[pos + 1]
        pos += 2
        text = payload[pos : pos + comp_len]
        pos += comp_len
        if comp_flags & SL_CONTINUE:
            parts.append(text)
        elif comp_flags & SL_CURRENT:
            parts.append(b".")
        elif comp_flags & SL_PARENT:
            parts.append(b"..")
        elif comp_flags & (SL_ROOT | SL_VOLROOT):
            parts.append(b"/")
        else:
            parts.append(text)
    return b"/".join(parts).decode("latin-1")


def _apply(info, sig, version, payload):
    """fold one System Use entry into ``info``"""
    if sig == NM:
        if len(payload) < 1:
            return
        flags = payload[0]
        # current/parent and reserved names are not alternate names
        if flags & ~NM_CONTINUE:
            return
        if info.name is not None and not info.name_continues:
            return
        if info.name is None:
            info.name = ""
        info.name += payload[1:].decode("latin-1")
        info.name_continues = bool(flags & NM_CONTINUE)
        info.has_rr = True
    elif sig == PX:
        if len(payload) < 32:
            return
        info.has_rr = True
        info.mode = _read_both32(payload, 0)
        info.nlink = _read_both32(payload, 8)
        info.uid = _read_both32(payload, 16)
        info.gid = _read_both32(payload, 24)
    elif sig == CL:
        if len(payload) < 8:
            return
        info.has_rr = True
        info.child_link = _read_both32(payload, 0)
    elif sig == PL:
        if len(payload) < 8:
            return
        info.has_rr = True
        info.parent_link = _read_both32(payload, 0)
    elif sig == RE:
        info.relocated = True
        info.has_rr = True
    elif sig == ST:
        info.stopped = True
    elif sig == SL:
        info.symlink = _parse_sl(payload)
        info.has_rr = True
    elif sig == SF:
        info.sparse = True
        info.has_rr = True
    elif sig == AS:
        _apply_as(info, version, payload)


def _apply_as(info, version, payload):
    """the Amiga ``AS`` entry: protection and/or a comment chunk"""
    if version != AS_VERSION or len(payload) < 1:
        return
    flags = payload[0]
    pos = 1
    if flags & RR_AS_PROTECTION:
        if len(payload) - pos < 4:
            return
        user, zero, multi, prot = payload[pos : pos + 4]
        info.amiga_protect = (user << 24) | (zero << 16) | (multi << 8) | prot
        pos += 4
    if flags & RR_AS_COMMENT:
        if pos >= len(payload):
            return
        clen = payload[pos]
        pos += 1
        chunk = payload[pos : pos + clen]
        text = chunk.decode("latin-1")
        if info.amiga_comment is None:
            info.amiga_comment = text
        else:
            info.amiga_comment += text


def parse_system_use(data, skip=0, read_area=None, _seen=None):
    """parse a System Use Area into a :class:`RockRidgeInfo`

    ``read_area(block, offset, length)`` reads a Rock Ridge continuation area
    (a ``CE`` entry) from the volume; ``None`` stops at the first ``CE`` entry.
    ``_seen`` guards against a continuation loop.
    """
    info = RockRidgeInfo()
    _parse_into(info, data, skip, read_area, _seen)
    return info


def _parse_into(info, data, skip, read_area, seen):
    for sig, version, payload in iter_entries(data, skip):
        if sig == CE:
            if read_area is None:
                return
            if len(payload) < 24:
                return
            block = _read_both32(payload, 0)
            offset = _read_both32(payload, 8)
            length = _read_both32(payload, 16)
            if seen is None:
                seen = set()
            key = (block, offset, length)
            if key in seen:
                return
            seen.add(key)
            cont = read_area(block, offset, length)
            if cont:
                _parse_into(info, cont, 0, read_area, seen)
            continue
        _apply(info, sig, version, payload)
        if info.stopped:
            return
