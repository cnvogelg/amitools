"""Amiga Workbench colour palette mapped onto host terminal colours.

The Amiga ``console.device`` SGR selects the *character colour* (``CSI 30-37``),
the *cell colour* (``CSI 40-47``) or the *background colour* (``CSI >N m``) by
the screen's colour register index (0-7). A host terminal only has one
foreground and one background colour, so each Amiga register is mapped through a
palette table to a *host* colour index.

The default table approximates the classic Workbench palette (grey, black, white,
blue) rather than the host's own 8 ANSI colours, because they are not the same.
``[console] palette`` in ``vamosrc`` (or ``--console-palette``) overrides it with
a list of eight host colour indices.
"""

# host colour for the Amiga colour registers 0..7. The first four approximate
# the classic Workbench palette; 4..7 extend it with the remaining colours.
DEFAULT_PALETTE = (
    7,  # 0  Workbench grey  -> silver / light grey
    0,  # 1  black
    15,  # 2  white           -> bright white
    4,  # 3  Workbench blue
    9,  # 4  -> bright red
    10,  # 5  -> bright green
    14,  # 6  -> bright yellow
    13,  # 7  -> bright magenta
)

# the number of Amiga colour registers a console.device colour names
PALETTE_SIZE = len(DEFAULT_PALETTE)


class Palette:
    """map an Amiga colour register (0..7) to a host colour index (0..255)."""

    def __init__(self, colors=None):
        if colors is None:
            colors = DEFAULT_PALETTE
        colors = tuple(int(c) for c in colors)
        for c in colors:
            if not 0 <= c <= 255:
                raise ValueError("host colour out of range: %r" % (c,))
        self.colors = colors

    def lookup(self, register):
        """host colour for an Amiga colour register, or ``None`` if unknown"""
        if 0 <= register < len(self.colors):
            return self.colors[register]
        return None

    def __eq__(self, other):
        return isinstance(other, Palette) and self.colors == other.colors

    def __repr__(self):
        return "Palette(%r)" % (self.colors,)


def parse_palette(value):
    """parse a ``vamosrc`` palette: eight comma/space separated host colours.

    An empty value (or ``None``) yields the default palette. A ``Palette`` is
    returned unchanged so callers may pass either a string or an object.
    """
    if value is None:
        return Palette()
    if isinstance(value, Palette):
        return value
    text = str(value).strip()
    if not text:
        return Palette()
    parts = text.replace(",", " ").split()
    try:
        colors = [int(p) for p in parts]
    except ValueError:
        raise ValueError("invalid palette entry in %r" % (value,))
    if len(colors) != PALETTE_SIZE:
        raise ValueError(
            "palette needs %d colours, got %d" % (PALETTE_SIZE, len(colors))
        )
    return Palette(colors)
