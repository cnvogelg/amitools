vamos - Console, console.device and the CON: handler
====================================================

vamos reaches the console through two AmigaOS faces that share one engine:

* the ``CONSOLE:`` device (and its alias ``*``) as an AmigaDOS *handler*,
  reached through DOS packets (``Open``/``Read``/``Write``/``SetMode``/...), and
* ``console.device`` as a *library* (``LibImpl``), reached through
  ``OpenDevice``/``DoIO``/``AbortIO`` and the ``CD_*KEYMAP`` commands.

Both faces drive the same host-tty machinery, which lives in
:mod:`amitools.vamos.console`. The package is renderer-agnostic: it never
imports :mod:`amitools.vamos.handler` or :mod:`amitools.vamos.lib`, so the
dependency only points *in* (``handler -> console`` and ``lib -> console``).
This page is the developer's view of that engine; the *user*'s view of what the
console understands is in :doc:`../user/console`.

Layering
--------

.. code-block:: text

        guest m68k program
             │  DOS packet                       │  OpenDevice / DoIO
             ▼                                   ▼
        CONSOLE: handler                   console.device LibImpl
        (handler/console.py)               (dev/console_device.py)
             │  ConsoleUnit                      │  ConsoleUnit
             └───────────────┬──────────────────┘
                             ▼
                 amitools.vamos.console engine
                 ConsoleUnit  ──►  HostBackend  ──►  host tty / door / screen
                                 │
                                 ├── esc.AmigaToHost / HostToAmiga  (ESC/CSI)
                                 ├── charset (Latin-1 ⇄ UTF-8)
                                 ├── medium.MediumEditor            (buffer mode 2)
                                 ├── keymap (RawKeyConvert)
                                 └── geometry (window size, DSR replies)

The two faces differ only in how they are *entered*; the byte handling, the
buffer modes, the line editor and the host backend are identical, because both
build a :class:`~amitools.vamos.console.device.ConsoleUnit` over a
:class:`~amitools.vamos.console.backend.HostBackend`.

The package
-----------

Everything under :mod:`amitools.vamos.console`:

.. list-table::
   :header-rows: 1

   * - Module
     - Responsibility
   * - ``device.py``
     - the engine: :class:`~amitools.vamos.console.device.ConsoleUnitConfig`,
       :class:`~amitools.vamos.console.device.ConsoleUnitOptions`,
       :class:`~amitools.vamos.console.device.ConsoleUnit`,
       :class:`~amitools.vamos.console.device.ConsoleDevice`, and the
       ``CMD_*``/``CD_*KEYMAP``/``CONU_*`` protocol constants
   * - ``esc.py``
     - the ESC/CSI translation: ``AmigaToHost`` (output) and ``HostToAmiga``
       (input)
   * - ``backend.py``
     - the host side: ``HostBackend`` and its ``AnsiBackend`` /
       ``TerminfoBackend`` / ``DumbBackend`` implementations, plus
       ``get_host_backend`` / ``get_tty_state``
   * - ``fullscreen.py``
     - the ``full`` backend: ``Screen`` (a cell buffer), ``CursesDisplay``
       (the curses painter), ``FullScreenBackend`` and ``FullScreenWriter``
   * - ``sdl/``
     - the ``sdl`` backend, the same full-screen console in a resizable SDL
       window: ``SDLConsoleDisplay`` / ``render_screen`` (the SDL painter and
       the pure pixel composition), ``SDLConsoleBackend`` and ``console_key``
       (the SDL → Amiga console key map)
   * - ``medium.py``
     - the buffer-mode-2 line editor, ``MediumEditor``
   * - ``keymap.py``
     - ``RawKeyConvert`` and the built-in US ``struct KeyMap``
   * - ``charset.py``
     - the Latin-1 ⇄ UTF-8 conversion (``Latin1ToUtf8Converter`` /
       ``Utf8ToLatin1Converter``)
   * - ``geometry.py``
     - ``ConsoleGeometry`` (live window size, page/line overrides,
       ``SIGWINCH``) and ``ReplyQueue`` (the reports fed back into the read
       stream)
   * - ``palette.py``
     - the Amiga colour-register → host-colour table (``Palette``,
       ``parse_palette``)
   * - ``modes.py``
     - the ``SCREEN_MODE_COOKED`` / ``RAW`` / ``MEDIUM`` constants
   * - ``win32.py``
     - Windows VT processing, ``GetConsoleScreenBufferInfo`` sizing and the
       ``WINDOW_BUFFER_SIZE_EVENT``

The engine: ``ConsoleUnit``
---------------------------

:class:`~amitools.vamos.console.device.ConsoleUnit` is the renderer-agnostic
core. As on AmigaOS it is *one* bidirectional unit: the same object reads the
host's keys and writes the Amiga output stream. It is driven by an injected
:class:`~amitools.vamos.console.backend.HostBackend` (the whole host side: the
stream(s), the termios/raw mode and the byte capabilities), and the DOS layer
wraps it as an ordinary file object.

