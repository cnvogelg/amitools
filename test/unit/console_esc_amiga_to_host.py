"""Golden vectors for the Amiga console output translator (``AmigaToHost``).

The vector table *is* the specification: each row is the raw Amiga bytes a guest
writes and the host bytes that must come out (with the deterministic
:class:`AnsiBackend`). It pins the C1 handling, the ``VT``/``FF`` fixes and the
interception of the Amiga-private sequences that collide with ANSI.
"""

import os
import signal

import pytest

from amitools.vamos.console.backend import AnsiBackend
from amitools.vamos.console.esc import AmigaToHost
from amitools.vamos.console.device import ConsoleUnitOptions

# (description, amiga bytes, expected host bytes)
VECTORS = [
    ("plain text", b"hello, world", b"hello, world"),
    ("BEL passthrough", b"\x07", b"\x07"),
    ("BS passthrough", b"\x08", b"\x08"),
    ("HT passthrough", b"\x09", b"\x09"),
    ("CR passthrough", b"\x0d", b"\x0d"),
    # C0 that the host gets wrong on its own
    ("VT moves up", b"\x0b", b"\x1b[1A"),
    ("FF clears the window", b"\x0c", b"\x1b[2J\x1b[H"),
    # a bare LF: the host tty's ONLCR adds the CR (line feed mode is on)
    ("LF plain", b"\n", b"\n"),
    # C1 controls become their 7-bit ESC form (never a raw C1 byte)
    ("IND", b"\x84", b"\x1bD"),
    ("NEL", b"\x85", b"\x1bE"),
    ("HTS", b"\x88", b"\x1bH"),
    ("RI", b"\x8d", b"\x1bM"),
    ("unknown C1 dropped", b"\x90", b""),
    # CSI via the single-byte 0x9B introducer
    ("CSI 0x9B up", b"\x9b1A", b"\x1b[1A"),
    ("CSI default count", b"\x9bA", b"\x1b[1A"),
    ("CSI down", b"\x9b3B", b"\x1b[3B"),
    ("CSI forward", b"\x9b2C", b"\x1b[2C"),
    ("CSI backward", b"\x9b2D", b"\x1b[2D"),
    ("CSI next line", b"\x9b2E", b"\x1b[2E"),
    ("CSI prev line", b"\x9b2F", b"\x1b[2F"),
    ("CSI position", b"\x9b5;10H", b"\x1b[5;10H"),
    ("CSI position default", b"\x9bH", b"\x1b[1;1H"),
    ("CSI forward tab", b"\x9b2I", b"\x1b[2I"),
    ("CSI backward tab", b"\x9b2Z", b"\x1b[2Z"),
    ("CSI erase display", b"\x9bJ", b"\x1b[J"),
    ("CSI erase display 2", b"\x9b2J", b"\x1b[2J"),
    ("CSI erase line", b"\x9bK", b"\x1b[K"),
    ("CSI insert line", b"\x9b2L", b"\x1b[2L"),
    ("CSI delete line", b"\x9b2M", b"\x1b[2M"),
    ("CSI delete char", b"\x9b2P", b"\x1b[2P"),
    ("CSI insert char", b"\x9b2@", b"\x1b[2@"),
    ("CSI scroll up", b"\x9b2S", b"\x1b[2S"),
    ("CSI scroll down", b"\x9b2T", b"\x1b[2T"),
    ("CSI set tab", b"\x9b0W", b"\x1bH"),
    ("CSI clear tab", b"\x9b2W", b"\x1b[0g"),
    ("CSI clear all tabs", b"\x9b5W", b"\x1b[3g"),
    ("SGR bold", b"\x9b1m", b"\x1b[1m"),
    ("SGR reset", b"\x9b0m", b"\x1b[0m"),
    ("SGR reverse", b"\x9b7m", b"\x1b[7m"),
    ("SGR bold+char colour", b"\x9b1;31m", b"\x1b[1m\x1b[30m"),
    # the V53 console.device SGR additions
    ("SGR faint", b"\x9b2m", b"\x1b[2m"),
    ("SGR italic", b"\x9b3m", b"\x1b[3m"),
    ("SGR italic off", b"\x9b23m", b"\x1b[23m"),
    ("SGR underscore", b"\x9b4m", b"\x1b[4m"),
    ("SGR underscore off", b"\x9b24m", b"\x1b[24m"),
    ("SGR slow blink", b"\x9b5m", b"\x1b[5m"),
    ("SGR fast blink", b"\x9b6m", b"\x1b[6m"),
    ("SGR blink off", b"\x9b25m", b"\x1b[25m"),
    ("SGR blink off 26", b"\x9b26m", b"\x1b[26m"),
    ("SGR concealed", b"\x9b8m", b"\x1b[8m"),
    ("SGR concealed off", b"\x9b28m", b"\x1b[28m"),
    ("SGR strike-through off", b"\x9b29m", b"\x1b[29m"),
    ("SGR normal", b"\x9b22m", b"\x1b[22m"),
    # character colour 30-37 -> Amiga colour register -> host foreground
    ("SGR char colour", b"\x9b32m", b"\x1b[97m"),
    ("SGR default fg", b"\x9b39m", b"\x1b[39m"),
    # cell colour 40-47 -> host background
    ("SGR cell colour", b"\x9b41m", b"\x1b[40m"),
    ("SGR default bg", b"\x9b49m", b"\x1b[49m"),
    # >N m: Amiga background colour (colour register) -> host background
    ("background colour", b"\x9b>3m", b"\x1b[44m"),
    # the two-character introducer ESC '[' is equivalent
    ("CSI ESC-bracket up", b"\x1b[1A", b"\x1b[1A"),
    ("CSI ESC-bracket position", b"\x1b[3;4H", b"\x1b[3;4H"),
    # ESC sequences
    ("ESC reset", b"\x1bc", b"\x1bc"),
    ("ESC save cursor passthrough", b"\x1b7", b"\x1b7"),
    ("ESC 7-bit IND", b"\x1bD", b"\x1bD"),
    # Amiga-private CSI sequences must never reach the host
    ("window status request", b"\x9b0q", b""),
    ("set page length", b"\x9b8;24;80t", b""),
    ("set line length", b"\x9bu", b""),
    ("set left offset", b"\x9b1;1x", b""),
    ("set top offset", b"\x9b1;1y", b""),
    ("paste request", b"\x9b0v", b""),
    ("raw events on", b"\x9b0{", b""),
    ("raw events off", b"\x9b0}", b""),
    ("cursor report", b"\x9b6;7R", b""),
    ("window bounds report", b"\x9b1;1;24;80r", b""),
    ("device status report", b"\x9b6n", b""),
    ("scroll enable", b"\x9b>1h", b""),
    ("cursor rendition off", b"\x9b0p", b"\x1b[?25l"),
    ("cursor rendition on", b"\x9b1p", b"\x1b[?25h"),
    # the documented V53 form uses a space intermediate: 0 hides, omitted shows
    ("cursor rendition invisible space", b"\x9b0 p", b"\x1b[?25l"),
    ("cursor rendition visible space", b"\x9b p", b"\x1b[?25h"),
    # DEC private that maps onto a host capability
    ("autowrap on", b"\x9b?7h", b"\x1b[?7h"),
    ("autowrap off", b"\x9b?7l", b"\x1b[?7l"),
    # an unknown non-private final is forwarded unchanged
    ("unknown REP", b"\x9b3b", b"\x1b[3b"),
    ("unknown VPA", b"\x9b5d", b"\x1b[5d"),
]


