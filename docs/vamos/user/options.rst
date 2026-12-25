Command-line reference
======================

``vamos`` runs an AmigaOS m68k command on the host. This page documents every
option accepted by the current command-line parser, grouped into logical
sections. For the configuration concept behind the file keys, see
:doc:`config`; for background and examples see :doc:`running`.

.. code-block:: text

    vamos [options] [--] <program> [program-arguments ...]

Options normally precede the Amiga program. Use ``--`` to end option parsing
when the program name or its arguments begin with ``-``. Run ``vamos --help``
to display the same options in the terminal.

Configuration and help
----------------------

``-h``, ``--help``
    Show help and exit.

    .. code-block:: text

        vamos --help

``-c FILE``, ``--config-file FILE``
    Read configuration from a specific INI or JSON file instead of the default
    ``.vamosrc`` discovery.

    .. code-block:: text

        vamos -c ./vamosrc myprog

``-S``, ``--skip-configs``
    Do not load any configuration file. Useful for a clean, reproducible setup.

    .. code-block:: text

        vamos -S myprog

``--config-debug``
    Log configuration-parser details.

    .. code-block:: text

        vamos --config-debug myprog

``--config-dump``
    Print the final merged configuration and exit.

    .. code-block:: text

        vamos --config-dump myprog

Paths, assigns and volumes
--------------------------

Amiga paths and assigns use AmigaOS syntax. ``--volume`` maps an Amiga volume
name to a host directory; ``--assign`` maps an Amiga assign name to an Amiga
path. Options that accept lists can be repeated or take comma-separated values.

``-V NAME:HOST-PATH``, ``--volume NAME:HOST-PATH``
    Map a host directory to an Amiga volume. Repeat for more volumes.

    .. code-block:: text

        vamos -V sys:$HOME/amiga/system -V work:$HOME/amiga/work myprog

    A volume spec may carry options after ``?``, such as ``?create`` (create
    the host directory). The ``handler`` option selects the handler that backs
    the volume: ``hostfs`` (a host directory, the default), ``ram`` (an
    in-memory file system), ``adfs`` (an AmigaDOS file system inside an image
    file), or the ``nil``/``console`` devices. A non-host volume needs no host
    path, and ``ram`` accepts a nominal size in KiB.

    .. code-block:: text

        vamos -V work:/abs/path?handler=hostfs -V scratch:?handler=ram,size=2048 myprog

    A ``hostfs`` volume accepts ``?ro`` to mount it read-only: reads work as
    usual, but every mutating operation (create, write, delete, rename, set
    protection/date, ...) fails with ``ERROR_WRITE_PROTECTED``.

    .. code-block:: text

        vamos -V system:/abs/path/to/system?ro myprog

    A ``hostfs`` volume accepts ``?uaem`` to keep the AmigaDOS metadata a host
    directory cannot hold: each object's comment, full protection mask and
    owner/group is stored in a ``<name>.uaem`` sidecar next to it, in the
    FS-UAE format (so FS-UAE, WinUAE and Amiberry can read the same files).
    Without ``?uaem``, ``Filenote``/``Owner``/``Group`` report
    ``ERROR_NOT_IMPLEMENTED`` and ``Protect`` rejects the flags the host mode
    cannot represent (the archive and set-user-id bits). Sidecars are hidden
    from directory listings and are created only when there is metadata to
    store. ``Relabel`` also keeps the volume name in the volume root's sidecar,
    so it comes back on the next ``?uaem`` mount. See :doc:`hostfs_metadata` for
    the details.

    .. code-block:: text

        vamos -V work:/abs/path/to/work?uaem myprog

    A volume whose source is a *file* is an ADFS image volume: the handler
    defaults to ``adfs`` and the file is not mapped to the host file system.
    The image is a raw floppy image (``.adf``), a hardfile (``.hdf``) or one
    RDB partition (``.rdb``); the type is auto-detected, ``?img=`` forces it
    (``adf``/``adf_hd``/``hdf``/``rdb``, or ``xdf`` for "raw image, detect")
    and ``?part=`` selects the RDB partition.

    .. code-block:: text

        vamos -V work:disk.adf myprog
        vamos -V work:disk.rdb?part=1 myprog

    See :doc:`../dev/handler` for the handler layer and how to write your own.

    A volume can also be added while vamos is running, from the emulated shell:
    ``vamos mount NAME:SOURCE`` uses the same spec (see :doc:`commands`).

``-a NAME:AMIGA-PATH``, ``--assign NAME:AMIGA-PATH``
    Define an Amiga assign. Use ``+`` to add paths to a multi-assign.

    .. code-block:: text

        vamos -a c:sys:c -a include:sys:include myprog

    An assign can also be added or removed while vamos is running with ``vamos
    assign`` / ``vamos unassign`` (see :doc:`commands`).

``-p PATH``, ``--path PATH``
    Set the command search path; comma-separate Amiga paths.

    .. code-block:: text

        vamos -p sys:c,work:bin myprog

