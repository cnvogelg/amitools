"""Tests for the SDL console backend (``console/sdl``).

The pixel composition (:func:`render_screen`) and the key mapping
(:func:`console_key`) are pure and are checked directly. The window painter is
driven with a fake :class:`SDLDisplay` and a fake ``sdl2`` event queue, and the
backend is wired into a :class:`ConsoleStream` end to end.
"""

import sys
from types import SimpleNamespace

import pytest

from amitools.vamos.console.backend import BackendError, get_host_backend
from amitools.vamos.console.fullscreen import FullScreenBackend, Screen
from amitools.vamos.console.sdl.backend import SDLConsoleBackend
from amitools.vamos.console.sdl.display import (
    HOST_COLORS,
    SDLConsoleDisplay,
    render_screen,
)
from amitools.vamos.console.sdl.keymap import console_key
from amitools.vamos.lib.graphics_font import load_topaz_font

sdl2 = pytest.importorskip("sdl2")


# ----- key mapping -----


def _keysym(sym, mod=0):
    return SimpleNamespace(sym=sym, mod=mod, scancode=0)


def console_sdl_keymap_cursor_test():
    # the cursor keys are the Amiga console reports
    assert console_key(_keysym(sdl2.SDLK_UP)) == b"\x9bA"
    assert console_key(_keysym(sdl2.SDLK_DOWN)) == b"\x9bB"
    assert console_key(_keysym(sdl2.SDLK_RIGHT)) == b"\x9bC"
    assert console_key(_keysym(sdl2.SDLK_LEFT)) == b"\x9bD"
    # the shifted cursor keys have their own reports
    assert console_key(_keysym(sdl2.SDLK_UP, sdl2.KMOD_LSHIFT)) == b"\x9bT"
    assert console_key(_keysym(sdl2.SDLK_DOWN, sdl2.KMOD_LSHIFT)) == b"\x9bS"
    assert console_key(_keysym(sdl2.SDLK_LEFT, sdl2.KMOD_LSHIFT)) == b"\x9b A"
    assert console_key(_keysym(sdl2.SDLK_RIGHT, sdl2.KMOD_LSHIFT)) == b"\x9b @"


def console_sdl_keymap_named_test():
    assert console_key(_keysym(sdl2.SDLK_HOME)) == b"\x9b44~"
    assert console_key(_keysym(sdl2.SDLK_END)) == b"\x9b45~"
    assert console_key(_keysym(sdl2.SDLK_HOME, sdl2.KMOD_LSHIFT)) == b"\x9b54~"
    assert console_key(_keysym(sdl2.SDLK_INSERT)) == b"\x9b40~"
    assert console_key(_keysym(sdl2.SDLK_PAGEUP)) == b"\x9b41~"
    assert console_key(_keysym(sdl2.SDLK_PAGEDOWN)) == b"\x9b42~"
    assert console_key(_keysym(sdl2.SDLK_DELETE)) == b"\x7f"


def console_sdl_keymap_function_test():
    assert console_key(_keysym(sdl2.SDLK_F1)) == b"\x9b0~"
    assert console_key(_keysym(sdl2.SDLK_F10)) == b"\x9b9~"
    assert console_key(_keysym(sdl2.SDLK_F11)) == b"\x9b20~"
    assert console_key(_keysym(sdl2.SDLK_F12)) == b"\x9b21~"


def console_sdl_keymap_control_test():
    assert console_key(_keysym(sdl2.SDLK_RETURN)) == b"\r"
    assert console_key(_keysym(sdl2.SDLK_KP_ENTER)) == b"\r"
    assert console_key(_keysym(sdl2.SDLK_TAB)) == b"\t"
    assert console_key(_keysym(sdl2.SDLK_TAB, sdl2.KMOD_LSHIFT)) == b"\x9bZ"
    assert console_key(_keysym(sdl2.SDLK_BACKSPACE)) == b"\x08"
    # Escape is not part of the console input
    assert console_key(_keysym(sdl2.SDLK_ESCAPE)) is None


