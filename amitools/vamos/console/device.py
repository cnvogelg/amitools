"""The console.device engine (``ConsoleUnit`` and ``ConsoleDevice``).

A :class:`ConsoleUnit` is the renderer-agnostic core of the Amiga console: it
owns the buffer mode, the ordered read stream (the completed input lines and the
medium-mode TAB Reports), the console report queue, the window geometry and the
ESC/CSI translation, and it moves bytes through a
:class:`~amitools.vamos.console.backend.HostBackend`. As on AmigaOS it is *one*
bidirectional unit: the same object reads the host's keys and writes the Amiga
output stream. The ``CONSOLE:`` handler drives it through DOS packets; a real
``console.device`` LibImpl drives the same engine with a different backend.

The medium-mode *editing* loop is the con-handler side
(:class:`~amitools.vamos.console.medium.MediumEditor`); the unit injects it and
lets it fill the read stream through :meth:`ConsoleUnit.report` /
:meth:`ConsoleUnit.queue_line`, so the console.device side keeps ownership of
the report wire format and of the reader's byte order.

:class:`ConsoleDevice` is the device on top of the units: it owns one
:class:`ConsoleUnit` per open unit (``CONU_STANDARD``/``CHARMAP``/``SNIPMAP``)
plus the ``CONU_LIBRARY`` library unit, implements the ``CMD_*``/``CD_*KEYMAP``
protocol, ``RawKeyConvert`` and ``CDInputHandler``. It never touches the host
tty itself; the injected ``make_unit`` builds each unit over a backend.

The backend is the whole host side: it owns the host stream(s), the termios/raw
mode, the host byte mapping and it reports the host's encoding. The engine owns
the Amiga side: the ESC/CSI translation
(:class:`~amitools.vamos.console.esc.AmigaToHost` /
:class:`~amitools.vamos.console.esc.HostToAmiga`) and the Latin-1 <-> UTF-8
charset translation (see :mod:`amitools.vamos.console.charset`), in both
directions.

The ESC/CSI translation runs only for a host tty -- a raw door pipe or a
redirected file passes its bytes through untouched -- unless a caller forces
either direction (a remote backend that is not a tty but still speaks the Amiga
sequences). The charset translation follows the encoding the backend reports:
``None`` (a raw door or a byte stream) means pass the bytes through.
"""

from amitools.vamos.dev.base import (
    CMD_CLEAR,
    CMD_NONSTD,
    CMD_READ,
    CMD_WRITE,
    IOERR_BADADDRESS,
    IOERR_BADLENGTH,
    IOERR_NOCMD,
)
from amitools.vamos.libstructs import UnitStruct

from . import keymap as _keymap
from .charset import (
    Latin1ToUtf8Converter,
    Utf8ToLatin1Converter,
    is_utf8,
)
from .esc import CSI_C1, AmigaToHost, HostToAmiga
from .medium import MediumEditor
from .modes import SCREEN_MODE_COOKED, SCREEN_MODE_MEDIUM, SCREEN_MODE_RAW
from .palette import parse_palette

# console.device unit numbers (devices/conunit.h)
CONU_LIBRARY = -1
CONU_STANDARD = 0
CONU_CHARMAP = 1
CONU_SNIPMAP = 3

# the io_Unit value the library unit (CONU_LIBRARY) reports
CONU_LIBRARY_ADDR = 0xFFFFFFFF

# open flags (devices/conunit.h)
CONFLAG_DEFAULT = 0
CONFLAG_NODRAW_ON_NEWSIZE = 1

# console.device private commands (devices/console.h); the CMD_* and IOERR_*
# constants come from the shared dev/base.py (exec/io.h + exec/errors.h)
CD_ASKKEYMAP = CMD_NONSTD + 0
CD_SETKEYMAP = CMD_NONSTD + 1
CD_ASKDEFAULTKEYMAP = CMD_NONSTD + 2
CD_SETDEFAULTKEYMAP = CMD_NONSTD + 3

