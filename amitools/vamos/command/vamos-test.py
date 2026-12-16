"""The internal ``vamos-test`` command.

A diagnostic tool that exercises a subsystem it runs on and describes on
screen what to look for, so the behaviour can be checked by hand.

``vamos-test console`` drives the console.device control language described in
the RKRM (*Devices*, chapter 4 *Console Device*) through ordinary AmigaDOS
``Write()`` / ``Read()`` calls on ``Output()`` / ``Input()`` -- exactly what any
Amiga program would do -- and describes each section so the user can verify the
rendering and the input handling.

Options:

* ``--auto`` / ``-y`` -- do not wait for the user (skip the interactive steps);
* ``--keys`` -- also exercise the special-key input reports (switches the
  console to raw mode for that one section, then back).
"""

#: the single-byte control sequence introducer (CSI) console.device uses
CSI = "\x9b"
#: the two-byte introducer a bare host terminal understands (no console.device)
CSI_HOST = "\x1b["

USAGE = [
    "usage: vamos-test <subcommand> [options]",
    "subcommands:",
    "  console        exercise the console (ESC sequences, rendering, input)",
    "options for console:",
    "  --auto, -y     do not wait for the user",
    "  --keys         also test the special-key input reports (raw mode)",
]

#: special keys and the Amiga report the console.device should emit for them
#: (RKRM: Devices, "SPECIAL KEY REPORT SEQUENCES")
KEYS = [
    ("Up arrow", "\x9bA"),
    ("Down arrow", "\x9bB"),
    ("Left arrow", "\x9bD"),
    ("Right arrow", "\x9bC"),
    ("Home", "\x9b44~"),
    ("End", "\x9b45~"),
    ("Insert", "\x9b40~"),
    ("Page Up", "\x9b41~"),
    ("Page Down", "\x9b42~"),
    ("F1", "\x9b0~"),
    ("F2", "\x9b1~"),
    ("Help", "\x9b?~"),
]


# ----- report decoding -----


def parse_report(data):
    """decode a console report into ``(kind, ...)``.

    Returns ``("bounds", rows, cols)`` for a window bounds report,
    ``("cursor", row, col)`` for a cursor position report, and
    ``("unknown", data)`` otherwise. Both reports are documented in the RKRM
    ("WINDOW BOUNDS REPORT" and "CURSOR POSITION REPORT").
    """
    body = data
    if body.startswith(b"\x1b["):
        body = body[2:]
    elif body[:1] == b"\x9b":
        body = body[1:]
    # window bounds report: CSI 1;1;<bottom>;<right> SP r
    if body.endswith(b" r"):
        parts = body[:-2].split(b";")
        if len(parts) == 4 and all(p.isdigit() for p in parts):
            return ("bounds", int(parts[2]), int(parts[3]))
    # cursor position report: CSI <row>;<col> R
    if body.endswith(b"R"):
        parts = body[:-1].split(b";")
        if len(parts) == 2 and all(p.isdigit() for p in parts):
            return ("cursor", int(parts[0]), int(parts[1]))
    return ("unknown", data)


def hex_dump(data):
    """return the bytes as space-separated hex pairs"""
    return " ".join("%02x" % b for b in data)


def printable(data):
    """return the bytes with non-printables replaced by ``.``"""
    return "".join(chr(b) if 32 <= b < 127 else "." for b in data)


# ----- options -----


class _Options:
    def __init__(self):
        self.auto = False
        self.keys = False


def _parse_options(args):
    """parse the ``console`` options; return None on an unknown option"""
    opts = _Options()
    for arg in args:
        a = arg.lower()
        if a in ("--auto", "-y", "--yes"):
            opts.auto = True
        elif a == "--keys":
            opts.keys = True
        else:
            return None
    return opts


# ----- the console, driven like an ordinary Amiga program -----


