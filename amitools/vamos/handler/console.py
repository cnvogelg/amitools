"""CONSOLE: device handler.

``CONSOLE:`` (and its alias ``*``) is the AmigaDOS console device. In vamos
the console is the host's standard input/output. The handler is thin: it builds
one bidirectional :class:`~amitools.vamos.console.device.ConsoleUnit` over a host
:class:`~amitools.vamos.console.backend.HostBackend`, and drives it through DOS
packets. The console.device engine (the buffer modes, the ESC/CSI and Latin-1
conversions, the line editor) lives in :mod:`amitools.vamos.console`; the DOS
layer only ever sees a plain byte stream.
"""

import sys

from .base import (
    ERROR_OBJECT_NOT_FOUND,
    MODE_NEWFILE,
    DeviceLock,
    Handler,
    HandlerError,
    HandlerFile,
    HandlerInfoData,
)
from amitools.vamos.console.backend import get_host_backend, get_tty_state
from amitools.vamos.console.device import (
    ConsoleUnit,
    ConsoleUnitConfig,
    ConsoleUnitOptions,
)
from amitools.vamos.console.geometry import ConsoleGeometry, ReplyQueue

# ``id_DiskType`` the V47 shell expects from a real console handler: "CON\0".
# SetMode(fh, 2) alone does not enable medium mode; the shell additionally
# probes ACTION_DISK_INFO and only accepts medium mode when the disk type is
# this value (see the Shell-Seg medium-mode check at 0x65bc).
CONSOLE_DISK_TYPE = 0x434F4E00  # 'CON\0'

# the console stream is the console.device engine. The name is kept as an alias:
# the tests (and the remote client) import ``ConsoleStream``.
ConsoleStream = ConsoleUnit


class ConsoleFile(HandlerFile):
    """open ``CONSOLE:`` handle backed by a console unit.

    The unit is bidirectional (as on AmigaOS); the *direction* belongs to the
    open, so an input open and an output open over the same unit are told apart
    here (``direction`` is ``"in"`` or ``"out"``). AmigaDOS uses it to redirect
    a read on the output handle to the input side and vice versa.
    """

    need_close = False

    def __init__(self, stream, name, auto_flush=False, direction=None):
        super().__init__(key=name.lower())
        self.fobj = stream
        self.name = name
        self.auto_flush = auto_flush
        self.direction = direction


