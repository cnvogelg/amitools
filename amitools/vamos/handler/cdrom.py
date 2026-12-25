"""CD-ROM handler: a read-only ISO9660 file system on a block device.

The handler wraps :class:`~amitools.fs.cdrom.cdrom_volume` so an ISO9660 image
(with Rock Ridge and the Amiga ``AS`` extension) is usable through the handler
API. It is *block* based: the source of blocks is an
:class:`amitools.fs.blkdev.block_device`, so the handler never touches the host
file system.

A CD-ROM is always read-only: every mutating action is refused with
``ERROR_WRITE_PROTECTED``. All paths are volume-relative and use AmigaDOS ``/``
separators; resolution is case-insensitive and collapses AmigaDOS parent
steps.
"""

from amitools.fs.blkdev.blkdev_factory import BlkDevFactory
from amitools.fs.cdrom import BACKEND_BUILTIN, CdromVolume
from amitools.vamos.log import log_handler
from amitools.vamos.path.amipath import collapse_parent_steps

from .base import (
    ERROR_NO_MORE_ENTRIES,
    ERROR_NOT_IMPLEMENTED,
    ERROR_OBJECT_NOT_FOUND,
    ERROR_OBJECT_WRONG_TYPE,
    ERROR_SEEK_ERROR,
    ERROR_WRITE_PROTECTED,
    MODE_NEWFILE,
    MODE_OLDFILE,
    FileSystemHandler,
    HandlerError,
    HandlerFile,
    HandlerFileInfo,
    HandlerInfoData,
    HandlerLock,
)


def _node_key(node):
    """the number that identifies a node within its volume

    A CD-ROM has no header blocks; a node is identified by where its data
    lives (its extent) and, for a file, its length. Two lookups of the same
    object therefore share a key.
    """
    return (node.get_extent(), node.get_size(), node.is_dir())


class CdromLock(HandlerLock):
    """lock on an object in a CD-ROM volume"""

    def __init__(self, node, rel_path):
        super().__init__(key=_node_key(node))
        self.node = node
        self.rel_path = rel_path
        self._entries = None

    def get_entries(self):
        return self._entries

    def set_entries(self, entries):
        self._entries = entries

    def reset_entries(self):
        self._entries = None


class CdromFile(HandlerFile):
    """open file in a CD-ROM volume (read-only)

    The whole file's bytes are read from the image when the handle is opened,
    so reads are plain slices of a buffer.
    """

    def __init__(self, node, data, rel_path, mode):
        super().__init__(key=rel_path.lower())
        self.node = node
        self.data = data
        self.rel_path = rel_path
        self.mode = mode
        self.pos = 0
        # ``end`` is overridden, but keep ``fobj`` pointing at the buffer
        # owner so code that only knows the base handler does not trip
        self.fobj = self

    def read(self, size=-1):
        data = self.data
        if size is None or size < 0:
            chunk = data[self.pos :]
        else:
            chunk = data[self.pos : self.pos + size]
        self.pos += len(chunk)
        return chunk

    def write(self, data):
        raise HandlerError(ERROR_WRITE_PROTECTED)

    def tell(self):
        return self.pos

    def seek(self, offset, whence=0):
        if whence == 0:
            new_pos = offset
        elif whence == 1:
            new_pos = self.pos + offset
        elif whence == 2:
            new_pos = len(self.data) + offset
        else:
            raise ValueError("invalid whence: %r" % whence)
        if new_pos < 0:
            raise OSError("negative seek position")
        self.pos = new_pos
        return new_pos

    def get_size(self):
        return len(self.data)

    def flush(self):
        pass

    def close(self):
        pass

    def isatty(self):
        return False

    def fileno(self):
        raise OSError("CD-ROM: has no file descriptor")