``--cwd AMIGA-PATH``
    Set the Amiga current working directory. By default it is derived from the
    host working directory.

    .. code-block:: text

        vamos --cwd work:src myprog

``--vols-base-dir HOST-PATH``
    Set the host directory used for local volumes.

    .. code-block:: text

        vamos --vols-base-dir ./vamos-volumes myprog

``--auto-volumes NAME,...``
    Select the automatically created volumes (``root`` and ``ram`` by default);
    use ``off`` to disable them. ``root`` is a host directory (the host ``/``)
    and ``ram`` is the in-memory ``ram`` handler.

    .. code-block:: text

        vamos --auto-volumes root,ram myprog

``-A NAME,...``, ``--auto-assigns NAME,...``
    Select the automatically created assigns (``c``, ``s``, ``libs``, ``devs``
    and ``t`` by default); use ``off`` to disable them.

    .. code-block:: text

        vamos -A c,libs myprog

Disks
-----

``-D IMAGE``, ``--disk IMAGE``
    Expose a disk image through ``scsi.device``; repeat to add units in order.
    An RDB image publishes its partitions as DOS devices; a raw ADF/HDF (or
    gzipped ``.adz``/``.hdz``) is exposed as one whole-disk device.

    .. code-block:: text

        vamos --disk work.hdf myprog
        vamos -D work.hdf -D floppy.adf myprog

    A value may carry per-image options as ``IMAGE?key=val,key=val``:
    ``rw``/``ro`` select the read/write mode, ``part=<NAME|INDEX>`` exposes a
    single RDB partition instead of all of them, ``name=<NAME>`` sets the raw
    device name, and ``type=``/``bs=``/``chs=``/``algo=`` override the raw
    geometry.

    .. code-block:: text

        vamos --disk floppy.adf?name=DF0 myprog
        vamos --disk work.hdf?rw,bs=512 myprog
        vamos --disk big.hdf?part=DH1 myprog

    Images are read-only by default; ``?rw`` is the only way to opt a disk into
    write access, so a native file system handler can write through to it. A
    gzipped floppy (``.adz``) is decompressed into memory and re-compressed when
    it is closed; a gzipped HDF stays read-only.

    ``scsi.device`` is always installed (even with no ``--disk``), so a disk can
    be added while vamos runs with ``vamos attach`` and removed with ``vamos
    detach`` (see :doc:`commands`). The device can be turned off entirely with
    ``--no-scsi-device``.

Floppies
--------

``-F IMAGE``, ``--floppy IMAGE``
    Expose a floppy image through ``trackdisk.device`` as ``DF0:``, ``DF1:``,
    ...; repeat to add units. An ADF (DD/HD) or gzipped ``.adz`` is served at
    whole-disk granularity, so software that talks to the device directly
    (disk copiers, games, track loaders) works.

    .. code-block:: text

        vamos --floppy workbench.adf myprog
        vamos -F wb.adf -F data.adf myprog

    The unit is auto-assigned from the lowest free number (0 to 3); a value may
    carry per-image options as ``IMAGE?key=val,key=val``:

    * ``unit=N`` pins the trackdisk unit (``0``..``3``),
    * ``rw``/``ro`` select the read/write mode,
    * ``name=<NAME>`` overrides the DOS device name (default ``DF<N>``),
    * ``type=``/``bs=``/``chs=``/``algo=`` override the raw geometry.

    .. code-block:: text

        vamos --floppy data.adf?unit=1 myprog
        vamos --floppy workbench.adf?name=WB myprog

    An explicit ``unit=`` is reserved, so later auto-assigned floppies skip it:
    ``-F a.adf -F b.adf?unit=2 -F c.adf`` yields ``a=DF0``, ``b=DF2``,
    ``c=DF1``. A duplicate or out-of-range unit is a configuration error.

    Floppies are read-only by default, matching ``--disk``; ``?rw`` opts into
    writes. A read-only image reports ``TD_PROTSTATUS`` and rejects every
    write with a write-protect error.

    A disk can also be swapped while vamos runs with ``vamos insert`` / ``vamos
    eject`` (see :doc:`commands`). All four units exist whether or not a floppy
    is configured, so a run with no ``--floppy`` still has empty ``DF0:``..
    ``DF3:`` drives to insert into; I/O on an empty drive reports the "no disk"
    error (``TDERR_NotSpecified``) and each insert/eject advances the unit's
    ``TD_CHANGENUM`` counter. The number of drives is controlled by
    ``--num-floppy-drives``.

Floppy drives
-------------

``--num-floppy-drives N``
    Set how many ``trackdisk.device`` floppy drives exist, ``0`` to ``4``
    (default ``4``): ``DF0:`` up to ``DF<N-1>:``. ``--num-floppy-drives 0``
    removes ``trackdisk.device`` entirely, so ``OpenDevice("trackdisk.device")``
    fails and no ``DFx:`` unit exists. A ``--floppy`` image or ``vamos insert``
    unit outside the configured range is an error.

    .. code-block:: text

        vamos --num-floppy-drives 2 -F wb.adf myprog