class Console:
    """talk to the console the way any Amiga program would.

    Output goes through ``Write()`` on ``Output()`` and input through ``Read()``
    on ``Input()``. The console.device stream uses the single-byte ``0x9B``
    introducer; with no console.device (a bare machine in a unit test) the
    command falls back to the host stream and the two-byte ``ESC [`` form.
    """

    def __init__(self, ctx):
        self.ctx = ctx
        self.dos = getattr(ctx, "dos", None)
        self.alloc = getattr(ctx, "alloc", None)
        self.mem = getattr(ctx, "mem", None)
        self._out = None
        self._in = None
        if self.dos is not None:
            self._out = self.dos.Output()
            self._in = self.dos.Input()
        self.csi = CSI if self._out else CSI_HOST

    # --- output ---

    def write(self, text):
        data = text.encode("latin-1", "replace")
        if self._out:
            mem = self.alloc.alloc_memory(max(1, len(data)))
            try:
                self.mem.w_block(mem.addr, data)
                self.dos.Write(self._out, mem.addr, len(data))
            finally:
                self.alloc.free_memory(mem)
        else:
            self.ctx.stdout.write(text)
            self.ctx.stdout.flush()
        return len(data)

    def writeln(self, text=""):
        return self.write(text + "\n")

    # --- input ---

    def read(self, size=256):
        if not self._in:
            return b""
        mem = self.alloc.alloc_memory(max(1, size))
        try:
            got = self.dos.Read(self._in, mem.addr, size)
            if not got or got < 0:
                return b""
            return self.mem.r_block(mem.addr, got)
        finally:
            self.alloc.free_memory(mem)

    def read_line(self, size=256):
        return self.read(size)

    def wait_for_char(self, timeout_us):
        if not self._in:
            return False
        return bool(self.dos.WaitForChar(self._in, timeout_us))

    def set_mode(self, mode):
        """set the console buffer mode (0 cooked / 1 raw / 2 medium)"""
        if not self._in:
            return False
        return bool(self.dos.SetMode(self._in, mode))

    def read_keys(self, timeout_us=15_000_000):
        """wait up to ``timeout_us`` for a key and return its Amiga report"""
        while timeout_us > 0:
            if self.wait_for_char(200_000):
                return self.read(64)
            timeout_us -= 200_000
        return b""


# ----- small presentation helpers -----


def _header(con, title):
    con.writeln("")
    con.write("%s1m== %s ==%s0m\n" % (con.csi, title, con.csi))


def _pause(con, opts, message):
    if opts.auto:
        return
    con.writeln("")
    con.writeln(">>> %s" % message)
    con.read_line()


def _query(con, seq):
    """send a request sequence and read the report it places in the read stream"""
    con.write(con.csi + seq)
    return con.read(64)


def _show_report(con, data):
    if not data:
        con.writeln("  (no report received)")
        return
    con.writeln("  raw: %s  (%s)" % (hex_dump(data), printable(data)))
    parsed = parse_report(data)
    if parsed[0] == "bounds":
        con.writeln("  -> window is %d rows x %d columns" % (parsed[1], parsed[2]))
    elif parsed[0] == "cursor":
        con.writeln("  -> cursor at row %d, column %d" % (parsed[1], parsed[2]))


# ----- sections -----


def _section_controls(con, opts):
    _header(con, "1. Control characters (C0 and C1)")
    con.writeln("Plain text passes through unchanged: Hello, Amiga!")
    con.writeln("CARRIAGE RETURN (0x0D) -> column 1:  ABCD<CR>XY  shows  XYCD")
    con.write("ABCD\rXY\n")
    con.writeln("BACKSPACE (0x08) -> one column left:  AB<BS>C  shows  AC")
    con.write("AB\bC\n")
    con.writeln("HORIZONTAL TAB (0x09) -> next tab stop:  A<TAB>B")
    con.write("A\tB\n")
    con.writeln("LINEFEED (0x0A) -> down one line")
    con.write("first\nsecond\n")
    con.writeln("VERTICAL TAB (0x0B) -> UP one line (a host tty moves down)")
    con.write("row one\nrow two\n\v^ VT moved up onto the 'row two' line\n")
    con.writeln("BELL (0x07) -> flash the display (and maybe a beep)")
    con.write("\x07")
    con.writeln(
        "INDEX (0x84) down, NEXT LINE (0x85) down+column 1, REVERSE INDEX (0x8D) up"
    )
    con.write("a\x84b\x8dc\n")
    con.writeln(
        "SHIFT OUT (0x0F) sets the MSB of each character, SHIFT IN (0x0E) undoes it"
    )
    con.write("plain \x0fhigh \x0eplain\n")
    _pause(con, opts, "Press Return for the form feed (it clears the window)")
    con.writeln("FORMFEED (0x0C) -> clear the window and home the cursor")
    con.write("\x0c")
    con.writeln("(the window should now be blank)")


