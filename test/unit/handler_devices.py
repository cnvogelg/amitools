import io
import os
import sys

import pytest

from amitools.vamos.handler import (
    MODE_NEWFILE,
    MODE_OLDFILE,
    MODE_READWRITE,
    SCREEN_MODE_COOKED,
    SCREEN_MODE_MEDIUM,
    SCREEN_MODE_RAW,
    ConsoleHandler,
    DeviceLock,
    HandlerError,
    NilHandler,
)
from amitools.vamos.handler.base import ERROR_OBJECT_NOT_FOUND
from amitools.vamos.handler.console import CONSOLE_DISK_TYPE, ConsoleStream
from amitools.vamos.handler.terminal import Latin1ToUtf8Converter


def handler_nil_test():
    h = NilHandler("nil")
    assert h.is_fs is False
    assert h.name == "nil"
    for mode in (MODE_OLDFILE, MODE_NEWFILE, MODE_READWRITE):
        fh = h.find_output("", mode)
        assert fh.is_nil is True
        # reads give EOF, writes are discarded
        assert h.read(fh, 10) == b""
        assert h.write(fh, b"data") == 4
        assert h.seek(fh, 0, 0) == 0
        h.flush(fh)
        h.end(fh)
    fh = h.find_input("")
    assert fh.is_nil is True
    # the underlying stream behaves like a null device
    assert fh.fobj.read(10) == b""
    assert fh.fobj.read1(10) == b""
    assert fh.fobj.write(b"x") == 1
    assert fh.fobj.isatty() is False
    assert fh.fobj.tell() == 0


def handler_device_root_lock_test():
    # device handlers expose a lock on the device root only
    for handler in (NilHandler("nil"), ConsoleHandler("console")):
        lock = handler.locate_object("")
        assert isinstance(lock, DeviceLock)
        assert lock.handler is handler
        handler.free_lock(lock)
        with pytest.raises(HandlerError) as exc:
            handler.locate_object("foo")
        assert exc.value.code == ERROR_OBJECT_NOT_FOUND


def handler_device_volume_actions_unsupported_test():
    # a device is not a file system: the file-system actions are not
    # implemented (as opposed to "unknown action")
    for h in (NilHandler("nil"), ConsoleHandler("console")):
        assert h.is_filesystem() is False
        # a device caches nothing
        assert h.more_cache(1) == 0
        calls = [
            (h.rename_disk, ("x",)),
            (h.inhibit, (True,)),
            (h.format, ("x", 0)),
            (h.write_protect, (True,)),
            (h.change_mode, (None, 0)),
            (h.examine_fh, (None,)),
            (h.set_owner, (None, "f", 0)),
            (h.lock_record, (None, 0, 1, 0, 0)),
            (h.free_record, (None, 0, 1)),
            (h.add_notify, (0,)),
            (h.remove_notify, (0,)),
            (h.make_link, (None, "l", "t", True)),
            (h.read_link, (None, "l", 32)),
        ]
        for func, args in calls:
            with pytest.raises(HandlerError) as exc:
                func(*args)
            assert exc.value.code == 236


def handler_console_test():
    h = ConsoleHandler("console")
    assert h.is_fs is False
    # output opens wrap the standard output stream and auto-flush
    out = h.find_output("", MODE_NEWFILE)
    assert out.fobj.obj is sys.stdout.buffer
    assert out.fobj.direction == "out"
    assert out.need_close is False
    assert out.auto_flush is True
    # the console file is named CON (the V47 shell expects a CON: console)
    assert out.name == "CON"
    # input opens wrap the standard input stream
    inp = h.find_input("")
    assert inp.fobj.obj is sys.stdin.buffer
    assert inp.fobj.direction == "in"
    assert inp.need_close is False
    assert inp.name == "CON"
    # find_update is an output open too
    upd = h.find_update("")
    assert upd.fobj.obj is sys.stdout.buffer
    assert upd.name == "CON"
    # all opens share one stream per direction
    assert h.find_output("").fobj is out.fobj
    assert h.find_input("").fobj is inp.fobj
    # shutdown restores the tty state and drops the streams
    h.shutdown()
    assert h._in is None and h._out is None


