"""Golden vectors for the host input mapper (``HostToAmiga``).

Each row is the raw host bytes a terminal sends and the Amiga console bytes that
must come out (with the deterministic :class:`AnsiBackend`): a recognised special
key becomes its Amiga report, a typed ``ESC [`` becomes the Amiga ``0x9B`` CSI
form and ordinary bytes pass through. It pins the key table and the streaming
behaviour (a partial sequence is buffered).
"""

import io

import pytest

from amitools.vamos.console.backend import AnsiBackend
from amitools.vamos.console.esc import AMIGA_KEY_REPORTS, HostToAmiga
from amitools.vamos.console.device import ConsoleUnitOptions

# (description, host bytes, expected Amiga bytes)
VECTORS = [
    ("plain text", b"hello, world", b"hello, world"),
    ("CR passthrough", b"\r", b"\r"),
    ("backspace passthrough", b"\x7f", b"\x7f"),
    # arrows: both the CSI and the SS3 form
    ("up CSI", b"\x1b[A", b"\x9bA"),
    ("up SS3", b"\x1bOA", b"\x9bA"),
    ("down CSI", b"\x1b[B", b"\x9bB"),
    ("right CSI", b"\x1b[C", b"\x9bC"),
    ("left CSI", b"\x1b[D", b"\x9bD"),
    # shifted arrows use the Amiga report forms
    ("shift up", b"\x1b[1;2A", b"\x9bT"),
    ("shift down", b"\x1b[1;2B", b"\x9bS"),
    ("shift right", b"\x1b[1;2C", b"\x9b @"),
    ("shift left", b"\x1b[1;2D", b"\x9b A"),
    # Home/End: every common spelling maps to the Amiga report
    ("home CSI", b"\x1b[H", b"\x9b44~"),
    ("home SS3", b"\x1bOH", b"\x9b44~"),
    ("home tilde", b"\x1b[1~", b"\x9b44~"),
    ("home rxvt", b"\x1b[7~", b"\x9b44~"),
    ("end CSI", b"\x1b[F", b"\x9b45~"),
    ("end SS3", b"\x1bOF", b"\x9b45~"),
    ("end tilde", b"\x1b[4~", b"\x9b45~"),
    ("end rxvt", b"\x1b[8~", b"\x9b45~"),
    ("shift home", b"\x1b[1;2H", b"\x9b54~"),
    ("shift end", b"\x1b[1;2F", b"\x9b55~"),
    # editing / paging / function keys
    ("insert", b"\x1b[2~", b"\x9b40~"),
    ("page up", b"\x1b[5~", b"\x9b41~"),
    ("page down", b"\x1b[6~", b"\x9b42~"),
    ("delete", b"\x1b[3~", b"\x7f"),
    ("shift tab", b"\x1b[Z", b"\x9bZ"),
    ("f1 SS3", b"\x1bOP", b"\x9b0~"),
    ("f1 CSI", b"\x1b[11~", b"\x9b0~"),
    ("f4 SS3", b"\x1bOS", b"\x9b3~"),
    ("f5", b"\x1b[15~", b"\x9b4~"),
    ("f10", b"\x1b[21~", b"\x9b9~"),
    ("f11", b"\x1b[23~", b"\x9b20~"),
    ("f12", b"\x1b[24~", b"\x9b21~"),
    # a host sequence we do not know: keep it as an Amiga CSI sequence
    ("bracketed paste", b"\x1b[200~", b"\x9b200~"),
    ("cursor hide", b"\x1b[?25l", b"\x9b?25l"),
    ("ctrl up", b"\x1b[1;5A", b"\x9b1;5A"),
    # a plain ESC and an unknown ESC pair pass through
    ("lone ESC", b"\x1b", b"\x1b"),
    ("ESC x", b"\x1bx", b"\x1bx"),
]


class _FakeIn:
    """a scripted host input: ``read1`` returns up to ``size`` bytes.

    ``chunk`` caps how many bytes a single read returns, so a sequence can be
    split across reads.
    """

    def __init__(self, data=b"", chunk=None):
        self.buf = bytearray(data)
        self.chunk = chunk

    def fileno(self):
        raise io.UnsupportedOperation

    def read1(self, size):
        if self.chunk is not None:
            size = min(size, self.chunk)
        if not self.buf:
            return b""
        n = min(size, len(self.buf))
        data = bytes(self.buf[:n])
        del self.buf[:n]
        return data


def _translate(data, **kwargs):
    return HostToAmiga(AnsiBackend(in_obj=_FakeIn(data)), **kwargs).read(256)


def console_esc_host_to_amiga_vectors_test():
    for desc, host, amiga in VECTORS:
        got = _translate(host)
        assert got == amiga, "%s: %r -> %r (want %r)" % (desc, host, got, amiga)


