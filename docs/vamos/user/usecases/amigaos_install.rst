Installing AmigaOS 3.2
======================

``vamos`` runs individual Amiga programs; it does not boot a Workbench. You can
still use it to lay down a complete AmigaOS 3.2 system in a host directory: the
base OS ships as a set of AmigaDOS floppy images, and the AmigaOS ``Copy``
command -- run by ``vamos`` -- merges those images into one volume. The result
is a normal AmigaOS 3.2 installation that you can then boot with ``vamos -x``
and fill with your own programs.

The one thing that does **not** work headless is the graphical ``Installer``
(``System/Installer``) that the AmigaOS 3.2 CD normally runs: it needs Intuition
and a pointer. This page therefore reproduces what the installer's ``Install``
script does -- copying the contents of the OS disks into the target -- with the
``Copy`` command instead. The same merge also works for the 3.2.x point-release
media; see `Point releases`_ below.

The AmigaOS files used here are copyrighted and are not part of amitools. Use a
CD image you own.

What you need
-------------

* The AmigaOS 3.2 CD image, ``AmigaOS3.2CD.iso``. It is a bootable AmigaOS 3.2
  medium: its root holds a runnable ``C:`` drawer and the base OS disks live in
  ``ADF/``.
* A host directory for the installation. The examples use ``$HOME/amiga/os32``
  and keep the extracted disk images in ``$HOME/amiga/os32-media``.

Nothing else is required: the ``Copy`` command and the ``C:`` drawer are taken
from the mounted CD, so no pre-existing AmigaOS installation is needed.

The CD layout
-------------

Mounting the CD exposes it as the read-only volume ``CD0:``:

.. code-block:: text

    CD0:C/          the commands used to do the install (Copy, Protect, ...)
    CD0:ADF/        the base AmigaOS 3.2 floppy images (*.adf)
    CD0:Install/    the graphical installer and the HDToolBox helper
    CD0:Libs/       libraries the CD's own programs need
    CD0:S/          CD startup files and the CD integrity hashes

The important drawer is ``CD0:ADF``. It holds ``Workbench3.2.adf``,
``Extras3.2.adf``, ``Classes3.2.adf``, ``Storage3.2.adf``, ``Locale*.adf``,
``Fonts.adf``, ``Backdrops3.2.adf``, ``GlowIcons3.2.adf``, ``Install3.2.adf``,
``DiskDoctor.adf`` and one ``Modules*_3.2.adf`` per Amiga model.

Step 1 -- copy the OS disks out of the CD
-----------------------------------------

``vamos`` can mount a host ``.adf`` as a volume, but not an ``.adf`` that lives
*inside* an ISO. So first copy the disk images from the CD to a host directory,
using the CD's own ``Copy``:

.. code-block:: text

    ISO=$HOME/amiga/AmigaOS3.2CD.iso
    MEDIA=$HOME/amiga/os32-media
    TARGET=$HOME/amiga/os32
    mkdir -p "$MEDIA" "$TARGET"

    vamos -q --cdrom "$ISO" -V media:"$MEDIA" \
        -- CD0:C/Copy CD0:ADF media: ALL FORCE

``--cdrom`` mounts the ISO as ``CD0:`` (see :doc:`../cdrom`). ``Copy ... ALL
FORCE`` copies the whole ``ADF/`` drawer; ``FORCE`` lets a copy replace a
read-only file that is already there, which the later merge steps need.

Step 2 -- merge the base OS disks
---------------------------------

Now mount each base disk as a volume and copy its contents into the target. The
destination matches what the AmigaOS installer does: most disks merge at the
root, while ``Storage``, ``Locale``, ``Fonts`` and ``Backdrops`` go into their
own drawers.

.. code-block:: text

    copy_disk() {  # <adf> <target-subdir>
      vamos -q --cdrom "$ISO" -V os:"$TARGET" -V s:"$MEDIA/$1" \
          -- CD0:C/Copy s: "os:$2" ALL FORCE
    }

    copy_disk Workbench3.2.adf ""                          # C, Devs, Libs, Prefs, S, System, ...
    copy_disk Extras3.2.adf    ""                          # L, Tools, more Prefs/System
    copy_disk Classes3.2.adf   ""                          # Classes, Devs
    copy_disk Storage3.2.adf   Storage                     # optional storage/HD drawers
    copy_disk Locale.adf       Locale                      # Catalogs, Countries
    copy_disk Fonts.adf        Fonts                       # the standard font set
    copy_disk Backdrops3.2.adf Prefs/Presets/Backdrops     # desktop backdrops
    copy_disk GlowIcons3.2.adf ""                          # GlowIcon .info files

