"""Tests for the medium-mode console line editor (handler/medium.py)."""

from amitools.vamos.handler.medium import (
    CSI,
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


def _drain(editor):
    """read all bytes the editor currently produces (until EOF)"""
    out = bytearray()
    while True:
        data = editor.read(256)
        if data == b"":
            break
        out.extend(data)
    return bytes(out)


def _editor(data=b""):
    tty = _FakeTty(data)
    return MediumEditor(tty.read, tty.write), tty


def _report(m, s, c, line=b""):
    return bytes((CSI,)) + b"%d;%d;%dU" % (m, s, c) + line


def medium_complete_line_test():
    editor, tty = _editor(b"echo hi\r")
    assert _drain(editor) == b"echo hi\n"
    # the line is echoed as typed
    assert bytes(tty.written) == b"echo hi\n"


def medium_backspace_test():
    editor, tty = _editor(b"abX\x7f\r")
    assert _drain(editor) == b"ab\n"
    assert bytes(tty.written) == b"abX\x08 \x08\n"


def medium_ctrl_h_and_del_test():
    # Ctrl+H is a backspace, Del (CSI 3~) deletes under the cursor
    editor, _ = _editor(b"abc\x08\r")
    assert _drain(editor) == b"ab\n"
    editor, _ = _editor(b"abc\x9bD\x9b3~\r")
    assert _drain(editor) == b"ab\n"


def medium_cursor_and_mid_insert_test():
    # type "ac", move left, insert "b" -> "abc"
    editor, _ = _editor(b"ac\x9bDb\r")
    assert _drain(editor) == b"abc\n"


def medium_erase_line_test():
    # Ctrl+X erases the whole line (also used by ACTION_FORCE)
    editor, _ = _editor(b"junk\x18ok\r")
    assert _drain(editor) == b"ok\n"


def medium_ctrl_u_kill_and_yank_test():
    # Ctrl+U deletes everything left of the cursor
    editor, _ = _editor(b"hello\x15new\r")
    assert _drain(editor) == b"new\n"
    # Ctrl+K cuts to the yank buffer, Ctrl+Y pastes it back
    editor, _ = _editor(b"abcd\x9bD\x9bD\x0b\x19\r")
    assert _drain(editor) == b"abcd\n"


def medium_ctrl_w_delete_word_test():
    editor, _ = _editor(b"one two\x17\r")
    assert _drain(editor) == b"one \n"


def medium_tab_report_test():
    editor, _ = _editor(b"echo S\t")
    assert _drain(editor) == _report(REPORT_TAB, 6, 7, b"echo S")


def medium_shift_tab_report_test():
    editor, _ = _editor(b"abc\x9bZ")
    assert _drain(editor) == _report(REPORT_SHIFT_TAB, 3, 4, b"abc")


def medium_arrow_reports_test():
    editor, _ = _editor(b"\x9bA")
    assert _drain(editor) == _report(REPORT_UP, 0, 1)
    editor, _ = _editor(b"\x9bB")
    assert _drain(editor) == _report(REPORT_DOWN, 0, 1)
    editor, _ = _editor(b"\x9b1;2A")
    assert _drain(editor) == _report(REPORT_SHIFT_UP, 0, 1)
    editor, _ = _editor(b"\x9b1;2B")
    assert _drain(editor) == _report(REPORT_SHIFT_DOWN, 0, 1)


def medium_ctrl_r_and_b_report_test():
    editor, _ = _editor(b"\x12")
    assert _drain(editor) == _report(REPORT_CTRL_R, 0, 1)
    editor, _ = _editor(b"\x02")
    assert _drain(editor) == _report(REPORT_CTRL_B, 0, 1)


def medium_cursor_moves_do_not_report_test():
    # left/right are handled locally in medium mode
    editor, _ = _editor(b"ab\x9bD\x9bC\r")
    assert _drain(editor) == b"ab\n"


def medium_force_uses_cooked_semantics_test():
    editor, _ = _editor(b"old\t")
    assert _drain(editor) == _report(REPORT_TAB, 3, 4, b"old")
    # the shell replies with Ctrl+X (erase line) + text, then Return
    assert editor.feed(b"\x18new") == 4
    assert bytes(editor.line) == b"new"
    assert editor.feed(b"\r") == 1
    assert _drain(editor) == b"new\n"


def medium_force_ctrl_b_does_not_report_test():
    # ACTION_FORCE Ctrl+B must erase the line, not produce a rewind report
    editor, _ = _editor(b"old")
    assert editor.feed(b"\x02fresh") == 6
    assert bytes(editor.line) == b"fresh"
    assert _drain(editor) == b""


def medium_force_cursor_left_test():
    # the shell injects ESC[1D for cursor left; it must not echo or report
    editor, _ = _editor(b"abc")
    assert _drain(editor) == b""
    assert bytes(editor.line) == b"abc"
    assert editor.feed(b"\x1b[1D") == 4
    assert editor.pos == 2
    assert editor.feed(b"X") == 1
    assert bytes(editor.line) == b"abXc"
    assert _drain(editor) == b""


def medium_partial_force_does_not_block_test():
    # a force payload that ends in an incomplete CSI is kept, not read from tty
    tty = _FakeTty(b"")
    editor = MediumEditor(tty.read, tty.write)
    assert editor.feed(b"ab\x9b") == 3
    assert bytes(editor.line) == b"ab"
    # the incomplete CSI stays pending and is completed by the next feed
    assert editor.feed(b"1;2A") == 4
    assert _drain(editor) == b""


def medium_ctrl_c_interrupts_test():
    # a raw tty does not raise SIGINT itself: Ctrl+C must signal the reader
    calls = []
    tty = _FakeTty(b"ab\x03")
    editor = MediumEditor(tty.read, tty.write, interrupt=lambda: calls.append(True))
    assert _drain(editor) == b""
    assert calls == [True]
    # the pending line is cancelled
    assert bytes(editor.line) == b""


def medium_force_ctrl_c_does_not_interrupt_test():
    # forced input (the shell's own replies) must never signal the process
    calls = []
    tty = _FakeTty(b"")
    editor = MediumEditor(tty.read, tty.write, interrupt=lambda: calls.append(True))
    assert editor.feed(b"\x03") == 1
    assert calls == []


def medium_break_signals_test():
    # with a break handler the four console break keys raise the matching
    # Amiga exec break signal for the reading process
    calls = []
    tty = _FakeTty(b"\x03\x04\x05\x06")
    editor = MediumEditor(tty.read, tty.write, break_handler=calls.append)
    assert _drain(editor) == b""
    assert calls == [
        SIGBREAKF_CTRL_C,
        SIGBREAKF_CTRL_D,
        SIGBREAKF_CTRL_E,
        SIGBREAKF_CTRL_F,
    ]
    # Ctrl+C cancels the pending line, the others do not insert anything
    assert bytes(editor.line) == b""


def medium_break_cancels_line_test():
    calls = []
    tty = _FakeTty(b"junk\x03")
    editor = MediumEditor(tty.read, tty.write, break_handler=calls.append)
    assert _drain(editor) == b""
    assert calls == [SIGBREAKF_CTRL_C]
    assert bytes(editor.line) == b""


def medium_force_break_does_not_signal_test():
    # forced input (the shell's own replies) must never raise a break
    calls = []
    tty = _FakeTty(b"")
    editor = MediumEditor(tty.read, tty.write, break_handler=calls.append)
    assert editor.feed(b"\x03\x04\x05\x06") == 4
    assert calls == []


def medium_ctrl_d_inserts_without_break_handler_test():
    # without a break handler the old behaviour is kept: Ctrl+D is a plain
    # character and Ctrl+E/F are reserved
    editor, _ = _editor(b"a\x04b\r")
    assert _drain(editor) == b"a\x04b\n"
    editor, _ = _editor(b"a\x05b\r")
    assert _drain(editor) == b"ab\n"