# sizeof(struct KeyMap), the buffer the CD_*KEYMAP commands copy
KEYMAP_SIZE = _keymap.KEYMAP_SIZE


def _strlen(mem, addr):
    """the length of a NUL-terminated guest string (``io_Length`` -1)"""
    if not addr:
        return 0
    n = 0
    while mem.r8(addr + n) != 0:
        n += 1
    return n


def make_console_break_handler(scheduler):
    """build the console break handler delivering a break to the running task.

    The console raises the Amiga Ctrl+C/D/E/F break signals through this
    callable, which sets the signal on the scheduler's running task. It is the
    shared wiring used both by the ``CONSOLE:`` handler (built before the
    libraries, so it gets the callable passed in) and by the ``console.device``
    engine (which derives it from the scheduler on its ctx).
    """

    def console_break(signals):
        task = scheduler.get_running_task()
        if task is not None:
            task.set_signal(signals, signals)

    return console_break


class ConsoleUnitConfig:
    """the shared console configuration: the parsed options, as pure data.

    One object is built from the ``console`` config options and shared by the
    ``CONSOLE:`` handler and the ``console.device`` engine, so both resolve the
    same host backend and honour the same buffer-mode, break-signal, raw-door
    and palette settings. It holds *only* parsed configuration; the per-unit
    runtime state (the break handler, the report queue, the geometry) belongs to
    :class:`ConsoleUnitOptions`, built from this config through
    :meth:`ConsoleUnitOptions.from_config`.
    """

    def __init__(
        self,
        backend=None,
        medium_mode=True,
        ctrl_signals=True,
        raw_console=False,
        palette=None,
        scale=2,
        aspect="4:3",
    ):
        # the host backend selector ("auto"/"term"/"ansi"/"dumb"/"full"/"sdl");
        # None lets the unit pick the automatic backend
        self.backend = backend
        # whether medium mode (SetMode(2)) is supported
        self.medium_mode = bool(medium_mode)
        # whether Ctrl+C/D/E/F raise the Amiga console break signals
        self.ctrl_signals = bool(ctrl_signals)
        # treat the console as a raw BBS door connection
        self.raw_console = bool(raw_console)
        # the parsed Amiga colour register -> host colour table
        self.palette = parse_palette(palette)
        # the SDL console window presentation (--console-scale /
        # --console-aspect); unused by the byte and curses backends
        self.scale = scale
        self.aspect = aspect

    @classmethod
    def from_console_cfg(cls, console_cfg):
        """build the config from a parsed ``console`` options object (or None)"""
        if console_cfg is None:
            return cls()
        return cls(
            backend=console_cfg.backend,
            medium_mode=console_cfg.medium_mode,
            ctrl_signals=console_cfg.ctrl_signals,
            raw_console=console_cfg.raw_console,
            palette=console_cfg.palette,
            scale=getattr(console_cfg, "scale", 2),
            aspect=getattr(console_cfg, "aspect", "4:3"),
        )


