"""The ``sdl`` console backend: the full-screen console in an SDL window.

This subpackage mirrors the curses ``full`` backend: it interprets the Amiga
console stream into the shared in-memory
:class:`~amitools.vamos.console.fullscreen.Screen` and repaints it -- here with
the bundled Topaz font in a resizable SDL window -- and it feeds SDL key events
back as Amiga console bytes.

* :class:`~amitools.vamos.console.sdl.display.SDLConsoleDisplay` paints the
  screen and owns the window/input; :func:`render_screen` is the pure pixel
  composition.
* :class:`~amitools.vamos.console.sdl.backend.SDLConsoleBackend` is the
  :class:`~amitools.vamos.console.backend.HostBackend`.
* :func:`~amitools.vamos.console.sdl.keymap.console_key` maps an SDL keysym onto
  the Amiga console input bytes.
"""

from .backend import SDLConsoleBackend, make_sdl_console_backend
from .display import (
    DEFAULT_ASPECT,
    DEFAULT_COLS,
    DEFAULT_ROWS,
    DEFAULT_SCALE,
    HOST_COLORS,
    SDLConsoleDisplay,
    parse_aspect,
    render_screen,
)
from .keymap import console_key

__all__ = [
    "DEFAULT_ASPECT",
    "DEFAULT_COLS",
    "DEFAULT_ROWS",
    "DEFAULT_SCALE",
    "HOST_COLORS",
    "SDLConsoleBackend",
    "SDLConsoleDisplay",
    "console_key",
    "make_sdl_console_backend",
    "parse_aspect",
    "render_screen",
]
