"""FS-UAE ``.uaem`` metadata sidecars (with a vamos extension line).

A host file system has no place for an AmigaDOS comment, a full protection
mask or an owner/group. With the hostfs ``?uaem`` option the handler keeps
that metadata in a per-object sidecar ``<name>.uaem`` next to the host object,
using the FS-UAE format so FS-UAE/WinUAE/Amiberry can read the same files:

    <hsparwed> YYYY-MM-DD HH:MM:SS.cc <comment>

FS-UAE's record only carries the eight owner protection bits (``hsparwed``), a
UTC timestamp and the comment. The group/other/SUID protection bits and the
owner uid/gid have no field, so they are kept in an optional second line that
the upstream readers ignore (they stop the comment at the first newline):

    #vamos <prot-mask-hex> <uid> <gid>

The volume root has no host object of its own, so its sidecar is the sibling
``<root_dir>.uaem`` (FS-UAE's uniform ``<name>.uaem`` rule applied to the root).
That same file also carries the volume label set by ``Relabel`` in a further
optional line:

    #vamos-label <name>

See "Slice 8" in ``vibe/SHELL_TODO.md`` for the background.
"""

import time

from .protection import DosProtection

#: suffix of a metadata sidecar
UAEM_SUFFIX = ".uaem"

#: marker of the vamos extension line
VAMOS_LINE = "#vamos"

#: marker of the volume label line (only in a volume root's sidecar)
VAMOS_LABEL_LINE = "#vamos-label"

#: the eight owner protection bits, most significant first (FS-UAE spelling)
UAEM_FLAGS = "hsparwed"
UAEM_OWNER_BITS = (
    DosProtection.FIBF_HOLD,
    DosProtection.FIBF_SCRIPT,
    DosProtection.FIBF_PURE,
    DosProtection.FIBF_ARCHIVE,
    DosProtection.FIBF_READ,
    DosProtection.FIBF_WRITE,
    DosProtection.FIBF_EXECUTE,
    DosProtection.FIBF_DELETE,
)

#: bits the FS-UAE owner byte cannot carry (kept in the extension line)
UAEM_EXTRA_BITS = (
    DosProtection.FIBF_GRP_DELETE
    | DosProtection.FIBF_GRP_EXECUTE
    | DosProtection.FIBF_GRP_WRITE
    | DosProtection.FIBF_GRP_READ
    | DosProtection.FIBF_OTR_DELETE
    | DosProtection.FIBF_OTR_EXECUTE
    | DosProtection.FIBF_OTR_WRITE
    | DosProtection.FIBF_OTR_READ
    | DosProtection.FIBF_SUID
)

TS_FORMAT = "%Y-%m-%d %H:%M:%S"


class UaemInfo:
    """the metadata of one ``.uaem`` sidecar

    ``protect`` is the full AmigaDOS protection mask. ``has_extra_line`` says
    whether that mask is authoritative (the extension line was present) or only
    the owner byte is stored, so the group/other bits come from the host mode.
    ``label`` is only used for a volume root's sidecar (the ``Relabel`` name).
    """

    def __init__(
        self, comment="", protect=0, uid=0, gid=0, has_extra_line=False, label=""
    ):
        self.comment = comment
        self.protect = protect
        self.uid = uid
        self.gid = gid
        self.has_extra_line = has_extra_line
        self.label = label


def format_owner_flags(protect):
    """the 8-char FS-UAE owner protection string of a mask"""
    return "".join(
        flag if protect & bit else "-" for flag, bit in zip(UAEM_FLAGS, UAEM_OWNER_BITS)
    )


def parse_owner_flags(text):
    """the owner protection mask of an 8-char FS-UAE string"""
    mask = 0
    for i, bit in enumerate(UAEM_OWNER_BITS):
        if i < len(text) and text[i] == UAEM_FLAGS[i]:
            mask |= bit
    return mask


def _single_line(text):
    """flatten a comment so it cannot break the record's line structure"""
    return text.replace("\r", " ").replace("\n", " ")


def format_uaem(info, date):
    """render a sidecar as text (FS-UAE line + optional extension line)"""
    secs = int(date)
    centisecs = int((date - secs) * 100) % 100
    ts = time.strftime(TS_FORMAT, time.gmtime(secs))
    lines = [
        "%s %s.%02d %s"
        % (format_owner_flags(info.protect), ts, centisecs, _single_line(info.comment))
    ]
    if info.has_extra_line or (info.protect & UAEM_EXTRA_BITS) or info.uid or info.gid:
        lines.append("%s 0x%08x %d %d" % (VAMOS_LINE, info.protect, info.uid, info.gid))
    if info.label:
        lines.append("%s %s" % (VAMOS_LABEL_LINE, _single_line(info.label)))
    return "\n".join(lines) + "\n"


def parse_uaem(data):
    """parse sidecar text into :class:`UaemInfo` or ``None`` if malformed

    A malformed sidecar is ignored (the caller falls back to the host mode)
    rather than reported, mirroring how a corrupt store is treated elsewhere.
    """
    if isinstance(data, bytes):
        data = data.decode("utf-8", "replace")
    if data.startswith("\ufeff"):
        data = data[1:]
    lines = data.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    first = lines[0]
    if len(first) < 31 or first[8] != " ":
        return None
    flags = first[0:8]
    for i, flag in enumerate(UAEM_FLAGS):
        if flags[i] not in ("-", flag):
            return None
    protect = parse_owner_flags(flags)
    ts = first[9:31]
    if ts[4] != "-" or ts[7] != "-" or ts[10] != " ":
        return None
    if ts[13] != ":" or ts[16] != ":" or ts[19] != ".":
        return None
    try:
        time.strptime(ts[0:19], TS_FORMAT)
        int(ts[20:22])
    except ValueError:
        return None
    comment = first[31:]
    if comment.startswith(" "):
        comment = comment[1:]
    info = UaemInfo(comment=comment, protect=protect)
    for line in lines[1:]:
        # the label line must be tested first: ``#vamos-label`` also starts
        # with ``#vamos``, but not with ``#vamos `` (a space follows)
        if line.startswith(VAMOS_LABEL_LINE + " "):
            info.label = line[len(VAMOS_LABEL_LINE) + 1 :]
        elif line.startswith(VAMOS_LINE + " "):
            parts = line.split()
            if len(parts) == 4:
                try:
                    info.protect = int(parts[1], 16)
                    info.uid = int(parts[2])
                    info.gid = int(parts[3])
                    info.has_extra_line = True
                except ValueError:
                    pass
    return info