def _section_charset(con, opts):
    _header(con, "2. Character set and glyphs")
    con.writeln("Printable ASCII 0x20-0x7E:")
    _dump_range(con, 0x20, 0x7F)
    con.writeln("")
    con.writeln("High Latin-1 0xA0-0xFF (vamos maps Latin-1 to the host's UTF-8):")
    _dump_range(con, 0xA0, 0x100)


def _dump_range(con, lo, hi):
    codes = list(range(lo, hi))
    for start in range(0, len(codes), 16):
        chunk = codes[start : start + 16]
        con.write("  %02X: " % chunk[0])
        for code in chunk:
            con.write(chr(code))
        con.write("\n")


def _section_colour(con, opts):
    _header(con, "3. Select Graphic Rendition (CSI ... m)")
    con.writeln("Text styles:")
    con.write("  %s1mBold%s22m " % (con.csi, con.csi))
    con.write("%s2mFaint%s22m " % (con.csi, con.csi))
    con.write("%s3mItalic%s23m " % (con.csi, con.csi))
    con.write("%s4mUnderscore%s24m " % (con.csi, con.csi))
    con.write("%s7mReverse%s27m " % (con.csi, con.csi))
    con.write("%s8mConcealed%s28m " % (con.csi, con.csi))
    con.write("%s0m\n" % con.csi)
    con.writeln("Character colour (30-37):")
    con.write("  ")
    for i in range(8):
        con.write("%s3%dm[%d]" % (con.csi, i, i))
    con.write("%s0m\n" % con.csi)
    con.writeln("Character cell colour (40-47):")
    con.write("  ")
    for i in range(8):
        con.write("%s4%dm[%d]" % (con.csi, i, i))
    con.write("%s0m\n" % con.csi)
    con.writeln("Background colour (>0-7, must be the last parameter):")
    con.write("  ")
    for i in range(8):
        con.write("%s>%dm[%d]" % (con.csi, i, i))
    con.write("%s0m\n" % con.csi)
    con.writeln("Combined example  CSI 1;33;40;>0 m  (bold, char 3, cell 0, bg 0):")
    con.write("  %s1;33;40;>0m combined %s0m\n" % (con.csi, con.csi))
    con.writeln("Default foreground / background (39 / 49):")
    con.write(
        "  %s31mchar%s39m default  %s41mcell%s49m default%s0m\n"
        % (con.csi, con.csi, con.csi, con.csi, con.csi)
    )
    con.writeln("RESET TO INITIAL STATE (ESC c) resets everything:")
    con.write("\x1b[1;31;44m  bold red on blue then reset \x1bc")
    con.writeln(" (back to plain text)")


def _section_cursor(con, opts):
    _header(con, "4. Cursor movement")
    con.write("%s2J%sH" % (con.csi, con.csi))
    con.writeln("Each marker is placed with CURSOR POSITION  CSI <row>;<col> H:")
    for row, col in [(3, 5), (3, 30), (6, 5), (6, 30), (9, 5)]:
        con.write("%s%d;%dH[%d;%d]" % (con.csi, row, col, row, col))
    con.write("%s1;1H\n" % con.csi)
    _pause(con, opts, "Press Return to continue")
    con.write("%s2J%sH" % (con.csi, con.csi))
    con.writeln("CURSOR UP/DOWN/FORWARD/BACKWARD (CSI A/B/C/D):")
    con.write("  start here\n")
    con.write("%sA%s5C" % (con.csi, con.csi))
    con.write("<- moved up 1 and forward 5\n")
    con.writeln("CURSOR NEXT / PRECEDING LINE (CSI E/F, both go to column 1):")
    con.write("  line A\n  line B\n")
    con.write("%sF" % con.csi)
    con.write("<- preceding line\n")
    con.writeln("INSERT [N] CHARACTERS (CSI @) and DELETE [N] CHARACTERS (CSI P):")
    con.write("  ABCDEF\r%s3C%s2@" % (con.csi, con.csi))
    con.write("<- 2 characters inserted\n")
    con.write("  ABCDEF\r%s3C%s2P" % (con.csi, con.csi))
    con.write("<- 2 characters deleted\n")
    con.writeln("CURSOR FORWARD/BACKWARD TABULATION (CSI I / CSI Z):")
    con.write("  A%sIB%sIC" % (con.csi, con.csi))
    con.write("\n")


