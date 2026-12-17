"""Pytask tests that drive the console through the guest on a real pty.

These run ``main()`` in-process (the ``vamos_task`` fixture) with a pty pair
substituted for the console's host streams, so the guest's ``dos.Write`` /
``dos.Read`` on ``CONSOLE:`` go through the real termios/``isatty`` path and
the assertions read the pty master. ``TERM`` is pinned to ``dumb`` so the
translator uses the deterministic :class:`AnsiBackend`.

The master is drained by a helper thread for the whole run: the console
restores the tty with ``tcsetattr(TCSAFLUSH)`` at shutdown, which on macOS
blocks until the master has consumed the output the console wrote.
"""

import os
import select
import sys
import threading

import pytest

MODE_OLDFILE = 1005
MODE_NEWFILE = 1006


def _open_pty(rows, cols):
    """open a pty pair with a fixed size and no output post-processing"""
    import fcntl
    import struct
    import termios

    master, slave = os.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
    # no ONLCR: the bytes the console writes arrive verbatim on the master
    attrs = termios.tcgetattr(slave)
    attrs[1] &= ~termios.OPOST
    termios.tcsetattr(slave, termios.TCSANOW, attrs)
    return master, slave


def _set_winsize(fd, rows, cols):
    import fcntl
    import struct
    import termios

    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


class _MasterReader:
    """drain the pty master in the background so the slave never blocks"""

    def __init__(self, fd):
        self.fd = fd
        self.data = bytearray()
        self._stop = False
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        while not self._stop:
            r, _, _ = select.select([self.fd], [], [], 0.05)
            if not r:
                continue
            try:
                chunk = os.read(self.fd, 4096)
            except OSError:
                break
            if not chunk:
                break
            self.data += chunk

    def stop(self):
        self._stop = True
        self._thread.join(timeout=1.0)
        # pick up anything that arrived between the last poll and the stop
        while True:
            r, _, _ = select.select([self.fd], [], [], 0)
            if not r:
                break
            chunk = os.read(self.fd, 4096)
            if not chunk:
                break
            self.data += chunk
        return bytes(self.data)


class _PtySide:
    """a minimal ``sys.stdin``/``sys.stdout`` stand-in over a pty slave"""

    def __init__(self, fobj, encoding="ascii"):
        self.buffer = fobj
        self.encoding = encoding

    def isatty(self):
        return self.buffer.isatty()

    def fileno(self):
        return self.buffer.fileno()

    def write(self, data):
        if isinstance(data, str):
            data = data.encode(self.encoding or "ascii", "replace")
        return self.buffer.write(data)

    def flush(self):
        self.buffer.flush()


def _use_pty(monkeypatch, master, slave_f):
    """make the console's host streams the pty slave"""
    monkeypatch.setenv("TERM", "dumb")
    monkeypatch.setattr(sys, "stdin", _PtySide(slave_f))
    monkeypatch.setattr(sys, "stdout", _PtySide(slave_f))


def _skip_without_pty():
    if not hasattr(os, "openpty"):
        pytest.skip("pty not supported on this platform")
    pytest.importorskip("termios")


def _write_to_console(ctx, dos, fh, data):
    buf = ctx.alloc.alloc_memory(len(data))
    ctx.mem.w_block(buf.addr, data)
    written = dos.Write(fh, buf.addr, len(data))
    ctx.alloc.free_memory(buf)
    return written


def pytask_console_esc_output_test(vamos_task, monkeypatch):
    _skip_without_pty()
    master, slave = _open_pty(24, 80)
    slave_f = os.fdopen(slave, "rb+", buffering=0)
    reader = _MasterReader(master)
    try:
        _use_pty(monkeypatch, master, slave_f)

        def proc(ctx, task):
            dos = ctx.proxies.get_dos_lib_proxy()
            name = ctx.alloc.alloc_cstr("CONSOLE:")
            fh = dos.Open(name.addr, MODE_NEWFILE)
            assert fh != 0
            # cup + reset + text + cursor hide (the space-intermediate form)
            data = b"\x9b1;4H\x9b0mHi\x9b0 p"
            assert _write_to_console(ctx, dos, fh, data) == len(data)
            dos.Close(fh)
            ctx.alloc.free_cstr(name)
            return 0

        assert vamos_task.run([proc], process=True) == [0]
        out = reader.stop()
    finally:
        slave_f.close()
        os.close(master)
    # the Amiga sequences arrive as their host (ANSI) equivalents
    assert b"\x1b[1;4H" in out
    assert b"\x1b[?25l" in out
    assert b"Hi" in out


def pytask_console_esc_report_test(vamos_task, monkeypatch):
    _skip_without_pty()
    master, slave = _open_pty(24, 80)
    slave_f = os.fdopen(slave, "rb+", buffering=0)
    reader = _MasterReader(master)
    reports = []
    try:
        _use_pty(monkeypatch, master, slave_f)

        def proc(ctx, task):
            dos = ctx.proxies.get_dos_lib_proxy()
            out_name = ctx.alloc.alloc_cstr("CONSOLE:")
            in_name = ctx.alloc.alloc_cstr("CONSOLE:")
            fh_out = dos.Open(out_name.addr, MODE_NEWFILE)
            fh_in = dos.Open(in_name.addr, MODE_OLDFILE)
            assert fh_out != 0 and fh_in != 0
            buf = ctx.alloc.alloc_memory(64)
            # window status request -> window bounds report
            _write_to_console(ctx, dos, fh_out, b"\x9b0 q")
            n = dos.Read(fh_in, buf.addr, 64)
            reports.append(bytes(ctx.mem.r_block(buf.addr, n)))
            # move the cursor, then a device status report -> cursor position
            _write_to_console(ctx, dos, fh_out, b"\x9b5;10H")
            _write_to_console(ctx, dos, fh_out, b"\x9b6n")
            n = dos.Read(fh_in, buf.addr, 64)
            reports.append(bytes(ctx.mem.r_block(buf.addr, n)))
            ctx.alloc.free_memory(buf)
            dos.Close(fh_in)
            dos.Close(fh_out)
            ctx.alloc.free_cstr(out_name)
            ctx.alloc.free_cstr(in_name)
            return 0

        assert vamos_task.run([proc], process=True) == [0]
    finally:
        reader.stop()
        slave_f.close()
        os.close(master)
    assert reports == [b"\x9b1;1;24;80 r", b"\x9b5;10R"]


