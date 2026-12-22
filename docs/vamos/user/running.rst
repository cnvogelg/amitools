Running programs
================

Program and arguments
---------------------

A typical vamos call to run a program looks like this:

.. code-block:: text

    vamos ami_bin arg1 arg2 ...

with ``ami_bin`` being the Amiga binary and ``arg1 arg2 ...`` being command line
arguments for the binary.

If you want to pass vamos options then provide them before the Amiga binary:

.. code-block:: text

    vamos -V myvol:~ ami_bin

If you want to use dashes (``-``) in your Amiga command line then terminate the
vamos option list with a double dash (``--``) first:

.. code-block:: text

    vamos -V myvol:~ -- ami_bin -my-amiga-option

On Linux the kernel can run an Amiga program without the ``vamos`` prefix at
all, by registering the executable format with ``binfmt_misc``; see
:doc:`binfmt`.

Program search path
-------------------

The given ``ami_bin`` Amiga executable is searched for at a number of places:

* if no local/abs path is given then the ``path`` is searched (see
  :doc:`options`)
* or the current working directory
* if a path is given then vamos tries to match an Amiga path first
* finally a system path is matched that is later converted to an Amiga path
  automatically (disable this option with ``pure_ami_paths=True``)

Run a Shell
-----------

In addition to running regular Amiga executables, vamos is also able to run a
real Amiga Shell. As a binary you need an original ``Shell-Seg``: either a
modern C shell (2.x–3.2.1) or the old BCPL shell from AmigaOS 1.3.

Run vamos with the ``-x`` switch (a shortcut for ``-M shell``) to start a shell:

.. code-block:: text

    vamos -x
    1.SYS:>

The shell seg is loaded from ``L:shell-seg`` by default; use ``--shell-bin`` to
name it explicitly:

.. code-block:: text

    vamos -x --shell-bin wb:l/Shell-Seg

If available the shell reads the file ``S:Vamos-Startup`` as its startup
configuration file. Use ``--shell-from`` to name another file; both Amiga and
host paths are accepted:

.. code-block:: text

    vamos -x --shell-from wb:s/startup-sequence
    vamos -x --shell-from /home/me/startup

Positional arguments are joined into a command line that the shell runs after
the startup file and before it goes interactive:

.. code-block:: text

    vamos -x dir work:
    vamos -x --shell-from wb:s/startup-sequence echo hello

Add ``-X``/``--shell-exit`` to exit once that input has been read instead of
staying interactive, for example to run a startup script as a batch job. The
startup file then also serves as the shell's standard input. ``-X`` implies
``-x``, so it is enough on its own:

.. code-block:: text

    vamos -X --shell-from wb:s/startup-sequence
    vamos -X dir work:

A program running under the shell can open a *new* shell with
``SystemTagList(NULL, SYS_UserShell, ...)`` -- this is what ``C:NewCLI`` and
``NewShell`` do. vamos starts a fresh shell process that reads the command file
passed as ``SYS_CmdStream`` (``C:NewCLI`` uses ``S:Shell-Startup``) before it
goes interactive, and with ``SYS_Asynch`` returns at once, so the caller keeps
running while the new shell is in the background.

A program that is not running under a shell can still start a background
process with ``Run``, which is a shell built-in with no file in ``C:``. When
``SystemTagList()`` or ``Execute()`` gets a ``Run`` command line and no ``Run``
command is on the command path, vamos does what the built-in does: it starts
the rest of the line as a process of its own and returns ``0`` at once. Run's
redirection (``Run >NIL: <NIL: prog``) or the ``Execute()`` handles become the
process's input and output, and ``[CLI n]`` is printed there. BBS doors such as
Operation: Elimination start their server this way.

A program can also ask for a shell with ``SystemTagList(cmd, SYS_UserShell)``.
vamos runs ``cmd`` through the user shell seglist as its own process, so the
command gets the full shell semantics -- redirection and the shell's built-ins
-- and the call returns the command's return code (the shell's ``RC``), not the
shell process's own exit status. A plain ``proc`` run has no user shell (mount
``L:shell-seg`` to provide one), so it warns and falls back to an ordinary
process, and a tool that passes ``SYS_UserShell`` only to get a parsed command
line, such as the SAS/C ``smake`` recipes, keeps working. Only the shell's own
``Run``/``Execute`` built-ins run a command through the *current* shell (they
pass no command string).

