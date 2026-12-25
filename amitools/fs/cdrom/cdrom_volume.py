"""Facade over the ISO9660 readers.

``CdromVolume`` is the entry point the ``cdrom`` handler uses. By default it
wraps the built-in, pure-Python :class:`~amitools.fs.cdrom.iso9660_volume`
reader. ``pycdlib`` (when importable and requested) is an optional second
backend; see :mod:`amitools.fs.cdrom.pycdlib_backend`.
"""

from .iso9660_volume import ISO9660Volume

# the backend names ``CdromVolume`` accepts
BACKEND_BUILTIN = "builtin"
BACKEND_PYCDLIB = "pycdlib"


class CdromVolume:
    """a read-only CD-ROM file system on a 2048-byte block device

    The public surface is the one the handler needs (``open``/``close``,
    ``get_volume_name``, ``get_root_dir``, ``get_path_name``, ...); it is
    delegated to the chosen backend.
    """

    def __init__(self, blkdev, backend=BACKEND_BUILTIN):
        self.blkdev = blkdev
        self.backend = backend
        self.reader = None

    def __getattr__(self, name):
        # delegate everything else to the opened reader
        reader = self.__dict__.get("reader")
        if reader is not None:
            try:
                return getattr(reader, name)
            except AttributeError:
                pass
        raise AttributeError(
            "%r object has no attribute %r" % (type(self).__name__, name)
        )

    def open(self):
        self.reader = self._open_reader()
        return self

    def _open_reader(self):
        if self.backend == BACKEND_PYCDLIB:
            from .pycdlib_backend import open_pycdlib_volume

            return open_pycdlib_volume(self.blkdev)
        return ISO9660Volume(self.blkdev).open()

    def close(self):
        if self.reader is not None:
            self.reader.close()
            self.reader = None

    @property
    def valid(self):
        return self.reader is not None and self.reader.valid
