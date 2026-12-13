"""Disk image support for programs running under vamos."""

from .backend import (
    FLOPPY_DEVICE,
    SCSI_DEVICE,
    BlockBackend,
    DiskImage,
    DiskPartition,
    DosDevice,
    EmptyFloppy,
    HostFileLock,
    RawDiskImage,
    open_disk_backend,
)
from .session import DiskSession
from .control import DiskControlError, DiskController
from .spec import DiskSpec
from .locking import PartitionFileLock

__all__ = [
    "BlockBackend",
    "DiskControlError",
    "DiskController",
    "DiskImage",
    "DiskPartition",
    "DiskSession",
    "DiskSpec",
    "DosDevice",
    "EmptyFloppy",
    "FLOPPY_DEVICE",
    "HostFileLock",
    "PartitionFileLock",
    "RawDiskImage",
    "SCSI_DEVICE",
    "open_disk_backend",
]
