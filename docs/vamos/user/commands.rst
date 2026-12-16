Python commands
===============

A **Python command** is a plain ``*.py`` file that runs inside vamos like an
Amiga program. Its first line is a Python shebang; vamos recognizes the file,
presents it to the m68k side as a tiny stub and calls a Python function in the
host process. This lets you script an emulated AmigaOS environment, drive
libraries, or replace a Workbench command with Python code.

A command is not a host script: it runs in the middle of a vamos run and can
use the emulated ``dos.library`` and ``exec.library`` through the proxies handed
to it.

Running a command
-----------------

Run a command file directly, exactly like an Amiga binary:

.. code-block:: text

    vamos hello.py arg1 arg2

The command's ``main`` function receives the raw Amiga argument line and the
program name; its return value becomes the exit code:

.. code-block:: python

    # hello.py  ->  run with:  vamos hello.py world
    def main(ctx, arg_line, prog_name):
        ctx.stdout.writeln("Hello from %s!" % prog_name)
        if arg_line:
            ctx.stdout.writeln("args: %s" % arg_line.rstrip())
        return 0

``prog_name`` is the file name without the ``.py`` extension, so the same
command reports the same name whether it runs directly or from the shell. Like
a real AmigaDOS program the argument line ends with a newline; ``rstrip()`` it
before displaying it.

The ``ctx`` object
------------------

The first argument passed to ``main`` is a command context:

``ctx.stdout`` / ``ctx.stderr``
    Write-only text streams. Output is routed through the Amiga DOS console
    handles, so it shows up on the emulated console and is captured like any
    other program's output.

``ctx.dos`` / ``ctx.exec``
    The ``dos.library`` and ``exec.library`` proxies. Call them as normal
    library functions, e.g. ``ctx.dos.Output()``, ``ctx.dos.IoErr()`` or
    ``ctx.exec.AllocMem(64, 0)``.

``ctx.mem`` / ``ctx.alloc``
    The emulated memory and its allocator, for lower-level access.

``ctx.runner``
    The m68k code runner, to execute raw code if needed.

``ctx.name``
    The name of the running command.

Resident commands
-----------------

The Amiga shell finds commands in the DOS *resident* list and on its command
path. ``--resident-dir`` publishes a directory of Python files as resident
commands so the shell can run them by name:

.. code-block:: text

    vamos -x --resident-dir ./my-commands

Every top-level ``*.py`` in the directory becomes a command named after the
file without ``.py`` (``hello.py`` -> ``hello``). Files whose name starts with
``_`` and ``__init__.py`` are skipped, so a directory can also hold shared
helper modules. Inside the shell:

.. code-block:: text

    1.SYS:> hello world
    Hello from hello!
    args: world

The option may be repeated to publish several directories.

Executable commands
-------------------

A command file must look like a Python program (a ``#!`` shebang naming
``python``) and, when the shell searches for it by a bare name, it must be
marked executable:

* on a host directory volume the host *execute* permission is used (``chmod +x``),
* on any other volume (``ram:``, a disk image, ...) the Amiga ``s`` (script)
  protection bit is used.

Explicitly naming a file (``vamos ./hello.py`` or ``RAM:hello.py``) loads it
without the executable check, just as ``LoadSeg`` does not care about
protection. Commands published with ``--resident-dir`` are trusted and always
run.

Built-in commands
-----------------

vamos ships a few internal commands that are always registered, so the shell has
a small guaranteed set of helpers even without ``--resident-dir``. The first is
``vamos``:

.. code-block:: text

    1.SYS:> vamos version
    0.9.2

The same command mounts and unmounts volumes and adds/removes assigns while
vamos is running, using the same spec notation as the command line:

.. code-block:: text

    1.SYS:> vamos mount work:/host/path/to/work
    1.SYS:> vamos assign inc:work:include
    1.SYS:> vamos unmount work

``vamos mount <name>:<source>?<options>`` takes the same volume spec as the
``-V`` / ``--volume`` option (see :doc:`options`), so a host directory, ``ram``,
an ADF/HDF/RDB image, ``nil``/``console`` and the ``?create`` / ``?ro`` /
``?handler=`` options all work. A host path that contains spaces is passed
quoted. Only the in-process handlers (``hostfs``, ``ram``, ``adfs``, ``nil``,
``console``) can be created at run time; the ``native`` and ``packet``
transport handlers are rejected with an error.

``vamos unmount <name>`` (also spelled ``umount`` or ``dismount``) removes a
volume. It refuses while the volume is in use: an open lock or file on it, the
current directory, or an assign that points into it. ``vamos unmount
<name>:?force`` bypasses the current-directory and assign checks (leaving such
assigns dangling and printing a warning) but still refuses while a lock or file
is open on the volume.

``vamos assign <name>:<amiga-path>[+path]`` adds or replaces an assign using
the ``-a`` / ``--assign`` notation; a ``+``-joined multi-assign may be created
from scratch. ``vamos unassign <name>`` removes one. A startup auto-assign
(``c:``, ``s:``, ``libs:``, ``devs:``, ``t:`` or ``sys:``) is only removed with
``vamos unassign <name>:?auto``.