class ConsoleHandler(Handler):
    """device handler for ``CONSOLE:`` / ``*``"""

    def __init__(
        self,
        name,
        console_config=None,
        break_handler=None,
        geometry=None,
        reply=None,
        backend_factory=None,
    ):
        super().__init__(name, is_filesystem=False)
        # the shared console configuration (backend selector, medium mode,
        # break signals, raw door, palette); shared with console.device
        self._config = console_config or ConsoleUnitConfig()
        # one bidirectional unit shared by all console opens
        self._console = None
        # called with the exec break signal mask for Ctrl+C/D/E/F
        self._break_handler = break_handler
        # how the unit builds its host backend: None uses the host's
        # stdin/stdout; a factory (a remote or null backend) owns its own
        # transport and tty state
        self._backend_factory = backend_factory
        # the tty state captured before the unit takes the tty over (so a
        # restore returns to the original cooked mode)
        self._tty_state = None
        # the console reports (window/device status answers) the output
        # translator generates and the read side drains, and the window
        # geometry they are built from. Both are shared with console.device so
        # a window-status request made through either face is answered on the
        # same read stream and follows the same resize
        self._reply = reply if reply is not None else ReplyQueue()
        self._geometry = geometry

    def _make_backend(self, cfg):
        """resolve the unit's host backend

        A ``backend_factory`` (a remote or null backend) owns its own transport
        and tty state. Otherwise the host's stdin/stdout are used with the
        shared tty state captured before the unit takes the tty over.
        """
        if self._backend_factory is not None:
            return self._backend_factory(cfg)
        # capture the original (cooked) tty state before the unit takes
        # the tty over for the break signals
        if self._tty_state is None:
            self._tty_state = get_tty_state(sys.stdin.buffer)
        return get_host_backend(
            backend=cfg.backend,
            in_obj=sys.stdin.buffer,
            out_obj=sys.stdout.buffer,
            tty_state=self._tty_state,
            capture_signals=cfg.ctrl_signals,
            raw_console=cfg.raw_console,
            console_scale=cfg.scale,
            console_aspect=cfg.aspect,
        )

    def _unit(self):
        """build the one bidirectional unit lazily"""
        if self._console is None:
            cfg = self._config
            backend = self._make_backend(cfg)
            if self._geometry is None:
                self._geometry = ConsoleGeometry(backend.fileno())
            options = ConsoleUnitOptions.from_config(
                cfg,
                break_handler=self._break_handler,
                reply_queue=self._reply,
                geometry=self._geometry,
            )
            self._console = ConsoleUnit(backend, options)
        return self._console

    # --- device root lock ---

    def locate_object(self, ami_path, exclusive=False):
        # only the device root exists; ``CONSOLE:foo`` is still openable but
        # has no object to lock
        if ami_path:
            raise HandlerError(ERROR_OBJECT_NOT_FOUND)
        lock = DeviceLock(self.name)
        lock.handler = self
        return lock

    def free_lock(self, lock):
        pass

    def find_input(self, ami_path):
        return ConsoleFile(self._unit(), "CON", direction="in")

    def find_output(self, ami_path, mode=MODE_NEWFILE):
        return ConsoleFile(self._unit(), "CON", auto_flush=True, direction="out")

    def find_update(self, ami_path):
        return ConsoleFile(self._unit(), "CON", auto_flush=True, direction="out")

    # ----- file ops (packet-backed) -----

    def read(self, fh, size):
        # A console is bidirectional: a Read on any handle reads the console
        # input. The V47 shell relies on this: it reads the TAB-Report header
        # from Input() but the report's <line> bytes from Output(). read1
        # returns whatever is available without waiting to fill the request.
        return fh.fobj.read1(size)

    def write(self, fh, data):
        return fh.fobj.write(data)

    def flush(self, fh):
        fh.fobj.flush()

    def end(self, fh):
        # never close the shared host stream (ConsoleFile.need_close is False)
        pass

    def set_mode(self, fh, mode):
        # the console buffer mode configures the tty; the mode is a property of
        # the console, not of a single open handle
        return self._unit().set_mode(mode)

    def disk_info(self, lock):
        # a console is a device, not a volume: it reports the "CON\0" disk
        # type. The V47 shell confirms medium mode by first calling SetMode(2)
        # and, only if that succeeds, checking this type against "CON\0". So
        # with medium mode disabled the shell already falls back to cooked mode
        # when SetMode(2) is rejected; reporting a plain 0 here keeps the
        # advertised type consistent with the capability the console accepts.
        disk_type = CONSOLE_DISK_TYPE if self._config.medium_mode else 0
        return HandlerInfoData(disk_type=disk_type)

    def undisk_info(self, info):
        # the caller owns the InfoData; nothing to release (see Handler)
        pass

    def wait_for_char(self, fh, timeout):
        return self._unit().wait_for_char(timeout)

    def force_chars(self, data):
        """inject characters as if typed (ACTION_FORCE)

        The shell uses this to feed a TAB expansion or a history entry back
        into the console. Returns the number of characters accepted or -1 if
        the full medium-mode editor is not engaged (the reader has not asked
        for medium mode, so the host tty is still in charge).
        """
        return self._unit().force_chars(data)

    def shutdown(self):
        # the unit's close releases the geometry install it took (the shared
        # geometry is reference-counted, so console.device keeps its own)
        if self._console is not None:
            self._console.close()
            self._console = None