class ConsoleUnitOptions:
    """the options that configure one :class:`ConsoleUnit`.

    Grouped into one namespace so the unit constructor stays small and a
    handler or a device can carry a single options object. Every value has a
    sensible default, so ``ConsoleUnit(backend)`` builds a plain cooked console.
    The transport lives on the injected backend, not here.
    """

    def __init__(
        self,
        medium_mode=True,
        ctrl_signals=True,
        break_handler=None,
        raw_console=False,
        palette=None,
        reply_queue=None,
        geometry=None,
        out_csi_conv=None,
        in_esc_conv=None,
    ):
        # whether medium mode (SetMode(2)) is supported: when disabled it is
        # reported as unsupported so the shell stays cooked
        self.medium_mode = bool(medium_mode)
        # whether Ctrl+C/D/E/F raise the Amiga console break signals. When on,
        # the interactive input is owned by our editor in every mode so the
        # keys can be intercepted; when off the host tty keeps the input until
        # medium mode is requested (the old behaviour).
        self.ctrl_signals = bool(ctrl_signals)
        # called with the exec break signal mask for Ctrl+C/D/E/F
        self.break_handler = break_handler
        # raw console (--raw-console): the console is a BBS door connection,
        # a raw byte stream.  A tty stays in raw mode (no line editing, no
        # echo) whatever SetMode() asks for; a pipe or socket is an
        # interactive stream read unbuffered, so WaitForChar() can poll it.
        self.raw_console = bool(raw_console)
        # the Amiga colour register -> host colour table for the SGR mapping
        self.palette = palette
        # console reports generated by the output translator (window status /
        # device status answers) are queued here and drained by the read side
        self.reply_queue = reply_queue
        # the shared window geometry (live size + page/line overrides)
        self.geometry = geometry
        # force the ESC/CSI translation on/off instead of following the tty
        # predicate (a remote backend that is not a tty but still speaks the
        # Amiga sequences); None follows the tty predicate
        self.out_csi_conv = out_csi_conv
        self.in_esc_conv = in_esc_conv

    @classmethod
    def from_config(
        cls,
        config,
        break_handler=None,
        reply_queue=None,
        geometry=None,
        out_csi_conv=None,
        in_esc_conv=None,
    ):
        """build the per-unit options from a shared :class:`ConsoleUnitConfig`.

        The config supplies the parsed settings; the caller adds the runtime
        state that is specific to one unit (the break handler, the report
        queue, the window geometry and any forced ESC/CSI translation).
        """
        if config is None:
            config = ConsoleUnitConfig()
        return cls(
            medium_mode=config.medium_mode,
            ctrl_signals=config.ctrl_signals,
            raw_console=config.raw_console,
            palette=config.palette,
            break_handler=break_handler,
            reply_queue=reply_queue,
            geometry=geometry,
            out_csi_conv=out_csi_conv,
            in_esc_conv=in_esc_conv,
        )


