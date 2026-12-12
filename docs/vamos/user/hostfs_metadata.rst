AmigaDOS metadata on host volumes (``?uaem``)
==============================================

A ``hostfs`` volume is backed by a normal host directory. The host file system
has no place for three pieces of AmigaDOS file metadata, so without help
``vamos`` either drops them or refuses to set them:

* a file's **comment** (``fib_Comment``) — ``C:Filenote`` fails with
  ``ERROR_NOT_IMPLEMENTED``;
* the full **protection mask** (``fib_Protection``) — only the subset the host
  mode can express is stored, and ``C:Protect`` rejects a mask that uses the
  archive or set-user-id bit;
* the **owner and group** (``fib_OwnerUID``/``fib_OwnerGID``) —
  ``C:Owner``/``C:Group`` fail with ``ERROR_NOT_IMPLEMENTED``.

The ``?uaem`` volume option makes all three round-trip by storing them in a
per-object sidecar next to the host file:

.. code-block:: text

    vamos -V work:$HOME/amiga/work?uaem myprog

It combines with the other ``hostfs`` options, for example ``?ro``. The same
option can be set in the configuration file:

.. code-block:: ini

    [volumes]
    work=$HOME/amiga/work?uaem

What is stored, and where
-------------------------

Each object that has metadata gets a sidecar ``<name>.uaem`` next to it, so the
file ``work:notes.txt`` uses ``notes.txt.uaem`` in the same host directory.

The format is the one FS-UAE uses, so the *same* sidecars are read by FS-UAE,
WinUAE and Amiberry: the first line carries the eight owner protection bits, a
UTC timestamp and the comment. An optional second line (``#vamos ...``) carries
the group/other/set-user-id bits and the owner/group that the FS-UAE record
cannot hold. The other emulators stop the comment at the first newline and
ignore the second line, so they still see a valid file.

The sidecar is authoritative: ``Examine``/``ExInfo`` and ``List`` read the
comment, protection and owner back from it, and ``SetDate`` keeps its timestamp
in sync with the host modification time.

Lifecycle
---------

* A sidecar is created **on demand** — only when there is metadata the host
  mode cannot already represent — and removed again when the metadata is
  cleared (an empty ``Filenote``, ``Owner``/``Group`` set to ``0``, or a
  protection mask equal to the host mode).
* Sidecars are hidden from directory listings, so ``Dir``/``List`` never show
  them.
* Renaming an object moves its sidecar; deleting the object removes it.
* A malformed sidecar is ignored: the object falls back to its host mode and
  name.

The volume root and the volume label
------------------------------------

The volume root has no host object of its own, so its sidecar is the *sibling*
``<root>.uaem`` next to the mounted directory — FS-UAE's uniform ``<name>.uaem``
rule applied to the root. This is also where ``C:Relabel`` keeps the volume
name: the root sidecar gets an extra line

.. code-block:: text

    #vamos-label <name>

and a later mount of the same directory under ``?uaem`` comes up with that
name, overriding the name from the volume specifier. A plain (no ``?uaem``)
host volume has nowhere to keep a name, so there a ``Relabel`` only lasts for
the run.

Examples
--------

Set a comment and read it back with ``List``:

.. code-block:: text

    vamos -V sys:$HOME/amiga/system -V work:$HOME/amiga/work?uaem \
        -p sys:c -- sys:c/Filenote work:notes.txt "a note"
    vamos -V sys:$HOME/amiga/system -V work:$HOME/amiga/work?uaem \
        -p sys:c -- sys:c/List work:notes.txt LFORMAT "%c"

Set the owner, group and an extra protection flag:

.. code-block:: text

    vamos -V sys:$HOME/amiga/system -V work:$HOME/amiga/work?uaem \
        -p sys:c -- sys:c/Owner work:notes.txt 1000
    vamos -V sys:$HOME/amiga/system -V work:$HOME/amiga/work?uaem \
        -p sys:c -- sys:c/Group work:notes.txt 100
    vamos -V sys:$HOME/amiga/system -V work:$HOME/amiga/work?uaem \
        -p sys:c -- sys:c/Protect work:notes.txt +a

Interoperating with FS-UAE and xdftool
--------------------------------------

Because the first line is a plain FS-UAE record, a host drawer prepared with
``?uaem`` keeps its comments and protection when it is opened in FS-UAE (and
vice versa). The same ``.uaem`` files are what ``xdftool unpack ... fsuae``
writes and ``xdftool pack`` reads, so an ``.adf``/``.hdf`` image can be unpacked
to a host directory and mounted with ``?uaem`` (and later repacked) without
losing the metadata — including the extra protection bits and owner ids carried
in the ``#vamos`` line.

See also
--------

* :doc:`options` — the ``--volume`` option and the other volume specifiers.
* :doc:`../dev/handler` — how the ``hostfs`` handler implements the sidecars.
