"""Headless display backend: tracks windows but renders nothing.

Unlike the PNG backend it writes no files, and unlike SDL it opens no host
window or native event thread. Use it for CI and for tests that only need the
guest to run.
"""

from .base import Display, Frame


class NullFrame(Frame):
    def present(self, scale=(1, 1)):
        pass


class NullDisplay(Display):
    def create_frame(self, window, width, height):
        return NullFrame(self, window, width, height)
