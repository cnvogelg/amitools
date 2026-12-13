"""CONSOLE: device handler.

``CONSOLE:`` (and its alias ``*``) is the AmigaDOS console device. In vamos
the console is the host's standard input/output. The handler owns the console
specific behavior: the tty (termios) handling and the ESC/CSI and Latin-1 to
UTF-8 conversions. The DOS layer only ever sees a plain byte stream.
"""

import os
import select
import stat
import sys

from .base import (
    ERROR_OBJECT_NOT_FOUND,
    MODE_NEWFILE,
    SCREEN_MODE_COOKED,
    SCREEN_MODE_MEDIUM,
    SCREEN_MODE_RAW,
    DeviceLock,
    Handler,
    HandlerError,
    HandlerFile,
    HandlerInfoData,
)
from .medium import MediumEditor
from .terminal import Latin1ToUtf8Converter, Terminal, get_tty_state

# ``id_DiskType`` the V47 shell expects from a real console handler: "CON\0".
# SetMode(fh, 2) alone does not enable medium mode; the shell additionally
# probes ACTION_DISK_INFO and only accepts medium mode when the disk type is
# this value (see the Shell-Seg medium-mode check at 0x65bc).
CONSOLE_DISK_TYPE = 0x434F4E00  # 'CON\0'


def _stream_fd(obj):
    """return the fd of ``obj`` if it is a pipe or a socket, else None"""
    try:
        fd = obj.fileno()
        mode = os.fstat(fd).st_mode
    except (AttributeError, OSError, ValueError):
        return None
    if stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode):
        return fd
    return None


