"""Amiga console.device machinery shared by the CON: handler.

This package owns the host-tty side of the console: the console.device engine
(the buffer modes, the medium-mode line editor and the raw-key keymap), the host
backend it drives (:class:`HostBackend`, the whole host side: the stream(s), the
termios/raw mode and the byte capabilities) and the ESC/CSI translator that maps
the Amiga sequences onto a real host tty. The CON: handler drives the engine
through DOS packets; nothing here imports :mod:`amitools.vamos.handler`, so the
dependency is ``handler -> console``.

The ESC-code translator (mapping the Amiga console.device sequences onto a real
host tty) lives here too, in :mod:`amitools.vamos.console.esc`.
"""

from .backend import (
    AnsiBackend,
    BackendError,
    DumbBackend,
    HostBackend,
    TerminfoBackend,
    TerminfoError,
    get_host_backend,
    get_tty_state,
)
from .charset import (
    Latin1ToUtf8Converter,
    Utf8ToLatin1Converter,
    is_utf8,
)
from .device import (
    ConsoleUnit,
    ConsoleUnitConfig,
    ConsoleUnitOptions,
    make_console_break_handler,
)
from .esc import AMIGA_KEY_REPORTS, AmigaToHost, HostToAmiga
from .fullscreen import CursesDisplay, FullScreenBackend, FullScreenError, Screen
from .geometry import ConsoleGeometry, ReplyQueue
from .keymap import raw_key_convert
from .medium import MediumEditor
from .modes import SCREEN_MODE_COOKED, SCREEN_MODE_MEDIUM, SCREEN_MODE_RAW
from .palette import DEFAULT_PALETTE, Palette, parse_palette

__all__ = [
    "AMIGA_KEY_REPORTS",
    "DEFAULT_PALETTE",
    "SCREEN_MODE_COOKED",
    "SCREEN_MODE_MEDIUM",
    "SCREEN_MODE_RAW",
    "AmigaToHost",
    "AnsiBackend",
    "BackendError",
    "ConsoleGeometry",
    "ConsoleUnit",
    "ConsoleUnitConfig",
    "ConsoleUnitOptions",
    "CursesDisplay",
    "DumbBackend",
    "FullScreenBackend",
    "FullScreenError",
    "HostBackend",
    "HostToAmiga",
    "Latin1ToUtf8Converter",
    "MediumEditor",
    "Palette",
    "ReplyQueue",
    "Screen",
    "TerminfoBackend",
    "TerminfoError",
    "Utf8ToLatin1Converter",
    "get_host_backend",
    "get_tty_state",
    "is_utf8",
    "make_console_break_handler",
    "parse_palette",
    "raw_key_convert",
]
