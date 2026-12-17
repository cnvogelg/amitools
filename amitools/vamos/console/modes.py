"""AmigaDOS console buffer modes (``SetMode()`` / ``ACTION_SCREEN_MODE``).

The values are the raw ``mode`` argument of ``SetMode()`` and the
``dp_Arg1`` of the matching ``ACTION_SCREEN_MODE`` packet. They are the
console.device side of the buffer-mode protocol the CON: handler drives.
"""

SCREEN_MODE_COOKED = 0  # "well done": line-buffered, the console edits/echoes
SCREEN_MODE_RAW = 1  # raw input, no echo or editing
SCREEN_MODE_MEDIUM = 2  # cooked input, plus CSI for TAB/arrows in a real console
