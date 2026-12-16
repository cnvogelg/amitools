"""Tests for the Amiga -> host colour palette (``console/palette.py``)."""

import pytest

from amitools.vamos.console.palette import (
    DEFAULT_PALETTE,
    Palette,
    parse_palette,
)


def console_palette_default_test():
    p = Palette()
    assert p.colors == DEFAULT_PALETTE
    assert p.lookup(0) == 7
    assert p.lookup(3) == 4
    assert p.lookup(7) == 13
    # an out-of-range register has no host colour
    assert p.lookup(8) is None
    assert p.lookup(-1) is None


def console_palette_custom_test():
    p = Palette([1, 2, 3, 4, 5, 6, 7, 8])
    assert p.lookup(0) == 1
    assert p.lookup(7) == 8
    assert p == Palette([1, 2, 3, 4, 5, 6, 7, 8])
    assert p != Palette()


def console_palette_parse_test():
    assert parse_palette(None) == Palette()
    assert parse_palette("") == Palette()
    assert parse_palette("  ") == Palette()
    assert parse_palette("1,2,3,4,5,6,7,8") == Palette([1, 2, 3, 4, 5, 6, 7, 8])
    # spaces and commas are both accepted
    assert parse_palette("1 2 3 4 5 6 7 8") == Palette([1, 2, 3, 4, 5, 6, 7, 8])
    # a Palette passes through unchanged
    p = Palette([8] * 8)
    assert parse_palette(p) is p


@pytest.mark.parametrize(
    "value",
    [
        "1,2,3",
        "1,2,3,4,5,6,7,8,9",
        "x,2,3,4,5,6,7,8",
        "1,2,3,4,5,6,7,256",
        "-1,2,3,4,5,6,7,8",
    ],
)
def console_palette_parse_invalid_test(value):
    with pytest.raises(ValueError):
        parse_palette(value)