def handler_console_disk_info_test():
    from amitools.vamos.handler import HandlerInfoData

    h = ConsoleHandler("console")
    # the V47 shell only accepts medium mode when ACTION_DISK_INFO reports a
    # "CON\0" disk type (see the Shell-Seg medium-mode check)
    info = h.disk_info(None)
    assert isinstance(info, HandlerInfoData)
    assert info.disk_type == CONSOLE_DISK_TYPE == 0x434F4E00
    # with medium mode disabled the console must not advertise the capability,
    # so ACTION_DISK_INFO reports a plain 0 instead of "CON\0". (The V47 shell
    # calls SetMode(2) before it reads this type, so the shell's cooked fallback
    # comes from the rejected SetMode; this keeps the reported type honest.)
    off = ConsoleHandler("console", medium_mode=False)
    off_info = off.disk_info(None)
    assert isinstance(off_info, HandlerInfoData)
    assert off_info.disk_type == 0
    # the obsolete counterpart is a no-op
    assert h.undisk_info(0) is None


def handler_console_file_ops_test():
    from amitools.vamos.handler.console import ConsoleFile

    h = ConsoleHandler("console")
    # input: read via the stream's read1 (short reads, no blocking)
    in_buf = io.BytesIO(b"hello")
    in_file = ConsoleFile(ConsoleStream(in_buf, "in"), "<TEST>")
    assert h.read(in_file, 3) == b"hel"
    assert h.read(in_file, 10) == b"lo"
    # end never closes the shared host stream
    h.end(in_file)
    assert in_buf.closed is False
    # output: write/flush go to the stream
    out_buf = io.BytesIO()
    out_file = ConsoleFile(ConsoleStream(out_buf, "out"), "<TEST>", auto_flush=True)
    assert h.write(out_file, b"abc") == 3
    h.flush(out_file)
    assert out_buf.getvalue() == b"abc"
    # mode switching and waiting are delegated to the stream; on a plain
    # (non-tty) stream they report "unsupported"
    assert h.set_mode(in_file, 0) is False
    assert h.wait_for_char(in_file, 0) is None


def handler_console_bidirectional_read_test():
    # a Read on the console's output handle reads the console input: the V47
    # shell reads a TAB-Report's <line> bytes from Output()
    from amitools.vamos.handler.console import ConsoleFile

    h = ConsoleHandler("console")
    h._in = ConsoleStream(io.BytesIO(b"hello"), "in")
    h._out = ConsoleStream(io.BytesIO(), "out")
    out_file = ConsoleFile(h._out, "CON", auto_flush=True)
    assert h.read(out_file, 3) == b"hel"
    assert h.read(out_file, 10) == b"lo"


def handler_console_stream_test():
    # non-interactive stream: plain byte pass-through
    buf = io.BytesIO(b"hello")
    stream = ConsoleStream(buf, "in")
    assert stream.isatty() is False
    assert stream.read(5) == b"hello"
    buf = io.BytesIO(b"hello")
    stream = ConsoleStream(buf, "out")
    assert stream.read1(5) == b"hello"
    assert stream.write(b"world") == 5
    assert buf.getvalue() == b"helloworld"
    assert stream.tell() == 10
    assert stream.seek(0) == 0
    stream.flush()
    # tty operations are unavailable on a plain stream
    assert stream.set_mode(0) is False
    assert stream.wait_for_char(0) is None
    # closing never closes the shared host stream
    stream.close()
    assert buf.closed is False


def handler_console_latin1_test():
    # the console handler converts Latin-1 output to UTF-8 when the host
    # stdout uses UTF-8; check the conversion itself on a plain stream
    buf = io.BytesIO()
    stream = ConsoleStream(buf, "out")
    stream.latin1_conv = Latin1ToUtf8Converter()
    assert stream.write("ä".encode("latin-1")) == 1
    assert buf.getvalue() == b"\xc3\xa4"


def handler_console_tty_csi_conversion_test():
    # writing to a real terminal converts the Amiga 8-bit CSI introducer (0x9b)
    # to the 7-bit ESC [ form a UTF-8 terminal understands, so an Amiga
    # program's screen/cursor/color sequences work (#166); the same bytes on a
    # redirected (non-tty) stream are passed through unchanged
    if not hasattr(os, "openpty"):
        pytest.skip("pty not supported on this platform")

    master_fd, slave_fd = os.openpty()
    slave = os.fdopen(slave_fd, "wb", buffering=0)
    try:
        stream = ConsoleStream(slave, "out")
        assert stream.isatty() is True
        assert stream.terminal is not None
        # CSI K (erase line), CSI J (erase display) and an ESC [ sequence
        payload = b"A\x9bKm\x9bJ\x1b[31mZ"
        expected = b"A\x1b[Km\x1b[J\x1b[31mZ"
        assert stream.write(payload) == len(payload)
        got = b""
        while len(got) < len(expected):
            got += os.read(master_fd, 100)
        assert got == expected
    finally:
        slave.close()
        os.close(master_fd)

    # a non-interactive stream leaves the Amiga bytes untouched
    buf = io.BytesIO()
    out = ConsoleStream(buf, "out")
    assert out.isatty() is False
    out.write(b"A\x9bKm")
    assert buf.getvalue() == b"A\x9bKm"


