"""The null display backend opens no host resources and writes no files."""

import builtins

from amitools.vamos.display import create_display
from amitools.vamos.display.base import Color
from amitools.vamos.display.null import NullDisplay


def display_null_is_headless_test(tmp_path, monkeypatch):
    # fail even a lazy SDL import: the null backend must not touch SDL
    original = builtins.__import__

    def no_sdl(name, *args, **kwargs):
        if name == "sdl2" or name.startswith("sdl2."):
            raise AssertionError("null backend imported SDL")
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_sdl)
    monkeypatch.chdir(tmp_path)
    display = create_display("null")
    assert isinstance(display, NullDisplay)
    assert display.interactive is False
    assert display.open()
    window = display.create_window("win", 8, 6)
    frame = display.create_frame(window, 4, 3)
    frame.upload(bytes([1, 2, 3, 4]), {n: Color(n, n, n) for n in range(256)})
    frame.present((2, 2))
    frame.finish()
    frame.close()
    assert display.poll() == []
    assert display.poll(20) == []
    display.close()
    # nothing is written, unlike the PNG backend's default "vamos-frames"
    assert list(tmp_path.iterdir()) == []