def console_sdl_keymap_chars_test():
    assert console_key(_keysym(ord("a"))) == b"a"
    assert console_key(_keysym(ord("a"), sdl2.KMOD_LSHIFT)) == b"A"
    assert console_key(_keysym(ord("1"), sdl2.KMOD_LSHIFT)) == b"!"
    # Ctrl+letter is the control byte
    assert console_key(_keysym(ord("c"), sdl2.KMOD_LCTRL)) == b"\x03"
    assert console_key(_keysym(ord("d"), sdl2.KMOD_LCTRL)) == b"\x04"
    # a Latin-1 character passes through
    assert console_key(_keysym(0xE9)) == b"\xe9"
    # a non-Latin-1 character cannot be represented
    assert console_key(_keysym(0x20AC)) is None


def console_sdl_keymap_keypad_test():
    assert console_key(_keysym(sdl2.SDLK_KP_7)) == b"7"
    assert console_key(_keysym(sdl2.SDLK_KP_PERIOD)) == b"."
    assert console_key(_keysym(sdl2.SDLK_KP_PLUS)) == b"+"
    assert console_key(_keysym(sdl2.SDLK_KP_DIVIDE)) == b"/"


def console_sdl_keymap_modifier_test():
    # a modifier on its own produces no input
    assert console_key(_keysym(sdl2.SDLK_LSHIFT)) is None
    assert console_key(_keysym(sdl2.SDLK_LCTRL)) is None


# ----- pixel composition -----


def _px(data, width, x, y):
    off = (y * width + x) * 4
    return tuple(data[off : off + 4])


def console_sdl_render_background_test():
    s = Screen(2, 3)
    s.cursor_visible = False
    font = load_topaz_font()
    data = render_screen(s, font)
    width = s.cols * font.width
    # an empty cell is the default background (black), fully opaque
    assert _px(data, width, 0, 0) == (0, 0, 0, 255)
    assert len(data) == width * (s.rows * font.height) * 4


def console_sdl_render_colour_test():
    s = Screen(1, 1)
    s.set_foreground(7)  # light grey
    s.set_background(1)  # red
    s.put_char(ord("M"))
    font = load_topaz_font()
    data = render_screen(s, font)
    width = font.width
    # the cell background is the red host colour
    assert _px(data, width, 0, 0) == (*HOST_COLORS[1], 255)
    # the glyph drew at least one light grey pixel somewhere in the cell
    grey = (*HOST_COLORS[7], 255)
    assert any(
        _px(data, width, x, y) == grey
        for y in range(font.height)
        for x in range(font.width)
    )


def console_sdl_render_reverse_test():
    s = Screen(1, 1)
    s.cursor_visible = False
    s.set_foreground(2)  # green
    s.set_background(1)  # red
    s.sgr_attr(7)  # reverse
    s.put_char(ord(" "))
    font = load_topaz_font()
    data = render_screen(s, font)
    # reverse swaps the colours: the (blank) cell is now the foreground green
    assert _px(data, font.width, 0, 0) == (*HOST_COLORS[2], 255)


def console_sdl_render_invisible_test():
    s = Screen(1, 1)
    s.cursor_visible = False
    s.set_foreground(2)
    s.set_background(1)
    s.sgr_attr(8)  # invisible: the glyph is drawn in the background colour
    s.put_char(ord("M"))
    font = load_topaz_font()
    data = render_screen(s, font)
    red = (*HOST_COLORS[1], 255)
    assert all(
        _px(data, font.width, x, y) == red
        for y in range(font.height)
        for x in range(font.width)
    )


def console_sdl_render_underline_test():
    s = Screen(1, 1)
    s.cursor_visible = False
    s.set_foreground(2)
    s.sgr_attr(4)  # underline
    s.put_char(ord(" "))
    font = load_topaz_font()
    data = render_screen(s, font)
    green = (*HOST_COLORS[2], 255)
    # the bottom row of the cell is underlined
    assert _px(data, font.width, 0, font.height - 1) == green


