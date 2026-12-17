"""The display configuration shared through a lib context."""

from types import SimpleNamespace

from amitools.vamos.display import DisplayConfig, get_display, get_display_config
from amitools.vamos.display.null import NullDisplay


def display_config_returns_context_config_test():
    display = NullDisplay()
    ctx = SimpleNamespace(display=DisplayConfig(display, (2, 2), "4:3"))
    # the context's config is returned as is, with its display and settings
    assert get_display_config(ctx) is ctx.display
    assert get_display(ctx) is display


def display_config_default_is_created_and_cached_test():
    ctx = SimpleNamespace()
    config = get_display_config(ctx)
    assert isinstance(config, DisplayConfig)
    assert config.scale == (1, 1)
    assert config.aspect == "square"
    # the default config is cached on the context
    assert get_display_config(ctx) is config
    # the display is created lazily on first use and cached in the config
    display = get_display(ctx)
    assert isinstance(display, NullDisplay)
    assert get_display(ctx) is display