Configuration is split in two:

* :class:`~amitools.vamos.console.device.ConsoleUnitConfig` is the *shared,
  parsed* configuration (backend selector, medium mode, break signals, raw-door
  flag, palette). One object is built from the ``console`` options and shared by
  the ``CONSOLE:`` handler and ``console.device``, so both resolve the same
  backend and settings.
* :class:`~amitools.vamos.console.device.ConsoleUnitOptions` is the *per-unit
  runtime* state (the break handler, the report queue, the window geometry, and
  any forced ESC/CSI translation). ``ConsoleUnitOptions.from_config(config, ...)``
  turns the former into the latter, adding the runtime pieces.

Read and write
~~~~~~~~~~~~~~

The unit keeps the host translation on the engine side:

* ``write(data)`` runs the output translator (``AmigaToHost``, or the
  full-screen writer) over the Amiga bytes, then encodes the guest's Latin-1 as
  the host's UTF-8, writes to the backend and lets a rendering backend repaint
  (``after_write()``).
* ``read``/``read1`` first drain the :class:`~amitools.vamos.console.geometry.ReplyQueue`
  (a window/device status answer the output side generated), then the ordered
  read stream (completed lines and medium-mode TAB Reports), then the host keys
  through the input translator (``HostToAmiga``).

The ESC/CSI translation runs only for a host tty; a raw door pipe or a
redirected file passes its bytes through untouched, unless a caller forces
either direction (a remote backend that is not a tty but still speaks the Amiga
sequences). The charset translation follows the encoding the backend reports:
``None`` (a raw door or a byte stream) means pass the bytes through. See
:doc:`../user/console` for the sequence inventory.

Buffer modes
~~~~~~~~~~~~

``set_mode(mode)`` implements the three AmigaDOS buffer modes:

* **cooked (0)** -- the host terminal owns echo and line editing; the ``full``
  backend keeps the tty raw (so it can never let the host tty edit), so it
  engages :class:`~amitools.vamos.console.medium.MediumEditor` for cooked mode
  too;
* **raw (1)** -- the tty is handed through with no editing or echo;
* **medium (2)** -- the full console is engaged (raw tty plus
  :class:`~amitools.vamos.console.medium.MediumEditor`) and the editor emits the
  TAB Reports the 3.2+ shell uses for history and completion.

``MediumEditor`` is the con-handler side of medium mode: it does the *editing*
but does not own the read stream. The TAB Report wire format and the ordered
input buffer belong to the engine, so the editor hands its results back through
the ``emit_report`` / ``queue_line`` callbacks (``ConsoleUnit.report`` /
``ConsoleUnit.queue_line``) and a report keeps its place relative to the lines
around it. The editor reads through the unit's ``_read_amiga`` (already
ESC→CSI converted), so the input mapper sits *below* the editor and the keys the
editor owns are never translated twice.

The device: ``ConsoleDevice``
-----------------------------

:class:`~amitools.vamos.console.device.ConsoleDevice` is the device on top of
the units. It owns one :class:`~amitools.vamos.console.device.ConsoleUnit` per
open *windowed* unit plus the
``CONU_LIBRARY`` library unit, and implements the device protocol on top of
them. It never touches the host tty itself: the injected ``make_unit(number,
flags)`` builds each unit over a backend, so the same engine serves a host tty, a
raw door or a future remote client.

* Unit numbers (from ``devices/conunit.h``): ``CONU_LIBRARY`` (-1),
  ``CONU_STANDARD`` (0), ``CONU_CHARMAP`` (1), ``CONU_SNIPMAP`` (3).
  ``CONU_LIBRARY`` opens no console and only exposes the conversion vectors.
* ``open_unit`` / ``close_unit`` allocate a guest ``struct Unit`` and a private
  ``struct KeyMap`` per windowed unit.
* ``dispatch(ctx, unit, command, length, data)`` handles ``CMD_WRITE``,
  ``CMD_READ``, ``CMD_CLEAR`` and the ``CD_ASKKEYMAP``/``CD_SETKEYMAP``/
  ``CD_ASKDEFAULTKEYMAP``/``CD_SETDEFAULTKEYMAP`` commands, returning
  ``(error, actual)``.
* ``raw_key_convert`` is ``RawKeyConvert`` (``keymap.library/MapRawKey``), and
  ``input_handler`` is ``CDInputHandler`` (see `Keymap and input events`_).

The two faces
-------------

``CONSOLE:`` handler
~~~~~~~~~~~~~~~~~~~~