def _translate(data, **kwargs):
    return AmigaToHost(**kwargs).feed(data)


def console_esc_amiga_to_host_vectors_test():
    conv = AmigaToHost()
    for desc, ami, host in VECTORS:
        got = conv.feed(ami)
        assert got == host, "%s: %r -> %r (want %r)" % (desc, ami, got, host)


def console_esc_amiga_to_host_newline_mode_test():
    # line feed mode is SET by default (the RKM console.device default), so the
    # cursor model returns to column 1 after an LF. The byte output is a bare
    # LF either way: the host tty's ONLCR adds the CR (see the vectors).
    conv = AmigaToHost()
    assert conv.feed(b"ab\n") == b"ab\n"
    assert (conv.row, conv.col) == (2, 1)
    # CSI 20 l resets it: LF only moves down, keeping the column
    assert conv.feed(b"\x9b20l") == b""
    assert conv.feed(b"cd\n") == b"cd\n"
    assert (conv.row, conv.col) == (3, 3)
    # CSI 20 h sets it again: LF also returns to column 1
    assert conv.feed(b"\x9b20h") == b""
    assert conv.feed(b"\n") == b"\n"
    assert (conv.row, conv.col) == (4, 1)


def console_esc_amiga_to_host_streaming_test():
    # an incomplete sequence at a chunk boundary is buffered, not emitted
    conv = AmigaToHost()
    assert conv.feed(b"abc\x9b") == b"abc"
    assert conv.feed(b"2C") == b"\x1b[2C"
    # a lone ESC is buffered too
    conv = AmigaToHost()
    assert conv.feed(b"\x1b") == b""
    assert conv.feed(b"[2B") == b"\x1b[2B"
    # split inside the parameters
    conv = AmigaToHost()
    assert conv.feed(b"\x9b5;") == b""
    assert conv.feed(b"10H") == b"\x1b[5;10H"


def console_esc_amiga_to_host_esc_bracket_split_test():
    conv = AmigaToHost()
    assert conv.feed(b"\x1b[") == b""
    assert conv.feed(b"1m") == b"\x1b[1m"


