"""SDL window painter for the full-screen console.

The ``full`` (curses) backend and this SDL backend share the same in-memory
cell buffer (:class:`~amitools.vamos.console.fullscreen.Screen`) and the same
:class:`~amitools.vamos.console.fullscreen.FullScreenWriter`; only the painter
differs. This one draws the cells into an SDL texture with the bundled Topaz
bitmap font (the same strike the SDL graphics backend uses), presents it in a
*resizable* window and feeds SDL key events back as Amiga console bytes.

The window is sized from the console geometry and two presentation options,
like the graphics backend's ``--display-scale`` / ``--display-aspect``:

* ``scale`` (``--console-scale``) is the integer pixel replication factor
  (default 2);
* ``aspect`` (``--console-aspect``) is the pixel aspect, ``square`` or ``4:3``
  (the default). The ratio is normalised so the larger component is 1, i.e.
  ``4:3`` makes each cell 4 wide by 3 tall.

The window is always ``columns * font_x * scale * aspect_x`` by
``rows * font_y * scale * aspect_y`` pixels. The frame itself stays at the font
resolution (one byte per font pixel) and the SDL renderer upscales it, so no
glyph rescaling is needed. Resizing the window only changes the console in
whole columns/rows: the cell grid is recomputed, the screen is resized, the
window is snapped to an exact cell multiple and the new size is reported through
the shared geometry, so ``CSI 0 q`` and the wrap model follow the window.

The pixel composition (:func:`render_screen`) is pure Python and independent of
SDL, so it is exercised without a display; only the window, the frame and the
event loop touch :mod:`sdl2`.
"""

from ..fullscreen import FullScreenError
from ..fullscreen import Screen as _Screen  # noqa: F401  (re-exported for callers)
from .keymap import console_key

# how long a blocking read waits for an SDL event before checking again
BLOCK_MS = 20

# the console window presentation defaults: scale 2, a 4:3 pixel aspect and an
# initial 80x50 console (see --console-scale / --console-aspect)
DEFAULT_SCALE = 2
DEFAULT_ASPECT = (1.0, 0.75)  # "4:3"
DEFAULT_ROWS = 50
DEFAULT_COLS = 80


def parse_aspect(value):
    """parse an aspect option into a normalised ``(x, y)`` pixel-aspect pair.

    ``square`` (or ``None``) is ``(1, 1)``. A ratio like ``4:3`` is normalised so
    the larger component is 1, giving ``(1, 0.75)`` -- the cell is 4 wide by 3
    tall. A ``(x, y)`` pair passes through (normalised). Anything unrecognised
    falls back to square.
    """
    if value is None or value == "square":
        return (1.0, 1.0)
    if isinstance(value, (tuple, list)) and len(value) == 2:
        a, b = float(value[0]), float(value[1])
    else:
        parts = str(value).split(":")
        if len(parts) != 2:
            return (1.0, 1.0)
        try:
            a, b = float(parts[0]), float(parts[1])
        except ValueError:
            return (1.0, 1.0)
    if a <= 0 or b <= 0:
        return (1.0, 1.0)
    largest = max(a, b)
    return (a / largest, b / largest)


def _host_colors():
    """the 256 xterm host colours the console palette maps the registers onto.

    The :class:`~amitools.vamos.console.palette.Palette` turns an Amiga colour
    register into a host colour *index*; a terminal renders that index with its
    own 256-colour table. The SDL console renders the same indices, so it uses
    the standard xterm table (16 system colours, the 6x6x6 cube, the greys).
    """
    levels = (0, 95, 135, 175, 215, 255)
    colors = [
        (0, 0, 0),
        (205, 0, 0),
        (0, 205, 0),
        (205, 205, 0),
        (0, 0, 238),
        (205, 0, 205),
        (0, 205, 205),
        (229, 229, 229),
        (127, 127, 127),
        (255, 0, 0),
        (0, 255, 0),
        (255, 255, 0),
        (92, 92, 255),
        (255, 0, 255),
        (0, 255, 255),
        (255, 255, 255),
    ]
    for r in levels:
        for g in levels:
            for b in levels:
                colors.append((r, g, b))
    for i in range(24):
        v = 8 + i * 10
        colors.append((v, v, v))
    return tuple(colors)


