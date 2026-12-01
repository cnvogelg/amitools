"""``trackdisk.device`` implementation for vamos.

vamos does not emulate Amiga floppy hardware, but it can serve a real floppy
image (``.adf``/``.adz``) through ``trackdisk.device`` so software that talks
to the device directly (disk copiers, games, ...) works. The block-command
handling is shared with :class:`~amitools.vamos.lib.ScsiDevice.ScsiDevice`;
without a configured floppy the device keeps its historical stub behaviour
(``BeginIO`` is rejected instead of inventing disk data).
"""

from amitools.vamos.libcore import LibImpl
from amitools.vamos.lib.ScsiDevice import ScsiDevice
from amitools.vamos.libstructs.exec_ import IORequestStruct

# trackdisk.device error code (from trackdisk.h)
TDERR_NotSpecified = 20


class TrackdiskDevice(LibImpl):
    """Serve floppy images on the trackdisk units (``DF0``..``DF3``).

    ``provider`` is a backend provider with ``get_backend(unit)``; without one
    the device is the boot stub that rejects every I/O request.
    """

    def __init__(self, provider=None, debug=False):
        super().__init__()
        self.debug = debug
        self._impl = None
        if provider is not None:
            self._impl = ScsiDevice(provider, debug=debug)

    def get_version(self):
        return 40

    def setup_lib(self, ctx, base_addr):
        if self._impl is not None:
            self._impl.setup_lib(ctx, base_addr)

    def finish_lib(self, ctx):
        if self._impl is not None:
            self._impl.finish_lib(ctx)

    def open_lib(self, ctx, open_cnt):
        if self._impl is not None:
            self._impl.open_lib(ctx, open_cnt)

    def close_lib(self, ctx, open_cnt):
        if self._impl is not None:
            self._impl.close_lib(ctx, open_cnt)

    def open_dev(self, ctx, io_request, unit, flags):
        if self._impl is not None:
            return self._impl.open_dev(ctx, io_request, unit, flags)
        return 0

    def close_dev(self, ctx, io_request):
        if self._impl is not None:
            self._impl.close_dev(ctx, io_request)

    def BeginIO(self, ctx, io_request):
        if self._impl is not None:
            return self._impl.BeginIO(ctx, io_request)
        io = IORequestStruct(ctx.mem, io_request)
        io.error.val = TDERR_NotSpecified
        return 0

    def AbortIO(self, ctx, io_request):
        if self._impl is not None:
            return self._impl.AbortIO(ctx, io_request)
        return 0
