"""Pytask test that runs ``vamos-test console`` through the guest on a pty.

``vamos-test console`` drives the console the way any Amiga program would:
``Write()`` on ``Output()`` and ``Read()`` on ``Input()``. Running it on a pty
therefore exercises the whole chain -- the command, the ``CONSOLE:`` handler,
the console.device engine and the host translator -- and the assertions read
the pty master, so they see the sequences that actually reach the terminal.

``TERM`` is pinned to ``dumb`` so the translator uses the deterministic
:class:`AnsiBackend`. The master is drained in the background for the whole run
(see ``pytask_console_esc``): the console restores the tty with
``tcsetattr(TCSAFLUSH)`` at shutdown, which on macOS blocks until the master has
consumed everything the console wrote.
"""

import importlib.util
import os

from amitools.vamos.command import get_command_dir

from pytask_console_esc import (
    MODE_NEWFILE,
    MODE_OLDFILE,
    _MasterReader,
    _open_pty,
    _skip_without_pty,
    _use_pty,
)


def _load_command():
    """load ``vamos-test.py`` by path (the file name has a hyphen)"""
    path = os.path.join(get_command_dir(), "vamos-test.py")
    spec = importlib.util.spec_from_file_location("vamos_test_cmd_pty", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run_command_on_console(ctx, arg_line):
    """point the process at a ``CONSOLE:`` pair and run the command

    This is what the shell does for a program it starts: it opens the console
    and stores the handles in the process. ``Output()`` / ``Input()`` then hand
    them to the command.
    """
    from amitools.vamos.cmdcore import CommandContext

    mod = _load_command()
    dos = ctx.proxies.get_dos_lib_proxy()
    out_name = ctx.alloc.alloc_cstr("CONSOLE:")
    in_name = ctx.alloc.alloc_cstr("CONSOLE:")
    fh_out = dos.Open(out_name.addr, MODE_NEWFILE)
    fh_in = dos.Open(in_name.addr, MODE_OLDFILE)
    assert fh_out != 0 and fh_in != 0
    proc = ctx.process.proc
    proc.pr_COS.aptr = fh_out << 2
    proc.pr_CIS.aptr = fh_in << 2
    try:
        cmd_ctx = CommandContext(ctx.machine, ctx.alloc, ctx.runner, dos_lib=dos)
        return mod.main(cmd_ctx, arg_line, "vamos-test")
    finally:
        proc.pr_COS.aptr = 0
        proc.pr_CIS.aptr = 0
        dos.Close(fh_in)
        dos.Close(fh_out)
        ctx.alloc.free_cstr(out_name)
        ctx.alloc.free_cstr(in_name)


def pytask_vamos_test_console_output_test(vamos_task, monkeypatch):
    """the command's console output reaches the terminal, translated to ANSI"""
    _skip_without_pty()
    master, slave = _open_pty(24, 80)
    slave_f = os.fdopen(slave, "rb+", buffering=0)
    reader = _MasterReader(master)
    try:
        _use_pty(monkeypatch, master, slave_f)

        def proc(ctx, task):
            return _run_command_on_console(ctx, "console --auto")

        assert vamos_task.run([proc], process=True) == [0]
        out = reader.stop()
    finally:
        slave_f.close()
        os.close(master)

    # the whole run completed
    assert b"console test complete." in out
    # every section heading arrived in bold: the Amiga CSI 0x9b was translated
    # to the host two-byte ESC [ introducer
    assert b"\x1b[1m== 1. Control characters" in out
    assert b"\x1b[1m== 11. Window resize" in out
    # the Amiga single-byte introducer never leaks to the host terminal
    assert b"\x9b" not in out


def pytask_vamos_test_console_reports_test(vamos_task, monkeypatch):
    """the device status reports round-trip through the pty-sized window"""
    _skip_without_pty()
    master, slave = _open_pty(24, 80)
    slave_f = os.fdopen(slave, "rb+", buffering=0)
    reader = _MasterReader(master)
    try:
        _use_pty(monkeypatch, master, slave_f)

        def proc(ctx, task):
            return _run_command_on_console(ctx, "console --auto")

        assert vamos_task.run([proc], process=True) == [0]
        out = reader.stop()
    finally:
        slave_f.close()
        os.close(master)

    # window status request -> window bounds report, decoded by the command
    assert b"-> window is 24 rows x 80 columns" in out
    # device status report -> cursor position report
    assert b"-> cursor at row 1, column 1" in out
    # a report that never arrives would say so
    assert b"(no report received)" not in out


def pytask_vamos_test_console_page_override_test(vamos_task, monkeypatch):
    """the page length override is visible in the window bounds report"""
    _skip_without_pty()
    master, slave = _open_pty(24, 80)
    slave_f = os.fdopen(slave, "rb+", buffering=0)
    reader = _MasterReader(master)
    try:
        _use_pty(monkeypatch, master, slave_f)

        def proc(ctx, task):
            return _run_command_on_console(ctx, "console --auto")

        assert vamos_task.run([proc], process=True) == [0]
        out = reader.stop()
    finally:
        slave_f.close()
        os.close(master)

    # after ``CSI 10 t`` the bounds report must follow the override
    assert b"-> window is 10 rows x 80 columns" in out
    # and after ``CSI 40 u`` the line length override shows up as well
    assert b"-> window is 24 rows x 40 columns" in out