``-V os:"$TARGET"`` mounts the host target directory as the volume ``os:``, and
``-V s:"$MEDIA/Workbench3.2.adf"`` mounts one disk image as the volume ``s:``.
Copying the *contents* of ``s:`` into ``os:`` merges the disk into the volume;
repeating it for every disk builds the installation.

The ``Locale.adf`` disk is the English/base one; the per-language
``Locale-DE.adf``, ``Locale-FR.adf``, ... disks add the other translations to
``Locale/`` the same way.

Step 3 -- add the machine modules
---------------------------------

The base disks still miss the ROM-replacement modules, including the
``L:Shell-Seg`` that the shell needs. They are on the per-model ``Modules``
disk. Pick the one that matches your machine (``ModulesA500_3.2`` also covers
an A1000 or CDTV):

.. code-block:: text

    MODEL=ModulesA500_3.2   # A600 -> ModulesA600_3.2, A1200 -> ModulesA1200_3.2, ...

    vamos -q --cdrom "$ISO" -V os:"$TARGET" -V s:"$MEDIA/$MODEL.adf" \
        -- CD0:C/Copy s:DEVS os:DEVS ALL FORCE
    vamos -q --cdrom "$ISO" -V os:"$TARGET" -V s:"$MEDIA/$MODEL.adf" \
        -- CD0:C/Copy s:L    os:L    ALL FORCE
    vamos -q --cdrom "$ISO" -V os:"$TARGET" -V s:"$MEDIA/$MODEL.adf" \
        -- CD0:C/Copy s:LIBS os:LIBS ALL FORCE

The other model disks are ``ModulesA2000_3.2``, ``ModulesA3000_3.2``,
``ModulesA4000D_3.2``, ``ModulesA4000T_3.2`` and ``ModulesCD32_3.2``.

Step 4 -- the pieces from the Install disk
------------------------------------------

A few files are only on ``Install3.2.adf``: the ``HDToolBox`` tool, the
``Installer`` itself, the GlowIcon-capable ``workbench.library`` and
``icon.library``, the hard-disk ``Startup-Sequence`` and the release marker.

.. code-block:: text

    ID="$MEDIA/Install3.2.adf"

    vamos -q --cdrom "$ISO" -V os:"$TARGET" -V s:"$ID" \
        -- CD0:C/Copy s:HDTools/HDToolBox os:Tools  ALL FORCE
    vamos -q --cdrom "$ISO" -V os:"$TARGET" -V s:"$ID" \
        -- CD0:C/Copy s:Installer         os:System ALL FORCE
    vamos -q --cdrom "$ISO" -V os:"$TARGET" -V s:"$ID" \
        -- CD0:C/Copy s:Libs              os:Libs   ALL FORCE
    vamos -q --cdrom "$ISO" -V os:"$TARGET" -V s:"$ID" \
        -- CD0:C/Copy s:Update/Startup-HardDrive os:S/Startup-Sequence FORCE
    vamos -q --cdrom "$ISO" -V os:"$TARGET" -V s:"$ID" \
        -- CD0:C/Copy s:Update/Release os:Prefs/Env-Archive/Versions FORCE

The last two give the installation its boot script (``S:Startup-Sequence``) and
the ``Prefs/Env-Archive/Versions/Release`` marker that the OS reads back.

The whole recipe as a script
----------------------------

Save this as ``install-os32.sh`` and run ``sh install-os32.sh``. It takes about
a few seconds and needs no other AmigaOS files.