def console_esc_host_to_amiga_reports_table_test():
    # the table must cover every key the backend advertises
    assert AMIGA_KEY_REPORTS["up"] == b"\x9bA"
    assert AMIGA_KEY_REPORTS["home"] == b"\x9b44~"
    assert AMIGA_KEY_REPORTS["end"] == b"\x9b45~"
    assert AMIGA_KEY_REPORTS["f1"] == b"\x9b0~"
    assert AMIGA_KEY_REPORTS["f10"] == b"\x9b9~"
    assert AMIGA_KEY_REPORTS["f11"] == b"\x9b20~"
    assert AMIGA_KEY_REPORTS["f12"] == b"\x9b21~"
    assert AMIGA_KEY_REPORTS["delete"] == b"\x7f"
    assert AMIGA_KEY_REPORTS["shift_tab"] == b"\x9bZ"


def console_esc_host_to_amiga_streaming_test():
    # a complete sequence split at the sequence boundary
    conv = HostToAmiga(AnsiBackend(in_obj=_FakeIn(b"\x1b[A\x1b[B", chunk=3)))
    assert conv.read(256) == b"\x9bA"
    assert conv.read(256) == b"\x9bB"
    # a trailing lone ESC is flushed literally
    conv = HostToAmiga(AnsiBackend(in_obj=_FakeIn(b"\x1b")))
    assert conv.read(256) == b"\x1b"
    # a trailing incomplete CSI is flushed as the Amiga introducer
    conv = HostToAmiga(AnsiBackend(in_obj=_FakeIn(b"\x1b[")))
    assert conv.read(256) == b"\x9b"
    # ... including its parameters
    conv = HostToAmiga(AnsiBackend(in_obj=_FakeIn(b"\x1b[1;2")))
    assert conv.read(256) == b"\x9b1;2"
    # an incomplete SS3 pair is flushed unchanged
    conv = HostToAmiga(AnsiBackend(in_obj=_FakeIn(b"\x1bO")))
    assert conv.read(256) == b"\x1bO"


def console_esc_host_to_amiga_eof_test():
    conv = HostToAmiga(AnsiBackend(in_obj=_FakeIn(b"")))
    assert conv.read(256) == b""


def console_esc_host_to_amiga_dumb_backend_test():
    # a dumb host advertises no keys: the ESC[->CSI conversion still happens
    from amitools.vamos.console.backend import DumbBackend

    conv = HostToAmiga(DumbBackend(in_obj=_FakeIn(b"\x1b[A")))
    assert conv.read(256) == b"\x9bA"


def console_esc_host_to_amiga_charset_conv_test():
    # the charset converter decodes the host's UTF-8 into the guest's Latin-1
    # before the key scan, so a multi-byte character is one Amiga byte
    from amitools.vamos.console.charset import Utf8ToLatin1Converter

    conv = HostToAmiga(
        AnsiBackend(in_obj=_FakeIn("ä".encode("utf-8"))),
        charset_conv=Utf8ToLatin1Converter(),
    )
    assert conv.read(256) == "ä".encode("latin-1")
    # a key sequence still maps after the decode (the ESC bytes are ASCII)
    conv = HostToAmiga(
        AnsiBackend(in_obj=_FakeIn(b"\x1b[A" + "ä".encode("utf-8"))),
        charset_conv=Utf8ToLatin1Converter(),
    )
    assert conv.read(256) == b"\x9bA" + "ä".encode("latin-1")


# ----- a real pty: the bytes the host sends arrive as Amiga reports -----


def _read_bytes(stream, n, timeout=2.0):
    import select
    import time

    data = bytearray()
    end = time.time() + timeout
    while len(data) < n and time.time() < end:
        r, _, _ = select.select([stream.fileno()], [], [], 0.2)
        if not r:
            continue
        chunk = stream.read1(n - len(data))
        if chunk == -1 or not chunk:
            break
        data += chunk
    return bytes(data)


def console_esc_host_to_amiga_pty_test():
    import os

    pytest.importorskip("termios")
    if not hasattr(os, "openpty"):
        pytest.skip("pty not supported on this platform")
    from amitools.vamos.handler.console import ConsoleStream

    master, slave = os.openpty()
    slave_f = os.fdopen(slave, "rb")
    try:
        stream = ConsoleStream(
            AnsiBackend(in_obj=slave_f, raw_console=True),
            ConsoleUnitOptions(ctrl_signals=False, raw_console=True),
        )
        try:
            # the host sends: Up, Home, F1, Shift+Up, Delete
            os.write(master, b"\x1b[A\x1b[H\x1bOP\x1b[1;2A\x1b[3~")
            got = _read_bytes(stream, 12)
            assert got == b"\x9bA\x9b44~\x9b0~\x9bT\x7f"
        finally:
            stream.close()
    finally:
        slave_f.close()
        os.close(master)
