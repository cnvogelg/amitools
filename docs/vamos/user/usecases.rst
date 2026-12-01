Use cases
=========

This chapter walks through complete setups for programs that need more than a
bare ``vamos`` call. Each use case lists the AmigaOS files it needs, how to
expose them to the emulated system, and a few example runs.

The AmigaOS files used below are copyrighted and are not part of amitools.
Copy them from an AmigaOS installation you own. The version numbers are those
of the final AmigaOS 3.2.3 state, which is what the examples were tested with.

ARexx
-----

ARexx is the Amiga's REXX scripting language. ``vamos`` does not reimplement it
in Python: it runs the original ARexx runtime -- the real
``rexxsyslib.library``, the ``RexxMast`` server and the ``Rexxc`` commands --
as native m68k code. That means you have to provide the original AmigaOS files
and tell ``vamos`` where to find them.

Files
~~~~~

The core console setup needs three files; the rest are optional:

.. list-table::
   :header-rows: 1

   * - AmigaOS path
     - Version
     - What it is
   * - ``Libs/rexxsyslib.library``
     - 47.2
     - core ARexx library (message ports, parser, host)
   * - ``System/RexxMast``
     - 47.2
     - ARexx master/daemon that runs REXX programs
   * - ``Rexxc/RX``
     - 45.9
     - the ``RX`` command that runs a REXX program
   * - ``Libs/rexxsupport.library``
     - 47.2
     - ARexx support functions (``SHOWDIR``, ``STATEF``, ...)
   * - ``Rexxc/*``
     - 45.1
     - the remaining host commands (see below)
   * - ``Classes/arexx.class``
     - 47.3
     - BOOPSI/ReAction ARexx class (only for GUI apps)

Where the files come from:

* ``Libs/rexxsyslib.library``, ``System/RexxMast`` and the ``Rexxc/*`` commands
  are on the AmigaOS 3.2 Workbench disk (``Workbench3.2.adf``).
* ``Libs/rexxsupport.library`` is in the 3.2.3 update
  (``Update3.2.3.adf``, stored ``.Z`` compressed).
* ``Classes/arexx.class`` is in the 3.2.3 update (``Classes3.2.3.adf``, stored
  ``.Z`` compressed). It is only needed by BOOPSI/ReAction applications and can
  be left out for console scripts.

Besides ``RX`` the ``Rexxc`` drawer holds ``HI``, ``RXC`` (compile), ``RXLIB``
(function libraries), ``RXSET`` (environment variables), ``WaitForPort`` and
the tokeniser helpers ``TCC``, ``TCO``, ``TE`` and ``TS``. ``RX`` is enough to
run scripts; the others are useful once an ARexx server is running.

Host layout
~~~~~~~~~~~

Mirror the AmigaOS layout in a host directory, for example
``$HOME/amiga/arexx``:

.. code-block:: text

    arexx/
      Classes/arexx.class
      Libs/rexxsupport.library
      Libs/rexxsyslib.library
      Rexxc/HI  RX  RXC  RXLIB  RXSET  TCC  TCO  TE  TS  WaitForPort
      S/hello.rexx
      System/RexxMast

``S/`` is the ARexx script directory (the ``REXX:`` assign); put your own REXX
programs there. ``Rexxc/`` is the command drawer that AmigaOS adds to the
command ``Path``.

Configuring vamos
~~~~~~~~~~~~~~~~~

Two assigns and two path entries make ARexx work:

* ``libs:`` must point at the directory holding ``rexxsyslib.library``.
* ``REXX:`` must point at your script directory.
* ``System`` (holding ``RexxMast``) and ``Rexxc`` (holding ``RX``) must be on
  the command path.

On the command line:

.. code-block:: text

    vamos \
        -V arexx:$HOME/amiga/arexx \
        -a libs:arexx:Libs \
        -a REXX:arexx:S \
        -p arexx:System,arexx:Rexxc \
        -q \
        -- arexx:Rexxc/RX SCRIPT=hello.rexx

The same setup as a configuration file (``arexx.vamosrc``):

.. code-block:: ini

    [volumes]
    arexx=$HOME/amiga/arexx

    [assigns]
    libs=arexx:Libs
    REXX=arexx:S

    [path]
    path=arexx:System,arexx:Rexxc

    [vamos]
    quiet=True
    ram_size=2048

Then run it with ``-c``:

.. code-block:: text

    vamos -c arexx.vamosrc -- arexx:Rexxc/RX SCRIPT=hello.rexx

If you already have a full ``sys:`` volume, you can instead drop the files into
their normal places (``sys:libs/rexxsyslib.library``,
``sys:system/RexxMast``, ``sys:rexxc/RX``, scripts in ``sys:s``) and point
``libs:`` and ``REXX:`` at those directories.

Writing scripts
~~~~~~~~~~~~~~~

A REXX program is a plain text file. Put it in ``S/`` (the ``REXX:`` assign).
A script must begin with a comment -- start it with ``/* ... */``:

.. code-block:: text

    /* hello.rexx - the simplest ARexx program */
    say "Hello from ARexx"
    say "1+2=" 1+2
    exit 0

Arguments are passed after the script name and read with ``parse arg``:

.. code-block:: text

    /* sum.rexx - add the two arguments */
    parse arg a b
    say a "+" b "=" a+b
    exit 0

Example runs
~~~~~~~~~~~~

Run a script from the ``REXX:`` assign. ``RX`` starts ``RexxMast`` on demand,
so a single ``vamos`` call is all you need:

.. code-block:: text

    > vamos -c arexx.vamosrc -- arexx:Rexxc/RX SCRIPT=hello.rexx
    ARexx Version 1.15
    Copyright © 1987 by William S. Hawes
    All Rights Reserved
    Hello from ARexx
    1+2= 3

Pass arguments to the script on the command line:

.. code-block:: text

    > vamos -c arexx.vamosrc -- arexx:Rexxc/RX sum.rexx 3 4
    ARexx Version 1.15
    Copyright © 1987 by William S. Hawes
    All Rights Reserved
    3 +  4 = 7

Run a program given directly on the command line (no file needed):

.. code-block:: text

    > vamos -c arexx.vamosrc -- arexx:Rexxc/RX "say 'Hello from the command line'"
    ARexx Version 1.15
    Copyright © 1987 by William S. Hawes
    All Rights Reserved
    Hello from the command line

A script that cannot be found is reported by ``RX`` and shows up in the exit
code:

.. code-block:: text

    > vamos -c arexx.vamosrc -- arexx:Rexxc/RX SCRIPT=missing.rexx
    ARexx Version 1.15
    Copyright © 1987 by William S. Hawes
    All Rights Reserved
    Command returned 5/1: Program not found
    > echo $?
    5

The other ``Rexxc`` commands (``HI``, ``RXC``, ``RXLIB``, ``RXSET``,
``WaitForPort``) talk to an already-running ARexx server and report
``ARexx server not active`` when none is up. ``RX`` is the command that starts
the server, so use it first.

Limitations
~~~~~~~~~~~

* Running the ARexx host commands from the interactive ``vamos`` shell
  (``-x``) does not work yet -- ``RX`` reports ``ARexx server not active``.
  Invoke ``RX`` directly as shown above.
* ARexx's master task may leave a few libraries open when ``vamos`` shuts
  down. The warnings this produces are harmless; ``quiet=True`` in the
  configuration file (or ``-q`` on the command line) hides them.

Virus scanning with VirusExecutor
---------------------------------

VirusExecutor (VE) is a virus scanner and cleaner. During startup it reads the
Kickstart version directly from the ROM window and never executes ROM code.
``--rom-fake`` supplies exactly that version information, so no Kickstart ROM
image is needed. VE also uses ``xvs.library`` (the eXternal Virus Scanner
library) and ``reqtools.library``; both are Amiga freeware.

Files
~~~~~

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

Host layout
~~~~~~~~~~~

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
~~~~~~~~~~~~~~~~~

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
~~~~~~~~~~~~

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
~~~~~~~~~~~

* VE needs ``--rom-fake`` (or a real ``--rom`` image). Without one the
  emulated ROM window reads as zero, VE computes a bogus ROM base and the
  scanner aborts.
* Scanning archives needs ``xfdmaster.library`` and ``xadmaster.library``,
  which are not covered here.
* Only the command-line scan mode is shown; the GUI front end is not used.