# ----- a real pty: the bytes the host actually receives -----


def _read_all(fd, timeout=1.0):
    import select

    data = bytearray()
    while True:
        r, _, _ = select.select([fd], [], [], timeout)
        if not r:
            break
        chunk = os.read(fd, 4096)
        if not chunk:
            break
        data += chunk
        timeout = 0.05
    return bytes(data)


def _set_winsize(fd, rows, cols):
    import fcntl
    import struct
    import termios

    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


def console_esc_amiga_to_host_pty_test():
    termios = pytest.importorskip("termios")
    if not hasattr(os, "openpty"):
        pytest.skip("pty not supported on this platform")
    from amitools.vamos.handler.console import ConsoleStream

    master, slave = os.openpty()
    slave_f = os.fdopen(slave, "wb", buffering=0)
    try:
        # disable output post-processing so the bytes arrive verbatim
        attrs = termios.tcgetattr(slave_f.fileno())
        attrs[1] &= ~termios.OPOST
        termios.tcsetattr(slave_f.fileno(), termios.TCSANOW, attrs)

        stream = ConsoleStream(AnsiBackend(out_obj=slave_f))
        try:
            stream.write(b"\x9b1A")  # CSI 1 A -> cursor up
            stream.write(b"\x0b")  # VT -> cursor up (the fix)
            stream.write(b"\x9b8;24;80t")  # private: intercepted, no output
            stream.write(b"\x0c")  # FF -> clear
            stream.write(b"hi")
            assert _read_all(master) == b"\x1b[1A\x1b[1A\x1b[2J\x1b[Hhi"
        finally:
            stream.close()
    finally:
        slave_f.close()
        os.close(master)


# ----- window/device status: request -> report loopback -----


def console_esc_amiga_to_host_scan_csi_split_test():
    # the scanner keeps parameter bytes (0x30-0x3F) apart from intermediate
    # bytes (0x20-0x2F)
    from amitools.vamos.console.esc import scan_csi

    assert scan_csi(b"1;1;24;80 r", 0) == (11, 0x72, b"1;1;24;80", b" ")
    assert scan_csi(b"0 q", 0) == (3, 0x71, b"0", b" ")
    assert scan_csi(b">1;1m", 0) == (5, 0x6D, b">1;1", b"")
    assert scan_csi(b"1;1;", 0) is None  # incomplete


def _conv_with_reply():
    from amitools.vamos.console.geometry import ConsoleGeometry, ReplyQueue

    q = ReplyQueue()
    g = ConsoleGeometry(rows=24, cols=80)
    return AmigaToHost(reply=q.push, geometry=g), q, g


def console_esc_amiga_to_host_window_status_reply_test():
    conv, q, _g = _conv_with_reply()
    # the documented V53 request has a space intermediate
    assert conv.feed(b"\x9b0 q") == b""
    assert q.pop() == b"\x9b1;1;24;80 r"
    # the no-space form is answered too (and never reaches the host)
    assert conv.feed(b"\x9b0q") == b""
    assert q.pop() == b"\x9b1;1;24;80 r"
    # a request with another parameter is not the window status request
    assert conv.feed(b"\x9b3q") == b""
    assert q.has_data() is False


def console_esc_amiga_to_host_device_status_reply_test():
    conv, q, _g = _conv_with_reply()
    assert conv.feed(b"\x9b6n") == b""
    assert q.pop() == b"\x9b1;1R"
    # move the cursor model, then ask again
    assert conv.feed(b"\x9b5;10H") == b"\x1b[5;10H"
    assert conv.feed(b"\x9b6n") == b""
    assert q.pop() == b"\x9b5;10R"
    # any other parameter is not a device status report
    assert conv.feed(b"\x9b5n") == b""
    assert q.has_data() is False


def console_esc_amiga_to_host_geometry_override_test():
    conv, q, _g = _conv_with_reply()
    # CSI 20 t / CSI 40 u override the page and line length
    assert conv.feed(b"\x9b20t") == b""
    assert conv.feed(b"\x9b40u") == b""
    conv.feed(b"\x9b0 q")
    assert q.pop() == b"\x9b1;1;20;40 r"
    # no parameter returns to automatic
    assert conv.feed(b"\x9bt") == b""
    assert conv.feed(b"\x9bu") == b""
    conv.feed(b"\x9b0 q")
    assert q.pop() == b"\x9b1;1;24;80 r"


