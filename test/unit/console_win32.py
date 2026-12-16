"""Tests for the Windows console support (``amitools.vamos.console.win32``).

The module talks to ``kernel32`` through ``ctypes``; every entry point takes an
optional ``kernel32`` object so the logic can be exercised with a fake. The
fake implements the handful of console calls the module makes and records the
arguments, so the tests pin the flags that are set, the fallback when an older
Windows rejects ``DISABLE_NEWLINE_AUTO_RETURN`` and the ``WINDOW_BUFFER_SIZE_EVENT``
parsing.
"""

import ctypes
import os
import struct
import sys
import types

import pytest

from amitools.vamos.console import win32
from amitools.vamos.console.backend import (
    AnsiBackend,
    BackendError,
    DumbBackend,
    get_host_backend,
)

RESIZE = win32.WINDOW_BUFFER_SIZE_EVENT
KEY_EVENT = 0x0001
VT = win32.ENABLE_VIRTUAL_TERMINAL_PROCESSING
VT_IN = win32.ENABLE_VIRTUAL_TERMINAL_INPUT
NL = win32.DISABLE_NEWLINE_AUTO_RETURN


def _resize_record(cols, rows):
    buf = bytearray(win32._INPUT_RECORD_SIZE)
    struct.pack_into("<H", buf, 0, RESIZE)
    struct.pack_into("<hh", buf, 4, cols, rows)
    return bytes(buf)


def _key_record():
    buf = bytearray(win32._INPUT_RECORD_SIZE)
    struct.pack_into("<H", buf, 0, KEY_EVENT)
    return bytes(buf)


class FakeKernel32:
    """the slice of the console API the module uses, with call recording"""

    def __init__(
        self,
        mode=0,
        get_ok=True,
        set_ok=True,
        set_results=None,
        std_handles=None,
        std_error=False,
        events=None,
        peek_ok=True,
        read_ok=True,
    ):
        self.mode = mode
        self.get_ok = get_ok
        self.set_ok = set_ok
        self.set_results = list(set_results) if set_results else []
        self.std_handles = (
            std_handles
            if std_handles is not None
            else {
                win32.STD_INPUT_HANDLE: 101,
                win32.STD_OUTPUT_HANDLE: 201,
            }
        )
        self.std_error = std_error
        self.events = list(events) if events else []
        self.peek_ok = peek_ok
        self.read_ok = read_ok
        self.get_calls = 0
        self.set_calls = []
        self.std_calls = []
        self.peek_calls = 0
        self.read_calls = 0

    def GetConsoleMode(self, handle, mode_ptr):
        self.get_calls += 1
        if not self.get_ok:
            return 0
        mode_ptr._obj.value = self.mode
        return 1

    def SetConsoleMode(self, handle, mode):
        self.set_calls.append(mode)
        if self.set_results:
            return 1 if self.set_results.pop(0) else 0
        return 1 if self.set_ok else 0

    def GetStdHandle(self, std_id):
        self.std_calls.append(std_id)
        if self.std_error:
            raise OSError("no handle")
        return self.std_handles.get(std_id)

    def GetNumberOfConsoleInputEvents(self, handle, count_ptr):
        count_ptr._obj.value = len(self.events)
        return 1

    def PeekConsoleInputW(self, handle, record, n, count_ptr):
        self.peek_calls += 1
        if not self.peek_ok:
            return 0
        ctypes.memmove(record, self.events[0], len(self.events[0]))
        return 1

    def ReadConsoleInputW(self, handle, record, n, count_ptr):
        self.read_calls += 1
        if not self.read_ok:
            return 0
        data = self.events.pop(0)
        ctypes.memmove(record, data, len(data))
        return 1


def _forget_kernel32(monkeypatch):
    monkeypatch.setattr(win32, "_kernel32", None)
    monkeypatch.setattr(win32, "_kernel32_loaded", False)


def console_win32_load_off_windows_test(monkeypatch):
    monkeypatch.setattr(win32, "IS_WINDOWS", False)
    _forget_kernel32(monkeypatch)
    assert win32.load_kernel32() is None
    # the (failed) result is cached
    assert win32._kernel32_loaded is True


def console_win32_load_failure_test(monkeypatch):
    def _raise(*args, **kwargs):
        raise OSError("kernel32 missing")

    monkeypatch.setattr(win32, "IS_WINDOWS", True)
    monkeypatch.setattr(ctypes, "WinDLL", _raise, raising=False)
    _forget_kernel32(monkeypatch)
    assert win32.load_kernel32() is None


def console_win32_no_kernel32_test(monkeypatch):
    monkeypatch.setattr(win32, "IS_WINDOWS", False)
    _forget_kernel32(monkeypatch)
    assert win32.get_std_handle(win32.STD_OUTPUT_HANDLE) is None
    assert win32.enable_vt_output(1) is False
    assert win32.enable_vt_input(1) is False
    assert win32.enable_console() is False
    assert win32.read_resize_event(1) is None


def console_win32_get_std_handle_test():
    fake = FakeKernel32()
    assert win32.get_std_handle(win32.STD_OUTPUT_HANDLE, fake) == 201
    assert fake.std_calls == [win32.STD_OUTPUT_HANDLE]

    failing = FakeKernel32(std_error=True)
    assert win32.get_std_handle(win32.STD_INPUT_HANDLE, failing) is None


def console_win32_enable_vt_output_test():
    # both flags are set in one call
    fake = FakeKernel32(mode=0, set_ok=True)
    assert win32.enable_vt_output(1, fake) is True
    assert fake.set_calls == [VT | NL]

    # already enabled: nothing to do
    fake = FakeKernel32(mode=VT | NL)
    assert win32.enable_vt_output(1, fake) is True
    assert fake.set_calls == []


