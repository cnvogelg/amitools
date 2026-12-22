"""A pure-Python, read-only ISO9660 / CD-ROM reader.

The package implements the parts of ISO9660 an Amiga CD-ROM uses:

* the Primary Volume Descriptor and the directory tree,
* the Rock Ridge (RRIP) extensions in each record's System Use Area,
* the Amiga ``AS`` System Use entry (protection bits and comment).

``CdromVolume`` is the facade the ``cdrom`` handler uses; the built-in
``ISO9660Volume`` is the default reader and ``pycdlib`` (when installed) is an
optional second backend.
"""

from .CdromVolume import BACKEND_BUILTIN, BACKEND_PYCDLIB, CdromVolume
from .ISO9660Dir import ISO9660Dir
from .ISO9660File import ISO9660File
from .ISO9660Record import ISO9660Record
from .ISO9660Volume import DOS_TYPE_ISO, ISO9660Volume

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
