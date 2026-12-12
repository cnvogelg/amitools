try:
    import termios
except ImportError:
    termios = None

try:
    import select
except ImportError:
    select = None

import io
import sys

from .base import SCREEN_MODE_COOKED, SCREEN_MODE_MEDIUM

ESC = b"\x1b"
ESC_CODE = 0x1B
CSI = b"\x9b"
BRACKET = b"\x5b"
CSI_ESC_SEQ = b"\x1b\x5b"


def get_tty_state(obj):
    """capture the termios state of ``obj`` or return None if not a tty

    Used to share one saved state between the input and output terminal of a
    console so a later restore always goes back to the original (cooked) mode.
    """
    if termios is None:
        return None
    try:
        return termios.tcgetattr(obj.fileno())
    except (
        AttributeError,
        OSError,
        ValueError,
        io.UnsupportedOperation,
        termios.error,
    ):
        return None


class CsiEscConverter:
    def convert(self, buffer):
        return buffer.replace(CSI, CSI_ESC_SEQ)


class Latin1ToUtf8Converter:
    def convert(self, buffer):
        return buffer.decode("latin-1").encode("utf-8")


class EscCsiConverter:
    def __init__(self, obj, esc_next_timeout=0.2):
        self.obj = obj
        self.esc_next_timeout = esc_next_timeout
        try:
            self.fd = obj.fileno()
        except io.UnsupportedOperation:
            self.fd = None
        self.next_ch = None

    def read(self, size):
        assert size > 0

        # if a character from last read is available
        if self.next_ch is not None:
            next_ch = self.next_ch
            self.next_ch = None

            # only a single char read? return it
            if size == 1:
                return next_ch

            left = size - 1
        else:
            next_ch = b""
            left = size

        # now read in 'left' bytes
        try:
            read_data = self.obj.read1(left)
        except IOError:
            # Error
            return -1
        if len(read_data) == 0:
            # EOF
            return next_ch

        # add extra char to include in conversion
        if next_ch:
            read_data = next_ch + read_data

        # convert ESC -> CSI
        data = self._convert(read_data)

        # check if last char is ESC
        last_ch = data[-1]
        if last_ch != ESC_CODE:
            # No ESC -> we are done
            return data

        # we need another char to decide if '[' follows ESC
        # if we have select we wait for it a bit
        # otherwise we simply read with possibly blocking
        if select and self.fd is not None:
            rx, _, _ = select.select([self.fd], [], [], self.esc_next_timeout)
            if self.fd not in rx:
                # no char arrived. assume isolated ESC in data and return
                return data

        # read next char
        try:
            next_ch = self.obj.read1(1)
        except IOError:
            # Error
            return -1
        if len(read_data) == 0:
            # EOF
            return data

        # if we got the '[' then last data byte is also a CSI
        if next_ch == BRACKET:
            return data[:-1] + CSI

        # keep char for next read
        self.next_ch = next_ch
        return data

    def _convert(self, buffer):
        return buffer.replace(CSI_ESC_SEQ, CSI)