:class:`~amitools.vamos.handler.console.ConsoleHandler` (in
:mod:`amitools.vamos.handler.console`) is a *device* handler
(``is_filesystem=False``). It is deliberately thin: it builds **one**
bidirectional :class:`~amitools.vamos.console.device.ConsoleUnit` lazily
(``_unit()``) and drives it through
DOS packets. ``ConsoleFile`` is the open-file handle; it carries the *direction*
of the open (``"in"``/``"out"``), because a console is bidirectional and the V47
shell reads the TAB-Report header from ``Input()`` but the report body from
``Output()``.

* ``find_input`` / ``find_output`` / ``find_update`` share the one unit;
* ``read`` uses ``read1`` (returns what is available, does not wait to fill the
  request), ``write`` / ``flush`` forward to the unit;
* ``set_mode`` configures the console (the mode is a property of the console,
  not of one handle), ``wait_for_char`` polls, and ``force_chars`` injects
  characters for ``ACTION_FORCE``;
* ``disk_info`` reports the ``"CON\0"`` disk type the V47 shell expects, unless
  medium mode is disabled (then it reports ``0`` so the advertised type matches
  the rejected capability).

The handler captures the original cooked tty state (``get_tty_state``) before
the unit takes the tty over, so a later restore returns to it. ``shutdown()``
closes the unit (which releases the geometry install it took; see
`Window size and status reports`_).

``console.device`` LibImpl
~~~~~~~~~~~~~~~~~~~~~~~~~~

:class:`~amitools.vamos.dev.console_device.ConsoleDevice` (in
:mod:`amitools.vamos.dev.console_device`) is the AmigaOS-compatible face. It is a
thin ``LibImpl`` adapter that reads and writes the guest ``IORequest`` and
routes ``RawKeyConvert``/``CDInputHandler`` to the engine:

* ``open_dev`` resolves the shared console config, the scheduler and the shared
  geometry/reply queue off the *context* (see `Startup wiring`_) and maps the
  guest's ``0xFFFFFFFF`` library unit to ``CONU_LIBRARY``;
* ``BeginIO`` dispatches the command and, for a successful ``CMD_WRITE``, reports
  the bytes written by zeroing ``io_Length`` and advancing ``io_Data``;
* ``AbortIO`` reports ``IOERR_ABORTED``; ``RawKeyConvert`` treats a negative
  length as unsatisfiable (like AROS); ``finish_lib`` shuts the engine down.

A windowed ``OpenDevice`` maps onto the host terminal -- a convenience
divergence from AmigaOS, where it would need an Intuition window. The engine is
the same, so the device answers ``CSI 0 q`` / ``CSI 6 n`` and follows a host
resize exactly like the handler.

Backends
--------

:class:`~amitools.vamos.console.backend.HostBackend` is the whole host side: it
owns the host stream(s), the termios/raw-mode handling and it answers "what are
the host's bytes for cursor up / clear / ...". The engine asks it for
capabilities; the ``HostToAmiga`` input mapper asks it for the key sequences
(``key_map()``).

* ``AnsiBackend`` -- a deterministic ECMA-48 implementation; the fallback and
  what the golden-vector tests pin.
* ``TerminfoBackend`` -- uses the ``curses`` module (``setupterm`` / ``tigetstr``
  / ``tparm``) *without* entering curses mode; the normal Unix case.
* ``DumbBackend`` -- drops cursor addressing, erasing, colour and the
  cursor/autowrap toggles; used for a pipe or ``TERM=dumb``.
* ``FullScreenBackend`` -- interprets the stream into an in-memory
  :class:`~amitools.vamos.console.fullscreen.Screen` and repaints it with
  ``CursesDisplay`` on the host's alternate screen. It provides its own writer
  (``make_writer``) instead of ``AmigaToHost``, so ``ConsoleUnit`` uses it for a
  rendering backend and repaints in ``after_write()``.
* ``SDLConsoleBackend`` -- the same full-screen console, but painted with the
  bundled Topaz font in a resizable SDL window
  (:class:`~amitools.vamos.console.sdl.display.SDLConsoleDisplay`) and fed by
  SDL key events instead of the host tty. It is *not* a tty on either side
  (``is_tty_in()`` is false, so no host charset conversion is applied) and it is
  interactive, so the console's own editor always owns the input. It starts as
  an 80x50 console and sizes the window from the ``--console-scale`` /
  ``--console-aspect`` options: ``render_screen`` composes the cells at the
  *font* resolution and ``SDLFrame.present((scale_x, scale_y))`` upscales it, so
  a resize recomputes the cell grid, snaps the window to an exact cell multiple
  and reports the new size through the shared geometry.

``get_host_backend`` resolves the selector (``auto``/``term``/``ansi``/``dumb``/
``full``/``sdl``); ``auto`` picks the best available and a forced backend that
cannot be provided raises :class:`~amitools.vamos.console.backend.BackendError`.
The selector is validated when the handlers are built, but the real backend is
resolved later with the handler's streams.

