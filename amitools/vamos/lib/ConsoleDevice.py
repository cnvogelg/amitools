"""Headless console.device unit -1.

Only ``RawKeyConvert`` is implemented; it converts raw-key ``InputEvent``
chains to ANSI bytes through the ``keymap.library/MapRawKey`` port in
:mod:`amitools.vamos.lib.console_keymap` (AROS ``rom/keymap``).  Opening any
other unit (a real console window) is refused.
"""

from amitools.vamos.libcore import LibImpl

from . import console_keymap


class ConsoleDevice(LibImpl):
    def open_dev(self, ctx, request, unit, flags):
        # Unit -1 exposes the conversion vectors without opening a window.
        return 0 if unit & 0xFFFFFFFF == 0xFFFFFFFF else -1

    def RawKeyConvert(self, ctx, events, buffer, length, keyMap):
        # a negative length is treated as a huge count that can never be
        # satisfied, exactly like AROS comparing against a signed BufLength
        length &= 0xFFFFFFFF
        if length & 0x80000000:
            return -1
        return console_keymap.raw_key_convert(ctx.mem, events, buffer, length, keyMap)
