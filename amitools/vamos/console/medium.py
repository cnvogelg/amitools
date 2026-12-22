"""Medium-mode console line editor (AmigaOS V47 CON-Handler, buffer mode 2).

The console buffer mode~2 keeps the cooked line editing of mode~0, but a few
keystrokes are reported immediately to the reading process as *TAB Report* CSI
sequences instead of waiting for Return.  A shell interprets such a report and
feeds the result back into the console through ``ACTION_FORCE`` as emulated
keystrokes (see the RKRM, "CON-Handler Buffer Modes" and "Force Characters into
the Input Buffer").

This module is the con-handler side of medium mode. :class:`MediumEditor` drives
a host tty that has been switched to raw mode and does the *editing* (the line,
the cursor, yank and the history keys). It does not own the read stream: the TAB
Report wire format and the ordered input buffer belong to the console.device
engine (:class:`~amitools.vamos.console.device.ConsoleUnit`). The editor hands
its results to the engine through the injected ``emit_report`` / ``queue_line``
callbacks, so a report and the completed lines around it keep their order in the
one read stream the reader sees.
"""

import os
import signal

# the CSI control sequence introducer (console.device uses 0x9b, not ESC '[')
CSI = 0x9B


def _raise_sigint():
    """signal the process like the host tty does when Ctrl+C is pressed"""
    os.kill(os.getpid(), signal.SIGINT)


# <m> keystroke ids of the TAB Report sequences (RKRM table "mediumcsi")
REPORT_UP = 2  # Cursor up: move upwards in the history
REPORT_DOWN = 3  # Cursor down: move downwards in the history
REPORT_SHIFT_UP = 4  # Shift+Cursor up: search history upwards
REPORT_SHIFT_DOWN = 5  # Shift+Cursor down: search history downwards
REPORT_CTRL_R = 6  # Ctrl+R: search history upwards, partial pattern
REPORT_CTRL_B = 10  # Ctrl+B: rewind history
REPORT_TAB = 12  # TAB: iterate forwards through an expansion
REPORT_SHIFT_TAB = 13  # Shift+TAB: iterate backwards through an expansion

# ASCII control codes the line editor reacts to
CTRL_A = 0x01
CTRL_B = 0x02
CTRL_C = 0x03
CTRL_D = 0x04
CTRL_E = 0x05
CTRL_F = 0x06
CTRL_H = 0x08
TAB = 0x09
LF = 0x0A
CTRL_K = 0x0B
RETURN = 0x0D
CTRL_R = 0x12
CTRL_U = 0x15
CTRL_W = 0x17
CTRL_X = 0x18
CTRL_Y = 0x19
CTRL_Z = 0x1A
EOF_KEY = 0x1C
BACKSPACE = 0x08
DEL = 0x7F

# The four console break keys raise the matching exec break signal for the
# process reading the console (exec/tasks.h: SIGBREAKB_CTRL_C..CTRL_F). A real
# console device does the same when the keys are typed.
SIGBREAKF_CTRL_C = 1 << 12
SIGBREAKF_CTRL_D = 1 << 13
SIGBREAKF_CTRL_E = 1 << 14
SIGBREAKF_CTRL_F = 1 << 15

BREAK_SIGNALS = {
    CTRL_C: SIGBREAKF_CTRL_C,
    CTRL_D: SIGBREAKF_CTRL_D,
    CTRL_E: SIGBREAKF_CTRL_E,
    CTRL_F: SIGBREAKF_CTRL_F,
}


