CD-ROM images (``--cdrom``)
===========================

``vamos`` can expose an ISO9660 CD-ROM image (a ``.iso`` file) as a read-only
AmigaDOS volume. The image is parsed in Python, so no 68k file system handler
binary is needed and nothing has to be installed beyond ``vamos`` itself. The
reader honours the extensions an Amiga CD actually uses — Rock Ridge (RRIP) and
the Amiga ``AS`` entry (protection bits and comment) — so names, protection and
comments come through as they do on a real CD.

There are two routes:

* the built-in ``cdrom`` handler (the default, ``--cdrom``), and
* the original AmigaOS ``CDFileSystem`` (68k) run through the :doc:`native
  handler <../dev/handler>`, for the most faithful behaviour.

Mounting an image
-----------------

``--cdrom IMAGE`` mounts a CD-ROM image as a read-only volume; repeat the option
to add more. Volumes are auto-named ``CD0``, ``CD1``, ... in the order given:

.. code-block:: text

    vamos --cdrom AmigaOS3.2CD.iso myprog
    vamos --cdrom disc.iso --cdrom data.iso myprog    # CD0 and CD1

A value may carry per-image options as ``IMAGE?key=val,key=val``:

* ``name=<NAME>`` overrides the DOS volume name (default ``CD<N>``),
* ``backend=<builtin|pycdlib>`` selects the reader (see `Reader backends`_),
* ``img=iso`` forces the block layout (it is auto-detected from a ``.iso``
  extension).

.. code-block:: text

    vamos --cdrom disc.iso?name=MYCD myprog

The same list can be set in the ``disk`` section of the configuration file with
the ``cdroms`` key:

.. code-block:: ini

    [disk]
    cdroms=disc.iso?name=MYCD
    cdroms=data.iso

A ``.iso`` file is recognized as a CD-ROM wherever a volume source is expected,
so it can also be declared as an ordinary volume, and mounted at run time with
``vamos mount``:

.. code-block:: text

    vamos -V "CD0:disc.iso" myprog
    vamos --cdrom disc.iso -x
    1.SYS:> vamos mount data:data.iso

Read-only
---------

A CD-ROM is **always read-only**: every mutating action (create, write, delete,
rename, set protection/date/comment, ...) fails with a write-protect error and
the volume reports itself write-protected. There is therefore no ``?rw`` option.
Blocks are 2048 bytes, as ISO9660 requires, and ``Info`` counts a file in
2048-byte blocks whatever its real size.

Reader backends
---------------

The built-in reader (``?backend=builtin``, the default) parses ISO9660 itself
and needs no dependency. It handles:

* the primary volume descriptor and the directory tree,
* Rock Ridge ``SP``/``CE``/``NM``/``PX``/``SL``/``CL``/``TF`` (long names,
  POSIX permissions, symlinks),
* the Amiga ``AS`` entry — the protection bits (which take precedence over
  ``PX``) and the file comment, including a comment split across several ``AS``
  entries,
* the ``;1`` version suffix that every CDFS strips from a file name.

The optional ``pycdlib`` package is an alternative reader
(``?backend=pycdlib``). It adds support for Joliet (the Microsoft UCS-2
extension) and UDF, and can be installed with ``pip install amitools[cdrom]``
(or ``pip install pycdlib``); the built-in reader is used when it is absent.
A small shim tolerates the Amiga ``AS`` entry so an Amiga disc still opens and
its protection and comment are read.

The original ``CDFileSystem`` (``?handler=native``)
---------------------------------------------------

The built-in reader is a re-implementation. For the most faithful behaviour —
including any quirk of the original handler — the real AmigaOS 68k
``CDFileSystem`` can be run inside the emulator through the :doc:`native
handler <../dev/handler>`. This needs the handler binary and is entirely
optional.

A CD image is a *raw* 2048-byte-block device, so it is first exposed through
``scsi.device`` with ``--disk`` and the block size forced, then a path-less
volume binds the native handler to it:

.. code-block:: text

    vamos --disk disc.iso?bs=2048,name=CD0 \
        -V "CD0:?handler=native,binary=L:CDFileSystem" myprog

``?bs=2048`` tells ``--disk`` the image's block size (CD sectors are 2048 bytes,
not the usual 512), and ``name=CD0`` names the raw device so the volume can name
it with ``device=CD0``.

The volume takes the usual ``?handler=native`` options (comma-separated after
``?``):

``binary``
    The handler seglist: a host path, an Amiga path (``L:CDFileSystem``), or
    omitted to mount the driver the RDB stores for the partition's DOS type.

``device`` / ``part``
    The ``--disk`` device to mount, named by its DOS device node
    (``device=CD0``), its RDB partition (``part=CD0`` or ``part=1``), or a raw
    image's whole-disk device name. With neither set the volume name is tried,
    then the first partition.

``unit``
    The unit number of the device, when it cannot be resolved by name.

``globvec``
    The handler's ``dol_GlobVec`` (``-1`` for a C handler, ``-2`` for an
    assembler one; ``CDFileSystem`` is C, the default). Overrides the value
    stored in the RDB driver.

``stack`` / ``priority``
    The handler process's stack size (default 4 KiB) and exec task priority.

Where to get the handler
~~~~~~~~~~~~~~~~~~~~~~~~~~

* **AmigaOS 3.2** ships ``L:CDFileSystem`` (version 47.26). It is on the
  *Extras3.2* disk of the base AmigaOS 3.2 release; the 3.2.x update disks carry
  no ``L:`` drawer, so 47.26 is the final version. It is copyrighted, so it is
  not bundled with ``vamos``.
* **CDVDFS** (``CDVDFS-1.10-AmigaOS.lha`` on Aminet) is a free, source-available
  descendant of the same code and works as a drop-in fallback.

Limitations
-----------

* **El Torito** (bootable CDs) and **multi-session** discs are out of scope; only
  the first session's ISO9660 volume is read.
* **Joliet** and **UDF** are read only through the optional ``pycdlib`` backend;
  the built-in reader understands ISO9660 and Rock Ridge (with the Amiga ``AS``
  entry) only.

See also
--------

* :doc:`options` — the ``--cdrom`` and ``--disk`` options in full.
* :doc:`../dev/handler` — the ``cdrom`` and ``native`` handler types and how to
  write your own handler.
* :doc:`commands` — ``vamos mount`` / ``vamos attach`` at run time.
