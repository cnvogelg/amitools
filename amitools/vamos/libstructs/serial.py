"""Serial device request layout and constants from ``devices/serial.h``.

``struct IOExtSer`` is ``struct IOStdReq`` (the 0x30-byte ``IORequestStruct``)
plus the serial extension, for a total of 0x52 bytes.  The ``IOSer`` subfield
aliases expose the common IOStdReq fields (``io_Actual``, ``io_Length``, ...)
directly on the struct, so a handler can read ``io.length``/``io.data`` just
like the other devices.

The module also carries the ``SDCMD_*`` commands, the ``SERF_*``/``SEXTF_*``
flags, the ``io_Status`` bits and the ``SerErr_*`` error codes.
"""

from amitools.vamos.astructs import AmigaStruct, AmigaStructDef
from amitools.vamos.astructs.scalar import UBYTE, ULONG, UWORD

from .exec_ import IORequestStruct


# --- commands (devices/serial.h, above CMD_NONSTD) ---

SDCMD_QUERY = 9  # CMD_NONSTD
SDCMD_BREAK = 10
SDCMD_SETPARAMS = 11

# --- New Style Device (exec/io.h) ---

NSCMD_DEVICEQUERY = 0x4000
NSDEVTYPE_SERIAL = 9

# --- io_SerFlags (devices/serial.h) ---

SERF_XDISABLED = 1 << 7
SERF_EOFMODE = 1 << 6
SERF_SHARED = 1 << 5
SERF_RAD_BOOGIE = 1 << 4
SERF_QUEUEDBRK = 1 << 3
SERF_7WIRE = 1 << 2
SERF_PARTY_ODD = 1 << 1
SERF_PARTY_ON = 1 << 0

# --- io_ExtFlags (devices/serial.h) ---

SEXTF_MSPON = 1 << 1
SEXTF_MARK = 1 << 0

# --- io_Status bits ---
# The cable/line status bits (RI, DSR, CTS, CD, RTS, DTR) are active low, so a
# set bit means the line is de-asserted.
IO_STATF_RI = 1 << 2
IO_STATF_DSR = 1 << 3
IO_STATF_CTS = 1 << 4
IO_STATF_CD = 1 << 5
IO_STATF_RTS = 1 << 6
IO_STATF_DTR = 1 << 7
# The remaining status bits are high active.
IO_STATF_OVERRUN = 1 << 8
IO_STATF_WROTEBREAK = 1 << 9
IO_STATF_READBREAK = 1 << 10
IO_STATF_XOFFWRITE = 1 << 11
IO_STATF_XOFFREAD = 1 << 12

# --- error codes (devices/serial.h) ---

SerErr_DevBusy = 1
SerErr_BaudMismatch = 2
SerErr_InvBaud = 3
SerErr_BufErr = 4
SerErr_InvParam = 5
SerErr_LineErr = 6
SerErr_NotOpen = 7
SerErr_PortReset = 8
SerErr_ParityErr = 9
SerErr_InitErr = 10
SerErr_TimerErr = 11
SerErr_BufOverflow = 12
SerErr_NoDSR = 13
SerErr_NoCTS = 14
SerErr_DetectedBreak = 15
SerErr_UnitBusy = 16

# --- defaults ---

SER_DEFAULT_CTLCHAR = 0x11130000
SER_DEFAULT_BRK_TIME = 250000
SER_MIN_BUF_LEN = 512


@AmigaStructDef
class IOTArrayStruct(AmigaStruct):
    """``struct IOTArray``: the eight termination characters as two ULONGs."""

    _format = [
        (ULONG, "TermArray0"),
        (ULONG, "TermArray1"),
    ]


@AmigaStructDef
class IOExtSerStruct(AmigaStruct):
    _format = [
        (IORequestStruct, "IOSer"),  # the 0x30 IOStdReq
        (ULONG, "io_CtlChar"),  # xON, xOFF, INQ, ACK control chars
        (ULONG, "io_RBufLen"),  # size of the read buffer in bytes
        (ULONG, "io_ExtFlags"),  # SEXTF_MSPON, SEXTF_MARK
        (ULONG, "io_Baud"),  # baud rate
        (ULONG, "io_BrkTime"),  # break duration in microseconds
        (IOTArrayStruct, "io_TermArray"),  # 8 termination chars
        (UBYTE, "io_ReadLen"),  # bits per read character (7/8)
        (UBYTE, "io_WriteLen"),  # bits per write character (7/8)
        (UBYTE, "io_StopBits"),  # stop bits (1/2)
        (UBYTE, "io_SerFlags"),  # SERF_* flags
        (UWORD, "io_Status"),  # line/register status (SDCMD_QUERY)
    ]
    _subfield_aliases = {
        "message": "IOSer.io_Message",
        "device": "IOSer.io_Device",
        "unit": "IOSer.io_Unit",
        "command": "IOSer.io_Command",
        "flags": "IOSer.io_Flags",
        "error": "IOSer.io_Error",
        "actual": "IOSer.io_Actual",
        "length": "IOSer.io_Length",
        "data": "IOSer.io_Data",
        "offset": "IOSer.io_Offset",
    }