class ConsoleStream:
    """A file-like view of a host standard stream with console conversions.

    It wraps a raw binary stream (``sys.stdin.buffer`` / ``sys.stdout.buffer``)
    and applies the same conversions the old ``Terminal`` helper did: ESC/CSI
    handling on a tty and a Latin-1 to UTF-8 conversion when the host stdout
    uses UTF-8. The DOS layer wraps it as an ordinary file object.
    """

    def __init__(
        self,
        obj,
        direction,
        medium_mode=True,
        ctrl_signals=True,
        break_handler=None,
        tty_state=None,
        raw_console=False,
    ):
        self.obj = obj
        self.direction = direction  # "in" or "out"
        self.interactive = obj.isatty()
        # raw console (--raw-console): the console is a BBS door connection,
        # a raw byte stream.  A tty stays in raw mode (no line editing, no
        # echo) whatever SetMode() asks for; a pipe or socket is an
        # interactive stream read unbuffered, so WaitForChar() can poll it.
        self.raw_console = bool(raw_console)
        self.stream_fd = None
        if self.raw_console and not self.interactive:
            self.stream_fd = _stream_fd(obj)
            if self.stream_fd is not None:
                self.interactive = True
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
        # the full console is engaged either right away (ctrl_signals on, see
        # below) or on demand, the first time the reader asks for medium mode.
        # Once engaged the tty stays raw and our editor owns echo and line
        # editing; until then the host tty owns them.
        self.full = False
        self.editor = None
        self.echo = None
        if self.stream_fd is not None:
            # a door stream passes the bytes through untouched
            self.terminal = None
            self.latin1_conv = None
        elif self.interactive:
            self.terminal = Terminal(
                obj,
                state=tty_state,
                # the input console captures the signal keys so Ctrl+C/D/E/F
                # reach the editor instead of the kernel turning Ctrl+C into
                # SIGINT
                capture_signals=self.ctrl_signals and direction == "in",
            )
            if direction == "in" and self.raw_console:
                # a door reads single keys: raw from the start, no editor;
                # Ctrl+C arrives as the byte 0x03 like on a BBS line
                self.terminal.set_mode(SCREEN_MODE_RAW)
            elif direction == "in" and self.ctrl_signals:
                # with break signals on, take over the console input right
                # away so Ctrl+C/D/E/F reach the editor instead of the host
                # tty (which would turn Ctrl+C into SIGINT)
                self._engage_editor(medium=False)
        else:
            self.terminal = None
            # convert Latin-1 to UTF-8 for non-tty stdout if the host uses it
            enc = sys.stdout.encoding
            is_utf8 = enc and enc.lower().replace("-", "") == "utf8"
            if direction == "out" and obj is sys.stdout.buffer and is_utf8:
                self.latin1_conv = Latin1ToUtf8Converter()
            else:
                self.latin1_conv = None

    # --- plain file protocol used by FileHandle ---

    def isatty(self):
        return self.interactive

    def fileno(self):
        return self.obj.fileno()

    def _stream_read(self, size):
        """one unbuffered read from the door stream (b"" at EOF)"""
        try:
            return os.read(self.stream_fd, size if size and size > 0 else 4096)
        except OSError:
            return -1

    def read(self, size=-1):
        if self.stream_fd is not None:
            return self._stream_read(size)
        if self.editor is not None:
            return self.editor.read(size)
        if self.terminal:
            return self.terminal.read(size)
        return self.obj.read(size)

    def read1(self, size=-1):
        if self.stream_fd is not None:
            return self._stream_read(size)
        if self.editor is not None:
            return self.editor.read(size if size and size > 0 else 1)
        if self.terminal:
            return self.terminal.read(size)
        read = getattr(self.obj, "read1", None)
        if read is None:
            return self.obj.read(size)
        return read(size)

    def write(self, data):
        orig_len = len(data)
        if self.terminal:
            return self.terminal.write(data)
        if self.latin1_conv:
            data = self.latin1_conv.convert(data)
        self.obj.write(data)
        return orig_len

    def tell(self):
        return self.obj.tell()

    def seek(self, pos, whence=0):
        return self.obj.seek(pos, whence)

    def flush(self):
        return self.obj.flush()

    def close(self):
        # never close the shared host stream, only restore the tty state
        if self.terminal:
            self.terminal.close()

    # --- console specific operations ---

    def set_mode(self, mode):
        if self.raw_console and self.interactive:
            # a raw door stream has no modes: raw and cooked are accepted and
            # change nothing; medium mode (shell TAB reports) is unsupported
            return mode != SCREEN_MODE_MEDIUM
        if self.terminal is None:
            return False
        if mode == SCREEN_MODE_MEDIUM:
            if not self.medium_mode:
                # medium mode is disabled: report it as unsupported so the
                # reading shell falls back to the cooked console
                return False
            # medium mode always engages the full console (raw tty + editor);
            # the editor then emits TAB Reports
            return self._engage_editor(medium=True)
        if mode == SCREEN_MODE_RAW:
            # a real raw read: hand the tty through without editing
            self.editor = None
            return self.terminal.set_mode(SCREEN_MODE_RAW)
        # cooked (0)
        if self.full:
            # the full console is already engaged (medium was used before, or
            # break signals forced it): the editor keeps editing but stops
            # emitting TAB Reports
            return self._engage_editor(medium=False)
        # not engaged yet: the host tty owns echo and line editing
        self.editor = None
        return self.terminal.set_mode(SCREEN_MODE_COOKED)

    def _engage_editor(self, medium):
        """take over the tty (raw + line editor); return False if unsupported"""
        if self.terminal is None:
            return False
        if not self.terminal.set_mode(SCREEN_MODE_RAW):
            return False
        if self.editor is None:
            self.editor = MediumEditor(
                self.terminal.read,
                self._echo_write,
                break_handler=self.break_handler,
            )
        self.editor.medium = medium
        self.full = True
        return True

    def _echo_write(self, data):
        if self.echo is not None:
            self.echo(data)
        else:
            try:
                self.obj.write(data)
                self.obj.flush()
            except IOError:
                pass

    def force_chars(self, data):
        """inject characters as if typed (ACTION_FORCE)"""
        if self.editor is None:
            return -1
        return self.editor.feed(data)

    def wait_for_char(self, timeout):
        if self.stream_fd is not None:
            # timeout is in microseconds like WaitForChar()
            rx, _, _ = select.select([self.stream_fd], [], [], timeout / 1_000_000)
            return bool(rx)
        if self.editor is not None and self.editor.has_data():
            return True
        if self.terminal:
            return self.terminal.wait_for_char(timeout)
        return None


class ConsoleFile(HandlerFile):
    """open ``CONSOLE:`` handle backed by a host console stream"""

    need_close = False

    def __init__(self, stream, name, auto_flush=False):
        super().__init__(key=name.lower())
        self.fobj = stream
        self.name = name
        self.auto_flush = auto_flush