CD-ROMs
-------

``--cdrom IMAGE``
    Mount an ISO9660 CD-ROM image as a read-only volume; repeat to add
    volumes. The image is parsed by a built-in pure-Python reader (no 68k
    ``CDFileSystem`` and no external dependency), so the Rock Ridge extensions
    and the Amiga ``AS`` entry (protection bits and comment) are honoured.

    .. code-block:: text

        vamos --cdrom AmigaOS3.2CD.iso myprog
        vamos --cdrom disc.iso?name=CD0 myprog
        vamos --cdrom disc.iso --cdrom data.iso myprog   # CD0, CD1

    Volumes are auto-named ``CD0``, ``CD1``, ... in the order given; a value may
    carry options as ``IMAGE?key=val,key=val``:

    * ``name=<NAME>`` overrides the DOS volume name (default ``CD<N>``),
    * ``backend=<builtin|pycdlib>`` selects the reader; ``builtin`` (the
      default) is the pure-Python reader, ``pycdlib`` uses the optional
      ``pycdlib`` package (install it with ``pip install amitools[cdrom]`` or
      ``pip install pycdlib``),
    * ``img=iso`` forces the block layout (also auto-detected from a ``.iso``
      extension).

    A CD-ROM is **always read-only**: every mutating action is refused with a
    write-protect error and the volume reports itself write-protected, so there
    is no ``?rw`` option. Blocks are 2048 bytes, as ISO9660 requires. A volume
    whose source is a ``.iso`` file is backed by the ``cdrom`` handler
    automatically, so it can also be declared like any other volume:

    .. code-block:: text

        vamos -V "CD0:disc.iso" myprog

SCSI device
-----------

``--no-scsi-device``
    Do not install ``scsi.device`` (``scsi_device=false`` in the ``disk``
    section). ``OpenDevice("scsi.device")`` then fails and no ``--disk`` image
    can be exposed: a ``--disk`` value is a configuration error, and the runtime
    ``vamos attach`` / ``vamos detach`` commands report that the device is
    disabled. Without this option ``scsi.device`` always exists (with no units
    until a ``--disk`` or ``vamos attach`` adds one).

    .. code-block:: text

        vamos --no-scsi-device -F wb.adf myprog

Program and process
-------------------

``-x``, ``--shell``
    Run an Amiga Shell instead of a binary. This is a shortcut for
    ``-M shell``. Positional arguments are joined into a command line that the
    shell runs first (see ``--shell-from`` and ``--shell-exit`` for the input
    order); ``-R``/``--raw-arg`` parses the single positional as an Amiga
    command line.

    .. code-block:: text

        vamos -x
        vamos -x dir work:

``--shell-bin NAME``
    Set the Amiga path of the Shell seg loaded by ``-x``/``-M shell``
    (default: ``L:shell-seg``).

    .. code-block:: text

        vamos -x --shell-bin wb:l/Shell-Seg

    The option applies to the shell mode only: a plain ``proc`` run does not
    load a shell with it and ignores it. When a program asks for a shell with
    ``SystemTagList(cmd, SYS_UserShell)`` and no shell seg is available (a plain
    ``proc`` run without ``L:shell-seg`` mounted), vamos warns and runs ``cmd``
    as an ordinary process instead (see :doc:`running`).

``-f FILE``, ``--shell-from FILE``
    Read shell commands from ``FILE`` before the interactive shell starts
    (default: ``S:Vamos-Startup``). Both Amiga and host paths are accepted; a
    host path is mapped to an Amiga path. If the file does not exist the shell
    starts interactively. Any positional command line is read after this file.

    .. code-block:: text

        vamos -x --shell-from wb:s/startup-sequence
        vamos -x --shell-from /home/me/startup

``-X``, ``--shell-exit``
    Exit the shell once the input has been read instead of going interactive.
    ``-X`` implies ``-x`` (an exit flag only makes sense for a shell), so it is
    enough on its own. Without a command line the ``--shell-from`` file is the
    input; the startup file is also used as the shell's standard input, so a
    command that reads standard input consumes the rest of the file. With a
    positional command line the shell reads the startup file first and then the
    command line. Useful to run a startup script as a batch job.

    .. code-block:: text

        vamos -X --shell-from wb:s/startup-sequence
        vamos -X dir work:

``-P``, ``--pure-ami-paths``
    Do not interpret the program name as a host-system path.

    .. code-block:: text

        vamos -P sys:c/myprog

``-R``, ``--raw-arg``
    Parse the single positional string as an Amiga command line, preserving
    Amiga-style quoting.

    .. code-block:: text

        vamos -R -- 'myprog "argument with spaces"'

``-M MODE``, ``--mode MODE``
    Select an execution mode. Available modes are ``proc``, ``shell`` and
    ``test``; ``list`` prints the available modes.

    .. code-block:: text

        vamos -M list