def _section_editing(con, opts):
    _header(con, "5. Screen editing")
    _edit_demo(
        con,
        opts,
        "ERASE IN DISPLAY (CSI J) clears to the end of display",
        "%s3;10H%sJ" % (con.csi, con.csi),
    )
    _edit_demo(
        con,
        opts,
        "ERASE IN LINE (CSI K) clears to the end of the line",
        "%s3;10H%sK" % (con.csi, con.csi),
    )
    _edit_demo(
        con,
        opts,
        "INSERT LINE (CSI L) opens a blank line above the cursor",
        "%s3;1H%sL" % (con.csi, con.csi),
    )
    _edit_demo(
        con,
        opts,
        "DELETE LINE (CSI M) removes the cursor line",
        "%s3;1H%sM" % (con.csi, con.csi),
    )
    _edit_demo(
        con, opts, "SCROLL UP 2 LINES (CSI 2S)", "%s1;1H%s2S" % (con.csi, con.csi)
    )
    _edit_demo(
        con, opts, "SCROLL DOWN 2 LINES (CSI 2T)", "%s1;1H%s2T" % (con.csi, con.csi)
    )


def _edit_demo(con, opts, desc, seq):
    con.write("%s2J%sH" % (con.csi, con.csi))
    for i in range(1, 7):
        con.writeln("  %d  ................" % i)
    _pause(con, opts, "Press Return to apply: %s" % desc)
    con.write(seq)
    con.write("%s8;1H" % con.csi)
    con.writeln("^ applied: %s" % desc)


def _section_tabs(con, opts):
    _header(con, "6. Tabulation")
    con.write("%s2J%sH" % (con.csi, con.csi))
    con.writeln("Default tab stops, reached with HORIZONTAL TAB (0x09):")
    con.write("  |")
    for _ in range(7):
        con.write("\t|")
    con.write("\n")
    con.writeln("SET TAB (CSI 0 W) at column 10, then jump to it with HT:")
    con.write("  %s1;10H%s0W%s1;1H|" % (con.csi, con.csi, con.csi))
    con.write("\t|")
    con.write("\t|\n")
    con.writeln("CURSOR FORWARD TABULATION (CSI I) and BACKWARD (CSI Z):")
    con.write("  %s1;1H|%sI|%sI|%sZ|" % (con.csi, con.csi, con.csi, con.csi))
    con.write("\n")
    con.writeln("CLEAR ONE TAB (CSI 2 W) / CLEAR ALL TABS (CSI 5 W) then HT:")
    con.write("  %s5W%s1;1H|" % (con.csi, con.csi))
    con.write("\t|")
    con.write("\t|\n")


def _section_geometry(con, opts):
    _header(con, "7. Window size and device status reports")
    con.writeln("WINDOW STATUS REQUEST (CSI 0 SP q) -> window bounds report:")
    _show_report(con, _query(con, "0 q"))
    con.writeln("DEVICE STATUS REPORT (CSI 6 n) -> cursor position report:")
    con.writeln("(the cursor is homed to row 1, column 1 first)")
    con.write("%s1;1H" % con.csi)
    _show_report(con, _query(con, "6n"))
    con.writeln("PAGE LENGTH override (CSI 10 t), then automatic again (CSI t):")
    con.write("%s10t" % con.csi)
    _show_report(con, _query(con, "0 q"))
    con.write("%st" % con.csi)
    _show_report(con, _query(con, "0 q"))
    con.writeln("LINE LENGTH override (CSI 40 u), then automatic again (CSI u):")
    con.write("%s40u" % con.csi)
    _show_report(con, _query(con, "0 q"))
    con.write("%su" % con.csi)
    _show_report(con, _query(con, "0 q"))


def _section_private(con, opts):
    _header(con, "8. Private sequences")
    con.writeln("Cursor rendition:  CSI 0 SP p hides,  CSI SP p shows")
    con.write("%s0 p" % con.csi)
    con.writeln("  (the cursor should be hidden)")
    _pause(con, opts, "Press Return to show the cursor again")
    con.write("%s p" % con.csi)
    con.writeln("  (the cursor should be visible)")
    con.writeln("AUTOWRAP ON (CSI ?7 h) -- a long line wraps at the right margin:")
    con.write("%s?7h%s\n" % (con.csi, "0123456789" * 12))
    con.writeln("AUTOWRAP OFF (CSI ?7 l) -- a long line runs off the margin:")
    con.write("%s?7l%s" % (con.csi, "0123456789" * 12))
    con.write("%s?7h\n" % con.csi)
    con.writeln("ENABLE / DISABLE SCROLL (CSI >1 h / l) are tracked, no visible change")
    con.writeln("SET LEFT / TOP OFFSET (CSI <n> x / y) are accepted and dropped")