Keymap and input events
-----------------------

:mod:`amitools.vamos.console.keymap` implements ``RawKeyConvert``: it reads a
chain of guest ``InputEvent``s and writes the resulting bytes, using a
``struct KeyMap`` (the caller's, the current default, or the built-in US one
materialised in guest memory). ``CDInputHandler`` accepts an event chain and
returns it unchanged: the engine has no window and no active unit to route a
single event to (that needs the renderer), so it keeps the same "events in,
events out" contract as the real handler.

Window size and status reports
------------------------------

A window status request (``CSI 0 q``) is answered with a window bounds report and
a device status request (``CSI 6 n``) with a cursor position report. Both are
placed in the **read** stream, so the output translator needs a way to push bytes
back into the input side: that is
:class:`~amitools.vamos.console.geometry.ReplyQueue`. The read side drains it
before it touches the host tty, so a program that does ``Write("CSI 0 q")`` then
``Read()`` gets the report instead of blocking.

:class:`~amitools.vamos.console.geometry.ConsoleGeometry` holds the live size
(read from the host tty) and the page/line-length overrides (``CSI <n> t`` /
``CSI <n> u``; sending either without a parameter returns to the live size).
A host window resize (``SIGWINCH``) is handled the way AmigaOS folds a window
resize into the console task, but vamos is single-threaded, so it is applied at
the unit's I/O entry points:

* the geometry installs one ``SIGWINCH`` handler (async-signal-safe: it only
  sets a flag);
* ``ConsoleUnit._poll_geometry()`` runs at the top of ``write``/``read``/
  ``read1``, re-reads the size on a flag and clamps the translator's cursor model
  into the new bounds once per change (mirroring ``console_newwindowsize``). No
  unsolicited report is ever sent -- ``bounds_report()``/``cursor_report()``
  remain the only place the size leaves.

Because the handler and the device share one geometry and one reply queue (see
`Startup wiring`_), the geometry's ``install()``/``restore()`` are
reference-counted: the ``SIGWINCH`` handler is only removed when the last owner
releases it. On Windows there is no ``SIGWINCH``; the size is re-read from the
console on each request (and a reader can watch ``WINDOW_BUFFER_SIZE_EVENT``).
A rendering backend (the ``full`` or ``sdl`` console) reports its own drawn size
through ``ConsoleGeometry.set_size()``, which is authoritative over the tty, so
the report and the wrap model match what was actually drawn.

Startup wiring
--------------

``main`` builds the shared objects once and publishes them on the library
context, so both faces see the same configuration and the same geometry:

* it builds one :class:`~amitools.vamos.console.device.ConsoleUnitConfig`, one
  :class:`~amitools.vamos.console.geometry.ConsoleGeometry` (from the console fd)
  and one :class:`~amitools.vamos.console.geometry.ReplyQueue`;
* it passes them to
  :func:`~amitools.vamos.handler.mgr.build_handler_manager`, which threads them
  into the ``console_factory`` and thus the built-in ``CONSOLE:`` handler;
* a ``ctx_setup`` hook sets the attributes below on the ``console.device``
  context (the ``CONSOLE:`` handler receives them directly from
  ``build_handler_manager`` instead).

The attributes a ``console.device`` open reads off its context:

.. list-table::
   :header-rows: 1

   * - Attribute
     - Meaning
   * - ``ctx.console``
     - the shared :class:`~amitools.vamos.console.device.ConsoleUnitConfig`
   * - ``ctx.console_geometry``
     - the shared :class:`~amitools.vamos.console.geometry.ConsoleGeometry`
   * - ``ctx.console_reply``
     - the shared :class:`~amitools.vamos.console.geometry.ReplyQueue`
   * - ``ctx.scheduler``
     - the scheduler the break handler is built from

A handler built standalone (without ``main``) falls back to its own geometry and
reply queue on the first open, so the engine stays usable outside the full
startup path.

Testing
-------

The console tests live in ``test/unit`` and start with ``console_`` (e.g.
``console_device.py``, ``console_esc_amiga_to_host.py``, ``console_fullscreen.py``,
``console_geometry.py``, ``console_keymap.py``, ``console_medium.py``), plus the
handler and LibImpl tests in ``handler_devices.py`` and ``lib_console.py``. The
output translator is pinned by golden byte vectors (``AnsiBackend``); the pty
tests open a real pseudo-terminal and drive ``TIOCSWINSZ``/``SIGWINCH`` to check
the live size path end to end.

See also
--------

* :doc:`../user/console` -- the sequences the console understands (user's view)
* :doc:`handler` -- the handler API the ``CONSOLE:`` device is built on
* :doc:`architecture` -- how the packages fit together