Called without a spec, ``vamos mount`` lists the mounted volumes and ``vamos
assign`` lists the assigns, one ``NAME:path`` line per path, like the AmigaDOS
``Assign`` command.

``vamos insert`` and ``vamos eject`` drive the ``trackdisk.device`` units
(``DF0:``..``DF3:`` by default; see ``--num-floppy-drives``) at run time, at the
block-device level rather than the volume level of ``mount`` / ``unmount``:

.. code-block:: text

    1.SYS:> vamos insert df0:/host/path/to/game.adf
    1.SYS:> vamos eject df0:

``vamos insert <unit>:<image>?<options>`` puts an ADF/ADZ/HDF image into a
trackdisk unit. The unit is ``dfN`` or a bare ``N`` (``0`` up to the configured
drive count minus one); the image takes the same ``?rw`` / ``?ro`` / ``?name=``
options as ``--floppy``. Every unit always exists, empty by default, so
``insert`` works even on a cold start with no ``--floppy``. The unit's
``DF<unit>:`` device node is published on the first insert.

``vamos eject <unit>[:?force]`` removes the disk. Like the button on a real
drive it always succeeds; if a guest still holds the disk, its next access
reports the "no disk" error (``TDERR_NotSpecified``) and a warning is printed.
``?force`` suppresses that warning. Each insert and eject advances the unit's
disk-change counter, which ``TD_CHANGENUM`` reports.

Called without an argument, both list the units, one ``DF<unit>:<image>`` line
each (``<empty>`` for an empty drive).

``vamos attach`` and ``vamos detach`` do the same for the ``scsi.device`` hard
disks, at the block-device level:

.. code-block:: text

    1.SYS:> vamos attach /host/path/to/work.hdf
    1.SYS:> vamos detach 0

``vamos attach <image>?<options>`` opens a disk image and adds it as a new
``scsi.device`` unit. The image takes the same ``IMAGE?key=val`` spec as
``--disk`` (``?rw``/``?ro``, ``?part=``, ``?name=``, ``?bs=``, ...); the unit is
auto-assigned from the lowest free number unless ``?unit=N`` pins it. An RDB
image publishes its partitions as DOS devices, a raw image a single whole-disk
device. ``scsi.device`` always exists (unless ``--no-scsi-device`` is given), so
``attach`` works even on a cold start with no ``--disk``.

``vamos detach <unit|name>[:?force]`` removes the unit and un-publishes its DOS
devices, so a guest that still holds one loses the device. The argument is the
scsi unit (``N`` or ``scsiN``) or a DOS device name the unit published (``DH0``).
When the unit is in use (an open lock or file on one of its volumes) a warning
is printed; ``?force`` silences it.

Called without an argument, both list the scsi units, one
``scsi<unit>:<image> (<names>)`` line each.

The second is ``Execute``: it runs a shell script (a file with the ``s``
protection bit, named directly or through ``execute``) on shells that have no
built-in ``Execute`` of their own, such as the AmigaOS 2.x-3.1.4 shells. The
AmigaOS 3.2 shell ships its own ``Execute`` and uses that instead.

The third is ``vamos-test``: a diagnostic helper that exercises a subsystem it
runs on and describes each step, so the behaviour can be checked by hand.
``vamos-test console`` drives the console.device control language described in
the RKRM (*Devices*, chapter 4 *Console Device*) through ordinary ``Write()`` /
``Read()`` calls on ``Output()`` / ``Input()`` -- ESC sequences, glyph
rendering, cursor movement, screen editing, tabulation, colour and the device
status reports:

.. code-block:: text

    1.SYS:> vamos-test console

It asks you to press Return between the interactive steps. ``--auto`` (or
``-y``) skips those steps, and ``--keys`` also checks the special-key input
reports (the console is switched to raw mode for that one section).

Use ``--no-internal-commands`` to skip them. The built-in commands are
registered first, so a ``--resident-dir`` command (or a file on the command
path) with the same name takes precedence; built-ins are a fallback, not an
override.

Writing an own command
----------------------

A command is any module that defines a ``main`` function:

.. code-block:: python

    # count.py  ->  run with:  vamos --resident-dir . count 3
    def main(ctx, arg_line, prog_name):
        try:
            count = int(arg_line.split()[0])
        except (IndexError, ValueError):
            ctx.stderr.writeln("usage: count <n>")
            return 5
        for i in range(count):
            ctx.stdout.writeln("%d" % i)
        return 0

Notes:

* Keep the first line a shebang, e.g. ``#!/usr/bin/env python3``, and make the
  file executable when the shell should find it by name.
* The return value is the exit code (``0``..``255``); ``None`` counts as ``0``.
  A command may also call ``sys.exit(code)``.
* A Python exception inside ``main`` is logged with its traceback and the
  command exits with the error code ``20`` instead of taking vamos down.
* The command's own directory is added to ``sys.path``, so it can ``import``
  sibling helper modules.
* Modules are loaded lazily on first use and cached per Amiga path, so repeated
  runs of a resident command do not re-import it.

The ``test/command`` directory in the source tree holds small, runnable examples
(``hello.py``, ``exit7.py``, ``args.py``, ``dosproxy.py``, ``execproxy.py``).