``-s KIB``, ``--stack-size KIB``
    Set the program stack size in KiB (default: 8).

    .. code-block:: text

        vamos -s 32 myprog

``--set-var NAME=VALUE``
    Set an AmigaDOS local variable before execution; repeat as needed.

    .. code-block:: text

        vamos --set-var MODE=fast --set-var DEST=ram: myprog

``PROGRAM [ARG ...]``
    The positional program name and its arguments.

    .. code-block:: text

        vamos myprog input.dat

Python commands
---------------

A ``*.py`` file with a Python shebang runs like an Amiga program; see
:doc:`commands`.

``--resident-dir DIR``
    Publish every top-level ``*.py`` in the host directory ``DIR`` as a resident
    command, named after the file without ``.py``. Repeat for more directories.

    .. code-block:: text

        vamos -x --resident-dir ./my-commands

``--no-internal-commands``
    Do not register the built-in commands (see :doc:`commands`).

    .. code-block:: text

        vamos -x --no-internal-commands

Machine and hardware
--------------------

``-b CONFIG``, ``--backend CONFIG``
    Select the machine backend. The default backend is ``machine68k``.

    .. code-block:: text

        vamos -b name:rmachine68k,host:localhost,port:18861 myprog

``-C CPU``, ``--cpu CPU``
    Select the CPU (``68000``, ``68020``, ``68030`` or ``68040``; short forms
    such as ``00``, ``20``, ``30`` and ``40`` are also accepted).

    .. code-block:: text

        vamos -C 68020 myprog

``-m KIB``, ``--ram-size KIB``
    Set emulated low RAM in KiB (default: 1024). Exec publishes this allocator
    as Fast RAM through its memory list, with live free chunks. Allocations are
    rounded to eight bytes; this is not chipset DMA memory.

    A 32-bit CPU can also use a high RAM block above the hardware register
    ranges; write ``-m KIB+HIKIB`` to set the low and the high size at once.

    .. code-block:: text

        vamos -m 8192 myprog
        vamos -C 68020 -m 8192+262144 myprog

``--hiram-size KIB``
    Set the size of the optional 32-bit high RAM ("hi RAM") block in KiB
    (default: 0, disabled). It requires a 32-bit CPU (68020 or later) and is
    published as a second Fast RAM ``MemHeader``, so the guest allocates low
    RAM first and only spills into hi RAM once low RAM is exhausted. Giving
    both ``-m KIB+HIKIB`` and ``--hiram-size`` is an error.

    .. code-block:: text

        vamos -C 68020 -m 8192 --hiram-size 262144 myprog

``--hiram-base ADDR``
    Set the base address of the high RAM block (default: ``0x40000000``, the
    conventional Zorro III RAM base). It must be 64 KiB aligned and must not
    overlap low RAM or any fixed hardware register/ROM window; the block is
    capped at 1 GiB. An out-of-range value is rejected rather than clamped.
    Only used when the high RAM size is non-zero.

    .. code-block:: text

        vamos -C 68020 -m 8192 --hiram-size 262144 --hiram-base 0x50000000 myprog

``-e EXCEPTION:MODE,...``, ``--hw-exception EXCEPTION:MODE,...``
    Choose ``ignore``, ``log`` or ``abort`` handling for CPU exceptions.

    .. code-block:: text

        vamos -e zero_div:abort,bus:log myprog

    Accepted exception names are ``bus``, ``address``, ``illegal``,
    ``zero_div``, ``chk``, ``trapv``, ``priv``, ``trace``, ``line_a``,
    ``line_f``, ``irqs`` and ``traps``.

``-H MODE``, ``--hw-access MODE``
    Handle direct hardware-address access with ``emu``, ``ignore``, ``abort``
    or ``disable``. In ``emu`` mode, absent motherboard devices at
    $DA0000-$DEFFFF read as all ones and ignore writes; the absent Kickstart
    image at $F80000-$FFFFFF reads as zero. These are probe defaults, not
    chipset emulation. ``abort`` rejects these accesses and ``ignore`` reads
    zero.

    .. code-block:: text

        vamos -H abort myprog

``--rom FILE``
    Load a Kickstart ROM image and serve its bytes from the ROM window at
    $F80000-$FFFFFF. By default that window reads as zero. Some programs and
    native libraries (for example ``xvs.library``) read the Kickstart version
    directly from ROM during init and need the real image. Encrypted images
    (``AMIROMTYPE1``) are decoded with a ``rom.key`` next to the file.

    .. code-block:: text

        vamos --rom kick31.rom myprog

``--rom-fake``
    Serve a synthetic Kickstart ROM that carries only the version information
    (header, ROM and Exec version, version banner, footer and checksum). Some
    native programs and libraries (for example ``xvs.library`` and
    VirusExecutor) read the Kickstart version directly from the ROM window
    during init and need a ROM there, even though they use none of its code.
    Use this when you have no Kickstart image at hand. If ``--rom`` is given
    too, the real image takes precedence.

    .. code-block:: text

        vamos --rom-fake myprog