class ConsoleUnit:
    """a renderer-agnostic view of the console.device protocol.

    It is one bidirectional unit driven by an injected
    :class:`~amitools.vamos.console.backend.HostBackend` (the whole host side:
    the host stream(s), the termios/raw mode and the byte capabilities). The DOS
    layer wraps it as an ordinary file object. The :class:`ConsoleUnitOptions`
    namespace holds the console-level configuration.
    """

    def __init__(self, backend, options=None):
        if options is None:
            options = ConsoleUnitOptions()
        self.backend = backend
        # the full-screen backend renders into its own screen and needs the raw
        # keys: the host tty is kept raw so echo never corrupts the screen
        self.full_screen = getattr(backend, "full_screen", False)
        # console reports generated by the output translator (window status /
        # device status answers) are queued here and drained by the read side
        self.reply_queue = options.reply_queue
        # the shared window geometry (live size + page/line overrides)
        self.geometry = options.geometry
        self._winch_installed = False
        # the effective size the cursor model was last clamped to (so a resize
        # is applied once per change, not on every I/O call)
        self._geom_size = None
        self.raw_console = options.raw_console
        self.medium_mode = options.medium_mode
        self.ctrl_signals = options.ctrl_signals
        self.break_handler = options.break_handler
        # the full console is engaged either right away (ctrl_signals on, see
        # below) or on demand, the first time the reader asks for medium mode.
        # Once engaged the tty stays raw and our editor owns echo and line
        # editing; until then the host tty owns them.
        self.full = False
        self.editor = None
        # the ordered read stream: the completed lines and TAB Reports the
        # reader may consume. It belongs to the engine (console.device), not to
        # the editing loop, so a report and the lines around it keep their order
        self._input = bytearray()
        self.interactive = backend.is_interactive()

        # the charset translation lives on the engine too: the backend only
        # reports the host's encoding, and we translate the guest's Latin-1 in
        # both directions when the host speaks UTF-8 (a raw door or a redirected
        # byte stream reports no encoding, so its bytes pass through)
        self.latin1_out = (
            Latin1ToUtf8Converter() if is_utf8(backend.out_encoding()) else None
        )
        self.latin1_in = (
            Utf8ToLatin1Converter() if is_utf8(backend.in_encoding()) else None
        )

        # the ESC/CSI translation lives on the engine: a host tty translates, a
        # door or redirected stream passes bytes through. A caller may force
        # either direction (a remote backend that is not a tty but still speaks
        # the Amiga sequences).
        translate_out = (
            backend.is_tty_out()
            if options.out_csi_conv is None
            else bool(options.out_csi_conv)
        )
        translate_in = (
            backend.is_tty_in()
            if options.in_esc_conv is None
            else bool(options.in_esc_conv)
        )
        self.out_conv = self._make_out_conv(options.palette) if translate_out else None
        self.in_conv = (
            HostToAmiga(backend, charset_conv=self.latin1_in) if translate_in else None
        )

        # the tty-only setup runs for a real terminal: a door stream and a
        # redirected file are left as they are
        if backend.is_tty_in():
            # the input side owns the tty, so it also watches SIGWINCH to keep
            # the shared geometry live (a resize changes the bounds report)
            if self.geometry is not None:
                self._winch_installed = self.geometry.install()
            if self.full_screen:
                # a full-screen console owns the whole screen, so the host tty
                # is kept raw and can never do the line editing or echo itself:
                # engage our own editor (cooked) so line editing and echo still
                # work -- a shell that asks for medium mode later turns the TAB
                # reports on, and the cooked fallback a shell uses when medium
                # mode is disabled keeps editing too
                self._engage_editor(medium=False)
            elif self.raw_console:
                # a door reads single keys: raw from the start, no editor;
                # Ctrl+C arrives as the byte 0x03 like on a BBS line
                backend.set_mode(SCREEN_MODE_RAW)
            elif self.ctrl_signals:
                # with break signals on, take over the console input right
                # away so Ctrl+C/D/E/F reach the editor instead of the host
                # tty (which would turn Ctrl+C into SIGINT)
                self._engage_editor(medium=False)
        elif self.full_screen and self.interactive:
            # a full-screen console with no host tty (the SDL window) owns the
            # whole screen and all of its input, so engage our own editor
            # (cooked) right away, exactly like the curses full-screen console
            # does on a tty
            self._engage_editor(medium=False)

    def _make_out_conv(self, palette):
        """build the output translator for the host backend"""
        reply = self.reply_queue.push if self.reply_queue is not None else None
        # a rendering backend (the full-screen console) provides its own writer
        # and repaints in after_write(); a byte backend uses AmigaToHost
        make_writer = getattr(self.backend, "make_writer", None)
        if make_writer is not None:
            return make_writer(palette, reply=reply, geometry=self.geometry)
        return AmigaToHost(self.backend, palette, reply=reply, geometry=self.geometry)

    # --- plain file protocol used by FileHandle ---

    def isatty(self):
        return self.interactive

    def fileno(self):
        return self.backend.fileno()

    def _drain_reply(self, size=-1):
        """return queued console reports, or None when there are none"""
        if self.reply_queue is None or not self.reply_queue.has_data():
            return None
        return self.reply_queue.pop(size)

    def _poll_geometry(self):
        """apply a pending host window resize to the output translator.

        The console task handles a window resize out-of-band; vamos is
        single-threaded, so the resize is folded into the console's I/O entry
        points. ``SIGWINCH`` marked the shared geometry dirty, :meth:`poll`
        re-reads the live size, and the translator's cursor model is clamped
        into the new bounds (mirrors ``console_newwindowsize``). The wrap width
        itself is read live from the geometry, so only the clamp needs doing.
        """
        if self.geometry is None or self.out_conv is None:
            return
        self.geometry.poll()
        size = (self.geometry.effective_rows(), self.geometry.effective_cols())
        if size == self._geom_size:
            return
        self._geom_size = size
        self.out_conv.apply_size(*size)

    def _read_amiga(self, size):
        """read from the backend and map the host's keys to Amiga console bytes"""
        if self.in_conv is not None:
            return self.in_conv.read(size)
        return self._convert_in(self.backend.read(size))

    def _convert_in(self, data):
        """decode the host's UTF-8 input into the guest's Latin-1 bytes"""
        if self.latin1_in is not None and data and data != -1:
            return self.latin1_in.convert(data)
        return data

    def has_input(self):
        """is there a completed line or TAB Report waiting for the reader?"""
        return bool(self._input)

    def _pop_input(self, size=-1):
        """remove and return up to ``size`` bytes of the read stream"""
        if not self._input:
            return b""
        if size is None or size <= 0:
            size = 1
        n = min(size, len(self._input))
        data = bytes(self._input[:n])
        del self._input[:n]
        return data

    def _pump_editor(self):
        """let the editing loop fill the read stream (blocks until it does)"""
        while not self._input and not self.editor.eof:
            self.editor.pump()

    def _read_input(self, size):
        """the engine's read stream, or None when it has none and no editor

        When the editor is engaged the read stays on its stream (a completed
        line or TAB Report); a raw backend read would bypass the editing. When
        there is no editor the caller falls through to the backend.
        """
        if not self._input and self.editor is not None:
            self._pump_editor()
        if self._input or self.editor is not None:
            return self._pop_input(size)
        return None

    def read(self, size=-1):
        self._poll_geometry()
        reply = self._drain_reply(size)
        if reply is not None:
            return reply
        data = self._read_input(size)
        if data is not None:
            return data
        return self._read_amiga(size)

    def read1(self, size=-1):
        self._poll_geometry()
        reply = self._drain_reply(size)
        if reply is not None:
            return reply
        data = self._read_input(size)
        if data is not None:
            return data
        if self.in_conv is not None:
            return self.in_conv.read(size)
        return self._convert_in(self.backend.read1(size))

    def _convert_out(self, data):
        """encode the guest's Latin-1 output as the host's UTF-8 bytes"""
        if self.latin1_out is not None:
            return self.latin1_out.convert(data)
        return data

    def write(self, data):
        self._poll_geometry()
        orig_len = len(data)
        # translate the Amiga console stream (ESC/CSI, C1, private sequences)
        if self.out_conv is not None:
            data = self.out_conv.feed(data)
        # then encode the guest's Latin-1 as the host's UTF-8
        data = self._convert_out(data)
        written = self.backend.write(data)
        # a rendering backend (the full-screen console) repaints its screen
        # here, after the whole chunk was applied
        self.backend.after_write()
        return -1 if written == -1 else orig_len

    def tell(self):
        return self.backend.tell()

    def seek(self, pos, whence=0):
        return self.backend.seek(pos, whence)

    def flush(self):
        return self.backend.flush()

    def close(self):
        # never close the shared host stream, only restore the tty state; a
        # rendering backend also releases its host resources here (the
        # full-screen console leaves curses mode)
        self.backend.close()
        if self._winch_installed and self.geometry is not None:
            self.geometry.restore()
            self._winch_installed = False

    # --- console specific operations ---

    def set_mode(self, mode):
        if self.full_screen and self.interactive:
            # a full-screen console owns the whole screen, so the host tty
            # stays raw and can never line-edit or echo itself: our editor does
            # the editing in every mode (it is already engaged for cooked), and
            # medium mode additionally emits the shell TAB reports
            if mode == SCREEN_MODE_MEDIUM:
                if not self.medium_mode:
                    return False
                return self._engage_editor(medium=True)
            if mode == SCREEN_MODE_RAW:
                # a real raw read: hand the keys through without editing and
                # drop the input the editor had buffered
                self.editor = None
                self._input.clear()
                return self.backend.set_mode(SCREEN_MODE_RAW)
            return self._engage_editor(medium=False)
        if self.raw_console and self.interactive:
            # a raw door stream has no modes: raw and cooked are accepted and
            # change nothing; medium mode (shell TAB reports) is unsupported
            return mode != SCREEN_MODE_MEDIUM
        if mode == SCREEN_MODE_MEDIUM:
            if not self.medium_mode:
                # medium mode is disabled: report it as unsupported so the
                # reading shell falls back to the cooked console
                return False
            # medium mode always engages the full console (raw tty + editor);
            # the editor then emits TAB Reports
            return self._engage_editor(medium=True)
        if mode == SCREEN_MODE_RAW:
            # a real raw read: hand the tty through without editing and drop the
            # input the editor had buffered
            self.editor = None
            self._input.clear()
            return self.backend.set_mode(SCREEN_MODE_RAW)
        # cooked (0)
        if self.full:
            # the full console is already engaged (medium was used before, or
            # break signals forced it): the editor keeps editing but stops
            # emitting TAB Reports
            return self._engage_editor(medium=False)
        # not engaged yet: the host tty owns echo and line editing
        self.editor = None
        self._input.clear()
        return self.backend.set_mode(SCREEN_MODE_COOKED)

    def _engage_editor(self, medium):
        """take over the tty (raw + line editor); return False if unsupported"""
        if not self.backend.set_mode(SCREEN_MODE_RAW):
            return False
        if self.editor is None:
            self.editor = MediumEditor(
                self._read_amiga,
                self._echo_write,
                self.report,
                self.queue_line,
                break_handler=self.break_handler,
            )
        self.editor.medium = medium
        self.full = True
        return True

    def _echo_write(self, data):
        # echo through the normal output path so the ESC/CSI and the charset
        # translation apply (the host tty must not see raw Amiga bytes)
        self.write(data)
        self.flush()

    def report(self, m, line, pos):
        """emit a medium-mode TAB Report into the read stream (console.device).

        ``m`` is the report id, ``line`` the current input line and ``pos`` the
        cursor (0-based). This is the console.device side of the medium
        protocol: the editing loop decides *when* a report is due and calls
        here. The report shares the one ordered read stream with the completed
        lines, so a report keeps its place relative to them.
        """
        header = bytes((CSI_C1,)) + b"%d;%d;%dU" % (m, len(line), pos + 1)
        self._input.extend(header)
        self._input.extend(line)

    def queue_line(self, data):
        """queue a completed input line (from the editing loop) for the reader"""
        self._input.extend(data)

    def force_chars(self, data):
        """inject characters as if typed (ACTION_FORCE)"""
        if self.editor is None:
            return -1
        return self.editor.feed(data)

    def wait_for_char(self, timeout):
        if self.reply_queue is not None and self.reply_queue.has_data():
            return True
        if self.has_input():
            return True
        return self.backend.wait_for_char(timeout)

    def clear(self):
        """clear the console input buffer (console.device ``CMD_CLEAR``).

        The command drops the reports waiting to satisfy read requests: the
        queued console reports (window/device status answers), the completed
        lines and TAB Reports in the read stream and any input the medium-mode
        editor has not processed. The output side is untouched -- the Amiga
        form-feed ``0x0c`` clears the window through the normal write path.
        """
        if self.reply_queue is not None:
            self.reply_queue.clear()
        self._input.clear()
        if self.editor is not None:
            self.editor.clear_input()