def console_sdl_render_cursor_test():
    s = Screen(1, 1)
    s.set_foreground(2)
    s.set_background(0)
    s.put_char(ord(" "))
    s.move(0, 0)
    font = load_topaz_font()
    data = render_screen(s, font)
    # a visible cursor inverts the cursor cell: the block is the foreground
    assert _px(data, font.width, 0, 0) == (*HOST_COLORS[2], 255)
    s.cursor_visible = False
    data = render_screen(s, font)
    assert _px(data, font.width, 0, 0) == (*HOST_COLORS[0], 255)


def console_sdl_render_cells_test():
    # a row of cells with different attributes is composed per cell, so the
    # cached/row-assembled buffer keeps each cell's own colours
    s = Screen(1, 3)
    s.cursor_visible = False
    # cell 0: green on red
    s.move(0, 0)
    s.set_foreground(2)
    s.set_background(1)
    s.put_char(ord(" "))
    # cell 1: the default colours
    s.move(0, 1)
    s.set_foreground(None)
    s.set_background(None)
    s.put_char(ord(" "))
    # cell 2: reverse (the default colours swapped)
    s.move(0, 2)
    s.sgr_attr(7)
    s.put_char(ord(" "))
    font = load_topaz_font()
    data = render_screen(s, font)
    width = s.cols * font.width
    assert _px(data, width, 0, 0) == (*HOST_COLORS[1], 255)
    assert _px(data, width, font.width, 0) == (*HOST_COLORS[0], 255)
    assert _px(data, width, 2 * font.width, 0) == (*HOST_COLORS[7], 255)


# ----- SDLConsoleDisplay (fake SDL) -----


class _FakeWindow:
    def __init__(self, wid, title, width, height, resizable):
        self.id = wid
        self.title = title
        self.width = width
        self.height = height
        self.resizable = resizable


class _FakeFrame:
    def __init__(self, width, height):
        self.width = width
        self.height = height
        self.rgba = None
        self.presented = 0
        self.present_scale = None
        self.closed = 0

    def close(self):
        self.closed += 1

    def present(self, scale=(1, 1)):
        self.presented += 1
        self.present_scale = scale


class _FakeSDLDisplay:
    def __init__(self):
        self.opened = 0
        self.closed = 0
        self.windows = {}
        self.frames = []
        self.snaps = []
        self.next_id = 1

    def open(self):
        self.opened += 1
        return True

    def create_window(self, title, width, height, resizable=False):
        window = _FakeWindow(self.next_id, title, width, height, resizable)
        self.next_id += 1
        self.windows[window.id] = window
        return window

    def create_frame(self, window, width, height):
        frame = _FakeFrame(width, height)
        self.frames.append(frame)
        return frame

    def resize_window(self, window, width, height):
        self.snaps.append((width, height))
        window.width = width
        window.height = height

    def close_window(self, window):
        self.windows.pop(window.id, None)
        self.closed += 1

    def close(self):
        self.closed += 1


class _EventQueue:
    """a fake ``sdl2`` module whose poll returns the queued events"""

    def __init__(self, monkeypatch, events=()):
        self.events = list(events)
        self.module = SimpleNamespace(
            SDL_Event=SimpleNamespace,
            SDL_QUIT=0x100,
            SDL_WINDOWEVENT=0x200,
            SDL_WINDOWEVENT_CLOSE=14,
            SDL_WINDOWEVENT_RESIZED=5,
            SDL_KEYDOWN=0x300,
        )
        # the key constants come from the real module
        for name in dir(sdl2):
            if name.startswith(("SDLK_", "KMOD_", "SDL_SCANCODE_")):
                setattr(self.module, name, getattr(sdl2, name))
        self.module.SDL_PollEvent = self._poll
        self.module.SDL_WaitEventTimeout = self._wait
        monkeypatch.setitem(sys.modules, "sdl2", self.module)

    def _poll(self, event):
        if not self.events:
            return 0
        src = self.events.pop(0)
        event.type = src.type
        event.window = getattr(src, "window", None)
        event.key = getattr(src, "key", None)
        return 1

    def _wait(self, event, timeout):
        return self._poll(event)