def handler_console_medium_autoengage_test():
    # the full medium console is engaged on demand: not until the reader asks
    # for medium mode; before that the host tty owns the buffer mode
    class _FakeTerminal:
        def __init__(self):
            self.modes = []
            self.ok = True

        def set_mode(self, mode):
            self.modes.append(mode)
            return self.ok

        def read(self, size):
            return b""

    stream = ConsoleStream(io.BytesIO(), "in")
    term = _FakeTerminal()
    stream.terminal = term
    # forced input needs the editor, which is not engaged yet
    assert stream.force_chars(b"x") == -1
    # cooked before any medium request: host tty keeps the mode, no editor
    assert stream.set_mode(SCREEN_MODE_COOKED) is True
    assert stream.full is False
    assert stream.editor is None
    assert term.modes == [SCREEN_MODE_COOKED]
    # the first medium request engages the full console: raw tty + editor
    assert stream.set_mode(SCREEN_MODE_MEDIUM) is True
    assert stream.full is True
    assert stream.editor is not None
    assert stream.editor.medium is True
    assert term.modes == [SCREEN_MODE_COOKED, SCREEN_MODE_RAW]
    # once engaged the tty stays raw; cooked only turns off TAB Reports
    assert stream.set_mode(SCREEN_MODE_COOKED) is True
    assert stream.editor.medium is False
    assert term.modes[-1] == SCREEN_MODE_RAW
    # a raw read hands the tty through without the editor
    assert stream.set_mode(SCREEN_MODE_RAW) is True
    assert stream.editor is None
    assert term.modes[-1] == SCREEN_MODE_RAW


def handler_console_medium_disabled_test():
    # with medium mode disabled (--no-medium-mode) SetMode(2) is reported
    # unsupported, so the shell stays cooked; no editor is ever engaged
    class _FakeTerminal:
        def __init__(self):
            self.modes = []

        def set_mode(self, mode):
            self.modes.append(mode)
            return True

        def read(self, size):
            return b""

    stream = ConsoleStream(io.BytesIO(), "in", medium_mode=False)
    term = _FakeTerminal()
    stream.terminal = term
    assert stream.set_mode(SCREEN_MODE_MEDIUM) is False
    assert stream.full is False
    assert stream.editor is None
    assert term.modes == []
    # cooked still goes through the host tty
    assert stream.set_mode(SCREEN_MODE_COOKED) is True
    assert stream.editor is None
    assert term.modes == [SCREEN_MODE_COOKED]
    # the handler forwards the flag to its streams
    assert ConsoleHandler("console", medium_mode=False)._medium_mode is False


def handler_console_ctrl_signals_eager_engage_test(monkeypatch):
    # with ctrl_signals on the interactive input is taken over right away so
    # Ctrl+C/D/E/F reach the editor instead of the host tty (SIGINT)
    import amitools.vamos.handler.console as console_mod

    class _FakeObj:
        def isatty(self):
            return True

        def fileno(self):
            return 0

    class _FakeTerminal:
        def __init__(self, obj, state=None, capture_signals=False):
            self.modes = []

        def set_mode(self, mode):
            self.modes.append(mode)
            return True

        def read(self, size):
            return b""

    monkeypatch.setattr(console_mod, "Terminal", _FakeTerminal)
    stream = ConsoleStream(_FakeObj(), "in", ctrl_signals=True)
    assert stream.full is True
    assert stream.editor is not None
    assert stream.editor.medium is False
    assert stream.terminal.modes == [SCREEN_MODE_RAW]
    # the break handler reaches the editor
    assert stream.editor._break_handler is None
    # the output direction is never taken over
    out = ConsoleStream(_FakeObj(), "out", ctrl_signals=True)
    assert out.editor is None
    assert out.full is False
    # with ctrl_signals off the host tty keeps the input until medium mode
    off = ConsoleStream(_FakeObj(), "in", ctrl_signals=False)
    assert off.full is False
    assert off.editor is None