class _ConsoleDeviceUnit:
    """one open ``console.device`` unit: the engine plus the guest bookkeeping.

    ``console`` is the :class:`ConsoleUnit` for a windowed unit and ``None`` for
    the ``CONU_LIBRARY`` library unit (which has no console and no keymap).
    ``keymap_mem`` owns the unit's private ``struct KeyMap`` copy.
    """

    def __init__(self, number, unit_mem, console, keymap_mem):
        self.number = number
        self.unit_mem = unit_mem
        self.console = console
        self.keymap_mem = keymap_mem

    @property
    def keymap_addr(self):
        return self.keymap_mem.addr if self.keymap_mem is not None else 0


class ConsoleDevice:
    """the renderer-agnostic ``console.device`` engine.

    It owns one :class:`ConsoleUnit` per open windowed unit and implements the
    device protocol on top of them: the ``CMD_READ``/``CMD_WRITE``/``CMD_CLEAR``
    commands, the ``CD_*KEYMAP`` keymap commands, ``RawKeyConvert`` and
    ``CDInputHandler``. The ``CONU_LIBRARY`` unit (``-1``) exposes the same
    vectors without opening a console.

    It never touches the host tty itself: the injected ``make_unit(number,
    flags)`` builds each :class:`ConsoleUnit` over a backend, so the same engine
    serves a host tty, a raw door or a future remote client.
    ``default_keymap`` is the guest address of the current default
    ``struct KeyMap`` (0 = the built-in US keymap).
    """

    def __init__(self, make_unit, default_keymap=0):
        self._make_unit = make_unit
        # the current default keymap: 0 means the built-in US keymap
        self._default_keymap = default_keymap or 0
        # the built-in default materialised in guest memory (lazily)
        self._builtin_keymap = 0
        self._builtin_keymap_mem = None
        # the open units, keyed by their guest io_Unit address
        self._units = {}

    # --- open / close ---

    def open_unit(self, ctx, unit, flags=0):
        """open a console unit; return its guest ``io_Unit``, or ``None``.

        ``CONU_LIBRARY`` opens no console: it reports the ``0xFFFFFFFF`` unit
        and has no keymap. The three windowed units (``CONU_STANDARD``,
        ``CONU_CHARMAP``, ``CONU_SNIPMAP``) create a :class:`ConsoleUnit` and a
        private ``struct KeyMap`` initialised from the current default. Any
        other unit number fails (the caller reports ``IOERR_OPENFAIL``).
        """
        if unit == CONU_LIBRARY:
            return CONU_LIBRARY_ADDR
        if unit not in (CONU_STANDARD, CONU_CHARMAP, CONU_SNIPMAP):
            return None
        console = self._make_unit(unit, flags)
        if console is None:
            return None
        unit_mem = ctx.alloc.alloc_astruct(UnitStruct, label="console.device unit")
        keymap_mem = self._alloc_keymap(ctx, self._default_keymap_addr(ctx))
        self._units[unit_mem.addr] = _ConsoleDeviceUnit(
            unit, unit_mem, console, keymap_mem
        )
        return unit_mem.addr

    def close_unit(self, ctx, unit_addr):
        """close an open unit (the ``CONU_LIBRARY`` unit is a no-op)"""
        state = self._units.pop(unit_addr, None)
        if state is None:
            return
        if state.console is not None:
            state.console.close()
        if state.keymap_mem is not None:
            ctx.alloc.free_memory(state.keymap_mem)
        state.unit_mem.free()

    def shutdown(self, ctx):
        """release every open unit and the built-in keymap (device teardown)"""
        for unit_addr in list(self._units):
            self.close_unit(ctx, unit_addr)
        if self._builtin_keymap_mem is not None:
            ctx.alloc.free_memory(self._builtin_keymap_mem)
            self._builtin_keymap_mem = None
            self._builtin_keymap = 0

    # --- the IORequest protocol ---

    def dispatch(self, ctx, unit_addr, command, length=0, data=0):
        """handle one IORequest command on the unit at ``unit_addr``.

        Returns ``(error, actual)``; the caller stores them in the IORequest.
        ``length`` and ``data`` are the request's ``io_Length`` and ``io_Data``.
        """
        state = self._units.get(unit_addr)
        if command == CMD_WRITE:
            return self._cmd_write(ctx, state, length, data)
        if command == CMD_READ:
            return self._cmd_read(ctx, state, length, data)
        if command == CMD_CLEAR:
            if state is not None and state.console is not None:
                state.console.clear()
            return 0, 0
        if command in (
            CD_ASKKEYMAP,
            CD_SETKEYMAP,
            CD_ASKDEFAULTKEYMAP,
            CD_SETDEFAULTKEYMAP,
        ):
            return self._cmd_keymap(ctx, state, command, length, data)
        return IOERR_NOCMD, 0

    @staticmethod
    def _cmd_write(ctx, state, length, data):
        if state is None or state.console is None:
            return IOERR_NOCMD, 0
        if length == 0xFFFFFFFF:  # -1: io_Data is a NUL-terminated string
            length = _strlen(ctx.mem, data)
        if length and not data:
            return IOERR_BADADDRESS, 0
        chunk = ctx.mem.r_block(data, length) if length else b""
        state.console.write(chunk)
        return 0, length

    @staticmethod
    def _cmd_read(ctx, state, length, data):
        if state is None or state.console is None:
            return IOERR_NOCMD, 0
        if length and not data:
            return IOERR_BADADDRESS, 0
        if not length:
            return 0, 0
        # read what is available without waiting to fill the request, exactly
        # like a console read that is satisfied with the pending input
        chunk = state.console.read1(length)
        if chunk is None or chunk == -1:
            return 0, 0
        chunk = bytes(chunk)[:length]
        if chunk:
            ctx.mem.w_block(data, chunk)
        return 0, len(chunk)

    def _cmd_keymap(self, ctx, state, command, length, data):
        if length < KEYMAP_SIZE:
            return IOERR_BADLENGTH, 0
        if command == CD_SETDEFAULTKEYMAP:
            # V36+: store the pointer, the caller keeps the struct in memory
            self._default_keymap = data
            return 0, 0
        library = state is None or state.number == CONU_LIBRARY
        if command == CD_ASKDEFAULTKEYMAP or (command == CD_ASKKEYMAP and library):
            src = self._default_keymap_addr(ctx)
            if not src or not data:
                return IOERR_BADADDRESS, 0
            ctx.mem.w_block(data, ctx.mem.r_block(src, KEYMAP_SIZE))
            return 0, 0
        if library:
            # the library unit has no per-unit keymap
            return IOERR_NOCMD, 0
        if not data:
            return IOERR_BADADDRESS, 0
        if command == CD_SETKEYMAP:
            ctx.mem.w_block(state.keymap_addr, ctx.mem.r_block(data, KEYMAP_SIZE))
        else:  # CD_ASKKEYMAP on a windowed unit
            ctx.mem.w_block(data, ctx.mem.r_block(state.keymap_addr, KEYMAP_SIZE))
        return 0, 0

    # --- console.device library vectors ---

    def raw_key_convert(self, ctx, events, buffer, length, keymap=0):
        """``console.device/RawKeyConvert`` (``keymap.library/MapRawKey``).

        A null ``keyMap`` uses the current default keymap; a null default means
        the built-in US keymap. See :mod:`amitools.vamos.console.keymap`.
        """
        if not keymap:
            keymap = self._default_keymap
        return _keymap.raw_key_convert(ctx.mem, events, buffer, length, keymap)

    def input_handler(self, ctx, events, console_device=0):
        """``console.device/CDInputHandler``: accept an ``InputEvent`` chain.

        Returns the events this handler did not consume. The engine has no
        window and no active unit to route a single event to (that needs the
        renderer), so it accepts the whole chain and returns it unchanged -- the
        same "events in, events out" contract as the real handler.
        """
        return events

    # --- keymap helpers ---

    def _default_keymap_addr(self, ctx):
        """the guest ``struct KeyMap`` of the current default (materialised)"""
        if self._default_keymap:
            return self._default_keymap
        if not self._builtin_keymap:
            addr, mem_obj = _keymap.build_default_keymap(ctx.mem, ctx.alloc)
            self._builtin_keymap = addr
            self._builtin_keymap_mem = mem_obj
        return self._builtin_keymap

    @staticmethod
    def _alloc_keymap(ctx, src):
        """allocate a private ``struct KeyMap`` copied from ``src``"""
        mem_obj = ctx.alloc.alloc_memory(KEYMAP_SIZE, label="console.device keymap")
        if src:
            ctx.mem.w_block(mem_obj.addr, ctx.mem.r_block(src, KEYMAP_SIZE))
        else:
            ctx.mem.w_block(mem_obj.addr, b"\x00" * KEYMAP_SIZE)
        return mem_obj
