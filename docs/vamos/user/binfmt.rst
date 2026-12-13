Direct execution with binfmt_misc
=================================

On Linux the kernel can hand a file to an interpreter based on its first
bytes. This feature is called ``binfmt_misc``. Registering the Amiga
executable format with it makes ``vamos`` the interpreter for Amiga programs,
so an Amiga binary can be run like any native program:

.. code-block:: text

    > ./my_program
    hello, Amiga!

There is no ``vamos`` prefix and no ``--``; the program and its arguments are
written exactly as for an ELF binary or a script with a shebang. A Workbench
``C:`` drawer whose files have the host execute bit set can then go on
``$PATH``, much like a host command directory, and a project can be built with
its own Amiga makefiles by typing the Amiga tool names.

This is a host integration, so it is set up once per machine and needs root
rights to register the format. The helper files in ``contrib/binfmt`` automate
the steps below; the sections here explain what they do and how to do it by
hand.

How it works
------------

``binfmt_misc`` recognises a binary by matching a *magic* byte sequence at a
fixed offset and then executes a registered *interpreter* with the binary as
its first argument. For an Amiga program the magic is the ``HUNK_HEADER``
long word ``$000003F3`` at offset 0, so the entry is:

.. code-block:: text

    :Amiga:M::\x00\x00\x03\xf3::/path/to/vamos:

The fields are ``:name:type:offset:magic:mask:interpreter:flags:``:

* ``Amiga`` is the entry name; it becomes a file under
  ``/proc/sys/fs/binfmt_misc/`` and has to be unique.
* ``M`` selects magic matching (``E`` would match a filename extension).
* the empty ``offset`` field means offset 0.
* ``\x00\x00\x03\xf3`` is the ``HUNK_HEADER`` magic. Only executables carry
  it; object modules (``HUNK_UNIT``) and libraries use other magics and are not
  matched.
* the empty ``mask`` field matches all bits.
* ``/path/to/vamos`` is the interpreter, named by an absolute path.
* the empty ``flags`` field is correct for ``vamos`` -- see `Flags`_ below.

The kernel then runs ``vamos /full/path/to/my_program arg1 arg2 ...``. The full
host path is passed, and ``vamos`` converts it to an Amiga path automatically,
so the binary is found no matter how it was named on the command line.

Prerequisites
-------------

* A Linux kernel with ``binfmt_misc`` (any distribution kernel has it; on some
  it is a module).
* ``vamos`` installed and reachable, so ``command -v vamos`` prints its path.
* A working AmigaOS setup, normally a ``~/.vamosrc``. The program runs with
  the emulated environment that ``vamos`` builds from that file, exactly as if
  it had been started by hand. See :doc:`config` and :doc:`options`.

The current directory is handled for you: ``vamos`` derives its Amiga current
directory from the host working directory (the ``root`` auto-volume maps the
host ``/``), so a program started with ``./my_program`` can open files next to
it with a relative name.

One-shot registration
---------------------

Register the format for the current boot. This is the quickest way to try it:

.. code-block:: text

    > VAMOS=$(command -v vamos)
    > printf '%s\n' ":Amiga:M::\x00\x00\x03\xf3::$VAMOS:" | sudo tee /proc/sys/fs/binfmt_misc/register

.. note::

    Use ``printf`` rather than ``echo``: the ``\x`` escapes must reach the
    kernel literally, and some ``echo`` implementations (``dash``) would
    expand them.

Check the entry:

.. code-block:: text

    > cat /proc/sys/fs/binfmt_misc/Amiga
    enabled
    interpreter /usr/local/bin/vamos
    flags:
    offset 0
    magic 000003f3

Run an Amiga program directly:

.. code-block:: text

    > chmod +x my_program
    > ./my_program

Remove it again:

.. code-block:: text

    > printf '%s' -1 | sudo tee /proc/sys/fs/binfmt_misc/Amiga

If ``/proc/sys/fs/binfmt_misc/register`` does not exist, the file system is
not mounted yet:

.. code-block:: text

    > sudo mount -t binfmt_misc binfmt_misc /proc/sys/fs/binfmt_misc

Adding ``none /proc/sys/fs/binfmt_misc binfmt_misc defaults 0 0`` to
``/etc/fstab`` mounts it at every boot.

Permanent setup
---------------

To keep the registration across reboots, write it to a file that the init
system reads. Most distributions -- both systemd and OpenRC -- use the same
``/etc/binfmt.d/`` directory:

.. code-block:: text

    > VAMOS=$(readlink -f "$(command -v vamos)")
    > printf '%s\n' ":Amiga:M::\x00\x00\x03\xf3::$VAMOS:" | sudo tee /etc/binfmt.d/vamos.conf