def console_esc_amiga_to_host_cursor_model_test():
    conv, _q, _g = _conv_with_reply()
    # printable characters advance the column
    conv.feed(b"abc")
    assert (conv.row, conv.col) == (1, 4)
    # CR + LF move to the next line
    conv.feed(b"\r\n")
    assert (conv.row, conv.col) == (2, 1)
    # a tab goes to the next multiple-of-8 stop
    conv.feed(b"\t")
    assert conv.col == 9
    # cup sets both coordinates
    conv.feed(b"\x9b3;7H")
    assert (conv.row, conv.col) == (3, 7)
    # VT/RI move up, NEL moves down to column 1, IND down
    conv.feed(b"\x0b")
    assert conv.row == 2
    conv.feed(b"\x85")
    assert (conv.row, conv.col) == (3, 1)
    conv.feed(b"\x8d")
    assert conv.row == 2
    conv.feed(b"\x84")
    assert conv.row == 3
    # cursor up/down clamp and never go below row 1
    conv.feed(b"\x9b99A")
    assert conv.row == 1


def console_esc_amiga_to_host_apply_size_test():
    # a host resize clamps the cursor model into the new bounds (mirrors
    # console_newwindowsize); a position still inside the new bounds is kept
    conv, _q, _g = _conv_with_reply()
    conv.feed(b"\x9b10;70H")
    assert (conv.row, conv.col) == (10, 70)
    conv.apply_size(5, 40)
    assert (conv.row, conv.col) == (5, 40)
    conv.apply_size(24, 80)
    assert (conv.row, conv.col) == (5, 40)


def console_esc_amiga_to_host_no_geometry_reply_test():
    # without a reply sink the requests are still intercepted, not forwarded
    conv = AmigaToHost()
    assert conv.feed(b"\x9b0 q") == b""
    assert conv.feed(b"\x9b6n") == b""
    assert conv.feed(b"\x9b0q") == b""


def console_esc_amiga_to_host_pty_reply_test():
    pytest.importorskip("termios")
    if not hasattr(os, "openpty"):
        pytest.skip("pty not supported on this platform")
    from amitools.vamos.console.geometry import ConsoleGeometry, ReplyQueue
    from amitools.vamos.handler.console import ConsoleStream

    master, slave = os.openpty()
    slave_f = os.fdopen(slave, "wb", buffering=0)
    stream = None
    try:
        _set_winsize(master, 24, 80)
        q = ReplyQueue()
        g = ConsoleGeometry(slave_f.fileno())
        backend = AnsiBackend(in_obj=slave_f, out_obj=slave_f)
        stream = ConsoleStream(
            backend,
            ConsoleUnitOptions(ctrl_signals=False, reply_queue=q, geometry=g),
        )
        # a window status request is answered into the read stream
        stream.write(b"\x9b0 q")
        assert stream.read(64) == b"\x9b1;1;24;80 r"
        # the live size follows a resize (request -> report loopback)
        _set_winsize(master, 40, 120)
        stream.write(b"\x9b0 q")
        assert stream.read(64) == b"\x9b1;1;40;120 r"
        # a device status report is answered with the cursor position
        stream.write(b"\x9b6n")
        assert stream.read(64) == b"\x9b1;1R"
    finally:
        if stream is not None:
            stream.close()
        slave_f.close()
        os.close(master)


def console_esc_amiga_to_host_pty_resize_test():
    # a SIGWINCH'd resize is consumed at the next I/O: the report and the wrap
    # width follow the new host size, and the cursor model is clamped
    pytest.importorskip("termios")
    if not hasattr(os, "openpty"):
        pytest.skip("pty not supported on this platform")
    if not hasattr(signal, "SIGWINCH"):
        pytest.skip("no SIGWINCH on this platform")
    from amitools.vamos.console.geometry import ConsoleGeometry, ReplyQueue
    from amitools.vamos.handler.console import ConsoleStream

    master, slave = os.openpty()
    slave_f = os.fdopen(slave, "wb", buffering=0)
    stream = None
    try:
        _set_winsize(master, 24, 80)
        q = ReplyQueue()
        g = ConsoleGeometry(slave_f.fileno())
        backend = AnsiBackend(in_obj=slave_f, out_obj=slave_f)
        stream = ConsoleStream(
            backend,
            ConsoleUnitOptions(ctrl_signals=False, reply_queue=q, geometry=g),
        )
        # the resize only marks the geometry dirty until the next I/O
        _set_winsize(master, 10, 40)
        os.kill(os.getpid(), signal.SIGWINCH)
        assert g._resized is True
        stream.write(b"\x9b0 q")
        assert stream.read(64) == b"\x9b1;1;10;40 r"
        assert g._resized is False
        # the wrap width follows: 45 columns now wrap at 40 (drain the master so
        # close()'s TCSAFLUSH does not block on the pending output)
        stream.write(b"\x9bH" + b"a" * 45)
        assert _read_all(master) == b"\x1b[1;1H" + b"a" * 45
        stream.write(b"\x9b6n")
        assert stream.read(64) == b"\x9b2;6R"
    finally:
        _read_all(master)  # drain before close so a failed assert cannot hang
        if stream is not None:
            stream.close()
        slave_f.close()
        os.close(master)
