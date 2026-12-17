"""Tests for the medium-mode console line editor (console/medium.py).

The editor is the con-handler side: it does the editing and hands its results to
the console.device engine through the ``emit_report`` / ``queue_line`` callbacks.
The harness below records those calls, so the tests assert the editor's
*decisions* (which report id for which key, which completed line) rather than the
report wire bytes (which the engine owns and ``console_device.py`` pins).
"""

from amitools.vamos.console.medium import (
    REPORT_CTRL_B,
    REPORT_CTRL_R,
    REPORT_DOWN,
    REPORT_SHIFT_DOWN,
    REPORT_SHIFT_TAB,
    REPORT_SHIFT_UP,
    REPORT_TAB,
    REPORT_UP,
    SIGBREAKF_CTRL_C,
    SIGBREAKF_CTRL_D,
    SIGBREAKF_CTRL_E,
    SIGBREAKF_CTRL_F,
    MediumEditor,
)


class _FakeTty:
    """a scripted host tty: ``read`` returns the given bytes then EOF"""

    def __init__(self, data=b""):
        self.buf = bytearray(data)
        self.written = bytearray()

    def read(self, size):
        if not self.buf:
            return b""
        n = min(size, len(self.buf))
        data = bytes(self.buf[:n])
        del self.buf[:n]
        return data

    def write(self, data):
        self.written.extend(data)
        return len(data)


class _Harness:
    """drive a MediumEditor and record what it hands to the engine.

    ``reports`` is a list of ``(m, line, pos)`` and ``lines`` the completed input
    lines; ``run`` pumps the editor until it emits one result (or hits EOF).
    """

    def __init__(self, data=b"", interrupt=None, break_handler=None):
        self.tty = _FakeTty(data)
        self.reports = []
        self.lines = []
        self.editor = MediumEditor(
            self.tty.read,
            self.tty.write,
            self._report,
            self._line,
            interrupt=interrupt,
            break_handler=break_handler,
        )

    def _report(self, m, line, pos):
        self.reports.append((m, bytes(line), pos))

    def _line(self, data):
        self.lines.append(bytes(data))

    def run(self):
        """pump until the editor emits one result; drop the previous one"""
        self.reports = []
        self.lines = []
        while not self.reports and not self.lines and not self.editor.eof:
            self.editor.pump()
        return self

    def feed(self, data):
        """inject forced input and return its count, resetting the results"""
        self.reports = []
        self.lines = []
        return self.editor.feed(data)


def _editor(data=b"", interrupt=None, break_handler=None):
    return _Harness(data, interrupt=interrupt, break_handler=break_handler)


def console_medium_complete_line_test():
    h = _editor(b"echo hi\r")
    h.run()
    assert h.lines == [b"echo hi\n"]
    # the line is echoed as typed
    assert bytes(h.tty.written) == b"echo hi\n"


def console_medium_backspace_test():
    h = _editor(b"abX\x7f\r")
    h.run()
    assert h.lines == [b"ab\n"]
    assert bytes(h.tty.written) == b"abX\x08 \x08\n"


def console_medium_ctrl_h_and_del_test():
    # Ctrl+H is a backspace, Del (CSI 3~) deletes under the cursor
    h = _editor(b"abc\x08\r")
    h.run()
    assert h.lines == [b"ab\n"]
    h = _editor(b"abc\x9bD\x9b3~\r")
    h.run()
    assert h.lines == [b"ab\n"]


def console_medium_cursor_and_mid_insert_test():
    # type "ac", move left, insert "b" -> "abc"
    h = _editor(b"ac\x9bDb\r")
    h.run()
    assert h.lines == [b"abc\n"]


def console_medium_erase_line_test():
    # Ctrl+X erases the whole line (also used by ACTION_FORCE)
    h = _editor(b"junk\x18ok\r")
    h.run()
    assert h.lines == [b"ok\n"]


def console_medium_ctrl_u_kill_and_yank_test():
    # Ctrl+U deletes everything left of the cursor
    h = _editor(b"hello\x15new\r")
    h.run()
    assert h.lines == [b"new\n"]
    # Ctrl+K cuts to the yank buffer, Ctrl+Y pastes it back
    h = _editor(b"abcd\x9bD\x9bD\x0b\x19\r")
    h.run()
    assert h.lines == [b"abcd\n"]


def console_medium_ctrl_w_delete_word_test():
    h = _editor(b"one two\x17\r")
    h.run()
    assert h.lines == [b"one \n"]


def console_medium_tab_report_test():
    h = _editor(b"echo S\t")
    h.run()
    assert h.reports == [(REPORT_TAB, b"echo S", 6)]


def console_medium_shift_tab_report_test():
    h = _editor(b"abc\x9bZ")
    h.run()
    assert h.reports == [(REPORT_SHIFT_TAB, b"abc", 3)]


def console_medium_arrow_reports_test():
    h = _editor(b"\x9bA")
    h.run()
    assert h.reports == [(REPORT_UP, b"", 0)]
    h = _editor(b"\x9bB")
    h.run()
    assert h.reports == [(REPORT_DOWN, b"", 0)]
    h = _editor(b"\x9b1;2A")
    h.run()
    assert h.reports == [(REPORT_SHIFT_UP, b"", 0)]
    h = _editor(b"\x9b1;2B")
    h.run()
    assert h.reports == [(REPORT_SHIFT_DOWN, b"", 0)]