The synthetic system reports PAL timing with 50 Hz vertical and supply
frequencies. The E-clock frequency is 709,379 Hz, matching the counter returned
by ``timer.device/ReadEClock``. The counter advances from host monotonic time;
vamos does not emulate the CIA oscillator.

Libraries and devices
---------------------

``-O OPTIONS``, ``--lib-options OPTIONS``
    Configure a library or device as ``<name>=<key>:<value>``. Separate settings
    with commas, libraries/devices with ``+``, or repeat ``-O``. Supported modes
    include ``auto``, ``vamos``, ``amiga``, ``fake`` and ``off``.

    .. code-block:: text

        vamos -O icon.library=mode:off,version:40 myprog

    See :doc:`../dev/lib` for the library modes and the config-file sections.

``--no-globvec``
    Do not build the BCPL Global Vector in ``dos.library``. Old AmigaDOS 1.x
    BCPL programs (the 1.x ``CLI``/``Shell-Seg``, BCPL ``l/`` handlers and most
    1.x ``C:`` commands) need it; when you only run C/assembler binaries,
    skipping it saves a little setup time and memory.

    .. code-block:: text

        vamos --no-globvec myprog

Console
-------

``--console-backend BACKEND``, ``-G BACKEND``
    Select the host backend the ``CONSOLE:`` ESC-code translator uses. ``auto``
    (the default) picks the best available: terminfo on a Unix terminal, or
    virtual-terminal processing on Windows, then plain ANSI, then the dumb
    fallback. ``term``, ``ansi`` and ``dumb`` force that backend without
    probing, and fail with an error if it is not available (for example
    ``term`` when there is no terminfo entry and no Windows VT support).
    ``full`` selects the curses full-screen console, which interprets the
    Amiga stream into an in-memory screen and repaints it on the host's
    alternate screen, so programs that address the screen directly (move the
    cursor, erase regions, scroll, colour cells) render correctly. It needs the
    host ``curses`` module and a real terminal and fails with an error
    otherwise. ``sdl`` is the same full-screen console drawn in a resizable SDL
    window (the bundled Topaz font); it needs the ``sdl2`` bindings and fails
    with an error otherwise.

    .. code-block:: text

        vamos --console-backend term myprog
        vamos -G dumb myprog
        vamos --console-backend full myprog
        vamos --console-backend sdl myprog

    The option is also available as the ``backend`` key in the ``console``
    config section. See the capabilities section in :doc:`console`.

``--console-scale N``
    Set the pixel replication factor of the SDL console window (the ``sdl``
    backend). One cell is ``N`` times the Topaz font size, so the window is
    ``columns * 8 * N * aspect_x`` by ``rows * 8 * N * aspect_y`` pixels. The
    default is ``2``. Resizing the window only changes the console in whole
    columns/rows: the window snaps to an exact cell multiple.

    .. code-block:: text

        vamos --console-backend sdl --console-scale 4 myprog

    The option is also available as the ``scale`` key in the ``console``
    config section.

``--console-aspect RATIO``
    Set the pixel aspect of the SDL console window (the ``sdl`` backend):
    ``square`` (square cells) or ``4:3`` (the default), which makes each cell
    four wide by three tall. The ratio is normalised by its larger component,
    so ``4:3`` gives a ``1 x 0.75`` pixel aspect. It only affects the ``sdl``
    backend; the other backends ignore it.

    .. code-block:: text

        vamos --console-backend sdl --console-aspect square myprog

    The option is also available as the ``aspect`` key in the ``console``
    config section.

``--console-palette COLOURS``
    Set the Amiga console colours: eight comma separated host colour indices
    (``0``-``255``) for the Amiga colour registers ``0``-``7``. An empty value
    selects the built-in Workbench approximation. See the colour palette
    section in :doc:`console`.

    .. code-block:: text

        vamos --console-palette 7,0,15,4,9,10,14,13 myprog

    The option is also available as the ``palette`` key in the ``console``
    config section.

``--no-medium-mode``
    Disable the medium-mode console. The ``CONSOLE:`` handler then reports
    ``SetMode(2)`` as unsupported, so a shell that would otherwise use medium
    mode (the 3.2 V47 shell) stays in the plain cooked console: the host
    terminal does the line editing and echo, and the shell's history and
    file-name completion are unavailable. Medium mode is enabled by default
    (see the interactive console section in :doc:`running`).

    .. code-block:: text

        vamos --no-medium-mode --shell-bin Shell-Seg myprog

    The option is also available as the ``medium_mode`` key in the ``console``
    config section.

``--no-ctrl-signals``
    Do not deliver the console break signals. By default, pressing ``Ctrl+C``,
    ``Ctrl+D``, ``Ctrl+E`` or ``Ctrl+F`` on the console raises the matching
    Amiga break signal (``SIGBREAKF_CTRL_C``/``D``/``E``/``F``) for the process
    that is reading the console, in every mode. To do so the console takes over
    the interactive input from the host terminal from the start (it keeps the
    tty raw and runs its own line editor). With ``--no-ctrl-signals`` the old
    behaviour is kept: the host terminal owns the input until medium mode is
    used and ``Ctrl+C`` interrupts the host process (``vamos`` itself).

    .. code-block:: text

        vamos --no-ctrl-signals myprog

    The option is also available as the ``ctrl_signals`` key (``on``/``off``)
    in the ``console`` config section.