**systemd** (Debian, Ubuntu, Fedora, Arch, ...). The file is read by
``systemd-binfmt.service``. Apply it now and enable it for the next boot:

.. code-block:: text

    > sudo systemctl restart systemd-binfmt.service
    > sudo systemctl enable systemd-binfmt.service

**OpenRC** (Gentoo, Alpine, ...). The same file is read by the ``binfmt``
service:

.. code-block:: text

    > sudo rc-service binfmt restart
    > sudo rc-update add binfmt boot

**Other init systems.** Mount ``binfmt_misc`` (see above) and register the
entry from a boot script, either by writing to
``/proc/sys/fs/binfmt_misc/register`` or by running ``systemd-binfmt`` if it is
available. The kernel documentation calls this out as the portable fallback.

Order matters: later registrations are matched first. If another entry also
claims the same magic, register the Amiga one last.

Flags
-----

The interpreter field is followed by an optional string of capital-letter
flags. The default -- no flags -- is what ``vamos`` wants:

* **Do not use** ``P`` (*preserve argv[0]*). It makes the kernel insert the
  original ``argv[0]`` as an extra argument, so ``vamos`` would receive the
  program path *and* a stray first argument.
* ``F`` (*fix binary*) opens the interpreter when the entry is registered and
  keeps using that opened file. This is useful if the interpreter path is
  resolved differently later (mount namespaces, ``chroot``). The trade-off is
  that upgrading or moving ``vamos`` needs a re-registration (reboot, or
  restart the binfmt service).
* ``O``, ``C`` and ``T`` change how the binary is handed over and are not
  needed here.

Long interpreter paths
----------------------

The interpreter string is limited to 127 characters, which a virtual
environment path can exceed. A one-line wrapper solves that and keeps the
registered path short and stable:

.. code-block:: text

    > printf '#!/bin/sh\nexec %s "$@"\n' "$(command -v vamos)" | sudo tee /usr/local/bin/vamos-binfmt
    > sudo chmod +x /usr/local/bin/vamos-binfmt

Register ``/usr/local/bin/vamos-binfmt`` as the interpreter instead of the
``vamos`` path. The wrapper is also the place to add options that should apply
to every direct run, for example ``-q``.

Helper files
------------

``contrib/binfmt`` in the source archive contains a small set of helpers that
do the setup and keep the interpreter path and flags in one place:

``contrib/binfmt/install.sh``
    Finds ``vamos``, writes ``/etc/binfmt.d/<name>.conf``, registers the format
    now and restarts the binfmt service. Creates a wrapper automatically when
    the ``vamos`` path is too long for the 127-character limit.

``contrib/binfmt/uninstall.sh``
    Removes the entry, the configuration file and the wrapper.

``contrib/binfmt/vamos-binfmt.conf.in``
    A template of the ``binfmt.d`` file, with ``@VAMOS@`` marking the
    interpreter path.

``contrib/binfmt/README.md``
    A short quick-start and the full option list.

For example:

.. code-block:: text

    > sudo contrib/binfmt/install.sh
    > ./my_program

    > sudo contrib/binfmt/uninstall.sh

Troubleshooting
---------------

``Exec format error`` when running a program
    The format is not registered, or the magic does not match. Check
    ``cat /proc/sys/fs/binfmt_misc/Amiga``; if it is missing, register it, and
    if it is ``disabled``, write ``1`` to the entry file. Confirm that the
    binary really starts with ``$000003F3`` (``hunktool`` shows the first
    hunks).

``vamos`` is found when run by hand but not by the kernel
    The kernel does not search ``$PATH`` and does not expand ``~``; the
    interpreter has to be an absolute path. Use
    ``readlink -f "$(command -v vamos)"`` to get it.

The program cannot find its data files
    ``vamos`` starts with the host current directory as its Amiga current
    directory, but the volumes, assigns and libraries the program expects come
    from the configuration. Provide a ``.vamosrc`` (see :doc:`config`).

Registration fails with ``File exists``
    An entry of that name is already registered. Remove it first
    (``printf '%s' -1 | sudo tee /proc/sys/fs/binfmt_misc/Amiga``) and register
    again, or pick another name with ``-n``.

References
----------

* Linux kernel: `Kernel Support for miscellaneous Binary Formats (binfmt_misc)
  <https://www.kernel.org/doc/html/latest/admin-guide/binfmt-misc.html>`_
* ``binfmt.d`` file format: `binfmt.d(5)
  <https://manpages.debian.org/testing/systemd/binfmt.d.5.en.html>`_