Interactive console
~~~~~~~~~~~~~~~~~~~

The shell reads its command line from the AmigaDOS console. The console has
three input buffer modes, selected by the shell with ``SetMode()``:

* *cooked* (``0``): the console edits and echoes the line and only delivers
  complete lines;
* *raw* (``1``): no editing or echo, bytes pass through unchanged;
* *medium* (``2``): cooked editing, but a few keys (cursor up/down, ``TAB``,
  ...) are reported immediately to the reading program as *TAB Report*
  sequences, so the program can implement history and completion.

The AmigaOS 3.2 (V47) shell switches the console to medium mode while it reads
a line. It uses the reports to run its command history and its file-name/command
completion, and feeds the result back into the console with an ``ACTION_FORCE``
packet.

While the console is cooked the host terminal does the line editing and echo.
The first time the shell switches the console to medium mode, vamos engages the
*full* medium-mode console: it keeps the host terminal raw and runs its own line
editor, emits the TAB Report sequences and applies the shell's ``ACTION_FORCE``
replies. No switch is needed -- a shell that never uses medium mode (the
2.x–3.1.4 C shells and the 1.3 BCPL shell) keeps the plain cooked console.

With a shell that supports medium mode (the 3.2 V47 shell) this enables:

* command history with the cursor up/down keys;
* history search (``Shift``+cursor, ``Ctrl+R``, ``Ctrl+B`` to rewind);
* file-name and command completion with ``TAB`` / ``Shift+TAB``;
* line editing with the cursor left/right keys, ``Home``/``End``, and the
  usual control keys (``Ctrl+A``/``E``, ``Ctrl+K``/``U``/``W``/``Y``, ...).

.. code-block:: text

    vamos -x --shell-bin wb:l/Shell-Seg

Pass ``--no-medium-mode`` (or set ``medium_mode=false`` in the ``console``
config section) to turn medium mode off: the console then answers ``SetMode(2)``
as unsupported and the shell stays in the cooked console (see :doc:`options`).

Break signals
~~~~~~~~~~~~~

Pressing ``Ctrl+C``, ``Ctrl+D``, ``Ctrl+E`` or ``Ctrl+F`` on the console raises
the matching Amiga console break signal (``SIGBREAKF_CTRL_C``, ``..._D``,
``..._E``, ``..._F``) for the process that is reading the console, exactly like
a real console device. This happens in every mode, whether or not the program
uses medium mode.

A raw host terminal does not do this by itself: the kernel turns ``Ctrl+C`` into
``SIGINT`` (which would interrupt ``vamos`` itself) and treats ``Ctrl+D`` as
end-of-input. So while ``ctrl_signals`` is on (the default) the console takes
over the interactive input from the start: it keeps the host terminal raw and
runs its own line editor, which also does the cooked line editing and echo.
Programs that never touch the console keep the host terminal untouched.

Pass ``--no-ctrl-signals`` (or set ``ctrl_signals=off`` in the ``console`` config
section) to keep the old behaviour: the host terminal owns the input until
medium mode is used, and ``Ctrl+C`` interrupts the host process (``vamos``
itself) instead of signalling the emulated process.

.. code-block:: text

    vamos --no-ctrl-signals myprog

.. _bbs-doors:

BBS doors
~~~~~~~~~

A BBS door program talks to its caller through the console, which the BBS
makes a raw connection: every key arrives at once, nothing is echoed and there
is no line editing. Many doors (Grotte, Battle Grounds) rely on that and never
call ``SetMode()``, so on the default cooked console they wait for a key that
the host line editor holds back until ``Return``.

Pass ``--raw-console`` (or set ``raw_console=on`` in the ``console`` config
section) to run such a door. On a terminal the console starts raw and stays raw, so
``Ctrl+C`` reaches the door as the byte ``0x03``. The door can also be run
behind a pipe or socket, the way a BBS or a telnet server hands over a
connection: the console is then interactive, ``WaitForChar()`` polls the
stream, and the bytes (ANSI, CP437 art) pass through without conversion.

.. code-block:: text

    vamos --raw-console -V bg:doors/BattleGrounds -a s:bg: -- bg Test User

Server mode
-----------

``vamos`` can also run as a *server* that keeps one emulated Amiga alive and
serves a fresh session to each connection. The server is the ``vamosd`` tool;
the ``vamos-rcli`` tool connects to it and presents the console. This lets a
slow-to-start machine be shared by many short client runs.