def console_medium_amiga_report_forms_test():
    # the input mapper rewrites host keys to the Amiga console reports, so the
    # editor must understand those too: Home=CSI 44~, End=CSI 45~,
    # Shift+Up/Down=CSI T/S, Shift+Left/Right=CSI ' A'/' @'
    h = _editor(b"abc\x9b44~X\r")
    h.run()
    assert h.lines == [b"Xabc\n"]
    h = _editor(b"abc\x9bD\x9b45~Y\r")
    h.run()
    assert h.lines == [b"abcY\n"]
    h = _editor(b"\x9bT")
    h.run()
    assert h.reports == [(REPORT_SHIFT_UP, b"", 0)]
    h = _editor(b"\x9bS")
    h.run()
    assert h.reports == [(REPORT_SHIFT_DOWN, b"", 0)]
    # Shift+Left moves to the start, Shift+Right to the end (no report)
    h = _editor(b"abc\x9b A")
    h.run()
    assert h.reports == [] and h.lines == []
    assert h.editor.pos == 0
    h = _editor(b"abc\x9bD\x9b @")
    h.run()
    assert h.reports == [] and h.lines == []
    assert h.editor.pos == 3


def console_medium_ctrl_r_and_b_report_test():
    h = _editor(b"\x12")
    h.run()
    assert h.reports == [(REPORT_CTRL_R, b"", 0)]
    h = _editor(b"\x02")
    h.run()
    assert h.reports == [(REPORT_CTRL_B, b"", 0)]


def console_medium_cursor_moves_do_not_report_test():
    # left/right are handled locally in medium mode
    h = _editor(b"ab\x9bD\x9bC\r")
    h.run()
    assert h.lines == [b"ab\n"]


def console_medium_force_uses_cooked_semantics_test():
    h = _editor(b"old\t")
    h.run()
    assert h.reports == [(REPORT_TAB, b"old", 3)]
    # the shell replies with Ctrl+X (erase line) + text, then Return
    assert h.feed(b"\x18new") == 4
    assert bytes(h.editor.line) == b"new"
    assert h.feed(b"\r") == 1
    assert h.lines == [b"new\n"]


def console_medium_force_ctrl_b_does_not_report_test():
    # ACTION_FORCE Ctrl+B must erase the line, not produce a rewind report
    h = _editor(b"old")
    assert h.feed(b"\x02fresh") == 6
    assert bytes(h.editor.line) == b"fresh"
    assert h.reports == [] and h.lines == []


def console_medium_force_cursor_left_test():
    # the shell injects ESC[1D for cursor left; it must not echo or report
    h = _editor(b"abc")
    h.run()
    assert h.reports == [] and h.lines == []
    assert bytes(h.editor.line) == b"abc"
    assert h.feed(b"\x1b[1D") == 4
    assert h.editor.pos == 2
    assert h.feed(b"X") == 1
    assert bytes(h.editor.line) == b"abXc"
    assert h.reports == [] and h.lines == []


def console_medium_partial_force_does_not_block_test():
    # a force payload that ends in an incomplete CSI is kept, not read from tty
    h = _Harness(b"")
    assert h.editor.feed(b"ab\x9b") == 3
    assert bytes(h.editor.line) == b"ab"
    # the incomplete CSI stays pending and is completed by the next feed
    assert h.editor.feed(b"1;2A") == 4
    assert h.reports == [] and h.lines == []


def console_medium_ctrl_c_interrupts_test():
    # a raw tty does not raise SIGINT itself: Ctrl+C must signal the reader
    calls = []
    h = _editor(b"ab\x03", interrupt=lambda: calls.append(True))
    h.run()
    assert h.reports == [] and h.lines == []
    assert calls == [True]
    # the pending line is cancelled
    assert bytes(h.editor.line) == b""


def console_medium_force_ctrl_c_does_not_interrupt_test():
    # forced input (the shell's own replies) must never signal the process
    calls = []
    h = _editor(interrupt=lambda: calls.append(True))
    assert h.feed(b"\x03") == 1
    assert calls == []


def console_medium_break_signals_test():
    # with a break handler the four console break keys raise the matching
    # Amiga exec break signal for the reading process
    calls = []
    h = _editor(b"\x03\x04\x05\x06", break_handler=calls.append)
    h.run()
    assert h.reports == [] and h.lines == []
    assert calls == [
        SIGBREAKF_CTRL_C,
        SIGBREAKF_CTRL_D,
        SIGBREAKF_CTRL_E,
        SIGBREAKF_CTRL_F,
    ]
    # Ctrl+C cancels the pending line, the others do not insert anything
    assert bytes(h.editor.line) == b""


def console_medium_break_cancels_line_test():
    calls = []
    h = _editor(b"junk\x03", break_handler=calls.append)
    h.run()
    assert calls == [SIGBREAKF_CTRL_C]
    assert bytes(h.editor.line) == b""


def console_medium_force_break_does_not_signal_test():
    # forced input (the shell's own replies) must never raise a break
    calls = []
    h = _editor(break_handler=calls.append)
    assert h.feed(b"\x03\x04\x05\x06") == 4
    assert calls == []


def console_medium_ctrl_d_inserts_without_break_handler_test():
    # without a break handler the old behaviour is kept: Ctrl+D is a plain
    # character and Ctrl+E/F are reserved
    h = _editor(b"a\x04b\r")
    h.run()
    assert h.lines == [b"a\x04b\n"]
    h = _editor(b"a\x05b\r")
    h.run()
    assert h.lines == [b"ab\n"]