class CdromHandler(FileSystemHandler):
    """file system handler backed by a read-only :class:`CdromVolume`"""

    def __init__(self, name, blkdev, backend=BACKEND_BUILTIN):
        super().__init__(name)
        self.blkdev = blkdev
        # a CD-ROM is always write protected
        self.read_only = True
        try:
            self.volume = CdromVolume(blkdev, backend=backend).open()
        except Exception as e:
            raise HandlerError(ERROR_NOT_IMPLEMENTED, str(e)) from None

    def shutdown(self):
        if self.volume is not None:
            self.volume.close()
            self.volume = None
        if self.blkdev is not None:
            self.blkdev.close()
            self.blkdev = None

    # ----- helpers -----

    def _rel(self, ami_path):
        """collapse AmigaDOS parent steps in a volume-relative path"""
        rel = str(ami_path)
        if rel in ("", ":"):
            return ""
        dirs = collapse_parent_steps(rel.split("/"))
        if dirs is None:
            raise HandlerError(ERROR_OBJECT_NOT_FOUND)
        return "/".join(dirs)

    def _make_lock(self, node, rel_path):
        lock = CdromLock(node, rel_path)
        lock.handler = self
        return lock

    def _make_file(self, node, data, rel_path, mode):
        fh = CdromFile(node, data, rel_path, mode)
        fh.handler = self
        return fh

    def _check_writable(self):
        # a CD-ROM can never be written
        raise HandlerError(ERROR_WRITE_PROTECTED)

    def _node(self, ami_path):
        """resolve an existing node, or raise ``ERROR_OBJECT_NOT_FOUND``"""
        rel = self._rel(ami_path)
        node = self.volume.get_path_name(rel)
        if node is None:
            raise HandlerError(ERROR_OBJECT_NOT_FOUND)
        return node, rel

    def _file_node(self, ami_path):
        """resolve an existing file node, or raise ``ERROR_OBJECT_NOT_FOUND``"""
        rel = self._rel(ami_path)
        node = self.volume.get_file_path_name(rel)
        if node is None:
            raise HandlerError(ERROR_OBJECT_NOT_FOUND)
        return node, rel

    def _open_existing(self, node, rel, mode):
        return self._make_file(node, node.get_file_data(), rel, mode)

    def _file_info(self, node, key):
        if node.is_dir():
            entry_type = HandlerFileInfo.DIR
        else:
            entry_type = HandlerFileInfo.FILE
        size = node.get_size()
        # cdfs counts a file in 2048-byte blocks, whatever its size
        blocks = (size + 2047) // 2048
        owner_uid, owner_gid = node.get_owner()
        return HandlerFileInfo(
            name=node.get_name(),
            entry_type=entry_type,
            protection=node.get_protect(),
            size=size,
            blocks=blocks,
            date=node.get_date(),
            key=key,
            comment=node.get_comment(),
            owner_uid=owner_uid,
            owner_gid=owner_gid,
        )

    def _info_data(self):
        return HandlerInfoData(
            num_blocks=self.volume.get_total_blocks(),
            num_blocks_used=self.volume.get_used_blocks(),
            bytes_per_block=self.blkdev.block_bytes,
            disk_state=HandlerInfoData.DISK_STATE_WRITE_PROTECTED,
        )

    # ----- locks -----

    def locate_object(self, ami_path, exclusive=False):
        node, rel = self._node(ami_path)
        log_handler.info("locate_object: '%s' -> %s", ami_path, node)
        return self._make_lock(node, rel)

    def free_lock(self, lock):
        pass

    def copy_dir(self, lock):
        # ACTION_COPY_DIR replicates any lock (it is LOCATE_OBJECT with an
        # empty name), so it must not require a directory here
        return self._make_lock(lock.node, lock.rel_path)

    def parent(self, lock):
        parent = lock.node.parent
        if parent is None:
            raise HandlerError(ERROR_OBJECT_NOT_FOUND)
        rel = lock.rel_path.rsplit("/", 1)[0] if "/" in lock.rel_path else ""
        return self._make_lock(parent, rel)

    def same_lock(self, a, b):
        return a.handler is b.handler and a.key == b.key

    def examine_object(self, lock):
        return self._file_info(lock.node, 0)

    def examine_next(self, lock, key):
        if not lock.node.is_dir():
            raise HandlerError(ERROR_OBJECT_WRONG_TYPE)
        entries = lock.get_entries()
        if entries is None:
            entries = lock.node.get_entries_sorted_by_name()
            lock.set_entries(entries)
        if key < len(entries):
            return self._file_info(entries[key], key + 1)
        lock.reset_entries()
        raise HandlerError(ERROR_NO_MORE_ENTRIES)

    def info(self, lock):
        return self._info_data()

    def disk_info(self, lock):
        return self._info_data()

    def fh_from_lock(self, lock, mode=MODE_OLDFILE):
        if lock.node.is_dir():
            raise HandlerError(ERROR_OBJECT_WRONG_TYPE)
        return self._open_existing(lock.node, lock.rel_path, mode)

    def parent_fh(self, fh):
        parent = fh.node.parent
        if parent is None:
            raise HandlerError(ERROR_OBJECT_NOT_FOUND)
        rel = fh.rel_path.rsplit("/", 1)[0] if "/" in fh.rel_path else ""
        return self._make_lock(parent, rel)

    def copy_dir_fh(self, fh):
        # ACTION_COPY_DIR_FH locks the file opened by the handle
        return self._make_lock(fh.node, fh.rel_path)

    # ----- files -----

    def find_input(self, ami_path):
        node, rel = self._file_node(ami_path)
        return self._open_existing(node, rel, MODE_OLDFILE)

    def find_output(self, ami_path, mode=MODE_NEWFILE):
        self._check_writable()

    def find_update(self, ami_path):
        self._check_writable()

    def read(self, fh, size):
        return fh.read(size)

    def write(self, fh, data):
        self._check_writable()

    def seek(self, fh, offset, whence):
        try:
            new_pos = fh.seek(offset, whence)
        except (OSError, ValueError):
            raise HandlerError(ERROR_SEEK_ERROR)
        file_size = len(fh.data)
        if new_pos > file_size:
            fh.pos = file_size
            return -2
        return new_pos

    def set_file_size(self, fh, size, mode):
        self._check_writable()

    def flush(self, fh):
        pass

    def end(self, fh):
        pass

    # ----- names -----

    def delete_object(self, ami_path):
        self._check_writable()

    def rename_object(self, old_path, new_path):
        self._check_writable()

    def set_protect(self, ami_path, mask):
        self._check_writable()

    def set_comment(self, ami_path, comment):
        self._check_writable()

    def set_owner(self, lock, path, owner):
        self._check_writable()

    def set_date(self, ami_path, date):
        self._check_writable()

    def create_dir(self, ami_path):
        self._check_writable()

    # ----- links -----

    def make_link(self, lock, name, dest, soft):
        # a CD-ROM has no links and is read-only
        self._check_writable()

    def read_link(self, lock, path, size):
        raise HandlerError(ERROR_OBJECT_WRONG_TYPE)

    # ----- volume maintenance -----

    def rename_disk(self, new_name):
        self._check_writable()

    def format(self, vol_name, dos_type):
        self._check_writable()

    def write_protect(self, enable):
        # a CD-ROM is always write protected; ACTION_WRITE_PROTECT cannot
        # clear that
        self.write_protected = True
        self.read_only = True

    # ----- objects / metadata -----

    def examine_fh(self, fh):
        return self._file_info(fh.node, 0)


def open_cdrom_blkdev(image, *, img=None, read_only=True):
    """open a block device for a CD-ROM image file

    A CD-ROM image is a flat 2048-byte-block device. ``img`` overrides the
    type detection; the default (``iso``) is the ISO9660 block layout.
    """
    options = {"type": img if img is not None else "iso"}
    return BlkDevFactory().open(image, read_only=read_only, options=options)