def handler_console_captures_tty_state_first_test(monkeypatch):
    # the handler must capture the original (cooked) tty state *before* the
    # stream engages the raw editor for the break signals, otherwise shutdown
    # would restore the tty to raw instead of the original mode
    import amitools.vamos.handler.console as console_mod

    events = []

    class _FakeBuffer:
        def isatty(self):
            return True

        def fileno(self):
            return 0

        def read(self, size=-1):
            return b""

        def write(self, data):
            return len(data)

        def flush(self):
            pass

    class _FakeStdin:
        buffer = _FakeBuffer()

    class _FakeTerminal:
        def __init__(self, obj, state=None, capture_signals=False):
            events.append("terminal")

        def set_mode(self, mode):
            events.append("set_mode")
            return True

        def read(self, size=-1):
            return b""

        def write(self, data):
            return len(data)

        def close(self):
            pass

    def _capture(obj):
        events.append("capture")
        return "STATE"

    monkeypatch.setattr(console_mod.sys, "stdin", _FakeStdin())
    monkeypatch.setattr(console_mod, "get_tty_state", _capture)
    monkeypatch.setattr(console_mod, "Terminal", _FakeTerminal)

    h = ConsoleHandler("console")
    h._input_stream()
    assert events == ["capture", "terminal", "set_mode"]


def handler_console_ctrl_signals_break_handler_test(monkeypatch):
    # the break handler is handed to the editor the stream engages
    import amitools.vamos.handler.console as console_mod

    class _FakeObj:
        def isatty(self):
            return True

        def fileno(self):
            return 0

    class _FakeTerminal:
        def __init__(self, obj, state=None, capture_signals=False):
            pass

        def set_mode(self, mode):
            return True

        def read(self, size):
            return b""

    monkeypatch.setattr(console_mod, "Terminal", _FakeTerminal)

    calls = []

    def on_break(signals):
        calls.append(signals)

    stream = ConsoleStream(_FakeObj(), "in", break_handler=on_break)
    assert stream.editor._break_handler is on_break
    # the handler stores and forwards the flag and the handler
    h = ConsoleHandler("console", ctrl_signals=False, break_handler=on_break)
    assert h._ctrl_signals is False
    assert h._break_handler is on_break
    assert ConsoleHandler("console")._ctrl_signals is True


def handler_terminal_raw_disables_isig_test(monkeypatch):
    # raw mode must disable ISIG when the console captures the break keys, so
    # Ctrl+C/D/E/F reach the editor instead of the kernel turning Ctrl+C into
    # SIGINT and swallowing the byte
    import amitools.vamos.handler.terminal as term_mod

    class _FakeTermios:
        ICRNL = 0x100
        IXON = 0x400
        ECHO = 0x8
        ICANON = 0x2
        IEXTEN = 0x8000
        ISIG = 0x1
        TCSANOW = 0
        TCSAFLUSH = 2

        def __init__(self):
            # [iflag, oflag, cflag, lflag, ispeed, ospeed, cc]
            self.state = [0xFFFFFFFF, 0, 0, 0xFFFFFFFF, 0, 0, []]

        def tcgetattr(self, fd):
            return list(self.state)

        def tcsetattr(self, fd, when, state):
            self.state = list(state)

    fake = _FakeTermios()
    monkeypatch.setattr(term_mod, "termios", fake)

    class _Obj:
        def fileno(self):
            return 0

    # capture_signals on: raw clears ISIG (and IXON), cooked restores them
    term = term_mod.Terminal(_Obj(), capture_signals=True)
    assert term.set_mode(SCREEN_MODE_RAW) is True
    iflag, lflag = fake.state[0], fake.state[3]
    assert not (lflag & fake.ISIG)
    assert not (lflag & fake.ICANON)
    assert not (lflag & fake.ECHO)
    assert not (iflag & fake.ICRNL)
    assert not (iflag & fake.IXON)
    assert term.set_mode(SCREEN_MODE_COOKED) is True
    iflag, lflag = fake.state[0], fake.state[3]
    assert lflag & fake.ISIG
    assert lflag & fake.ICANON
    assert iflag & fake.ICRNL
    assert iflag & fake.IXON

    # capture_signals off (--no-ctrl-signals): raw keeps ISIG, so Ctrl+C keeps
    # interrupting the host process
    term = term_mod.Terminal(_Obj())
    assert term.set_mode(SCREEN_MODE_RAW) is True
    assert fake.state[3] & fake.ISIG
    assert fake.state[0] & fake.IXON
