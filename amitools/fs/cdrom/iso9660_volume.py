"""The built-in, read-only ISO9660 reader.

``ISO9660Volume`` opens a 2048-byte block device, finds the Primary Volume
Descriptor (PVD), reads the root directory record and exposes the directory
tree. Rock Ridge (including the Amiga ``AS`` entry) is decoded from each
record's System Use Area by :mod:`amitools.fs.cdrom.rockridge`.

The reader is deliberately small and read-only: it never writes to the image.
It follows the AROS ``cdfs`` behavior (the CDVDFS lineage that AmigaOS
``CDFileSystem`` descends from).
"""

from .iso9660_dir import ISO9660Dir
from .iso9660_file import ISO9660File
from .iso9660_record import ISO9660Record
from . import rockridge

# the logical block size of every CD-ROM
BLOCK_SIZE = 2048
# the first block that can hold a volume descriptor
FIRST_VD_BLOCK = 16
# how many blocks to scan for the descriptor set before giving up
MAX_VD_BLOCKS = 64

# volume descriptor types
VD_PRIMARY = 1
VD_TERMINATOR = 255

# the identifier every volume descriptor carries at offset 1
VD_IDENTIFIER = b"CD001"

# the DOS type of an ISO9660 volume: AROS_MAKE_ID('I', 'S', 'O', 0)
DOS_TYPE_ISO = 0x49534F00

# the fallback volume name when the PVD carries none
DEFAULT_VOLUME_NAME = "ISO0"


class ISO9660Volume:
    """a read-only ISO9660 volume on a 2048-byte block device"""

    def __init__(self, blkdev):
        self.blkdev = blkdev
        self.block_size = blkdev.block_bytes
        self.pvd = None
        self.volume_id = DEFAULT_VOLUME_NAME
        self.volume_space_size = 0
        self.root_record = None
        self.root_dir = None
        self.susp_skip = 0
        self.valid = False

    def __str__(self):
        return "ISO9660Volume('%s', blocks=%d)" % (
            self.volume_id,
            self.volume_space_size,
        )

    # ----- open / close -----

    def open(self):
        if self.block_size != BLOCK_SIZE:
            raise ValueError(
                "an ISO9660 image needs 2048-byte blocks, got %d" % self.block_size
            )
        pvd = self._find_primary_vd()
        if pvd is None:
            raise ValueError("no ISO9660 primary volume descriptor found")
        self.pvd = pvd
        self.volume_id = self._parse_volume_id(pvd)
        self.volume_space_size = self._read_both32(pvd, 80)
        # the root directory record sits at offset 156 of the PVD
        rec_len = pvd[156]
        if rec_len < 34:
            raise ValueError("invalid root directory record")
        self.root_record = ISO9660Record(pvd[156 : 156 + rec_len])
        # the SUSP SP entry (in the root record) carries the skip count
        self._parse_sp()
        self.root_record.parse_rr(skip=0, read_area=self._read_area)
        self.root_dir = ISO9660Dir(self, self.root_record, parent=None)
        self.valid = True
        return self

    def close(self):
        # the reader owns no resources beyond the block device, which the
        # caller opened and closes
        self.root_dir = None
        self.root_record = None
        self.valid = False

    def _find_primary_vd(self):
        for block in range(FIRST_VD_BLOCK, FIRST_VD_BLOCK + MAX_VD_BLOCKS):
            if block >= self.blkdev.num_blocks:
                break
            data = self.blkdev.read_block(block)
            if len(data) < BLOCK_SIZE or data[1:6] != VD_IDENTIFIER:
                break
            vd_type = data[0]
            if vd_type == VD_PRIMARY:
                return data
            if vd_type == VD_TERMINATOR:
                break
        return None

    def _parse_volume_id(self, pvd):
        raw = bytes(pvd[40:72])
        # trim a NUL and trailing spaces (the ISO field is space-padded)
        raw = raw.split(b"\x00", 1)[0].rstrip(b" ")
        if not raw:
            return DEFAULT_VOLUME_NAME
        return raw.decode("latin-1")

    def _parse_sp(self):
        for sig, _version, payload in rockridge.iter_entries(
            self.root_record.system_use
        ):
            if sig == rockridge.SP and len(payload) >= 3:
                # payload[0..1] are the two SP check bytes, payload[2] the skip
                self.susp_skip = payload[2]
                break

    # ----- low level reads -----

    @staticmethod
    def _read_both32(data, off):
        import struct

        return struct.unpack_from("<I", data, off)[0]

    def _read_area(self, block, offset, length):
        """read a Rock Ridge continuation area (used for ``CE`` entries)"""
        if length <= 0:
            return b""
        return self._read_bytes(block, offset, length)

    def _read_bytes(self, extent, offset, length):
        bs = self.block_size
        start = offset // bs
        end = (offset + length + bs - 1) // bs
        data = self.blkdev.read_block(extent + start, end - start)
        within = offset - start * bs
        return data[within : within + length]

    def read_file_data(self, record, offset=0, size=None):
        """read a file record's data (or a byte range of it)"""
        total = record.get_size()
        if total == 0 or offset >= total:
            return b""
        if size is None or size < 0 or offset + size > total:
            size = total - offset
        return self._read_bytes(record.get_extent(), offset, size)

    def read_dir_entries(self, dir_node):
        """read and build the nodes of one directory"""
        extent = dir_node.get_extent()
        size = dir_node.record.get_size()
        if size == 0:
            return []
        bs = self.block_size
        num_blocks = (size + bs - 1) // bs
        data = self.blkdev.read_block(extent, num_blocks)
        entries = []
        off = 0
        while off < size and off + 34 <= len(data):
            rec_len = data[off]
            if rec_len == 0:
                # a zero length ends the sector, not the directory
                off = ((off // bs) + 1) * bs
                continue
            if rec_len < 34 or off + rec_len > len(data):
                break
            record = ISO9660Record(data[off : off + rec_len])
            off += rec_len
            # skip the self/parent records and anything hidden or associated
            if record.is_special():
                continue
            if record.is_hidden() or record.is_associated():
                continue
            record.parse_rr(skip=self.susp_skip, read_area=self._read_area)
            if record.is_relocated():
                # a Rock Ridge relocated-directory placeholder
                continue
            if record.is_dir():
                node = ISO9660Dir(self, record, parent=dir_node)
            else:
                node = ISO9660File(self, record, parent=dir_node)
            entries.append(node)
        return entries

    # ----- volume info -----

    def get_volume_name(self):
        return self.volume_id

    def get_dos_type(self):
        return DOS_TYPE_ISO

    def get_root_dir(self):
        return self.root_dir

    def get_total_blocks(self):
        if self.volume_space_size:
            return self.volume_space_size
        return self.blkdev.num_blocks

    def get_used_blocks(self):
        """sum of the file data blocks (directories carry no data of their own)"""
        total = 0
        bs = self.block_size
        for node in self._walk():
            if node.is_file():
                size = node.get_size()
                total += (size + bs - 1) // bs
        return total

    def _walk(self):
        stack = [self.root_dir]
        seen = set()
        while stack:
            node = stack.pop()
            if not node.is_dir():
                yield node
                continue
            extent = node.get_extent()
            if extent in seen:
                continue
            seen.add(extent)
            for entry in node.get_entries():
                if entry.is_dir():
                    stack.append(entry)
                else:
                    yield entry

    # ----- path lookup -----

    def get_path_name(self, path):
        """resolve a volume-relative ``/``-separated path (case-insensitive)

        Returns the node, or ``None`` when it does not exist.
        """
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