class ConsoleHandler(Handler):
    """device handler for ``CONSOLE:`` / ``*``"""

    def __init__(
        self,
        name,
        medium_mode=True,
        ctrl_signals=True,
        break_handler=None,
        raw_console=False,
    ):
        super().__init__(name, is_filesystem=False)
        # one stream per direction: all console opens share the tty state
        self._in = None
        self._out = None
        # whether SetMode(2) is supported (--no-medium-mode disables it)
        self._medium_mode = bool(medium_mode)
        # whether Ctrl+C/D/E/F raise the Amiga console break signals
        # (--no-ctrl-signals disables it)
        self._ctrl_signals = bool(ctrl_signals)
        # called with the exec break signal mask for Ctrl+C/D/E/F
        self._break_handler = break_handler
        # the console is a raw BBS door stream (--raw-console)
        self._raw_console = bool(raw_console)
        # one captured tty state shared by both directions so a restore always
        # returns to the original (cooked) mode
        self._tty_state = None

    def _input_stream(self):
        if self._in is None:
            # capture the original (cooked) tty state before the stream takes
            # the tty over for the break signals
            if self._tty_state is None:
                self._tty_state = get_tty_state(sys.stdin.buffer)
            self._in = ConsoleStream(
                sys.stdin.buffer,
                "in",
                medium_mode=self._medium_mode,
                ctrl_signals=self._ctrl_signals,
                break_handler=self._break_handler,
                tty_state=self._tty_state,
                raw_console=self._raw_console,
            )
            self._in.echo = self._echo
        return self._in

    def _output_stream(self):
        if self._out is None:
            if self._tty_state is None:
                self._tty_state = get_tty_state(sys.stdout.buffer)
            self._out = ConsoleStream(
                sys.stdout.buffer,
                "out",
                medium_mode=self._medium_mode,
                tty_state=self._tty_state,
                raw_console=self._raw_console,
            )
        return self._out

    def _echo(self, data):
        out = self._output_stream()
        out.write(data)
        out.flush()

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
        return ConsoleFile(self._input_stream(), "CON")

    def find_output(self, ami_path, mode=MODE_NEWFILE):
        return ConsoleFile(self._output_stream(), "CON", auto_flush=True)

    def find_update(self, ami_path):
        return ConsoleFile(self._output_stream(), "CON", auto_flush=True)

    # ----- file ops (packet-backed) -----

    def read(self, fh, size):
        # A console is bidirectional: a Read on the handle opened for output
        # reads the console input. The V47 shell relies on this: it reads the
        # TAB-Report header from Input() but the report's <line> bytes from
        # Output(). read1 returns whatever is available without waiting to
        # fill the whole request.
        stream = fh.fobj
        if getattr(stream, "direction", None) == "out":
            stream = self._input_stream()
        return stream.read1(size)

    def write(self, fh, data):
        return fh.fobj.write(data)

    def flush(self, fh):
        fh.fobj.flush()

    def end(self, fh):
        # never close the shared host stream (ConsoleFile.need_close is False)
        pass

    def set_mode(self, fh, mode):
        # the console buffer mode configures the tty (input side); the mode is a
        # property of the console, not of a single open handle
        return self._input_stream().set_mode(mode)

    def disk_info(self, lock):
        # a console is a device, not a volume: it reports the "CON\0" disk
        # type. The V47 shell confirms medium mode by first calling SetMode(2)
        # and, only if that succeeds, checking this type against "CON\0". So
        # with medium mode disabled the shell already falls back to cooked mode
        # when SetMode(2) is rejected; reporting a plain 0 here keeps the
        # advertised type consistent with the capability the console accepts.
        disk_type = CONSOLE_DISK_TYPE if self._medium_mode else 0
        return HandlerInfoData(disk_type=disk_type)

    def undisk_info(self, info):
        # the caller owns the InfoData; nothing to release (see Handler)
        pass

    def wait_for_char(self, fh, timeout):
        return self._input_stream().wait_for_char(timeout)

    def force_chars(self, data):
        """inject characters as if typed (ACTION_FORCE)

        The shell uses this to feed a TAB expansion or a history entry back
        into the console. Returns the number of characters accepted or -1 if
        the full medium-mode editor is not engaged (the reader has not asked
        for medium mode, so the host tty is still in charge).
        """
        return self._input_stream().force_chars(data)

    def shutdown(self):
        for stream in (self._in, self._out):
            if stream is not None:
                stream.close()
        self._in = None
        self._out = None