class MediumEditor:
    """a raw-tty line editor that drives the medium-mode console.

    The editor reads raw keys (``read``), echoes to the host (``write``) and
    hands its results to the console.device engine: ``emit_report(m, line, pos)``
    asks the engine to put a TAB Report in the read stream, ``queue_line(data)``
    queues a completed input line. ``pump()`` processes keys until it has
    produced one result (or hit EOF); ``feed(data)`` injects characters as if
    they had been typed (``ACTION_FORCE``) with the cooked editing semantics and
    never generates a report itself, otherwise the shell's own replies would
    loop.

    With a ``break_handler`` the four console break keys Ctrl+C/D/E/F raise the
    matching Amiga break signal (``SIGBREAKF_CTRL_C/D/E/F``) for the reading
    process; without one the old host behaviour is kept.
    """

    def __init__(
        self, read, write, emit_report, queue_line, interrupt=None, break_handler=None
    ):
        # ``read(size)`` reads raw tty bytes (already ESC->CSI converted),
        # ``write(data)`` echoes to the tty
        self._read = read
        self._write = write
        # the console.device engine owns the read stream: emit_report(m, line,
        # pos) formats and queues a TAB Report, queue_line(data) queues a
        # completed input line
        self._emit_report = emit_report
        self._queue_line = queue_line
        # called when Ctrl+C reaches the editor while the console does not own
        # the break signals (--no-ctrl-signals): signal the host process like
        # its tty would. Forced input (ACTION_FORCE) never triggers it (the
        # shell's own replies may use the same control bytes).
        self._interrupt = interrupt if interrupt is not None else _raise_sigint
        # called with the exec break signal mask for Ctrl+C/D/E/F. When set the
        # editor raises the Amiga console break signals instead of the host
        # interrupt; when None the old behaviour is kept (Ctrl+C interrupts the
        # host process, Ctrl+D is a plain character, Ctrl+E/F are reserved).
        self._break_handler = break_handler
        self._pending = bytearray()
        self._eof = False
        self._emitted = False
        # whether the current DOS buffer mode is medium (emit TAB Reports)
        self.medium = True
        self.reset()

    def reset(self):
        """drop the current line and the pending input"""
        self.line = bytearray()
        self.pos = 0
        self.yank = bytearray()
        self._pending = bytearray()
        self._eof = False
        self._emitted = False
        self._echo_pos = 0
        self._echo_len = 0

    def clear_input(self):
        """drop the partial input the editor has not processed yet

        The completed lines and TAB Reports live in the engine's read stream
        (console.device ``CMD_CLEAR`` clears those); here only the pending raw
        keys are discarded. The line currently being edited is kept.
        """
        self._pending = bytearray()

    # ----- reader interface -----

    @property
    def eof(self):
        """has the input reached EOF (no more keys will ever arrive)?"""
        return self._eof

    def pump(self):
        """process keys until one result is emitted or EOF; return True if emitted

        The engine calls this from its read path and loops while it wants more
        input. A key that only edits (a cursor move, a delete) produces nothing
        and ``pump`` keeps going; a completed line or a TAB Report is handed to
        the engine and ends the call.
        """
        self._emitted = False
        while not self._emitted and not self._eof:
            key = self._take_key(read_more=True)
            if key is None:
                self._eof = True
                break
            self._process(key, medium=self.medium)
        return self._emitted

    def feed(self, data):
        """inject characters as if typed (``ACTION_FORCE``); return their count

        Forced input is processed with the cooked editing semantics (no TAB
        Reports) and never blocks: an incomplete trailing CSI is kept pending
        and completed by the next ``feed``.
        """
        raw = bytes(data)
        # forced input bypasses the terminal's ESC->CSI converter, so do that
        # conversion here (a real console accepts the ANSI ESC '[' form too)
        self._pending.extend(raw.replace(b"\x1b[", bytes((CSI,))))
        while self._pending:
            key = self._take_key(read_more=False)
            if key is None:
                break
            self._process(key, medium=False, forced=True)
        return len(raw)

    # ----- key extraction -----

    def _take_key(self, read_more):
        """return the next key as bytes, or None on EOF / incomplete input

        A key is either a single byte or a complete CSI sequence starting with
        :data:`CSI`. ``read_more`` allows reading further tty bytes to complete
        a sequence; ``feed`` passes False so forced input never blocks.
        """
        while True:
            if not self._pending:
                if not read_more:
                    return None
                data = self._read(256)
                if data is None or data == -1 or len(data) == 0:
                    return None
                self._pending.extend(data)
            first = self._pending[0]
            if first != CSI:
                del self._pending[0]
                return bytes((first,))
            # CSI: find the final byte (0x40..0x7e)
            for i in range(1, len(self._pending)):
                if 0x40 <= self._pending[i] <= 0x7E:
                    key = bytes(self._pending[: i + 1])
                    del self._pending[: i + 1]
                    return key
            if not read_more:
                return None
            data = self._read(256)
            if data is None or data == -1 or len(data) == 0:
                self._pending.clear()
                return None
            self._pending.extend(data)

    # ----- dispatch -----

    def _process(self, key, medium, forced=False):
        if len(key) == 1:
            self._process_byte(key[0], medium, forced)
        else:
            self._process_csi(key, medium)

    def _process_byte(self, b, medium, forced):
        if b == RETURN:
            self._complete_line()
        elif b == LF:  # Ctrl+J: insert a line feed
            self._insert_bytes(b"\n")
        elif b in (BACKSPACE, DEL):  # Ctrl+H / Backspace / Del key
            self._delete_before()
        elif b == TAB:
            if medium:
                self._report(REPORT_TAB)
            else:
                self._insert_bytes(b"\t")
        elif b == CTRL_A:
            self._move_start()
        elif b == CTRL_B:
            if medium:
                self._report(REPORT_CTRL_B)
            else:
                self._erase_line()
        elif b == CTRL_C:
            # a real console raises a break for the reading process. With a
            # break handler we deliver SIGBREAKF_CTRL_C; without one the host
            # process is interrupted as before. Forced input must not trigger
            # it (the shell's replies reuse these bytes).
            if not forced:
                self._erase_line()
                self._raise_break(b)
        elif b in (CTRL_D, CTRL_E, CTRL_F):
            # with break signals enabled all four control keys raise the Amiga
            # console break; otherwise Ctrl+D is a plain character and Ctrl+E/F
            # stay reserved (no-op)
            if not forced and self._break_handler is not None:
                self._break_handler(BREAK_SIGNALS[b])
            elif b == CTRL_D:
                self._insert_bytes(bytes((b,)))
        elif b == CTRL_K:
            self._kill_to_end()
        elif b == CTRL_R:
            if medium:
                self._report(REPORT_CTRL_R)
        elif b == CTRL_U:
            self._delete_start()
        elif b == CTRL_W:
            self._delete_word()
        elif b == CTRL_X:
            self._erase_line()
        elif b == CTRL_Y:
            self._insert_bytes(bytes(self.yank))
        elif b == CTRL_Z:
            self._move_end()
        elif b == EOF_KEY:
            self._eof = True
        else:
            self._insert_bytes(bytes((b,)))

    def _raise_break(self, b):
        """raise the break of control key ``b`` for the reading process

        With break signals enabled the Amiga console break is delivered; else
        the old behaviour (interrupt the host process) is kept.
        """
        if self._break_handler is not None:
            self._break_handler(BREAK_SIGNALS[b])
        else:
            self._interrupt()

    def _process_csi(self, key, medium):
        body = key[1:]
        final = body[-1:]
        prefix = bytes(body[:-1])
        # The input mapper (HostToAmiga) rewrites the host keys to the Amiga
        # console reports, so the editor must understand those too: the shifted
        # left/right reports are "CSI  A" / "CSI  @" (a space modifier) and the
        # shifted up/down are the plain finals T/S. The xterm modifier form
        # ("CSI 1;2A") is still accepted for forced input and older terminals.
        space_shift = prefix == b" "
        params = []
        for part in prefix.split(b";"):
            params.append(int(part) if part.isdigit() else 0)
        shift = space_shift or (len(params) >= 2 and params[1] == 2)
        if final == b"A":  # cursor up (or Shift+Left: "CSI  A")
            if space_shift:
                self._move_start()
            elif medium:
                self._report(REPORT_SHIFT_UP if shift else REPORT_UP)
        elif final == b"B":  # cursor down
            if medium:
                self._report(REPORT_SHIFT_DOWN if shift else REPORT_DOWN)
        elif final == b"C":  # cursor right
            self._move_end() if shift else self._move_right()
        elif final == b"D":  # cursor left
            self._move_start() if shift else self._move_left()
        elif final == b"T":  # Shift+Up report
            if medium:
                self._report(REPORT_SHIFT_UP)
        elif final == b"S":  # Shift+Down report
            if medium:
                self._report(REPORT_SHIFT_DOWN)
        elif final == b"Z":  # Shift+TAB
            if medium:
                self._report(REPORT_SHIFT_TAB)
        elif final == b"H":  # Home
            self._move_start()
        elif final == b"F":  # End
            self._move_end()
        elif final == b"@" and space_shift:  # Shift+Right report: "CSI  @"
            self._move_end()
        elif final == b"~":
            code = params[0] if params else 0
            if code == 3:  # Del
                self._delete_under()
            elif code in (1, 7, 44, 54):  # Home (44~/54~ are the Amiga reports)
                self._move_start()
            elif code in (4, 8, 45, 55):  # End (45~/55~ are the Amiga reports)
                self._move_end()

    # ----- editing -----

    def _complete_line(self):
        # bring the cursor to the end, break the line and hand it to the engine
        if self.pos < len(self.line):
            self._write(bytes(self.line[self.pos :]))
        self._write(b"\n")
        self._queue_line(bytes(self.line) + b"\n")
        self.line = bytearray()
        self.pos = 0
        self._echo_pos = 0
        self._echo_len = 0
        self._emitted = True

    def _insert_bytes(self, data):
        if not data:
            return
        if self.pos == len(self.line):
            self.line.extend(data)
            self._write(bytes(data))
            self.pos = len(self.line)
            self._echo_pos = self.pos
            self._echo_len = len(self.line)
        else:
            new_line = self.line[: self.pos] + bytearray(data) + self.line[self.pos :]
            self._redraw(new_line, self.pos + len(data))

    def _delete_before(self):
        if self.pos == 0:
            return
        del self.line[self.pos - 1]
        self.pos -= 1
        if self.pos == len(self.line):
            self._write(b"\b \b")
            self._echo_pos = self.pos
            self._echo_len = len(self.line)
        else:
            self._redraw(self.line, self.pos)

    def _delete_under(self):
        if self.pos >= len(self.line):
            return
        del self.line[self.pos]
        self._redraw(self.line, self.pos)

    def _move_left(self):
        if self.pos > 0:
            self._write(b"\b")
            self.pos -= 1
            self._echo_pos = self.pos

    def _move_right(self):
        if self.pos < len(self.line):
            self._write(bytes((self.line[self.pos],)))
            self.pos += 1
            self._echo_pos = self.pos

    def _move_start(self):
        if self.pos > 0:
            self._write(b"\b" * self.pos)
            self.pos = 0
            self._echo_pos = 0

    def _move_end(self):
        if self.pos < len(self.line):
            self._write(bytes(self.line[self.pos :]))
            self.pos = len(self.line)
            self._echo_pos = self.pos

    def _erase_line(self):
        if self.pos > 0:
            self._write(b"\b" * self.pos)
        if self._echo_len > 0:
            self._write(b" " * self._echo_len)
            self._write(b"\b" * self._echo_len)
        self.line = bytearray()
        self.pos = 0
        self._echo_pos = 0
        self._echo_len = 0

    def _delete_start(self):
        if self.pos == 0:
            return
        del self.line[: self.pos]
        self.pos = 0
        self._redraw(self.line, 0)

    def _kill_to_end(self):
        self.yank = bytearray(self.line[self.pos :])
        del self.line[self.pos :]
        self._redraw(self.line, self.pos)

    def _delete_word(self):
        if self.pos == 0:
            return
        end = self.pos
        i = self.pos
        while i > 0 and self.line[i - 1] == 0x20:
            i -= 1
        while i > 0 and self.line[i - 1] != 0x20:
            i -= 1
        del self.line[i:end]
        self.pos = i
        self._redraw(self.line, i)

    def _redraw(self, new_line, new_pos):
        # move from the current cursor back to the start of the input, rewrite
        # the whole line, clear any trailing characters and reposition
        if self._echo_pos > 0:
            self._write(b"\b" * self._echo_pos)
        self._write(bytes(new_line))
        old_len = self._echo_len
        if len(new_line) < old_len:
            self._write(b" " * (old_len - len(new_line)))
        back = max(len(new_line), old_len) - new_pos
        if back > 0:
            self._write(b"\b" * back)
        self.line = bytearray(new_line)
        self.pos = new_pos
        self._echo_pos = new_pos
        self._echo_len = len(new_line)

    def _report(self, m):
        """ask the engine for a TAB Report: ``CSI <m>;<s>;<c>U<line>``"""
        self._emit_report(m, self.line, self.pos)
        self._emitted = True