def pytask_console_esc_live_resize_test(vamos_task, monkeypatch):
    _skip_without_pty()
    master, slave = _open_pty(24, 80)
    slave_f = os.fdopen(slave, "rb+", buffering=0)
    reader = _MasterReader(master)
    reports = []
    try:
        _use_pty(monkeypatch, master, slave_f)

        def proc(ctx, task):
            dos = ctx.proxies.get_dos_lib_proxy()
            out_name = ctx.alloc.alloc_cstr("CONSOLE:")
            in_name = ctx.alloc.alloc_cstr("CONSOLE:")
            fh_out = dos.Open(out_name.addr, MODE_NEWFILE)
            fh_in = dos.Open(in_name.addr, MODE_OLDFILE)
            buf = ctx.alloc.alloc_memory(64)

            def bounds():
                _write_to_console(ctx, dos, fh_out, b"\x9b0 q")
                n = dos.Read(fh_in, buf.addr, 64)
                return bytes(ctx.mem.r_block(buf.addr, n))

            reports.append(bounds())
            # resize the pty from inside the guest, then ask again: the report
            # must follow the live size
            _set_winsize(sys.stdout.buffer.fileno(), 40, 120)
            reports.append(bounds())

            ctx.alloc.free_memory(buf)
            dos.Close(fh_in)
            dos.Close(fh_out)
            ctx.alloc.free_cstr(out_name)
            ctx.alloc.free_cstr(in_name)
            return 0

        assert vamos_task.run([proc], process=True) == [0]
    finally:
        reader.stop()
        slave_f.close()
        os.close(master)
    assert reports == [b"\x9b1;1;24;80 r", b"\x9b1;1;40;120 r"]


def pytask_console_esc_input_test(vamos_task, monkeypatch):
    _skip_without_pty()
    master, slave = _open_pty(24, 80)
    slave_f = os.fdopen(slave, "rb+", buffering=0)
    reader = _MasterReader(master)
    seen = []
    try:
        _use_pty(monkeypatch, master, slave_f)
        # the host sends Home before the guest reads
        os.write(master, b"\x1b[H")

        def proc(ctx, task):
            dos = ctx.proxies.get_dos_lib_proxy()
            name = ctx.alloc.alloc_cstr("CONSOLE:")
            fh = dos.Open(name.addr, MODE_OLDFILE)
            assert fh != 0
            buf = ctx.alloc.alloc_memory(16)
            n = dos.Read(fh, buf.addr, 16)
            seen.append(bytes(ctx.mem.r_block(buf.addr, n)))
            ctx.alloc.free_memory(buf)
            dos.Close(fh)
            ctx.alloc.free_cstr(name)
            return 0

        # --raw-console keeps the tty raw without the line editor in front
        assert vamos_task.run([proc], process=True, args=["--raw-console"]) == [0]
    finally:
        reader.stop()
        slave_f.close()
        os.close(master)
    assert seen == [b"\x9b44~"]


def pytask_console_fullscreen_test(vamos_task, monkeypatch):
    _skip_without_pty()
    import amitools.vamos.console.fullscreen as fs

    pytest.importorskip("curses")
    master, slave = _open_pty(24, 80)
    slave_f = os.fdopen(slave, "rb+", buffering=0)
    reader = _MasterReader(master)
    try:
        _use_pty(monkeypatch, master, slave_f)

        class _Display:
            """stand-in for CursesDisplay: dump the screen to the host pty"""

            def paint(self, screen):
                rows = [
                    "".join(cell[0] for cell in screen.buf[r]).rstrip()
                    for r in range(screen.rows)
                ]
                sys.stdout.write("\n".join(rows))
                sys.stdout.flush()

            def close(self):
                pass

        monkeypatch.setattr(fs, "CursesDisplay", _Display)

        def proc(ctx, task):
            dos = ctx.proxies.get_dos_lib_proxy()
            name = ctx.alloc.alloc_cstr("CONSOLE:")
            fh = dos.Open(name.addr, MODE_NEWFILE)
            assert fh != 0
            # cup to row 1 column 4, reset, then text with a newline: the LF
            # must return to column 0 (line feed mode is on by default)
            data = b"\x9b1;4H\x9b0mHi\nBye"
            assert _write_to_console(ctx, dos, fh, data) == len(data)
            dos.Close(fh)
            ctx.alloc.free_cstr(name)
            return 0

        # the full-screen console renders into its own screen
        assert vamos_task.run(
            [proc], process=True, args=["--console-backend", "full"]
        ) == [0]
        out = reader.stop()
    finally:
        slave_f.close()
        os.close(master)
    # the rendered screen reached the pty, but the raw cursor sequence did not:
    # the full backend never forwards host escape bytes
    assert b"   Hi" in out
    # the text after the newline is left-aligned on the next row
    assert b"   Hi\nBye" in out
    assert b"\x1b[1;4H" not in out