``--raw-console``
    Treat the console as a raw BBS door connection: a byte stream of single
    keys with no line editing and no echo, which is what a BBS hands a door
    program. Many doors never call ``SetMode()`` and rely on it. A terminal is
    put into raw mode when the program first opens the console and stays raw
    whatever ``SetMode()`` asks for (``Ctrl+C`` reaches the program as the byte
    ``0x03``). A pipe or socket on standard input/output becomes an interactive
    stream: ``IsInteractive()`` is true, ``WaitForChar()`` polls it and the
    bytes pass through unconverted. Without the option a pipe is a plain
    non-interactive file. See :ref:`bbs-doors` in :doc:`running`.

    .. code-block:: text

        vamos --raw-console -V door:doors/mydoor -- MyDoor

    The option is also available as the ``raw_console`` key (``on``/``off``)
    in the ``console`` config section.

Every handler is reachable through its own packet port, so every file system
volume -- a host directory or an in-memory ``ram`` volume -- has a DOS device
entry with a matching handler port. Their capacity comes from the backing file
system (the host filesystem, or the ``ram`` handler's nominal size), so host
mounts on the same filesystem report overlapping space. The ``NIL:`` and
``CONSOLE:`` devices get a device entry backed by their own handler port too
(the ``NIL:`` sink and the console), with no startup message. None of these
entries represent physical block devices and they have no block geometry.

Serial
------

``--serial SPEC``
    Add one ``serial.device`` unit backed by the host transport named in
    ``SPEC``. The option is repeatable: each occurrence configures one unit, and
    the unit number is the occurrence's position in the list (the first
    ``--serial`` is unit ``0``, the next unit ``1``, and so on) unless the spec
    overrides it with ``?unit=N``. Without ``--serial`` the ``serial.device``
    is absent; a guest ``OpenDevice("serial.device", ...)`` then fails with
    ``IOERR_OPENFAIL``. Opening an unconfigured unit fails the same way.

    The transport is ``KIND[:ARGS][?OPTIONS]``. The available kinds are:

    ``loopback``
        A self-contained unit with no host transport: the guest reads back
        exactly the bytes it wrote. Useful for tests and for a program that only
        needs a working ``serial.device``.

    ``stdio``
        The vamos process' own standard input and output. Add ``?raw=1`` to put
        the host terminal into raw mode for the unit's lifetime, so single keys
        arrive without line buffering or echo.

    ``uds:PATH``
        A Unix domain socket at ``PATH``. ``serial.device`` binds and listens;
        one client is served at a time, and the guest reads what the client
        sends and writes what the client receives.

    ``tcp:[HOST:]PORT``
        A listening TCP socket, by default on ``127.0.0.1`` (``tcp:1234``); give
        an explicit host as ``tcp:HOST:PORT`` or ``tcp:[IPv6]:PORT``. As with
        ``uds:``, one client is served at a time. Use ``?reconnect=0`` to stop
        the socket from accepting a new client after the first one disconnects
        (by default it keeps listening).

    ``serial:PORT``
        A real host serial port through the optional ``pyserial`` package
        (install with ``pip install 'amitools[serial]'``). Without it the
        ``serial:`` transport reports that ``pyserial`` is missing.

    .. code-block:: text

        vamos --serial loopback myprog
        vamos --serial uds:/tmp/ser.sock --serial tcp:1234 myprog
        vamos --serial 'tcp:1234?reconnect=0' --serial 'serial:/dev/ttyUSB0' myprog

    ``CMD_READ`` completes with the first bytes that are available, so
    ``io_Actual`` may be smaller than ``io_Length``; a read issued with
    ``SendIO`` while the input buffer is empty stays pending until input
    arrives (or ``AbortIO``/``CMD_RESET``/``CMD_FLUSH`` aborts it). ``SDCMD_QUERY``
    reports the line status and the number of unread bytes, ``SDCMD_SETPARAMS``
    validates and stores the serial parameters, and ``SDCMD_BREAK`` sends a
    break.

    The option is also available as the ``units`` list in the ``serial`` config
    section:

    .. code-block:: ini

        [serial]
        units=loopback,tcp:1234

    or, with one entry per line, in a JSON configuration:

    .. code-block:: json

        {
          "serial": {
            "units": ["loopback", "uds:/tmp/ser.sock"]
          }
        }

Logging
-------

``-l SETTINGS``, ``--logging SETTINGS``
    Set channel levels as comma-separated ``<channel>:<level>`` pairs. Use
    ``all:debug`` for every channel.

    .. code-block:: text

        vamos -l dos:info,exec:debug myprog

