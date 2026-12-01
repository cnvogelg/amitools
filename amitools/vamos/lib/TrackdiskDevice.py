"""Minimal trackdisk.device stub.

vamos does not emulate Amiga floppy hardware. The device is, however, part of
the standard boot DeviceList on a real Amiga, and some libraries (e.g.
xvs.library) refuse to initialize when it is missing. This stub keeps the
device present; I/O requests are rejected instead of inventing disk data.
"""

from amitools.vamos.libcore import LibImpl
from amitools.vamos.libstructs.exec_ import IORequestStruct

# trackdisk.device error code (from trackdisk.h)
TDERR_NotSpecified = 20


class TrackdiskDevice(LibImpl):
    def BeginIO(self, ctx, io_request):
        io = IORequestStruct(ctx.mem, io_request)
        io.error.val = TDERR_NotSpecified
        return 0

    def AbortIO(self, ctx, io_request):
        return 0