Start the server (it binds the loopback address by default):

.. code-block:: text

    vamosd -V wb:$HOME/amiga/wb -V work:$HOME/amiga/work -H 127.0.0.1 -p 6800

and connect a client from another terminal:

.. code-block:: text

    vamos-rcli -H 127.0.0.1 -p 6800

``vamos-rcli`` gives you the same interactive shell console as ``vamos -x``:
the console engine runs on the server, which keeps the emulated console and runs
the line editor (history, completion, the break keys), while the client is a
thin byte terminal that only moves bytes and keeps your local terminal raw. Add
``--proc`` to run a single command instead of an interactive shell and exit when
it finishes:

.. code-block:: text

    vamos-rcli --proc -H 127.0.0.1 -p 6800 -- dir work:

Both tools take ``-H``/``--host`` and ``-p``/``--port``; when they are not given
the ``VAMOS_HOST`` and ``VAMOS_PORT`` environment variables are used, and then
the ``[server]``/``[client]`` configuration defaults (see :doc:`options`).

``vamosd`` takes the same machine configuration as ``vamos`` -- the volumes,
assigns, CPU and memory selection (``-C``, ``-m``), the shell seg
(``--shell-bin``), the disk and library options and so on -- except the
run-mode options (``-M``, ``-x``, ``-X``, ``-R`` and the command), because the
session kind and its command come from each connection. The two runtime options
whose short forms clash with the server's ``-H``/``-p`` are only available as
``--hw-access`` and ``--path``.

Each connection gets a fresh shell or command, but the *machine* is shared: the
volumes, assigns and libraries are set up once when the server starts, and
changes made at run time (``vamos mount``, ``vamos assign``, ...) persist for
later sessions. The current directory does *not* persist: every session starts
in the directory the server was started from. Every session has its own console,
so a break (``Ctrl+C``) reaches only the session that reads that console.

Several clients can be connected at the same time. Each session's process runs
as a task on the one shared scheduler and its console I/O yields, so a session
waiting at a prompt (or a slow client) does not stall the others. The machine
and the DOS state are shared, but every session has its own current directory
and its own console. Two sessions that write the same floppy or hard-disk image
can still interleave at a yield point, so treat a shared writable image as
single-user. ``[server] max_clients`` (``--max-clients``) caps how many sessions
may be live at once (a connection past the limit is refused) and
``[server] idle_timeout`` (``--idle-timeout``) reaps a session that is waiting
for input after its client stops sending; see :doc:`options`.

Stop the server with ``Ctrl+C`` (``SIGINT``) or ``SIGTERM``. It closes the
listen socket, tears the live sessions and the machine down in order and exits
with status 0, rather than unwinding with an interrupt traceback.

The server also accepts *raw* connections with no protocol banner, for example
from ``telnet`` or ``nc``. Such a connection runs the default session kind from
``[server] session`` (a shell by default) with a raw console, so it can be
driven by a script:

.. code-block:: text

    nc 127.0.0.1 6800

By default ``vamosd`` binds only the loopback address and allows a client to
request either a shell or an arbitrary command (``allow_proc``). A client that
can reach the port can run any command within the server's volumes, so bind
loopback only (the default) or enable authentication and TLS (below). Set
``allow_proc=false`` to serve shells only, and ``allow_shell=false`` to refuse
shells. When shell sessions are allowed, ``vamosd`` checks at startup that the
shell seg (``command.shell_bin``, ``L:shell-seg`` by default) can be loaded and
refuses to start otherwise, so a missing seg is reported once instead of failing
on every connection. See :doc:`options` for every ``[server]``/``[client]``
setting.

.. _server-auth:

Authentication and TLS
~~~~~~~~~~~~~~~~~~~~~~

By default ``vamosd`` has no authentication: any client that can reach the port
may open a session. Two independent mechanisms are available, both off by
default:

* a **shared-secret token** -- the client proves it is allowed to connect
  during the framed handshake;
* **TLS** -- encrypts the transport and authenticates the server (and, with a
  client certificate, the client).

The token is a bearer secret. Give the server a token with ``--auth-token`` (or
``[server] auth_token``), or keep it out of the shell history and ``ps`` by
reading it from a file with ``--auth-token-file`` (``[server]
auth_token_file``); a client presents the same token with ``--auth-token``,
``--auth-token-file`` or the ``VAMOS_TOKEN`` environment variable:

.. code-block:: text

    vamosd -V wb:$HOME/amiga/wb --auth-token s3cret
    vamos-rcli --auth-token s3cret

Over plain TCP the token travels in cleartext, so a token alone is only
meaningful on a trusted network; ``vamosd`` logs a warning when it binds a
non-loopback address with a token but no TLS. For an untrusted network, add TLS:
give the server a certificate chain and its key (``--tls-cert``/``--tls-key``)
and have the client trust the signing CA (``--tls-ca``):

.. code-block:: text

    vamosd --tls-cert server.pem --tls-key server.key
    vamos-rcli --tls --tls-ca ca.pem

``--tls-no-verify`` turns off certificate and hostname verification on the
client (for a self-signed server), and ``--tls-server-name`` sets the hostname
to verify against when it differs from the connect host. A server given
``--tls-ca`` additionally requires a client certificate signed by that CA
(mutual TLS); the client presents one with ``--tls-cert``/``--tls-key``.

A raw (non-framed) connection carries no handshake, so it can neither
authenticate nor encrypt; enabling a token or TLS therefore forces the raw
fallback off (``vamosd`` logs a warning). The raw ``telnet``/``nc`` access
described above is only available on an unauthenticated server.

Amiga escape sequences
----------------------

The Amiga console uses 8-bit ANSI codes: the single-byte ``CSI`` introducer
(``0x9b``) precedes every control sequence (erase line/display, cursor motion,
color, ...). A modern UTF-8 terminal expects the two-byte ``ESC [`` form
(``0x1b 0x5b``) and does not understand the bare ``0x9b``, so a program that
clears the screen or colors its output would leave stray characters behind.

When the console is written to a real terminal, vamos converts ``CSI`` to
``ESC [`` on the fly, so those sequences work as they do on an Amiga. The
conversion is only applied on the console output path: when the output is
redirected to a file or a pipe (or a program writes to a normal file) the bytes
pass through unchanged, so a capture keeps the original Amiga encoding.

Old AmigaDOS (BCPL) programs
----------------------------

AmigaDOS 1.0–1.3 was written in BCPL, not C: its command-line tools and file
system handlers do not ``jsr`` into a library but call through a *Global Vector*
(GV) of function pointers and use the BCPL calling convention. ``vamos`` builds
that Global Vector inside its ``dos.library``, so most old BCPL programs run
unmodified:

* the 1.3 ``Shell-Seg`` (the BCPL CLI), entered through the BCPL call-in;
* 1.x ``C:`` commands that are BCPL programs (for example ``Echo`` and
  ``Type``);
* 1.x ``l/`` handlers mounted with ``GlobVec = 0`` (the BCPL default), for
  example ``Ram-Handler``.

The Global Vector is built by default. If you only run C/assembler binaries,
``--no-globvec`` skips it and saves a little setup time and memory (see
:doc:`options`).

A BCPL process ends through the BCPL ``Exit``/``remProcess`` slot, so its exit
code is the value it passes there (or whatever its ``START`` routine left in
``D1``). The 1.3 shell has no built-in ``EndCLI``: it runs the BCPL ``C:EndCLI``
command, which ends the shell by setting ``cli_Background`` through the Global
Vector, exactly as on AmigaOS. ``readinput`` (the line reader that reads the
current input) is implemented as well; a few rarer slots -- the coroutine
helpers and the timer and system-request stubs -- remain unimplemented and
would fault if called.

Usage examples
--------------

Pick an Amiga binary (e.g. here the A68k assembler from Aminet) and run it:

.. code-block:: text

    > ./vamos a68k
    Source file name is missing.

    68000 Assembler - version 2.71 (April 16, 1991)
    Copyright 1985 by Brian R. Anderson
    AmigaDOS conversion copyright 1991 by Charlie Gibbs.

    Usage: a68k <source file>
     [-d[[!]<prefix>]]       [-o<object file>]
     ...
    Heap size default:  -w2047,1024

Yehaw! What has happened? vamos loaded the Amiga binary and ran it in the m68k
emulation; the output you see was generated by a68k itself.

Let's enable some verboseness during operation:

.. code-block:: text

    > ./vamos -v a68k
    19:14:26.661       main:   INFO:  setting up main memory with 1024 KiB RAM: top=100000
    19:14:26.661       main:   INFO:  loading binary: test_bin/a68k
    19:14:26.662       main:   INFO:  args: (2)
    19:14:26.692       main:   INFO:  setting up m68k
    19:14:26.694       main:   INFO:  start cpu: 002004
    ...
    19:14:26.705       main:   INFO:  done (284836 cycles in 0.0025s -> 114.19 MHz, trap time 0.0083s)

Wow! The m68k in the emulation is running really fast: 114 MHz. The trap time
mentioned there is the time spent in the library emulation of vamos written in
Python.

You can have more info during runtime by enabling logging channels with the
``-l`` switch:

.. code-block:: text

    > ./vamos -l dos:info,exec:info a68k
    19:18:10.840       exec:   INFO:  open exec.library V39
    19:18:10.843       exec:   INFO:  SetSignals: new_signals=00000000 signal_mask=00003000 old_signals=00000000
    19:18:10.845        dos:   INFO:  open dos.library V39
    ...
    19:18:10.846        dos:   INFO:  Write([FH:''(ami='*',sys='',nc=False)@00fe0058=B@003f8016], 0000ffa0, 29) -> 29
    ...

Now you see what library calls occurred and how they were handled by vamos.

Use ``-L <file>`` to redirect the logging into a file instead of stdout.

You can even look deeper inside the workings of vamos by enabling memory
tracing with ``-t`` (and ``-T`` for vamos' own memory accesses during traps).
You have to specify ``-t``/``-T`` to enable memory tracing at all and then
enable the according logging channels to see the traces. Memory tracing will
catch each memory access of the CPU emulation and redirects it to vamos. This is
very slow, so enable it only for debugging:

.. code-block:: text

    > ./vamos -t -T -l mem:info a68k
    19:23:36.033        mem:   INFO:  R(2): 0000f7c6: 4e70        TRAP  [@0000f5bc +0000020a exec.library] -306 [51]
    19:23:36.035        mem:   INFO:  R(4): 0000fa0c: 0000f4d8  Struct  [@0000f5bc +00000450 exec.library] ExecLibrary+276 = ThisTask(Task*)+0
    19:23:36.035        mem:   INFO:  R(4): 0000f570: 00000000  Struct  [@0000f4d8 +00000098 ThisTask] Process+152 = pr_CurrentDir(BPTR)+0
    ...

Now you can see every trapped library call and even access to in-memory
structures. It even labels every memory location with a source description
(library, code segment) and shows symbolic names of structure entries.

The lowest level is memory debugging on level ``debug``, where *every* access to
memory is logged:

.. code-block:: text

    > ./vamos -t -T -l mem:debug a68k
    19:26:47.022        mem:  DEBUG:  R(4): 00000000: 00001ff8          [@00000000 +00000000 zero_page]
    19:26:47.022        mem:  DEBUG:  R(2): 00002004: 48e7              [@00002004 +00000000 a68k:0:code]
    19:26:47.023        mem:  DEBUG:  W(4): 00001ff4: 00fc0000          [@00001000 +00000ff4 stack]
    ...

This output is very useful to see all code fetches and have a look at what code
is running now. Use a hunktool disassembly side by side to check out what is
going on or going wrong. See :doc:`debugging` for the full set of tracing,
label and profiling features.

That's it for now! Have fun playing with vamos!


Console key conversion
----------------------

``console.device`` supports opening unit -1 for ``RawKeyConvert`` without
creating a console window. ``RawKeyConvert`` is a port of ``keymap.library``'s
``MapRawKey`` (AROS ``rom/keymap``): it uses the built-in US keymap when the
caller passes a NULL ``struct KeyMap`` and the caller's own keymap otherwise.
It handles the plain, Shift, Alt and Control layers, Caps Lock, the
``KCF_STRING`` function and cursor keys (which expand to their ANSI escape
sequences, e.g. F1 is ``ESC 0 ~``), Alt/dead-key composition (through
``ie_Prev1DownCode``/``ie_Prev2DownCode``, e.g. Alt+F then ``a`` gives
``á``) and the keypad digits. It follows the ``InputEvent`` chain (which AROS
``MapRawKey`` does not), skips key releases and non-key events, and returns -1
on insufficient buffer space without writing beyond the supplied buffer.
Output is not NUL-terminated.

Window console units, console I/O beyond the ``CON:`` stream and the other
``keymap.library`` vectors (``MapRawKey``/``MapANSI`` themselves) are not
implemented; only the console.device ``RawKeyConvert`` entry point is. This
service is independent of SDL, graphics and Intuition.
