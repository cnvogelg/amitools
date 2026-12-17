The console and ESC codes
=========================

``CONSOLE:`` (and its alias ``*``) is the AmigaDOS console device. In vamos it
is backed by the host's standard input and output. The Amiga program on the
other side speaks the **console.device** control language: a mostly-ANSI byte
stream for output and a set of key/event reports for input. vamos translates
between that stream and the real host terminal instead of blindly forwarding
bytes, so an Amiga sequence means the same thing on the host as it would on a
real Amiga.

The translator follows the **V53 console.device baseline** (AmigaOS 4.x): the
classic 2.0 set, the V36 background colour and the V53 SGR additions. Programs
written for older versions send a subset, so this is a safe superset. The code
lives in ``amitools.vamos.console`` and is shared by the ``CONSOLE:`` handler
and the remote client.

This chapter describes what the console understands. For the buffer modes and
the interactive line editor see the console section in :doc:`running`; for the
configuration keys see :doc:`config` and :doc:`options`.

Two introducers
---------------

On output a control sequence starts with either the two-byte ``ESC [``
(``0x1B 0x5B``) or the single byte ``0x9B``. Both are accepted and mean the
same thing. On input the device generates ``0x9B``; a sequence the *user* types
arrives as ``ESC [`` and is turned back into the same report. This chapter
writes ``CSI`` for a control-sequence introducer and ``ESC`` for the escape
byte; the two output forms are interchangeable.

Output translation (Amiga to host)
----------------------------------

The Amiga output stream is parsed as a byte stream: ordinary bytes pass through
(the Latin-1 to UTF-8 conversion described in :doc:`running` still applies),
and the control sequences below are mapped onto the host terminal. An
incomplete sequence at the end of a write is buffered until the next write, so
chunk boundaries do not matter.

Control characters
~~~~~~~~~~~~~~~~~~

.. list-table::
    :header-rows: 1

    * - Byte
      - Name
      - Amiga action
      - Host output
    * - ``0x07``
      - BEL
      - flash the display
      - ``BEL`` (passed through)
    * - ``0x08``
      - BS
      - left one column
      - ``BS`` (passed through)
    * - ``0x09``
      - HT
      - next tab stop
      - ``HT`` (host tab stops, see below)
    * - ``0x0A``
      - LF
      - down one line (and to column 1 in newline mode)
      - ``LF``; the host tty's ``ONLCR`` turns it into ``CR LF`` (newline mode
        is on by default, see ``CSI 20 l``)
    * - ``0x0B``
      - VT
      - **up** one line
      - cursor up (the host ``VT`` would move down)
    * - ``0x0C``
      - FF
      - clear the window
      - clear screen and home the cursor
    * - ``0x0D``
      - CR
      - column 1
      - ``CR`` (passed through)
    * - ``0x0E`` / ``0x0F``
      - SI / SO
      - charset shift
      - passed through
    * - ``0x1B``
      - ESC
      - introducer
      - introducer
    * - ``0x84``
      - IND
      - down one line
      - ``ESC D``
    * - ``0x85``
      - NEL
      - down one line, column 1
      - ``ESC E``
    * - ``0x88``
      - HTS
      - set a tab stop here
      - ``ESC H``
    * - ``0x8D``
      - RI
      - up one line
      - ``ESC M``
    * - ``0x9B``
      - CSI
      - introducer
      - ``ESC [``

The four non-CSI C1 controls (``0x84``/``0x85``/``0x88``/``0x8D``) are never
forwarded as raw bytes: on a UTF-8 terminal they would be mangled. Any other
C1 byte is dropped rather than emitted.

The seven-bit ``ESC`` forms of the same controls (``ESC c`` reset, ``ESC D``
index, ``ESC E`` next line, ``ESC H`` set tab, ``ESC M`` reverse index) are
also recognised. An ``ESC`` sequence vamos does not know is passed through
unchanged.

Cursor and screen sequences
~~~~~~~~~~~~~~~~~~~~~~~~~~~

These ``CSI`` sequences are translated to the host backend (terminfo when
available, otherwise a deterministic ANSI sequence; see `Backends`_):

.. list-table::
    :header-rows: 1

    * - Sequence
      - Meaning
    * - ``CSI [N] @``
      - insert N characters
    * - ``CSI [N] A`` / ``B`` / ``C`` / ``D``
      - cursor up / down / forward / backward N
    * - ``CSI [N] E`` / ``F``
      - cursor next / preceding line N
    * - ``CSI [N][;M] H``
      - cursor position (row N, column M)
    * - ``CSI [N] I`` / ``Z``
      - forward / backward tabulation N
    * - ``CSI [N] J`` / ``K``
      - erase in display / line
    * - ``CSI [N] L`` / ``M``
      - insert / delete N lines
    * - ``CSI [N] P``
      - delete N characters
    * - ``CSI [N] S`` / ``T``
      - scroll up / down N lines
    * - ``CSI [N] W``
      - tabulation control (0 set, 2 clear one, 5 clear all)
    * - ``CSI 20 h`` / ``CSI 20 l``
      - set / reset newline mode (``LF`` also returns to column 1). The mode
        is **set** by default, as on the Amiga, so text after a newline is
        left-aligned; ``CSI 20 l`` makes ``LF`` move down only
    * - ``CSI ?7 h`` / ``CSI ?7 l``
      - autowrap on / off
    * - ``CSI >1 h`` / ``CSI >1 l``
      - enable / disable scroll (tracked, no host equivalent)
    * - ``CSI [N] m``
      - select graphic rendition (see `Colour and rendition`_)
    * - ``CSI [N] p`` / ``CSI [N] SP p``
      - cursor rendition (``0`` hides the cursor, an omitted parameter shows it)

A final byte that is not recognised and not Amiga-private is forwarded as a
host ``CSI`` unchanged.

Amiga-private sequences
~~~~~~~~~~~~~~~~~~~~~~~

Several Amiga sequences collide with real ANSI on a host and are therefore
**intercepted, never forwarded**:

.. list-table::
    :header-rows: 1

    * - Sequence
      - Amiga meaning
      - What vamos does
    * - ``CSI <n> t`` / ``CSI <n> u``
      - set page / line length
      - tracked as a size override (see `Window size and status reports`_);
        no parameter returns to the live size
    * - ``CSI 0 q`` / ``CSI 0 SP q``
      - window status request
      - answered with a window bounds report
    * - ``CSI 6 n``
      - device status request
      - answered with a cursor position report
    * - ``CSI <n> x`` / ``CSI <n> y``
      - set left / top offset
      - dropped
    * - ``CSI <n> {`` / ``}``
      - set / reset raw events
      - dropped
    * - ``CSI 0 v``
      - Right-Amiga-V paste request
      - dropped
    * - ``CSI <row>;<col> R`` / ``CSI 1;1;<rows>;<cols> r``
      - cursor / window bounds report
      - dropped (these are what vamos itself emits)

Dropping the offset and raw-event sequences is deliberate: ``CSI 8;24;80 t``
would resize an xterm window and ``CSI <n> {`` would be read as a different ANSI
control.

Window size and status reports
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The console tracks its window geometry so a full-screen program can ask how big
its window is and where the cursor is, the way it would on a real Amiga:

* a **window status request** (``CSI 0 SP q``, or the legacy ``CSI 0 q``) is
  answered with a **window bounds report** ``CSI 1;1;<rows>;<cols> SP r``;
* a **device status request** (``CSI 6 n``) is answered with a **cursor position
  report** ``CSI <row>;<col> R``.

The report is placed in the console's **read** stream, so a program that does
``Write("CSI 0 q")`` then ``Read()`` receives the answer instead of blocking.

The size is read live from the host tty (``TIOCGWINSZ``), and a host window
resize (``SIGWINCH``) is picked up on the next request, so the report follows a
resized terminal. ``CSI <n> t`` (page length) and ``CSI <n> u`` (line length)
override the height and width the report returns; sending either without a
parameter returns to the live size. The bounds report returns the *effective*
size (override or live). The cursor position is tracked from the output the
console itself emits, so it is exact for well-behaved programs but a rough
model, not a full cell buffer.

Colour and rendition
~~~~~~~~~~~~~~~~~~~~

``CSI … m`` selects graphic rendition. The Amiga separates three colours --
*character colour* (``30``-``37``), *cell colour* (``40``-``47``) and
*background colour* (``>N m``) -- while a host terminal has only a foreground
and a background, so the Amiga colour register is mapped through a palette
(see `Colour palette`_):

* character colour ``30``-``37`` -> host **foreground**;
* cell colour ``40``-``47`` -> host **background**;
* background colour ``CSI >N m`` -> host **background**;
* ``39`` / ``49`` -> the terminal's default foreground / background.

The attributes are mapped one by one. Where terminfo provides a capability it
is used (bold, dim, italic, underline, blink, reverse, concealed, reset);
otherwise the numeric SGR code is emitted. The V53 additions (slow/fast blink
``5``/``6``, blink off ``25``/``26`` and strike-through off ``29``) are
accepted. A code the host cannot express is dropped by a host that does not
support colour (see `Backends`_).

Input translation (host to Amiga)
---------------------------------

On input the console reads the host terminal, recognises the special keys and
emits the reports a real console.device would. A sequence the user *types*
(``ESC [`` …) is turned into the single-byte ``CSI`` (``0x9B``) form; the
special keys below are recognised through the host's key capabilities
(``terminfo`` when available, otherwise the common ANSI/xterm forms).

.. list-table::
    :header-rows: 1

    * - Key
      - Amiga report
      - Typical host sequence
    * - Up / Down / Right / Left
      - ``CSI A`` / ``B`` / ``C`` / ``D``
      - ``ESC [ A`` (also ``ESC O A``)
    * - Shift+Up / Down / Right / Left
      - ``CSI T`` / ``S`` / ``  A`` / ``  @``
      - ``ESC [ 1;2 A`` … (space before ``A``/``@`` for left/right)
    * - Home / End
      - ``CSI 44~`` / ``CSI 45~``
      - ``ESC [ H``, ``ESC [ 1~`` …
    * - Shift+Home / End
      - ``CSI 54~`` / ``CSI 55~``
      - ``ESC [ 1;2 H`` / ``F``
    * - Insert
      - ``CSI 40~``
      - ``ESC [ 2~``
    * - Page Up / Page Down
      - ``CSI 41~`` / ``CSI 42~``
      - ``ESC [ 5~`` / ``6~``
    * - Delete
      - ``0x7F``
      - ``ESC [ 3~``
    * - Shift+Tab
      - ``CSI Z``
      - ``ESC [ Z``
    * - F1 … F10
      - ``CSI 0~`` … ``CSI 9~``
      - ``ESC O P`` … / ``ESC [ 11~`` …
    * - F11 / F12
      - ``CSI 20~`` / ``CSI 21~``
      - ``ESC [ 23~`` / ``24~``
    * - Pause / Break
      - ``CSI 43~``
      - not bound by default

A trailing incomplete escape sequence is buffered; a lone ``ESC`` is emitted
literally after a short timeout so a bare escape key still reaches the program.

The input mapper runs **below** the medium-mode line editor. In medium mode the
editor consumes the keys it owns (arrows, Tab, Home/End) and turns them into
the console TAB reports itself, so those keys are not translated twice. See the
interactive console section in :doc:`running`.

Backends
--------

What the host terminal can do is asked for through ``HostBackend``:

* **terminfo** (``TerminfoBackend``) on Unix: ``curses.setupterm()`` reads the
  database *without* entering curses mode, and ``tigetstr``/``tparm`` answer the
  capabilities and key sequences. This is the normal case on a Unix terminal.
* **ANSI** (``AnsiBackend``) is the deterministic fallback used when terminfo is
  unavailable and by the tests; every sequence is a plain ECMA-48 form.
* **dumb** (``DumbBackend``) drops cursor addressing, erasing, colour and the
  cursor/autowrap toggles; it is used for a pipe or a ``TERM=dumb`` stream, so
  line-oriented output still advances with a line feed.
* **full-screen** (``FullScreenBackend``) interprets the stream into an in-memory
  character-cell screen and repaints it with ``curses`` on the host's alternate
  screen, so a program that addresses the screen directly (move the cursor,
  erase regions, scroll, colour cells) renders correctly. It is the ``full``
  backend and needs the host ``curses`` module and a real terminal.
* **SDL window** (``SDLConsoleBackend``) is the same full-screen console drawn in
  a resizable SDL window with the bundled Topaz font. It is the ``sdl`` backend
  and needs the optional ``sdl2`` bindings. It starts as an 80x50 console and
  SDL key events are mapped onto the Amiga console input. The window is sized
  like the graphics output: ``--console-scale`` (default ``4``) is the integer
  pixel replication factor and ``--console-aspect`` (default ``4:3``) is the
  pixel aspect, so the window is ``columns * 8 * scale * aspect_x`` by
  ``rows * 8 * scale * aspect_y`` pixels (a cell is 32x24 px by default).
  Resizing the window only changes the console in whole columns/rows: the window
  snaps to an exact cell multiple.

When no terminfo entry is usable the translator degrades to plain ANSI rather
than failing. Tab stops use the host's own ``HTS``/``TBC`` handling.

On **Windows** there is no terminfo and a console ignores ANSI until *virtual
terminal* processing is turned on. When the console is set up, vamos enables
``ENABLE_VIRTUAL_TERMINAL_PROCESSING`` (and ``DISABLE_NEWLINE_AUTO_RETURN``, so a
bare line feed does not also return to column 1) on the output handle and
``ENABLE_VIRTUAL_TERMINAL_INPUT`` on the input handle, then reuses ``AnsiBackend``.
This needs Windows 10 or later; if it cannot be enabled the console falls back to
``DumbBackend``. Windows has no ``SIGWINCH`` either: the window size is re-read from
the console on each request, so a resize is picked up by the next status report.

The backend is chosen automatically by default; ``--console-backend`` (or the
``backend`` key in the ``console`` config section) selects it explicitly.
``auto`` (the default) picks the best available (terminfo/VT, then ANSI, then
dumb); ``term``, ``ansi``, ``dumb``, ``full`` and ``sdl`` force one backend and
fail with an error if it is not available, e.g. ``term`` without a terminfo
entry, ``full`` without the ``curses`` module or ``sdl`` without the ``sdl2``
module. With ``full`` the console keeps the host tty raw (so echo never corrupts
the repainted screen) and routes the output through the screen buffer instead of
the byte translator; the input key map is unchanged. Because a raw tty can no
longer line-edit or echo, the console's own line editor does the editing in
cooked and medium mode (see below), so an interactive shell still works. The
``sdl`` backend owns the whole screen and input the same way, but in an SDL
window instead of the host terminal, so there is no host tty at all.

Console modes and the line editor
---------------------------------

The console has the three AmigaDOS buffer modes, selected with ``SetMode``:

* **cooked (0)** -- the host terminal does the line editing and echo; the
  ``full`` backend keeps the tty raw, so there the console's own line editor
  does it instead (a program that only ever uses cooked mode still gets
  editing);
* **raw (1)** -- the tty is handed through with no editing or echo;
* **medium (2)** -- the full console is engaged (raw tty plus the line editor)
  and the editor emits the console TAB reports the 3.2 shell uses for history
  and completion. This works with the ``full`` backend too, so the 3.2 shell's
  ``SetMode(2)`` succeeds there.

By default the console also delivers the Amiga break signals: ``Ctrl+C``,
``Ctrl+D``, ``Ctrl+E`` and ``Ctrl+F`` raise ``SIGBREAKF_CTRL_C``/``D``/``E``/``F``
for the reading process in every mode, instead of the host turning ``Ctrl+C``
into ``SIGINT``. See ``--no-medium-mode``, ``--no-ctrl-signals`` and
``--raw-console`` in :doc:`options`.

With ``--raw-console`` the console is a raw BBS door connection: single keys,
no echo, no editing, and a pipe or socket becomes an interactive stream that
``WaitForChar()`` can poll. See :ref:`bbs-doors` in :doc:`running`.

Colour palette
--------------

The palette maps each Amiga colour register (0-7) to a host colour. The default
approximates the classic Workbench palette rather than the host's own eight
ANSI colours, which are not the same:

============  =========================  =====================
Register      Workbench colour           Default host colour
============  =========================  =====================
0             grey                       light grey
1             black                      black
2             white                      bright white
3             blue                       blue
4-7           (unused)                   bright red/green/yellow/magenta
============  =========================  =====================

Override it with eight host colour indices (``0``-``255``; ``0``-``7`` are the
normal colours, ``8``-``15`` the bright ones, ``16``-``255`` the 256-colour
palette) on the command line::

    vamos --console-palette 7,0,15,4,9,10,14,13 myprog

or in the ``[console]`` section of the configuration file::

    [console]
    palette=7,0,15,4,9,10,14,13

An empty value selects the built-in default.

Limitations
-----------

The ``term``/``ansi``/``dumb`` backends are a translator, not a full screen
emulator. They keep only a small state (the newline mode, the DEC-private
toggles, the page/line overrides and a rough cursor model); they do not maintain
a cell buffer, so the cursor position reported for ``CSI 6 n`` is only as
accurate as the output the console itself saw. The Amiga's own tab stops are not
tracked; the host's ``HTS``/``TBC`` handling is used. The ``full`` backend does
keep a cell buffer (see `Backends`_), so it renders screen-addressing
programs faithfully, but it needs ``curses`` and a real terminal. On Windows the
colour-only fallback for a console without virtual-terminal support is not
implemented yet: such a console degrades to ``DumbBackend``.
