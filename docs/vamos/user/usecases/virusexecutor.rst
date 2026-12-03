Virus scanning with VirusExecutor
=================================

VirusExecutor (VE) is a virus scanner and cleaner. During startup it reads the
Kickstart version directly from the ROM window and never executes ROM code.
``--rom-fake`` supplies exactly that version information, so no Kickstart ROM
image is needed. VE also uses ``xvs.library`` (the eXternal Virus Scanner
library) and ``reqtools.library``; both are Amiga freeware.

Files
-----

.. list-table::
   :header-rows: 1

   * - AmigaOS path
     - What it is
   * - ``VirusExecutor``
     - the scanner itself
   * - ``Libs/xvs.library``
     - external virus scanner library (shipped with VE)
   * - ``Libs/reqtools.library``
     - request/GUI toolkit used by VE
   * - ``Libs/xfdmaster.library``
     - optional archive decruncher
   * - ``Libs/xadmaster.library``
     - optional archive decruncher

Where the files come from:

* ``VirusExecutor`` and ``Libs/xvs.library`` are in the VE archive on Aminet
  (``util/virus/VirusExecutor.lha``).
* ``reqtools.library`` is on Aminet (``util/libs/ReqToolsLib.lha``).
* ``xfdmaster.library`` and ``xadmaster.library`` are optional. Without them
  VE still scans plain files; it just cannot unpack archives.

VE, ``xvs.library`` and ``reqtools.library`` are freely distributable, so
amitools keeps a ready-to-run copy in ``test/apps/virusex`` and drives it from
``test/apps/virusex.py``; the layout below matches that folder.

Host layout
-----------

Mirror the Amiga layout in a host directory, for example ``$HOME/amiga/ve``:

.. code-block:: text

    ve/
      VirusExecutor
      VirusExecutor.prefs          # optional settings
      Libs/
        reqtools.library
        xvs.library
      eicar.com                    # a test file

The scanner resolves relative arguments against ``SYS:``, so address the files
through a volume and pass them with that volume prefix (for example
``ve:eicar.com``).

Configuring vamos
-----------------

VE needs a 68020 or later, the libraries on ``libs:`` and a Kickstart version
in the ROM window. ``--rom-fake`` supplies the latter:

.. code-block:: text

    vamos \
        -C 68020 \
        --rom-fake \
        -V ve:$HOME/amiga/ve \
        -a libs:ve:Libs \
        -q \
        -- ve:VirusExecutor ve:eicar.com

The same setup as a configuration file (``ve.vamosrc``):

.. code-block:: ini

    [vamos]
    cpu=68020
    rom_fake=True
    quiet=True

    [volumes]
    ve=$HOME/amiga/ve

    [assigns]
    libs=ve:Libs

Then run it with ``-c``:

.. code-block:: text

    vamos -c ve.vamosrc -- ve:VirusExecutor ve:eicar.com

Example runs
------------

Scan a file. A detected virus is reported on standard output:

.. code-block:: text

    > vamos -c ve.vamosrc -- ve:VirusExecutor ve:eicar.com
    VIRUS: 'EICAR AV-Testfile'
     FILE: 've:eicar.com'

Several files can be scanned in one run; VE reports each detection:

.. code-block:: text

    > vamos -c ve.vamosrc -- ve:VirusExecutor ve:eicar.com ve:readme.txt
    VIRUS: 'EICAR AV-Testfile'
     FILE: 've:eicar.com'

A clean, non-empty file produces no output, while a missing or empty file is
reported:

.. code-block:: text

    > vamos -c ve.vamosrc -- ve:VirusExecutor ve:readme.txt
    > vamos -c ve.vamosrc -- ve:VirusExecutor ve:missing.txt
    ERROR: Opening 've:missing.txt'!

Limitations
-----------

* VE needs ``--rom-fake`` (or a real ``--rom`` image). Without one the
  emulated ROM window reads as zero, VE computes a bogus ROM base and the
  scanner aborts.
* Scanning archives needs ``xfdmaster.library`` and ``xadmaster.library``,
  which are not covered here.
* Only the command-line scan mode is shown; the GUI front end is not used.
