"""``console.device`` implementation for vamos.

This is the AmigaOS-compatible face of the renderer-agnostic
:class:`~amitools.vamos.console.device.ConsoleDevice` engine. Opening a unit
builds a :class:`~amitools.vamos.console.device.ConsoleUnit` over the host tty
(a windowed open maps onto the host terminal -- a convenience divergence from
AmigaOS, where it would need an Intuition window) using the shared
:class:`~amitools.vamos.console.device.ConsoleUnitConfig` the lib manager
publishes on the context; unit ``-1`` (``CONU_LIBRARY``) opens no console and
only exposes the conversion vectors.

The device protocol (``OpenDevice``/``CloseDevice``/``DoIO``/``AbortIO`` and the
``CD_*KEYMAP`` commands) lives in the engine; this class is the thin LibImpl
adapter that reads and writes the guest ``IORequest`` and routes
``RawKeyConvert``/``CDInputHandler``.
"""

import sys

from amitools.vamos.console.backend import get_host_backend
from amitools.vamos.console.device import (
    CMD_WRITE,
    CONU_LIBRARY,
    CONU_LIBRARY_ADDR,
    IOERR_ABORTED,
    IOERR_OPENFAIL,
    IOF_QUICK,
    ConsoleDevice as _ConsoleDevice,
    ConsoleUnit,
    ConsoleUnitConfig,
    ConsoleUnitOptions,
    make_console_break_handler,
)
from amitools.vamos.libcore import LibImpl
from amitools.vamos.libstructs import IORequestStruct


def _make_unit_from_config(
    config, scheduler, number, flags, geometry=None, reply_queue=None
):
    """build a console unit over the host tty honoring the shared config.

    A windowed open maps onto the host terminal; the backend selector, the
    buffer-mode settings, the raw-door flag and the palette come from the
    shared :class:`ConsoleUnitConfig` the lib manager publishes on the context
    (the same one the ``CONSOLE:`` handler uses). The Ctrl+C/D/E/F break signals
    are delivered through a handler built from the ``scheduler``. The shared
    window geometry and report queue (also published on the context) make the
    device answer ``CSI 0 q`` / ``CSI 6 n`` and follow a host resize. With no
    config the automatic backend and the defaults are used.
    """
    if config is None:
        config = ConsoleUnitConfig()
    backend = get_host_backend(
        backend=config.backend,
        in_obj=sys.stdin.buffer,
        out_obj=sys.stdout.buffer,
        capture_signals=config.ctrl_signals,
        raw_console=config.raw_console,
        console_scale=config.scale,
        console_aspect=config.aspect,
    )
    break_handler = (
        make_console_break_handler(scheduler) if scheduler is not None else None
    )
    options = ConsoleUnitOptions.from_config(
        config,
        break_handler=break_handler,
        reply_queue=reply_queue,
        geometry=geometry,
    )
    return ConsoleUnit(backend, options)


class ConsoleDevice(LibImpl):
    """the ``console.device`` LibImpl: the engine plus the IORequest adapter"""

    def __init__(self, make_unit=None):
        super().__init__()
        # an explicit factory (tests, embedders) overrides the shared config
        self._make_unit = make_unit
        # resolved from the context on the first open: the shared console
        # configuration, the scheduler (for the break signals) and the shared
        # window geometry + report queue (so the device answers the window
        # status requests and follows a resize like the CONSOLE: handler)
        self._config = None
        self._scheduler = None
        self._geometry = None
        self._reply = None
        self._engine = _ConsoleDevice(self._make_unit_for_open)

    def _make_unit_for_open(self, number, flags):
        if self._make_unit is not None:
            return self._make_unit(number, flags)
        return _make_unit_from_config(
            self._config,
            self._scheduler,
            number,
            flags,
            geometry=self._geometry,
            reply_queue=self._reply,
        )

    def open_dev(self, ctx, io_request, unit, flags):
        # the lib manager publishes the shared console config and the scheduler
        # on the context, so console.device drives the same backend and settings
        # as the CONSOLE: handler; the shared geometry and reply queue let it
        # answer CSI 0 q / CSI 6 n on the same read stream
        self._config = getattr(ctx, "console", None)
        self._scheduler = getattr(ctx, "scheduler", None)
        self._geometry = getattr(ctx, "console_geometry", None)
        self._reply = getattr(ctx, "console_reply", None)
        # the guest passes the library unit as 0xFFFFFFFF; the engine speaks
        # signed unit numbers (CONU_LIBRARY == -1)
        unit &= 0xFFFFFFFF
        if unit == CONU_LIBRARY_ADDR:
            unit = CONU_LIBRARY
        unit_addr = self._engine.open_unit(ctx, unit, flags)
        if unit_addr is None:
            return IOERR_OPENFAIL
        IORequestStruct(ctx.mem, io_request).unit.aptr = unit_addr
        return 0

    def close_dev(self, ctx, io_request):
        io = IORequestStruct(ctx.mem, io_request)
        if io.unit.aptr:
            self._engine.close_unit(ctx, io.unit.aptr)
            io.unit.aptr = 0

    def BeginIO(self, ctx, io_request):
        io = IORequestStruct(ctx.mem, io_request)
        command = io.command.val
        length = io.length.val
        data = io.data.val
        error, actual = self._engine.dispatch(ctx, io.unit.aptr, command, length, data)
        io.error.val = error
        io.actual.val = actual
        io.flags.val |= IOF_QUICK
        if error == 0 and command == CMD_WRITE:
            # CMD_WRITE reports the bytes written: io_Length is zero and
            # io_Data is the original pointer plus io_Actual (console.device
            # CMD_WRITE autodoc)
            io.length.val = 0
            io.data.val = data + actual
        return 0

    def AbortIO(self, ctx, io_request):
        if io_request:
            io = IORequestStruct(ctx.mem, io_request)
            io.error.val = IOERR_ABORTED
            io.actual.val = 0
            io.flags.val |= IOF_QUICK
        return 0

    def RawKeyConvert(self, ctx, events, buffer, length, keyMap):
        # a negative length is treated as a huge count that can never be
        # satisfied, exactly like AROS comparing against a signed BufLength
        length &= 0xFFFFFFFF
        if length & 0x80000000:
            return -1
        return self._engine.raw_key_convert(ctx, events, buffer, length, keyMap)

    def CDInputHandler(self, ctx, events, consoleDevice):
        return self._engine.input_handler(ctx, events, consoleDevice)

    def finish_lib(self, ctx):
        self._engine.shutdown(ctx)