def _resize_event(width, height):
    return SimpleNamespace(
        type=0x200,
        window=SimpleNamespace(event=5, data1=width, data2=height),
    )


def _key_event(sym, mod=0):
    keysym = SimpleNamespace(sym=sym, mod=mod, scancode=0)
    return SimpleNamespace(type=0x300, key=SimpleNamespace(keysym=keysym))


def _close_event():
    return SimpleNamespace(
        type=0x200, window=SimpleNamespace(event=14, data1=0, data2=0)
    )


def console_sdl_display_window_test(monkeypatch):
    _EventQueue(monkeypatch)
    sdl = _FakeSDLDisplay()
    screen = Screen(4, 10)
    # a neutral presentation keeps the window at the font resolution
    disp = SDLConsoleDisplay(screen, display=sdl, scale=1, aspect="square")
    disp.paint(screen)
    assert sdl.opened == 1
    window = sdl.windows[1]
    assert window.resizable is True
    # the window fits the cell grid (Topaz is 8x8, scale 1)
    assert (window.width, window.height) == (80, 32)
    # the frame carries the rendered pixels and was presented once
    frame = sdl.frames[-1]
    assert len(frame.rgba) == 80 * 32 * 4
    assert frame.presented == 1
    assert frame.present_scale == (1.0, 1.0)


def console_sdl_display_scale_test(monkeypatch):
    # the default presentation is scale 2 with a 4:3 pixel aspect: a cell is
    # 16x12 px and an 80x50 console fills a 1280x600 window
    _EventQueue(monkeypatch)
    sdl = _FakeSDLDisplay()
    screen = Screen(50, 80)
    disp = SDLConsoleDisplay(screen, display=sdl)
    assert disp.cell == (16, 12)
    disp.paint(screen)
    window = sdl.windows[1]
    assert (window.width, window.height) == (1280, 600)
    # the frame stays at the font resolution and is upscaled on presentation
    frame = sdl.frames[-1]
    assert (frame.width, frame.height) == (640, 400)
    assert len(frame.rgba) == 640 * 400 * 4
    assert frame.present_scale == (2.0, 1.5)


def console_sdl_display_square_scale_test(monkeypatch):
    _EventQueue(monkeypatch)
    sdl = _FakeSDLDisplay()
    screen = Screen(25, 80)
    disp = SDLConsoleDisplay(screen, display=sdl, scale=2, aspect="square")
    assert disp.cell == (16, 16)
    disp.paint(screen)
    assert (sdl.windows[1].width, sdl.windows[1].height) == (1280, 400)


def console_sdl_display_resize_test(monkeypatch):
    events = _EventQueue(monkeypatch, [_resize_event(160, 64)])
    sdl = _FakeSDLDisplay()
    screen = Screen(4, 10)
    disp = SDLConsoleDisplay(screen, display=sdl, scale=1, aspect="square")
    disp.paint(screen)
    # the console grew to the new window size (160x64 -> 20x8 cells)
    assert (screen.rows, screen.cols) == (8, 20)
    # a new frame was created at the font resolution
    assert (sdl.frames[-1].width, sdl.frames[-1].height) == (160, 64)
    assert sdl.frames[-1].presented == 1
    # shrinking works too
    events.events.append(_resize_event(40, 16))
    disp.paint(screen)
    assert (screen.rows, screen.cols) == (2, 5)


def console_sdl_display_resize_snap_test(monkeypatch):
    # a resize that is not a whole number of cells only changes the console in
    # whole columns/rows and the window is snapped to the exact cell multiple
    events = _EventQueue(monkeypatch, [_resize_event(150, 70)])
    sdl = _FakeSDLDisplay()
    screen = Screen(4, 10)
    disp = SDLConsoleDisplay(screen, display=sdl, scale=1, aspect="square")
    disp.paint(screen)
    # 150x70 with 8x8 cells -> 18x8 cells, window snapped to 144x64
    assert (screen.rows, screen.cols) == (8, 18)
    assert sdl.snaps[-1] == (144, 64)
    assert (sdl.windows[1].width, sdl.windows[1].height) == (144, 64)
    # an exact multiple needs no snap
    events.events.append(_resize_event(80, 80))
    disp.paint(screen)
    assert (screen.rows, screen.cols) == (10, 10)
    assert sdl.snaps[-1] == (144, 64)


