"""``trackdisk.device`` implementation for vamos.

vamos does not emulate Amiga floppy hardware, but it can serve a real floppy
image (``.adf``/``.adz``) through ``trackdisk.device`` so software that talks
to the device directly (disk copiers, games, ...) works.  The block-command
handling is shared with :class:`~amitools.vamos.dev.scsi_device.ScsiDevice`;
without a configured floppy the device keeps its historical stub behaviour
(``BeginIO`` is rejected instead of inventing disk data).
"""

from amitools.vamos.libstructs import IORequestStruct

from .scsi_device import TDERR_NOT_SPECIFIED, ScsiDevice

# trackdisk.device error code (from trackdisk.h)
TDERR_NotSpecified = TDERR_NOT_SPECIFIED


class TrackdiskDevice(ScsiDevice):
    """Serve floppy images on the trackdisk units (``DF0``..``DF3``).

    ``provider`` is a backend provider with ``get_backend(unit)``; without one
    the device is the boot stub that rejects every I/O request.
    """

    device_name = "trackdisk.device"

    def __init__(self, provider=None, debug=False):
        super().__init__(provider, debug=debug)

    def _is_stub(self):
        return self.backend_provider is None and self.backend is None

    def open_dev(self, ctx, io_request, unit, flags):
        # the boot stub has no units to bind: opening always succeeds
        if self._is_stub():
            return 0
        return super().open_dev(ctx, io_request, unit, flags)

    def BeginIO(self, ctx, io_request):
        if self._is_stub():
            io = IORequestStruct(ctx.mem, io_request)
            io.error.val = TDERR_NotSpecified
            return 0
        return super().BeginIO(ctx, io_request)
