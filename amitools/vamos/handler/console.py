"""CONSOLE: device handler.

``CONSOLE:`` (and its alias ``*``) is the AmigaDOS console device. In vamos
the console is the host's standard input/output. The handler owns the console
specific behavior: the tty (termios) handling and the ESC/CSI and Latin-1 to
UTF-8 conversions. The DOS layer only ever sees a plain byte stream.
"""

import sys

from .base import (
    ERROR_OBJECT_NOT_FOUND,
    MODE_NEWFILE,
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


class ConsoleStream:
    """A file-like view of a host standard stream with console conversions.

    It wraps a raw binary stream (``sys.stdin.buffer`` / ``sys.stdout.buffer``)
    and applies the same conversions the old ``Terminal`` helper did: ESC/CSI
    handling on a tty and a Latin-1 to UTF-8 conversion when the host stdout
    uses UTF-8. The DOS layer wraps it as an ordinary file object.
    """

    def __init__(self, obj, direction, medium_mode=True, tty_state=None):
        self.obj = obj
        self.direction = direction  # "in" or "out"
        self.interactive = obj.isatty()
        # whether medium mode (SetMode(2)) is supported: when disabled it is
        # reported as unsupported so the shell stays cooked
        self.medium_mode = bool(medium_mode)
        # the full medium console is engaged on demand: the first time the
        # reader asks for medium mode the tty is taken over (kept raw and run
        # through our own line editor). Until then the host tty owns echo and
        # line editing.
        self.full = False
        self.editor = None
        self.echo = None
        if self.interactive:
            self.terminal = Terminal(obj, state=tty_state)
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

    def read(self, size=-1):
        if self.editor is not None:
            return self.editor.read(size)
        if self.terminal:
            return self.terminal.read(size)
        return self.obj.read(size)

    def read1(self, size=-1):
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
        if self.terminal is None:
            return False
        if mode == SCREEN_MODE_MEDIUM:
            if not self.medium_mode:
                # medium mode is disabled: report it as unsupported so the
                # reading shell falls back to the cooked console
                return False
            # The full medium console is engaged the first time the reader
            # asks for medium mode (SetMode(2)). From then on the host tty
            # stays raw and our editor owns echo and line editing for the rest
            # of the console lifetime; the DOS mode only selects whether the
            # editor emits TAB Reports (medium) or plain cooked editing
            # (cooked). A program that never uses medium mode keeps the host
            # tty's own cooked line editing.
            self.full = True
        if not self.full:
            self.editor = None
            return self.terminal.set_mode(mode)
        # Full medium console: once engaged, the host tty stays raw and our
        # editor owns echo and line editing for the whole console lifetime.
        # The shell toggles the DOS mode (2 while reading, 0 while executing),
        # so the mode only selects whether the editor emits TAB Reports.
        if mode == SCREEN_MODE_RAW:
            # a real raw read: hand the tty through without editing
            self.editor = None
            return self.terminal.set_mode(SCREEN_MODE_RAW)
        if not self.terminal.set_mode(SCREEN_MODE_RAW):
            return False
        if self.editor is None:
            self.editor = MediumEditor(self.terminal.read, self._echo_write)
        self.editor.medium = mode == SCREEN_MODE_MEDIUM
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

    def __init__(self, name, medium_mode=True):
        super().__init__(name, is_filesystem=False)
        # one stream per direction: all console opens share the tty state
        self._in = None
        self._out = None
        # whether SetMode(2) is supported (--no-medium-mode disables it)
        self._medium_mode = bool(medium_mode)
        # one captured tty state shared by both directions so a restore always
        # returns to the original (cooked) mode
        self._tty_state = None

    def _input_stream(self):
        if self._in is None:
            self._in = ConsoleStream(
                sys.stdin.buffer,
                "in",
                medium_mode=self._medium_mode,
                tty_state=self._tty_state,
            )
            self._in.echo = self._echo
            if self._tty_state is None:
                self._tty_state = get_tty_state(sys.stdin.buffer)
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