def console_sdl_parse_aspect_test():
    from amitools.vamos.console.sdl.display import parse_aspect

    assert parse_aspect("square") == (1.0, 1.0)
    assert parse_aspect(None) == (1.0, 1.0)
    assert parse_aspect("4:3") == (1.0, 0.75)
    # a taller ratio keeps the height and shrinks the width
    assert parse_aspect("3:4") == (0.75, 1.0)
    assert parse_aspect((1.0, 0.75)) == (1.0, 0.75)
    # an unrecognised value falls back to square
    assert parse_aspect("bogus") == (1.0, 1.0)
    assert parse_aspect("4:0") == (1.0, 1.0)


def console_sdl_display_key_test(monkeypatch):
    _EventQueue(
        monkeypatch,
        [_key_event(sdl2.SDLK_UP), _key_event(ord("a")), _key_event(sdl2.SDLK_F1)],
    )
    sdl = _FakeSDLDisplay()
    screen = Screen(4, 10)
    disp = SDLConsoleDisplay(screen, display=sdl)
    disp.paint(screen)
    assert bytes(disp.keys) == b"\x9bAa\x9b0~"
    assert disp.read(2) == b"\x9bA"
    assert disp.read(10) == b"a\x9b0~"
    # all queued keys are consumed
    assert bytes(disp.keys) == b""


def console_sdl_display_close_test(monkeypatch):
    _EventQueue(monkeypatch, [_close_event()])
    sdl = _FakeSDLDisplay()
    screen = Screen(4, 10)
    disp = SDLConsoleDisplay(screen, display=sdl)
    disp.paint(screen)
    assert disp.closed is True
    # a closed window reads as end-of-input
    assert disp.read(5) == b""
    disp.close()
    # close_window() and close() are both called
    assert sdl.closed == 2
    assert sdl.frames[-1].closed == 1


def console_sdl_display_wait_test(monkeypatch):
    _EventQueue(monkeypatch, [_key_event(ord("x"))])
    sdl = _FakeSDLDisplay()
    screen = Screen(4, 10)
    disp = SDLConsoleDisplay(screen, display=sdl)
    disp.open()
    assert disp.wait(0) is True
    assert disp.read(1) == b"x"


# ----- SDLConsoleBackend -----


class _RecordingDisplay:
    def __init__(self, keys=b""):
        self.painted = 0
        self.closed = 0
        self.keys = bytearray(keys)
        self.waited = []

    def paint(self, screen):
        self.painted += 1

    def read(self, size=-1):
        n = len(self.keys) if size is None or size <= 0 else min(size, len(self.keys))
        data = bytes(self.keys[:n])
        del self.keys[:n]
        return data

    def wait(self, timeout):
        self.waited.append(timeout)
        return bool(self.keys)

    def close(self):
        self.closed += 1


def console_sdl_backend_traits_test():
    backend = SDLConsoleBackend(display=_RecordingDisplay())
    assert backend.full_screen is True
    assert backend.is_tty_out() is True
    assert backend.is_tty_in() is False
    assert backend.is_interactive() is True
    # there is no host tty to put into raw mode
    assert backend.set_mode(0) is True
    assert backend.set_mode(1) is True


def console_sdl_backend_paint_test():
    display = _RecordingDisplay()
    backend = SDLConsoleBackend(display=display)
    backend.make_writer().feed(b"\x9b1;4HHi")
    backend.after_write()
    assert display.painted == 1
    assert "".join(cell[0] for cell in backend.screen.buf[0]).rstrip() == "   Hi"