def console_win32_enable_vt_output_fallback_test():
    # an older Windows rejects DISABLE_NEWLINE_AUTO_RETURN; retry with VT only
    fake = FakeKernel32(mode=0, set_results=[False, True])
    assert win32.enable_vt_output(1, fake) is True
    assert fake.set_calls == [VT | NL, VT]

    # both attempts fail
    fake = FakeKernel32(mode=0, set_results=[False, False])
    assert win32.enable_vt_output(1, fake) is False

    # GetConsoleMode itself fails
    fake = FakeKernel32(get_ok=False)
    assert win32.enable_vt_output(1, fake) is False
    assert fake.set_calls == []


def console_win32_enable_vt_input_test():
    fake = FakeKernel32(mode=0, set_ok=True)
    assert win32.enable_vt_input(1, fake) is True
    assert fake.set_calls == [VT_IN]

    # already enabled
    fake = FakeKernel32(mode=VT_IN)
    assert win32.enable_vt_input(1, fake) is True
    assert fake.set_calls == []

    # failures
    assert win32.enable_vt_input(1, FakeKernel32(get_ok=False)) is False
    assert win32.enable_vt_input(1, FakeKernel32(set_ok=False)) is False


def console_win32_enable_console_test():
    fake = FakeKernel32(mode=0, set_ok=True)
    assert win32.enable_console(fake) is True
    # output first (its result is the return value), then input
    assert fake.std_calls == [win32.STD_OUTPUT_HANDLE, win32.STD_INPUT_HANDLE]
    assert fake.set_calls == [VT | NL, VT_IN]

    # input is best effort: a missing stdin handle does not fail the call
    fake = FakeKernel32(mode=0, std_handles={win32.STD_OUTPUT_HANDLE: 201})
    assert win32.enable_console(fake) is True

    # a failed output enable is reported
    fake = FakeKernel32(mode=0, set_ok=False)
    assert win32.enable_console(fake) is False


def console_win32_enable_fd_off_windows_test(monkeypatch):
    monkeypatch.setattr(win32, "IS_WINDOWS", False)
    assert win32.enable_fd(1) is False


def console_win32_enable_fd_windows_test(monkeypatch):
    fake_msvcrt = types.ModuleType("msvcrt")
    fake_msvcrt.get_osfhandle = lambda fd: 555
    monkeypatch.setitem(sys.modules, "msvcrt", fake_msvcrt)
    monkeypatch.setattr(win32, "IS_WINDOWS", True)

    fake = FakeKernel32(mode=0, set_ok=True)
    assert win32.enable_fd(1, fake) is True
    assert fake.set_calls == [VT | NL]


def console_win32_read_resize_event_test():
    fake = FakeKernel32(events=[_resize_record(120, 40)])
    assert win32.read_resize_event(1, fake) == (40, 120)
    assert fake.read_calls == 1
    # the record was consumed
    assert fake.events == []


def console_win32_read_resize_event_leaves_key_test():
    # a leading key event is left in the queue for the console reader
    fake = FakeKernel32(events=[_key_record()])
    assert win32.read_resize_event(1, fake) is None
    assert fake.peek_calls == 1
    assert fake.read_calls == 0
    assert len(fake.events) == 1


def console_win32_read_resize_event_empty_test():
    fake = FakeKernel32(events=[])
    assert win32.read_resize_event(1, fake) is None
    assert fake.peek_calls == 0


def console_win32_read_resize_event_failure_test():
    assert win32.read_resize_event(1, FakeKernel32(events=[], peek_ok=True)) is None
    # peek fails
    fake = FakeKernel32(events=[_resize_record(80, 24)], peek_ok=False)
    assert win32.read_resize_event(1, fake) is None
    # read fails (peek succeeded)
    fake = FakeKernel32(events=[_resize_record(80, 24)], read_ok=False)
    assert win32.read_resize_event(1, fake) is None
    assert fake.read_calls == 1


def console_win32_console_size_test(monkeypatch):
    monkeypatch.setattr(os, "get_terminal_size", lambda fd: os.terminal_size((120, 40)))
    assert win32.console_size(1) == (40, 120)

    def _fail(fd):
        raise OSError("not a tty")

    monkeypatch.setattr(os, "get_terminal_size", _fail)
    assert win32.console_size(1) is None


def console_win32_get_host_backend_windows_test(monkeypatch):
    monkeypatch.setattr(win32, "IS_WINDOWS", True)
    monkeypatch.setattr(win32, "enable_console", lambda: True)
    assert isinstance(get_host_backend(), AnsiBackend)
    monkeypatch.setattr(win32, "enable_console", lambda: False)
    assert isinstance(get_host_backend(), DumbBackend)


def console_win32_get_host_backend_term_test(monkeypatch):
    # the 'term' backend is VT processing on Windows; a forced backend that
    # cannot be provided fails instead of degrading
    monkeypatch.setattr(win32, "IS_WINDOWS", True)
    monkeypatch.setattr(win32, "enable_console", lambda: True)
    assert isinstance(get_host_backend(backend="term"), AnsiBackend)
    monkeypatch.setattr(win32, "enable_console", lambda: False)
    with pytest.raises(BackendError):
        get_host_backend(backend="term")
    # ansi and dumb never need VT
    assert isinstance(get_host_backend(backend="ansi"), AnsiBackend)
    assert isinstance(get_host_backend(backend="dumb"), DumbBackend)