def _section_interaction(con, opts):
    _header(con, "9. Interaction: line input")
    con.writeln("Read() on Input() returns a whole line once Return is pressed.")
    if opts.auto:
        con.writeln("(--auto: the interactive steps are skipped)")
        return
    con.write("  type a line > ")
    data = con.read_line()
    con.writeln("")
    con.writeln("  received %d byte(s): %s" % (len(data), hex_dump(data)))
    con.writeln("  as text: %s" % printable(data))
    con.writeln("")
    con.writeln("Now type a line with accented characters (for example ae oe ue):")
    con.write("  type a line > ")
    data = con.read_line()
    con.writeln("")
    con.writeln("  received %d byte(s): %s" % (len(data), hex_dump(data)))
    con.writeln("  as text: %s" % printable(data))


def _section_keys(con, opts):
    _header(con, "10. Special-key input reports (raw mode)")
    con.writeln("The console is switched to RAW mode so the line editor does not")
    con.writeln("consume the keys; each special key should give its Amiga report.")
    if opts.auto:
        con.writeln("(--auto: the interactive steps are skipped)")
        return
    con.set_mode(1)
    try:
        for name, expect in KEYS:
            con.writeln("")
            con.writeln("Press %s (expected %s):" % (name, hex_dump(_bytes(expect))))
            data = con.read_keys()
            if data:
                con.writeln("  got %s" % hex_dump(data))
            else:
                con.writeln("  (nothing received)")
    finally:
        if not con.set_mode(2):
            con.set_mode(0)


def _section_resize(con, opts):
    _header(con, "11. Window resize")
    con.writeln("Current window bounds report:")
    _show_report(con, _query(con, "0 q"))
    if opts.auto:
        con.writeln("(--auto: not waiting for a resize)")
        return
    con.writeln("Resize the terminal window now, then press Return.")
    con.read_line()
    con.writeln("New window bounds report:")
    _show_report(con, _query(con, "0 q"))


def _bytes(text):
    return text.encode("latin-1", "replace")


def _done(con):
    con.writeln("")
    con.writeln("console test complete.")


def console_test(ctx, args):
    """run the ``console`` subcommand"""
    opts = _parse_options(args)
    if opts is None:
        ctx.stderr.writeln("vamos-test console: unknown option")
        return _usage(ctx, error=True)
    con = Console(ctx)
    con.writeln("vamos console test")
    con.writeln("==================")
    con.writeln("")
    con.writeln("This drives the console.device control language (RKRM: Devices,")
    con.writeln("chapter 4) through ordinary Write()/Read() calls, so you can check")
    con.writeln("the rendering and the input handling by eye.")
    if opts.auto:
        con.writeln("")
        con.writeln("(--auto: the interactive steps are skipped)")
    _pause(con, opts, "Press Return to begin")
    _section_controls(con, opts)
    _section_charset(con, opts)
    _section_colour(con, opts)
    _section_cursor(con, opts)
    _section_editing(con, opts)
    _section_tabs(con, opts)
    _section_geometry(con, opts)
    _section_private(con, opts)
    _section_interaction(con, opts)
    if opts.keys:
        _section_keys(con, opts)
    _section_resize(con, opts)
    _done(con)
    return 0


def _usage(ctx, error=False):
    out = ctx.stderr if error else ctx.stdout
    for line in USAGE:
        out.writeln(line)
    return 5 if error else 0


def main(ctx, arg_line, prog_name):
    args = arg_line.split()
    if not args:
        return _usage(ctx)
    cmd = args[0].lower()
    if cmd == "console":
        return console_test(ctx, args[1:])
    if cmd in ("help", "?", "--help", "-h"):
        return _usage(ctx)
    ctx.stderr.writeln("vamos-test: unknown subcommand '%s'" % args[0])
    return _usage(ctx, error=True)