``-L FILE``, ``--log-file FILE``
    Write log messages to a file instead of standard output.

    .. code-block:: text

        vamos -L vamos.log myprog

``-v``, ``--verbose``
    Enable more verbose main logging.

    .. code-block:: text

        vamos -v myprog

``-q``, ``--quiet``
    Reduce logging output.

    .. code-block:: text

        vamos -q myprog

``--no-ts``
    Omit timestamps from log messages.

    .. code-block:: text

        vamos --no-ts myprog

Logging levels are ``debug``, ``info``, ``warn``, ``error``, ``fatal`` and
``off``. Channels include ``main``, ``mode``, ``mem``, ``mem_map``,
``mem_alloc``, ``mem_int``, ``instr``, ``lib``, ``libmgr``, ``path``, ``file``,
``lock``, ``doslist``, ``handler``, ``segload``, ``dos``, ``exec``, ``proc``,
``prof``, ``tp``, ``utility``, ``hw``, ``math``, ``machine``, ``schedule``,
``intuition`` and ``timer``. See :doc:`debugging` for how to use them.

Tracing
-------

``-I``, ``--instr-trace``
    Trace executed instructions.

    .. code-block:: text

        vamos -I myprog

``-t``, ``--memory-trace``
    Trace CPU memory accesses; this can be slow.

    .. code-block:: text

        vamos -t -l mem:info myprog

``-T``, ``--vamos-ram-trace``
    Also trace vamos's internal RAM accesses.

    .. code-block:: text

        vamos -T -l mem:info myprog

``-r``, ``--reg-dump``
    Include register dumps in instruction traces.

    .. code-block:: text

        vamos -I -r myprog

``-B``, ``--labels``
    Add memory labels to tracing output.

    .. code-block:: text

        vamos -t -B -l mem:info myprog

See :doc:`debugging` for the trace output format and the label manager.

Profiling and scheduling
------------------------

``--profile``
    Enable vamos profiling.

    .. code-block:: text

        vamos --profile myprog

``--profile-libs NAMES``
    Profile named libraries/devices or ``all``; may be repeated.

    .. code-block:: text

        vamos --profile --profile-libs exec.library,dos.library myprog

``--profile-lib-calls``
    Record individual library calls.

    .. code-block:: text

        vamos --profile --profile-lib-calls myprog

``--profile-file FILE``
    Save profile data to a file.

    .. code-block:: text

        vamos --profile --profile-file profile.json myprog

``--profile-file-append``
    Append profile data to an existing profile file.

    .. code-block:: text

        vamos --profile --profile-file profile.json --profile-file-append myprog

``--profile-dump``
    Dump profile results to the log.

    .. code-block:: text

        vamos --profile --profile-dump myprog

``--slice-cycles N``
    Set the duration of a scheduler slice in m68k cycles (default: 100000).
    This sets the scheduling quantum; it is not a maximum execution-cycle
    limit.

    .. code-block:: text

        vamos --slice-cycles 50000 myprog

See :doc:`debugging` for the profile file format and the ``vamostool libprof``
post-processing commands.

Display backends
----------------

* ``--display-scale N`` or ``--display-scale XxY``: Scale host windows by
  integer factors from 1 to 8 (default: 1). Guest dimensions are unchanged.
* ``--display-aspect square`` or ``--display-aspect 4:3``: Use independent
  axis scales, or present the entire window at 4:3 using its scaled width.
  The default is ``square``. For example:
  ``vamos --display-scale 2 --display-aspect 4:3 myprog``.

* ``-g null|sdl|png``, ``--display-backend null|sdl|png``: Select a headless null backend that opens
  no host window and writes no files (the default), interactive SDL windows, or
  offline PNG frames. The null backend needs no SDL and is meant for CI or
  scripted runs that only need the guest to execute.
* ``--display-output PATH``: PNG output directory (default ``vamos-frames``).
  Files are named ``window-0001.png`` and contain the latest guest-resolution
  frame for each window. The PNG backend requests normal guest window closure
  at idle. The null backend ignores this setting. INI settings are ``backend``
  and ``output`` in ``[display]``.

Server mode (``vamosd`` / ``vamos-rcli``)
-----------------------------------------

``vamosd`` runs the emulated machine and serves one session per connection;
``vamos-rcli`` connects to it. Both read the usual ``.vamosrc`` -- the machine
setup for ``vamosd``, the ``[server]``/``[client]`` sections for both -- and
accept ``-H``/``--host`` and ``-p``/``--port``, which fall back to the
``VAMOS_HOST``/``VAMOS_PORT`` environment variables and then the configuration
default. The default port is ``6800``. See :doc:`running` for the workflow.

``-H HOST``, ``--host HOST``
    Bind (``vamosd``) or connect (``vamos-rcli``) to this address. Default
    ``127.0.0.1``.

    .. code-block:: text

        vamosd -H 127.0.0.1