.. code-block:: sh

    #!/bin/sh
    # Install AmigaOS 3.2 into a host directory with vamos.
    set -e

    ISO=$HOME/amiga/AmigaOS3.2CD.iso
    MEDIA=$HOME/amiga/os32-media
    TARGET=$HOME/amiga/os32
    MODEL=ModulesA500_3.2        # pick the Modules disk for your Amiga model

    # The Copy command and the C: drawer come from the mounted CD (CD0:).
    run() { vamos -q --cdrom "$ISO" -V os:"$TARGET" "$@"; }

    mkdir -p "$MEDIA" "$TARGET"

    # 1. get the OS disk images out of the CD
    run -V media:"$MEDIA" -- CD0:C/Copy CD0:ADF media: ALL FORCE

    # 2. merge the base OS disks into the target
    cp_disk() { run -V s:"$MEDIA/$1" -- CD0:C/Copy s: "os:$2" ALL FORCE; }
    cp_disk Workbench3.2.adf ""
    cp_disk Extras3.2.adf    ""
    cp_disk Classes3.2.adf   ""
    cp_disk Storage3.2.adf   Storage
    cp_disk Locale.adf       Locale
    cp_disk Fonts.adf        Fonts
    cp_disk Backdrops3.2.adf Prefs/Presets/Backdrops
    cp_disk GlowIcons3.2.adf ""

    # 3. system modules for the machine (L:Shell-Seg, devices, libs)
    run -V s:"$MEDIA/$MODEL.adf" -- CD0:C/Copy s:DEVS os:DEVS ALL FORCE
    run -V s:"$MEDIA/$MODEL.adf" -- CD0:C/Copy s:L    os:L    ALL FORCE
    run -V s:"$MEDIA/$MODEL.adf" -- CD0:C/Copy s:LIBS os:LIBS ALL FORCE

    # 4. the DiskDoctor tools (optional)
    run -V s:"$MEDIA/DiskDoctor.adf" -- CD0:C/Copy s:C/DAControl          os:C    ALL FORCE
    run -V s:"$MEDIA/DiskDoctor.adf" -- CD0:C/Copy s:C/DiskDoctor         os:C    ALL FORCE
    run -V s:"$MEDIA/DiskDoctor.adf" -- CD0:C/Copy s:Devs/trackfile.device os:Devs ALL FORCE

    # 5. pieces that come from the Install disk
    ID="$MEDIA/Install3.2.adf"
    run -V s:"$ID" -- CD0:C/Copy s:HDTools/HDToolBox os:Tools  ALL FORCE
    run -V s:"$ID" -- CD0:C/Copy s:Installer         os:System ALL FORCE
    run -V s:"$ID" -- CD0:C/Copy s:Libs              os:Libs   ALL FORCE
    run -V s:"$ID" -- CD0:C/Copy s:Update/Startup-HardDrive os:S/Startup-Sequence FORCE
    run -V s:"$ID" -- CD0:C/Copy s:Update/Release os:Prefs/Env-Archive/Versions FORCE

    echo "installed into $TARGET"

Booting the installation
------------------------

Point the shell at the installed ``L:Shell-Seg`` and give the volume its usual
assigns (the ``Startup-Sequence`` would do this at boot on a real Amiga):

.. code-block:: text

    vamos -q -x \
        -V os:$HOME/amiga/os32 \
        -a c:os:c -a libs:os:libs -a devs:os:devs -a s:os:s \
        --shell-bin os:L/Shell-Seg

The shell starts and its own commands run from the new installation:

.. code-block:: text

    1.SYS:> version
    Kickstart 47.0, Workbench 47.2
    1.SYS:> which version
    os:c/version
    1.SYS:> type os:Prefs/Env-Archive/Versions/Release
    Release 3.2
    1.SYS:> endcli
    PROCESS 1 ENDING

Because ``C:``, ``Libs:``, ``Devs:`` and ``S:`` now point into the installed
volume, any of the OS commands work in that session. Add your own programs to
the tree and run them the same way, or add ``-a`` entries for further drawers
(for example ``-a rexx:os:rexxc``).

Point releases
--------------

AmigaOS 3.2.1, 3.2.2 and 3.2.3 are distributed as update media, not as a fresh
CD. Their ``Install`` script is applied by the graphical ``Installer`` and uses
its ``(compression)`` option to unpack the many ``.Z`` (LZW) members on the
update disks -- a plain ``Copy`` would copy those files still compressed.

The installation produced above is exactly the base system the update expects to
find (``SYS:`` with ``C:``, ``L:``, ``Libs:``, ... and the ``Release`` marker),
so the simplest way to reach a point release is to run the update's ``Installer``
against the target from a booted AmigaOS 3.2 -- on real hardware, or in an
emulator such as FS-UAE. If you only need the base system to run individual
programs, the merge above is enough.

Limitations
-----------

* The graphical ``Installer`` and the Workbench are not used, so the install is
  a file merge: icon positions and a few ``ENV:``/``ENVARC:`` preferences are
  not set up the way a first boot would.
* A point release cannot be applied by a plain ``Copy`` (see `Point releases`_);
  its ``.Z`` members must be decompressed by the update installer.
* The CD root itself is a bootable but *partial* system -- it has no
  ``L:Shell-Seg``. The ``Modules`` disk in step 3 is what makes the install
  bootable under ``vamos``.

See also
--------

* :doc:`../cdrom` -- the ``--cdrom`` option and the CD-ROM handler.
* :doc:`../running` -- shell mode, ``--shell-bin`` and assigns.
* :doc:`../options` -- ``-V``/``--volume``, ``-a``/``--assign`` and the rest.