def console_sdl_backend_input_test():
    display = _RecordingDisplay(b"hi\r")
    backend = SDLConsoleBackend(display=display)
    assert backend.read(2) == b"hi"
    assert backend.read1(4) == b"\r"
    backend.wait_for_char(1000)
    assert display.waited == [1000]


def console_sdl_backend_geometry_test():
    from amitools.vamos.console.geometry import ConsoleGeometry

    display = _RecordingDisplay()
    backend = SDLConsoleBackend(screen=Screen(24, 80), display=display)
    geometry = ConsoleGeometry(rows=24, cols=80)
    backend.make_writer(geometry=geometry)
    backend.screen.resize(10, 40)
    backend.after_write()
    assert (geometry.rows, geometry.cols) == (10, 40)


def console_sdl_backend_is_full_screen_test():
    backend = SDLConsoleBackend(display=_RecordingDisplay())
    assert isinstance(backend, FullScreenBackend)


def console_sdl_backend_default_size_test():
    from amitools.vamos.console.geometry import ConsoleGeometry

    # the SDL console starts at 80x50 cells and reports that size
    backend = SDLConsoleBackend(display=_RecordingDisplay())
    assert (backend.screen.rows, backend.screen.cols) == (50, 80)
    assert backend._scale == 2
    assert backend._aspect == (1.0, 0.75)
    geometry = ConsoleGeometry(rows=24, cols=80)
    backend.make_writer(geometry=geometry)
    assert (geometry.rows, geometry.cols) == (50, 80)


def console_sdl_backend_scale_aspect_test():
    backend = SDLConsoleBackend(scale=2, aspect="square")
    assert backend._scale == 2
    assert backend._aspect == (1.0, 1.0)
    # the display receives the scale/aspect and sizes a cell accordingly
    display = backend._ensure_display()
    assert display.cell == (16, 16)


def console_sdl_backend_explicit_screen_test():
    # an explicit screen overrides the 80x50 default
    backend = SDLConsoleBackend(screen=Screen(10, 40), display=_RecordingDisplay())
    assert (backend.screen.rows, backend.screen.cols) == (10, 40)


# ----- get_host_backend selection -----


def console_sdl_get_host_backend_test():
    backend = get_host_backend(backend="sdl")
    assert isinstance(backend, SDLConsoleBackend)
    assert backend.full_screen is True
    # the console window starts at 80x50 cells
    assert (backend.screen.rows, backend.screen.cols) == (50, 80)


def console_sdl_get_host_backend_options_test():
    # --console-scale / --console-aspect reach the sdl backend
    backend = get_host_backend(backend="sdl", console_scale=2, console_aspect="square")
    assert backend._scale == 2
    assert backend._aspect == (1.0, 1.0)


def console_sdl_get_host_backend_missing_test(monkeypatch):
    # without the sdl2 module a forced 'sdl' backend is unavailable
    monkeypatch.setitem(sys.modules, "sdl2", None)
    with pytest.raises(BackendError):
        get_host_backend(backend="sdl")


# ----- end to end through a ConsoleStream -----


def console_sdl_stream_write_read_test():
    from amitools.vamos.handler.console import ConsoleStream

    display = _RecordingDisplay(b"hi\r")
    backend = SDLConsoleBackend(screen=Screen(4, 10), display=display)
    stream = ConsoleStream(backend)
    try:
        # the full-screen console owns its screen: the editor is engaged at once
        assert stream.editor is not None
        # a write is rendered into the screen and repainted
        assert stream.write(b"\x9b1;4HHi") == len(b"\x9b1;4HHi")
        assert display.painted == 1
        assert "".join(cell[0] for cell in backend.screen.buf[0]).rstrip() == "   Hi"
        # the typed line is edited and returned on Return
        assert stream.read(5) == b"hi\n"
        # medium mode is supported (the 3.2 shell's SetMode(2) succeeds)
        assert stream.set_mode(2) is True
        assert stream.editor is not None and stream.editor.medium is True
    finally:
        stream.close()
