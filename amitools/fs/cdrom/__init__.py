"""A pure-Python, read-only ISO9660 / CD-ROM reader.

The package implements the parts of ISO9660 an Amiga CD-ROM uses:

* the Primary Volume Descriptor and the directory tree,
* the Rock Ridge (RRIP) extensions in each record's System Use Area,
* the Amiga ``AS`` System Use entry (protection bits and comment).

``CdromVolume`` is the facade the ``cdrom`` handler uses; the built-in
``ISO9660Volume`` is the default reader and ``pycdlib`` (when installed) is an
optional second backend.
"""

from .cdrom_volume import BACKEND_BUILTIN, BACKEND_PYCDLIB, CdromVolume
from .iso9660_dir import ISO9660Dir
from .iso9660_file import ISO9660File
from .iso9660_record import ISO9660Record
from .iso9660_volume import DOS_TYPE_ISO, ISO9660Volume

__all__ = [
    "BACKEND_BUILTIN",
    "BACKEND_PYCDLIB",
    "CdromVolume",
    "DOS_TYPE_ISO",
    "ISO9660Dir",
    "ISO9660File",
    "ISO9660Record",
    "ISO9660Volume",
]
