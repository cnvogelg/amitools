"""Windows console support for the ESC-code translator.

A Windows console does not understand ANSI by default. Windows 10+ runs the
same byte stream as a Unix terminal once the console handle has
``ENABLE_VIRTUAL_TERMINAL_PROCESSING`` (output) and
``ENABLE_VIRTUAL_TERMINAL_INPUT`` (input) set; :func:`enable_vt_output`,
:func:`enable_vt_input` and :func:`enable_console` do that through ``kernel32``
with ``ctypes`` (no pywin32 dependency). When VT cannot be enabled the caller
falls back to a colour-only mapping and then to
:class:`~amitools.vamos.console.backend.DumbBackend`.

Windows has no ``SIGWINCH``. ``os.get_terminal_size`` already reads the console
window size (``GetConsoleScreenBufferInfo``) and the geometry re-reads it on
every request, so a resize is picked up by polling. A reader that wants an
event instead can watch ``WINDOW_BUFFER_SIZE_EVENT`` records with
:func:`read_resize_event`.

Every function takes an optional ``kernel32`` object so the logic can be unit
tested without a Windows host.
"""

import ctypes
import os
import struct
import sys

IS_WINDOWS = sys.platform == "win32"

# GetStdHandle ids (winbase.h)
STD_INPUT_HANDLE = -10
STD_OUTPUT_HANDLE = -11

# console mode flags (wincon.h)
ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
ENABLE_VIRTUAL_TERMINAL_INPUT = 0x0200
DISABLE_NEWLINE_AUTO_RETURN = 0x0008

# input event type (wincon.h)
WINDOW_BUFFER_SIZE_EVENT = 0x0004

# the INPUT_RECORD is 20 bytes: a WORD EventType, two bytes of padding, then a
# union whose largest member (KEY_EVENT_RECORD) is 16 bytes. Only the
# WINDOW_BUFFER_SIZE_RECORD at the union's start is read here; the rest is
# padding so the buffer has the size ReadConsoleInputW expects.
_INPUT_RECORD_SIZE = 20

_kernel32 = None
_kernel32_loaded = False


def load_kernel32():
    """return the ``kernel32`` DLL, or None off Windows / when unloadable

    The result (including a failed load) is cached: the DLL is loaded once per
    process.
    """
    global _kernel32, _kernel32_loaded
    if _kernel32_loaded:
        return _kernel32
    _kernel32_loaded = True
    if not IS_WINDOWS:
        _kernel32 = None
        return None
    try:
        _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    except (OSError, AttributeError):
        _kernel32 = None
    return _kernel32


def get_std_handle(std_id, kernel32=None):
    """return a standard console handle, or None"""
    if kernel32 is None:
        kernel32 = load_kernel32()
    if kernel32 is None:
        return None
    try:
        return kernel32.GetStdHandle(std_id)
    except (OSError, ValueError, AttributeError):
        return None


def enable_vt_output(handle, kernel32=None):
    """enable VT output processing on a console ``handle``; return True on success

    Sets ``ENABLE_VIRTUAL_TERMINAL_PROCESSING`` and (so a bare ``LF`` moves down
    a line without also returning to column 1, matching the Amiga console)
    ``DISABLE_NEWLINE_AUTO_RETURN``. Older Windows 10 builds reject the latter,
    so it is retried without it.
    """
    if kernel32 is None:
        kernel32 = load_kernel32()
    if kernel32 is None:
        return False
    try:
        mode = ctypes.c_ulong()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        current = mode.value
        wanted = (
            current | ENABLE_VIRTUAL_TERMINAL_PROCESSING | DISABLE_NEWLINE_AUTO_RETURN
        )
        if wanted == current:
            return True
        if kernel32.SetConsoleMode(handle, wanted):
            return True
        fallback = current | ENABLE_VIRTUAL_TERMINAL_PROCESSING
        if fallback == current:
            return True
        return bool(kernel32.SetConsoleMode(handle, fallback))
    except (OSError, ValueError, AttributeError):
        return False


def enable_vt_input(handle, kernel32=None):
    """enable VT input on a console ``handle``; return True on success"""
    if kernel32 is None:
        kernel32 = load_kernel32()
    if kernel32 is None:
        return False
    try:
        mode = ctypes.c_ulong()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        wanted = mode.value | ENABLE_VIRTUAL_TERMINAL_INPUT
        if wanted == mode.value:
            return True
        return bool(kernel32.SetConsoleMode(handle, wanted))
    except (OSError, ValueError, AttributeError):
        return False


def enable_console(kernel32=None):
    """enable VT on the process standard handles; return True if output VT is on

    Input VT is best effort (a redirected stdin has no console handle).
    """
    if kernel32 is None:
        kernel32 = load_kernel32()
    if kernel32 is None:
        return False
    out = enable_vt_output(get_std_handle(STD_OUTPUT_HANDLE, kernel32), kernel32)
    enable_vt_input(get_std_handle(STD_INPUT_HANDLE, kernel32), kernel32)
    return out


def enable_fd(fd, kernel32=None):
    """enable VT output on the console behind a Python ``fd``; return True on success"""
    if not IS_WINDOWS:
        return False
    try:
        import msvcrt

        handle = msvcrt.get_osfhandle(fd)
    except (ImportError, OSError, ValueError):
        return False
    return enable_vt_output(handle, kernel32)


def read_resize_event(handle, kernel32=None):
    """consume a pending ``WINDOW_BUFFER_SIZE_EVENT``; return ``(rows, cols)``

    Peeks the console input queue first and only consumes a *leading* resize
    record, so a pending key or mouse event is left for the console reader.
    Returns None when there is no resize event (or on any failure).
    """
    if kernel32 is None:
        kernel32 = load_kernel32()
    if kernel32 is None:
        return None
    try:
        count = ctypes.c_ulong()
        if not kernel32.GetNumberOfConsoleInputEvents(handle, ctypes.byref(count)):
            return None
        if count.value == 0:
            return None
        record = ctypes.create_string_buffer(_INPUT_RECORD_SIZE)
        if not kernel32.PeekConsoleInputW(handle, record, 1, ctypes.byref(count)):
            return None
        event_type = struct.unpack_from("<H", record, 0)[0]
        if event_type != WINDOW_BUFFER_SIZE_EVENT:
            return None
        if not kernel32.ReadConsoleInputW(handle, record, 1, ctypes.byref(count)):
            return None
        cols, rows = struct.unpack_from("<hh", record, 4)
        return (rows, cols)
    except (OSError, ValueError, AttributeError):
        return None


def console_size(fd=None):
    """return the live ``(rows, cols)`` of the console behind ``fd``, or None"""
    try:
        if fd is None:
            fd = sys.stdout.fileno()
        size = os.get_terminal_size(fd)
    except (OSError, ValueError, AttributeError):
        return None
    return (size.lines, size.columns)