HOST_COLORS = _host_colors()

# the host colours used for a cell with no explicit colour (``None``)
DEFAULT_FG = 7  # light grey
DEFAULT_BG = 0  # black

# SGR attribute bits (bit ``code`` set = attribute on), see ``Screen.sgr_attr``
_SGR_BOLD = 1
_SGR_DIM = 2
_SGR_UNDERLINE = 4
_SGR_REVERSE = 7
_SGR_INVISIBLE = 8
_SGR_STRIKE = 9


def _dim(rgb):
    return (rgb[0] // 2, rgb[1] // 2, rgb[2] // 2)


def _fill(buf, width, x0, y0, w, h, rgb):
    """fill a ``w`` x ``h`` pixel rectangle with an opaque RGB colour"""
    pixel = bytes((rgb[0], rgb[1], rgb[2], 255)) * w
    for y in range(y0, y0 + h):
        off = (y * width + x0) * 4
        buf[off : off + w * 4] = pixel


def _glyph(buf, width, x0, y0, char, rgb, font, dx=0):
    """blit one character of the Topaz strike in ``rgb`` at ``(x0, y0)``"""
    code = ord(char)
    locations = font.strike.locations
    index = code - 32 if 32 <= code <= 255 else len(locations) - 1
    loc = locations[index]
    bit0 = loc >> 16
    gw = loc & 0xFFFF
    data = font.strike.data
    modulo = font.strike.modulo
    height = font.height
    pixel = bytes((rgb[0], rgb[1], rgb[2], 255))
    for y in range(height):
        base = y * modulo
        off = ((y0 + y) * width + x0 + dx) * 4
        for x in range(gw):
            bit = bit0 + x
            if data[base + bit // 8] & (0x80 >> (bit & 7)):
                buf[off + x * 4 : off + x * 4 + 4] = pixel


def _hline(buf, width, x0, y0, w, rgb):
    pixel = bytes((rgb[0], rgb[1], rgb[2], 255)) * w
    off = (y0 * width + x0) * 4
    buf[off : off + w * 4] = pixel


def render_screen(
    screen, font, colors=HOST_COLORS, default_fg=DEFAULT_FG, default_bg=DEFAULT_BG
):
    """compose the console cells into an RGBA byte buffer.

    The buffer is at the *font* resolution (``screen.cols * font.width`` by
    ``screen.rows * font.height``); the SDL renderer upscales it by the window
    scale. ``colors`` is a 256-entry table of ``(r, g, b)`` for the host colour
    indices a cell carries (``None`` means the default foreground/background).
    The common SGR attributes are rendered: reverse, bold (faux), dim,
    underline, strike-through and invisible. Returns ``width * height * 4``
    bytes.

    Every distinct cell (its character, colours and attributes) is composed
    once into its ``ch`` pixel rows and cached, so a screen of repeated cells
    (the usual case: spaces, a filled editor, a log) is blitted row by row
    instead of being redrawn pixel by pixel.
    """
    cw, ch = font.width, font.height
    width = screen.cols * cw
    height = screen.rows * ch
    buf = bytearray(width * height * 4)
    fg_default = colors[default_fg] if default_fg is not None else (0, 0, 0)
    bg_default = colors[default_bg] if default_bg is not None else (0, 0, 0)
    # key (char, fg, bg, attr, cursor) -> the cell's ``ch`` pixel rows
    cache = {}

    def cell_rows(char, fg, bg, attr, cursor):
        key = (char, fg, bg, attr, cursor)
        rows = cache.get(key)
        if rows is None:
            fgrgb = colors[fg] if fg is not None else fg_default
            bgrgb = colors[bg] if bg is not None else bg_default
            if attr & (1 << _SGR_REVERSE) or cursor:
                fgrgb, bgrgb = bgrgb, fgrgb
            if attr & (1 << _SGR_DIM):
                fgrgb = _dim(fgrgb)
            if attr & (1 << _SGR_INVISIBLE):
                fgrgb = bgrgb
            cell = bytearray(cw * ch * 4)
            _fill(cell, cw, 0, 0, cw, ch, bgrgb)
            _glyph(cell, cw, 0, 0, char, fgrgb, font)
            if attr & (1 << _SGR_BOLD):
                _glyph(cell, cw, 0, 0, char, fgrgb, font, dx=1)
            if attr & (1 << _SGR_UNDERLINE):
                _hline(cell, cw, 0, ch - 1, cw, fgrgb)
            if attr & (1 << _SGR_STRIKE):
                _hline(cell, cw, 0, ch // 2, cw, fgrgb)
            rows = [bytes(cell[y * cw * 4 : (y + 1) * cw * 4]) for y in range(ch)]
            cache[key] = rows
        return rows

    if screen.cursor_visible:
        cursor_row = min(screen.row, screen.rows - 1)
        cursor_col = min(screen.col, screen.cols - 1)
    else:
        cursor_row = cursor_col = -1
    row_len = width * ch * 4
    for row in range(screen.rows):
        cells = screen.buf[row]
        segs = [
            cell_rows(
                cells[col][0],
                cells[col][1],
                cells[col][2],
                cells[col][3],
                row == cursor_row and col == cursor_col,
            )
            for col in range(screen.cols)
        ]
        # assemble the text row one pixel row at a time, then blit it whole
        buf[row * row_len : (row + 1) * row_len] = b"".join(
            b"".join(segs[col][y] for col in range(screen.cols)) for y in range(ch)
        )
    return bytes(buf)


class SDLConsoleDisplay:
    """paint a :class:`Screen` into a resizable SDL window.

    It owns the SDL window, the presentation frame and the buffered console
    input. :meth:`paint` renders the screen (and processes the queued SDL
    events first, so a resize or a key is handled on the same call);
    :meth:`read` blocks until a key has been mapped and returns the Amiga
    console bytes. The underlying :class:`~amitools.vamos.display.sdl.SDLDisplay`
    is created lazily so a screen can be driven in tests without a window.

    ``scale`` and ``aspect`` set the window size: one cell is
    ``font.width * scale * aspect_x`` by ``font.height * scale * aspect_y``
    pixels (see :func:`parse_aspect`). The frame is kept at the font resolution
    and upscaled by the renderer.
    """

    def __init__(
        self,
        screen,
        display=None,
        font=None,
        scale=DEFAULT_SCALE,
        aspect=DEFAULT_ASPECT,
        title="vamos console",
        colors=HOST_COLORS,
        default_fg=DEFAULT_FG,
        default_bg=DEFAULT_BG,
    ):
        self.screen = screen
        self.display = display
        if font is None:
            from ...lib.graphics_font import load_topaz_font

            font = load_topaz_font()
        self.font = font
        self.scale = max(1, int(scale))
        self.aspect = parse_aspect(aspect)
        # the per-cell presentation scale the renderer upscales by, and the
        # cell size in window pixels
        self.scale_x = self.scale * self.aspect[0]
        self.scale_y = self.scale * self.aspect[1]
        self.cell = (
            round(font.width * self.scale_x),
            round(font.height * self.scale_y),
        )
        self.title = title
        self.colors = colors
        self.default_fg = default_fg
        self.default_bg = default_bg
        # the Amiga console bytes the key events produced, waiting for a read
        self.keys = bytearray()
        self.window = None
        self.frame = None
        self.closed = False
        self._opened = False

    # ----- window / frame -----

    def open(self):
        """create the SDL window and the first frame (idempotent)"""
        if self._opened or self.closed:
            return
        display = self.display
        if display is None:
            from ...display.sdl import SDLDisplay

            display = SDLDisplay()
            self.display = display
        if not display.open():
            raise FullScreenError("cannot start the SDL console: SDL is not available")
        self._opened = True
        cw, ch = self.cell
        self._make_window(self.screen.cols * cw, self.screen.rows * ch)

    def _make_window(self, width, height):
        self.window = self.display.create_window(
            self.title, width, height, resizable=True
        )
        if self.window is None:
            raise FullScreenError("cannot create the SDL console window")
        self._make_frame()

    def _make_frame(self):
        # the frame is always at the font resolution; the renderer upscales it
        if self.frame is not None:
            self.frame.close()
        width = self.screen.cols * self.font.width
        height = self.screen.rows * self.font.height
        self.frame = self.display.create_frame(self.window, width, height)
        if self.frame is None:
            raise FullScreenError("cannot create the SDL console frame")

    def _apply_size(self, width, height):
        """fit the console to a new window pixel size (a resize event).

        The console only changes in whole columns/rows, so the window is snapped
        to an exact cell multiple: dragging the window changes the console one
        column or row at a time, never a fractional cell.
        """
        cw, ch = self.cell
        cols = max(1, width // cw)
        rows = max(1, height // ch)
        if (rows, cols) != (self.screen.rows, self.screen.cols):
            self.screen.resize(rows, cols)
            self._make_frame()
        snap = (cols * cw, rows * ch)
        if snap != (width, height):
            self.display.resize_window(self.window, snap[0], snap[1])

    # ----- events -----

    def poll(self, wait_ms=0):
        """process the queued SDL events; return True if a key is buffered"""
        import sdl2

        event = sdl2.SDL_Event()
        for n in range(64):
            if n == 0 and wait_ms:
                got = sdl2.SDL_WaitEventTimeout(event, wait_ms)
            else:
                got = sdl2.SDL_PollEvent(event)
            if not got:
                break
            self._handle(event)
        return bool(self.keys) or self.closed

    def _handle(self, event):
        import sdl2

        kind = event.type
        if kind == sdl2.SDL_QUIT:
            self.closed = True
        elif kind == sdl2.SDL_WINDOWEVENT:
            if event.window.event == sdl2.SDL_WINDOWEVENT_CLOSE:
                self.closed = True
            elif event.window.event == sdl2.SDL_WINDOWEVENT_RESIZED:
                self._apply_size(event.window.data1, event.window.data2)
        elif kind == sdl2.SDL_KEYDOWN:
            data = console_key(event.key.keysym)
            if data:
                self.keys += data

    # ----- rendering -----

    def paint(self, screen=None):
        if screen is not None:
            self.screen = screen
        self.open()
        self.poll(0)
        if self.closed or self.frame is None:
            return
        self.frame.rgba = render_screen(
            self.screen,
            self.font,
            self.colors,
            self.default_fg,
            self.default_bg,
        )
        self.frame.present((self.scale_x, self.scale_y))

    # ----- input -----

    def read(self, size=-1):
        """return up to ``size`` Amiga console bytes, blocking for a key.

        Returns ``b""`` once the window is closed, so the console's editor sees
        end-of-input and the reader stops instead of hanging.
        """
        if size is None or size <= 0:
            size = 1
        self.open()
        while not self.keys and not self.closed:
            self.poll(BLOCK_MS)
        if not self.keys:
            return b""
        n = min(size, len(self.keys))
        data = bytes(self.keys[:n])
        del self.keys[:n]
        return data

    def wait(self, timeout):
        """poll for a key (``WaitForChar``); ``timeout`` is in microseconds"""
        if self.keys:
            return True
        self.open()
        wait_ms = 0 if timeout is None or timeout <= 0 else max(1, timeout // 1000)
        self.poll(wait_ms)
        return bool(self.keys) or self.closed

    def close(self):
        if self.frame is not None:
            self.frame.close()
            self.frame = None
        if self.window is not None and self.display is not None:
            self.display.close_window(self.window)
            self.window = None
        if self.display is not None:
            self.display.close()
        self._opened = False