``-p PORT``, ``--port PORT``
    Bind or connect to this TCP port. Default ``6800``.

    .. code-block:: text

        vamos-rcli -p 6800

``--unix PATH``
    Use the Unix domain socket at ``PATH`` instead of TCP: ``vamosd`` binds it
    and ``vamos-rcli`` connects to it.

``--auth-token TOKEN``
    Require (``vamosd``) or present (``vamos-rcli``) this shared-secret token
    during the framed handshake. ``vamosd`` refuses a session that does not
    present the matching token; the token is also read from ``VAMOS_TOKEN``.
    Enabling a token forces the raw fallback off. See :ref:`server-auth` in
    :doc:`running`.

    .. code-block:: text

        vamosd --auth-token s3cret
        vamos-rcli --auth-token s3cret

``--auth-token-file FILE``
    Read the token from ``FILE`` instead of taking it on the command line
    (keeps it out of the shell history and ``ps``); a single trailing newline is
    stripped. A missing or empty file is an error. Mutually exclusive with
    ``--auth-token`` at the same level.

    .. code-block:: text

        vamosd --auth-token-file /etc/vamos/token

``vamosd`` only:

``--backlog N``
    Listen backlog (default 8).

``--session shell|proc``
    Session kind used for *raw* (non-framed) connections. A ``proc`` session
    needs a command from the client, so it is rarely useful for a raw
    connection. Default ``shell``.

``--no-shell``, ``--no-proc``
    Refuse shell / proc sessions.

``--no-raw-fallback``
    Refuse connections that do not open with the protocol banner.

``--detect-timeout MS``
    How long to wait for the protocol banner before treating a connection as
    raw (default 500 ms).

``--one-shot``
    Exit after the first session.

``--idle-timeout SEC``
    Reap a session that is waiting for input whose client has not sent
    anything for this many seconds (default 0 = off). A session whose process
    is still running is never reaped.

``--max-clients N``
    Maximum number of live sessions (default 0 = unlimited). A connection
    accepted past the limit is refused with a protocol error (``ERROR`` +
    ``CLOSE``); a raw connection is simply dropped.

``--max-frame N``
    Maximum protocol frame payload (default 65536).

``--tls-cert FILE``, ``--tls-key FILE``
    Serve TLS: the certificate chain (PEM) and its private key. Both are
    required to enable TLS. TLS forces the raw fallback off (a raw connection
    cannot encrypt).

    .. code-block:: text

        vamosd --tls-cert server.pem --tls-key server.key

``--tls-ca FILE``
    Additionally require every client to present a certificate signed by this
    CA (mutual TLS).

    .. code-block:: text

        vamosd --tls-cert server.pem --tls-key server.key --tls-ca ca.pem

``vamosd`` also takes the full machine/runtime configuration that ``vamos``
takes -- ``-V``/``--volume``, ``-a``/``--assign``, ``-C``/``--cpu``,
``-m``/``--ram-size``, ``--shell-bin``, the path/disk/libs/dos/trace options,
the shared logging options and so on. The only exceptions are ``vamos``'s
run-mode options (``-M``/``--mode``, ``-x``/``--shell``, ``-X``/``--shell-exit``,
``-R``/``--raw-arg`` and the command itself): the session kind and its command
are requested per connection. Because ``vamosd`` uses ``-H``/``--host`` and
``-p``/``--port`` for the server, the two runtime options that share those
short forms keep only their long form (``--hw-access``, ``--path``).

``vamos-rcli`` only:

``--proc``
    Run one command (the positional command line) instead of an interactive
    shell. The command is a pure Amiga path/line; host paths are not
    translated.

``--ping-interval SEC``
    Send a keepalive ping every ``SEC`` seconds (default off).

``--tls``
    Connect with TLS.

``--tls-ca FILE``
    Verify the server certificate against this CA (PEM) instead of the system
    trust store.

``--tls-no-verify``
    Do not verify the server certificate or its hostname (a self-signed
    server).

``--tls-server-name NAME``
    Verify the server against this hostname instead of the connect host.

``--tls-cert FILE``, ``--tls-key FILE``
    Present a client certificate (PEM) and its key for a server that requires
    one (mutual TLS).

    .. code-block:: text

        vamos-rcli --tls --tls-ca ca.pem
        vamos-rcli --tls --tls-no-verify

The same settings can be given in the ``[server]`` and ``[client]`` sections of
the configuration file:

.. code-block:: ini

    [server]
    host=127.0.0.1
    port=6800
    unix=
    backlog=8
    session=shell
    allow_shell=true
    allow_proc=true
    raw_fallback=true
    detect_timeout_ms=500
    one_shot=false
    idle_timeout=0
    max_clients=0
    max_frame=65536
    auth_token=
    auth_token_file=
    tls_cert=
    tls_key=
    tls_ca=

    [client]
    host=127.0.0.1
    port=6800
    unix=
    proc=false
    auth_token=
    auth_token_file=
    tls=false
    tls_ca=
    tls_verify=true
    tls_server_name=
    tls_cert=
    tls_key=