class Terminal:
    def __init__(
        self,
        obj,
        out_csi_conv=True,
        in_esc_conv=True,
        state=None,
        capture_signals=False,
    ):
        self.fd = obj.fileno()
        self.obj = obj
        # current console mode (see handler.base.SCREEN_MODE_*)
        self.mode = None
        # whether raw mode should also capture the signal keys: the console
        # then receives Ctrl+C/\/Z as bytes (so it can raise the Amiga break
        # signal) instead of the kernel turning them into SIGINT/SIGQUIT/SIGTSTP
        self.capture_signals = capture_signals

        # have termios on this platform
        if termios:
            # a caller may share one captured state between the input and the
            # output terminal so restoring the tty does not depend on which
            # stream was created (and in which mode) first
            if state is not None:
                self.tty_state = state
            else:
                self.tty_state = termios.tcgetattr(self.fd)

        # do CSI -> ESC '[' conversion on output
        if out_csi_conv:
            self.out_conv = CsiEscConverter()
        else:
            self.out_conv = None

        # do ESC '[' to CSI conversion
        if in_esc_conv:
            self.in_conv = EscCsiConverter(self.obj)
        else:
            self.in_conv = None

        # convert Latin-1 to UTF-8 if stdout uses UTF-8 encoding
        if (
            sys.stdout.encoding
            and sys.stdout.encoding.lower().replace("-", "") == "utf8"
        ):
            self.latin1_conv = Latin1ToUtf8Converter()
        else:
            self.latin1_conv = None

    def close(self):
        if termios:
            termios.tcsetattr(self.fd, termios.TCSAFLUSH, self.tty_state)

    def set_mode(self, mode):
        # [iflag, oflag, cflag, lflag, ispeed, ospeed, cc]
        #  0      1      2      3
        # cooked (0): line-buffered; the host tty echoes and edits the line.
        # raw (1): no echo, no line editing and no CR->NL mapping.
        # medium (2): a real con-handler keeps echoing/editing and additionally
        #   sends CSI sequences on TAB/Shift-TAB/arrows so the V47 shell can do
        #   history and tab expansion itself. vamos does not emulate that CSI
        #   emission, so the host tty keeps the cooked behaviour (echo,
        #   editing, CR->NL): the shell still accepts medium mode and runs its
        #   own read loop, but its history/tab expansion is unavailable while
        #   typing and editing keep working. This is a deliberate
        #   approximation - raw (1) is the only mode that turns the host line
        #   discipline off.
        cooked = mode in (SCREEN_MODE_COOKED, SCREEN_MODE_MEDIUM)
        if termios:
            state = termios.tcgetattr(self.fd)

            # input modes: ICRNL maps CR to NL on input (cooked/medium only)
            flags = termios.ICRNL
            if cooked:
                state[0] |= flags
                state[0] |= termios.IXON
            else:
                state[0] &= ~flags
                # a console that owns the input must not let the host tty
                # swallow Ctrl+S/Ctrl+Q as flow control
                if self.capture_signals:
                    state[0] &= ~termios.IXON

            # local modes: ECHO/ICANON/IEXTEN and (optionally) ISIG
            # ECHO: local echo
            # ICANON/IEXTEN: line-wise editing
            flags = termios.ECHO | termios.ICANON | termios.IEXTEN
            if cooked:
                # restore the full host line discipline, including the signal
                # keys (Ctrl+C/\/Z -> SIGINT/SIGQUIT/SIGTSTP)
                state[3] |= flags | termios.ISIG
            else:
                state[3] &= ~flags
                # ISIG makes the kernel turn Ctrl+C into SIGINT and swallow the
                # byte. When the console owns the break signals (ctrl_signals)
                # it must receive the byte itself, so ISIG has to go; otherwise
                # the host keeps interrupting on Ctrl+C.
                if self.capture_signals:
                    state[3] &= ~termios.ISIG

            termios.tcsetattr(self.fd, termios.TCSANOW, state)
            self.mode = mode
            return True
        else:
            return False

    def wait_for_char(self, timeout):
        """return True for a char available, False no char, None not supported

        ``timeout`` is given in microseconds (like WaitForChar()) but
        :func:`select.select` expects seconds.
        """
        if select:
            timeout = timeout / 1_000_000
            rx, _, _ = select.select([self.fd], [], [], timeout)
            return self.fd in rx
        else:
            return None

    def read(self, size):
        """read from terminal and do some covnersions.

        return -1 on Error, or data bytes with len = 0: EOF
        """

        # do ESC to CSI conversion
        if self.in_conv:
            return self.in_conv.read(size)
        else:
            try:
                return self.obj.read1(size)
            except IOError:
                return -1

    def write(self, data):
        """write to terminal and do some conversions.

        return -1 on Error, 0 on EOF, and >0 written bytes
        """
        orig_len = len(data)

        # do CSI to ESC conversion
        if self.out_conv:
            data = self.out_conv.convert(data)

        # do Latin-1 to UTF-8 conversion
        if self.latin1_conv:
            data = self.latin1_conv.convert(data)

        try:
            self.obj.write(data)
            return orig_len
        except IOError:
            return -1
