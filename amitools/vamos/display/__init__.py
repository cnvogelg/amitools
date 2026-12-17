"""RTG-style host display boundary; importing it never imports SDL."""

from dataclasses import dataclass


@dataclass
class DisplayConfig:
    """The host display plus the settings that map guest pixels onto it.

    Built once by the caller (``main``) from the display options and published
    on the lib context, so the display-using libraries (graphics, intuition,
    asl) share one host display and one scale/aspect. ``display`` is ``None``
    until a display is configured; :func:`get_display` then creates the default
    (null) display lazily.
    """

    display: object = None
    scale: tuple = (1, 1)
    aspect: str = "square"


def create_display(name="null", output="vamos-frames"):
    if name == "null":
        from .null import NullDisplay

        return NullDisplay()
    if name == "png":
        from .png import PNGDisplay

        return PNGDisplay(output)
    if name == "sdl":
        from .sdl import SDLDisplay

        return SDLDisplay()
    raise ValueError("unknown display backend: " + name)


def get_display_config(ctx):
    """Return the context's :class:`DisplayConfig`, creating a default one.

    A context without a display configuration (standalone use/embedder) gets a
    default config, so the display-using libraries keep working.
    """
    config = getattr(ctx, "display", None)
    if config is None:
        config = ctx.display = DisplayConfig()
    return config


def get_display(ctx):
    """Return the context's host display, creating the default if needed."""
    config = get_display_config(ctx)
    if config.display is None:
        config.display = create_display()
    return config.display
