"""vamos device implementations and the shared command dispatcher.

The package is the home for device implementations (``input.device``,
``timer.device``, ``scsi.device``, ...) and for the :class:`DeviceImpl`
framework they are built on.  The framework lives in :mod:`amitools.vamos.dev.base`
and holds the exec/io.h command and error constants, the ``@device_command``
decorator and the ``DeviceImpl`` base class.
"""

from .base import (
    CMD_INVALIDATE,
    CMD_RESET,
    CMD_READ,
    CMD_WRITE,
    CMD_UPDATE,
    CMD_CLEAR,
    CMD_STOP,
    CMD_START,
    CMD_FLUSH,
    CMD_NONSTD,
    IOF_QUICK,
    IOERR_OPENFAIL,
    IOERR_ABORTED,
    IOERR_NOCMD,
    IOERR_BADLENGTH,
    IOERR_BADADDRESS,
    IOERR_UNITBUSY,
    IOERR_SELFTEST,
    DeviceImpl,
    UnitState,
    device_command,
)

__all__ = [
    "CMD_INVALIDATE",
    "CMD_RESET",
    "CMD_READ",
    "CMD_WRITE",
    "CMD_UPDATE",
    "CMD_CLEAR",
    "CMD_STOP",
    "CMD_START",
    "CMD_FLUSH",
    "CMD_NONSTD",
    "IOF_QUICK",
    "IOERR_OPENFAIL",
    "IOERR_ABORTED",
    "IOERR_NOCMD",
    "IOERR_BADLENGTH",
    "IOERR_BADADDRESS",
    "IOERR_UNITBUSY",
    "IOERR_SELFTEST",
    "DeviceImpl",
    "UnitState",
    "device_command",
]
