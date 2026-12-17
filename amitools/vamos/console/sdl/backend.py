"""The ``sdl`` console backend: the full-screen console in an SDL window.

It reuses everything of the ``full`` (curses) backend -- the same
:class:`~amitools.vamos.console.fullscreen.Screen`, the same
:class:`~amitools.vamos.console.fullscreen.FullScreenWriter` and the same
:class:`~amitools.vamos.console.fullscreen.FullScreenBackend` sequence handling
-- and swaps only the two host-facing ends:

* the *painter* is :class:`~amitools.vamos.console.sdl.display.SDLConsoleDisplay`
  (a resizable SDL window with the bundled Topaz font) instead of curses;
* the *input* is a queue of Amiga console bytes built from SDL key events
  instead of the host tty, so there is no host stream and no termios handling.

The backend reports ``is_tty_out()`` so the engine still builds the output
writer, and ``is_interactive()`` so the console owns its screen and input; it is
*not* a tty on either side, so no host charset conversion or termios is applied
and the raw Amiga bytes the key mapper produces reach the editor untouched.

The window starts at 80x50 cells and the presentation follows the shared
``--console-scale`` / ``--console-aspect`` options (see
:class:`~amitools.vamos.console.sdl.display.SDLConsoleDisplay`).
"""

from ..backend import AnsiBackend, BackendError
from ..fullscreen import FullScreenBackend, Screen
from .display import (
    DEFAULT_ASPECT,
    DEFAULT_COLS,
    DEFAULT_ROWS,
    DEFAULT_SCALE,
    parse_aspect,
)


class SDLConsoleBackend(FullScreenBackend):
    """host backend that renders into an SDL window and reads SDL key events."""

    full_screen = True

    def __init__(
        self,
        screen=None,
        display=None,
        base=None,
        font=None,
        scale=None,
        aspect=None,
        rows=None,
        cols=None,
        **kwargs,
    ):
        # the console starts at 80x50 cells unless the caller supplies a screen
        if screen is None:
            screen = Screen(rows or DEFAULT_ROWS, cols or DEFAULT_COLS)
        super().__init__(screen=screen, display=display, base=base, **kwargs)
        # the Topaz font for the window (None selects the bundled strike)
        self._font = font
        # the window presentation: the pixel replication factor and aspect
        self._scale = DEFAULT_SCALE if scale is None else max(1, int(scale))
        self._aspect = parse_aspect(DEFAULT_ASPECT if aspect is None else aspect)

    def _ensure_display(self):
        if self.display is None:
            from .display import SDLConsoleDisplay

            self.display = SDLConsoleDisplay(
                self.screen,
                font=self._font,
                scale=self._scale,
                aspect=self._aspect,
            )
        return self.display

    def make_writer(self, palette=None, reply=None, geometry=None):
        writer = super().make_writer(palette=palette, reply=reply, geometry=geometry)
        # the window size (and the initial 80x50) is authoritative for the
        # geometry, so a window status request reports what is drawn
        if geometry is not None:
            geometry.set_size(self.screen.rows, self.screen.cols)
        return writer

    def paint(self):
        display = self._ensure_display()
        display.paint(self.screen)
        # the window size (and any resize) is authoritative for the geometry,
        # so a window status request reports what is drawn
        if self.geometry is not None:
            self.geometry.set_size(self.screen.rows, self.screen.cols)

    # ----- input: SDL key events, not a host tty -----

    def is_tty_in(self):
        return False

    def is_tty_out(self):
        # the output writer is still built (and renders into the screen)
        return True

    def is_interactive(self):
        return True

    def read(self, size=-1):
        return self._ensure_display().read(size)

    def read1(self, size=-1):
        return self._ensure_display().read(size)

    def wait_for_char(self, timeout):
        return self._ensure_display().wait(timeout)

    def set_mode(self, mode):
        # there is no host tty to put into raw mode; the console's own editor
        # always owns the input
        return True


def make_sdl_console_backend(term=None, scale=None, aspect=None, **kwargs):
    """build the ``sdl`` backend; raise :class:`BackendError` when unavailable.

    The backend needs the :mod:`sdl2` module; without it the backend is not
    available. The host stream and termios arguments of the byte backends are
    dropped: the SDL window replaces the host terminal entirely. ``scale`` and
    ``aspect`` are the ``--console-scale`` / ``--console-aspect`` presentation
    options.
    """
    try:
        import sdl2  # noqa: F401
    except ImportError as e:
        raise BackendError(
            "console backend 'sdl' is not available: the sdl2 module is missing"
        ) from e
    kwargs.pop("in_obj", None)
    kwargs.pop("out_obj", None)
    kwargs.pop("tty_state", None)
    # the byte key map is unused (the input comes from SDL events); ANSI keeps
    # the backend free of a terminfo dependency
    return SDLConsoleBackend(
        scale=scale, aspect=aspect, base=AnsiBackend(), **kwargs
    )
