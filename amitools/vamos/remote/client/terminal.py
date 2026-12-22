"""the client's local terminal: raw/cooked mode only.

The line editor, the ESC/CSI translation and the charset conversion all live
on the **server** (the console engine); the client is a thin byte terminal.
It only puts its own tty into raw mode while the server's editor is engaged
(so single keys reach the server at once and nothing echoes locally) and
restores the original mode on exit.  The bytes themselves pass through
untouched.
"""

try:
    import termios
except ImportError:  # pragma: no cover - non-Unix
    termios = None

from amitools.vamos.console.modes import SCREEN_MODE_COOKED, SCREEN_MODE_RAW


def _fileno(obj):
    try:
        return obj.fileno()
    except (AttributeError, OSError, ValueError):
        return None


def _isatty(obj):
    try:
        return bool(obj.isatty())
    except (AttributeError, OSError, ValueError):
        return False


class ClientTerminal:
    """the client's tty: raw while the server edits, cooked otherwise.

    ``in_obj``/``out_obj`` are the local streams.  The client is interactive
    only when the input is a tty (a piped client has no mode to set).
    """

    def __init__(self, in_obj, out_obj):
        self.in_obj = in_obj
        self.out_obj = out_obj
        self.fd = _fileno(in_obj)
        self.interactive = _isatty(in_obj) and self.fd is not None
        # the tty state captured before the first raw switch, so a restore
        # always returns to the original (cooked) mode
        self._saved = None
        self.mode = None

    def is_interactive(self):
        return self.interactive

    # --- modes ---

    def set_mode(self, mode):
        """apply a console buffer mode to the local tty; False if there is none.

        Raw and medium both put the tty in raw mode: the server's engine does
        the line editing and echo.  Cooked restores the original state.
        """
        if not self.interactive or termios is None:
            return False
        if mode == SCREEN_MODE_COOKED:
            return self._restore()
        return self._raw()

    def _raw(self):
        try:
            if self._saved is None:
                self._saved = termios.tcgetattr(self.fd)
            state = termios.tcgetattr(self.fd)
            # no echo, no line editing, no signal keys: the server's editor
            # owns the console and wants the raw bytes
            state[3] &= ~(termios.ICANON | termios.ECHO | termios.IEXTEN | termios.ISIG)
            state[0] &= ~(termios.ICRNL | termios.IXON)
            termios.tcsetattr(self.fd, termios.TCSANOW, state)
            self.mode = SCREEN_MODE_RAW
            return True
        except (OSError, termios.error):
            return False

    def _restore(self):
        if self._saved is None:
            return False
        try:
            termios.tcsetattr(self.fd, termios.TCSAFLUSH, self._saved)
        except (OSError, termios.error):
            return False
        self._saved = None
        self.mode = SCREEN_MODE_COOKED
        return True

    # --- byte transport ---

    def write_output(self, data):
        """write server output bytes to the local output stream, verbatim"""
        try:
            self.out_obj.write(data)
        except OSError:
            return -1
        try:
            self.out_obj.flush()
        except (AttributeError, OSError, ValueError):
            pass
        return len(data)

    def read_input(self, size=4096):
        """read available local input bytes; None on EOF/error (never empty)"""
        read1 = getattr(self.in_obj, "read1", None)
        try:
            data = read1(size) if read1 is not None else self.in_obj.read(size)
        except (AttributeError, OSError, ValueError):
            return None
        if not data:
            return None
        return data

    def close(self):
        # restore the original tty mode
        self._restore()
