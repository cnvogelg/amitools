SAS/C
=====

SAS/C 6.58 is the final release of the SAS Institute C and C++ development
system for the Amiga (it began life as Lattice C).  It is a complete native
m68k toolchain: the ``sc`` compiler driver, the ``sc5`` code generator, the
``asm`` assembler, the ``slink`` linker, the ``smake`` make, the ``se`` editor,
the ``cpr`` source debugger, the runtime libraries and the headers.  ``vamos``
does not reimplement any of it; it runs the original tools as native m68k code,
so you can build real Amiga executables and shared libraries with them.

SAS/C is a commercial third-party suite, not part of AmigaOS, and the files are
copyrighted SAS Institute material.  You need an installation you own; the
version numbers used by the AmigaOS use cases do not apply here.

Files
-----

A hard-disk installation is the ``sc`` drawer:

.. list-table::
   :header-rows: 1

   * - Drawer
     - What it is
   * - ``c/``
     - the tools (``sc``, ``sc5``, ``asm``, ``slink``, ``smake``, ``se``,
       ``cpr``, ``gst``, ``dumpobj``, ``fd2pragma``, ``mkmk``, ...)
   * - ``include/``
     - the C headers, plus the AmigaOS assembler includes (``exec/types.i``,
       ...)
   * - ``cxxinclude/``
     - the C++ headers
   * - ``lib/``
     - the linker libraries (``sc.lib``, ``libinit.o``, ``libent.o``, ...)
   * - ``libs/``
     - the runtime shared libraries (``sc1.library``, ``sc2.library``,
       ``scdebug.library``, ``sccxx.library``, ``schi.library``,
       ``scgo.library``)
   * - ``help/``, ``extras/``, ``examples/``, ``source/``
     - the shipped AmigaGuide manuals, add-ons, examples and sources

The tools you will use most:

.. list-table::
   :header-rows: 1

   * - Tool
     - What it is
   * - ``sc``
     - the compiler driver: preprocess, compile, assemble and optionally link
   * - ``sc5``
     - the 680x0 code generator that ``sc`` invokes
   * - ``asm``
     - the 680x0 assembler
   * - ``slink``
     - the linker for programs and shared libraries
   * - ``smake``
     - the make tool
   * - ``se``
     - the screen editor
   * - ``cpr``
     - the source-level debugger

Where the files come from:

* SAS/C was distributed commercially.  The 6.50 -> 6.58 upgrade was a chain of
  Aminet binary patches (``dev/c/sc655pch`` ... ``sc658pch``) that only match
  the exact bytes of the original 1993-10-01 six-disk 6.50 set.  Only disk 1 of
  that set survives in the public archives, so the final 6.58 tree cannot be
  rebuilt from public downloads alone.
* The amitools test suite ships an extractor that copies a complete SAS/C 6.58
  installation drawer, checks the key files against their known SHA-256 sums and
  drops the FSUAE ``.uaem`` sidecars:

  .. code-block:: text

      python3 test/apps/sas_c/extract-sas_c.py <source-sc-drawer>

  See ``test/apps/sas_c/README.md``.  The tests skip when the folder is absent,
  and the same tree is restored from the encrypted test blob
  (see ``test/README.md``).

Host layout
-----------

Mirror the installed ``sc`` drawer in a host directory, for example
``$HOME/amiga/sas_c``, and keep your sources in a scratch directory:

.. code-block:: text

    sas_c/
      c/          sc sc5 asm slink smake se cpr ...
      include/    stdio.h exec/types.i ...
      cxxinclude/ ...
      lib/        sc.lib libinit.o libent.o ...
      libs/       sc1.library sc2.library ...
    work/
      hello.c

Configuring vamos
-----------------

Three things make the tools run:

* the ``sc:`` volume for the installation,
* the ``include:``, ``includeasm:`` and ``lib:`` assigns the tools look up for
  their headers and libraries,
* ``sc:c`` on the command search path, so the ``sc`` driver and ``smake`` find
  the other tools.

SAS/C assumes a 2 MiB machine; raise ``ram_size`` to 2048, because with the
vamos default of 1024 ``slink`` fails with *Out of memory*.  The tools open a
console (``CON:``) for interactive prompts and error requesters, so mount a
console handler as well.

On the command line:

.. code-block:: text

    vamos \
        -V sc:$HOME/amiga/sas_c \
        -V work:$PWD/work \
        -V 'CON:?handler=console' \
        -a include:sc:include \
        -a includeasm:sc:include \
        -a lib:sc:lib \
        --cwd work: \
        -p sc:c \
        -m 2048 \
        -q \
        -- sc NOSTKCHK SMALLDATA SMALLCODE STRICT ANSI NOICONS LINK TO work:hello work:hello.c

The same setup as a configuration file (``sas_c.vamosrc``):

.. code-block:: ini

    [volumes]
    sc=$HOME/amiga/sas_c
    work=$PWD/work
    CON=?handler=console

    [assigns]
    include=sc:include
    includeasm=sc:include
    lib=sc:lib

    [path]
    cwd=work:
    path=sc:c

    [vamos]
    quiet=True
    ram_size=2048

Then run the tools with ``-c``:

.. code-block:: text

    vamos -c sas_c.vamosrc -- sc NOSTKCHK SMALLDATA SMALLCODE STRICT ANSI NOICONS LINK TO work:hello work:hello.c

The ``--`` separates vamos' own options from the Amiga program and its
arguments; everything after it is passed to the tool unchanged.

Example runs
------------

Hello, world
~~~~~~~~~~~~

A minimal program (``work/hello.c``):

.. code-block:: c

    #include <stdio.h>

    int main(void)
    {
    	printf("hello, sas/c!\n");
    	return 0;
    }

``sc`` compiles and links in one step with ``LINK TO``:

.. code-block:: text

    > vamos -c sas_c.vamosrc -- sc NOSTKCHK SMALLDATA SMALLCODE STRICT ANSI NOICONS LINK TO work:hello work:hello.c
    SAS/C Amiga Compiler 6.58
    Copyright (c) 1988-1995 SAS Institute Inc.
    Slink - Version 6.58
    Copyright (c) 1988-1995 SAS Institute, Inc.  All Rights Reserved.


    SLINK Complete - Maximum code size = 5136 ($00001410) bytes

    Final output file size = 5136 ($00001410) bytes

Run the linked program:

.. code-block:: text

    > vamos -c sas_c.vamosrc -- work:hello
    hello, sas/c!

Without ``NOICONS`` the driver writes a ``.info`` icon next to the program, and
it always leaves a ``.lnk`` link script behind; both can be deleted after a
build.

Common compiler options
~~~~~~~~~~~~~~~~~~~~~~~

``sc`` takes its options as bare words (no leading dash), before the source
files.  The ones used here:

.. list-table::
   :header-rows: 1

   * - Option
     - Meaning
   * - ``SMALLDATA`` / ``SMALLCODE``
     - small (16-bit) data/code addressing model
   * - ``NOSTKCHK``
     - do not emit stack checking (``nostackcheck`` for library code)
   * - ``STRICT`` / ``ANSI``
     - strict ANSI C
   * - ``NOICONS``
     - do not create a ``.info`` icon file
   * - ``DEBUG=F``, ``OPT``, ``OPTTIME``, ``OPTSCHEDULE``
     - debugging information and optimization switches
   * - ``INCDIR=<dir>``
     - add an include directory (the ``include:`` assign is the default)
   * - ``LINK`` / ``TO <file>``
     - link after compiling, writing ``<file>``
   * - ``objectname=<file>``
     - name the object file explicitly (used for libraries)
   * - ``Math=i`` / ``Math=f``
     - inline or fast floating point math

The full list is in the ``sc.guide`` AmigaGuide manual in ``sc:help``.

Compiling and linking separately
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Omit ``LINK`` to produce just an object file.  ``sc`` names it after the source
(``hello.c`` -> ``hello.o``):

.. code-block:: text

    > vamos -c sas_c.vamosrc -- sc NOSTKCHK SMALLDATA SMALLCODE STRICT ANSI NOICONS work:hello.c
    SAS/C Amiga Compiler 6.58
    Copyright (c) 1988-1995 SAS Institute Inc.

Link the object later with ``sc LINK TO``:

.. code-block:: text

    > vamos -c sas_c.vamosrc -- sc LINK TO work:hello work:hello.o
    SAS/C Amiga Compiler 6.58
    Copyright (c) 1988-1995 SAS Institute Inc.
    Slink - Version 6.58
    Copyright (c) 1988-1995 SAS Institute, Inc.  All Rights Reserved.


    SLINK Complete - Maximum code size = 5136 ($00001410) bytes

    Final output file size = 5136 ($00001410) bytes

This split is the usual one when several sources are compiled once and linked
together.

Mixing C and assembler
~~~~~~~~~~~~~~~~~~~~~~

``asm`` builds object modules that link with C.  A hand-written module
(``work/answer.asm``); C symbols are underscore-prefixed and an ``int`` return
value is left in ``D0``:

.. code-block:: none

            XDEF    _answer
            SECTION code

    _answer:
            moveq   #42,d0
            rts

            END

A C program that calls it (``work/useanswer.c``):

.. code-block:: c

    #include <stdio.h>

    extern int answer(void);

    int main(void)
    {
    	printf("answer=%d\n", answer());
    	return 0;
    }

Assemble, compile and link the two modules:

.. code-block:: text

    > vamos -c sas_c.vamosrc -- asm work:answer.asm
    SAS/C 680x0 Assembler V6.58 for AmigaDOS
    Copyright 1988-1995 SAS Institute, Inc.  All Rights Reserved
    > vamos -c sas_c.vamosrc -- sc NOSTKCHK SMALLDATA SMALLCODE STRICT ANSI NOICONS work:useanswer.c
    SAS/C Amiga Compiler 6.58
    Copyright (c) 1988-1995 SAS Institute Inc.
    > vamos -c sas_c.vamosrc -- sc NOSTKCHK LINK TO work:useanswer work:useanswer.o work:answer.o
    SAS/C Amiga Compiler 6.58
    Copyright (c) 1988-1995 SAS Institute Inc.
    Slink - Version 6.58
    ...
    > vamos -c sas_c.vamosrc -- work:useanswer
    answer=42

``asm`` resolves ``INCLUDE "exec/types.i"`` and the other AmigaOS assembler
includes through the ``includeasm:`` assign.

Building with smake
~~~~~~~~~~~~~~~~~~~

SAS/C's make is ``smake``.  A ``work/smakefile`` for the hello build (recipes
are indented; ``smake`` accepts spaces or tabs):

.. code-block:: make

    all: hello

    hello: hello.o
        sc LINK TO hello hello.o

    hello.o: hello.c
        sc NOSTKCHK SMALLDATA SMALLCODE STRICT ANSI hello.c

Run it from ``work:`` (the current directory):

.. code-block:: text

    > vamos -c sas_c.vamosrc -- smake
    SAS/C_SMAKE 6.58 (27.12.96)
    Copyright (c) 1988-1995 SAS Institute, Inc.
    	sc NOSTKCHK SMALLDATA SMALLCODE STRICT ANSI hello.c
    SAS/C Amiga Compiler 6.58
    Copyright (c) 1988-1995 SAS Institute Inc.
    	sc LINK TO hello hello.o
    SAS/C Amiga Compiler 6.58
    Copyright (c) 1988-1995 SAS Institute Inc.
    Slink - Version 6.58
    Copyright (c) 1988-1995 SAS Institute, Inc.  All Rights Reserved.


    SLINK Complete - Maximum code size = 5136 ($00001410) bytes

    Final output file size = 5136 ($00001410) bytes

``smake`` finds ``sc`` and ``slink`` through the ``sc:c`` command path, so the
recipes name the tools without a path.

``smake`` runs each recipe with ``SystemTagList(cmd, SYS_UserShell)``, i.e. it
asks for the command to be run through a shell.  A program that hands a command
to the shell this way gets its own process for it (vamos does not feed it into
the current shell's input), so the recipe still runs as an ordinary process and
can not yet use shell syntax (redirection, ``|``, ``>>``) or a shell built-in.
The plain ``proc`` mode above has no user shell at all, so vamos warns (the
warning is hidden by ``-q``) and falls back to the same ordinary process; that
is fine for the simple commands here.

Running ``smake`` under a real shell with ``-x`` lets the shell handle the
request and silences the warning.  ``-X`` implies ``-x``, so it is enough on its
own for a batch build:

.. code-block:: text

    > vamos -c sas_c.vamosrc -X --shell-bin <your-shell-seg> smake

A shell only runs a hostfs command whose host mode has the execute bit set
(``fib_Protection``), so ``chmod +x`` the tools in ``sc/c`` (at least ``smake``)
before running it under ``-x``; ``proc`` mode does not apply that check.

Building a shared library with slink
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``sc`` compiles library code with ``libcode`` and an explicit object name;
``slink`` then links it with the library runtime start-up code.  The function
descriptors come from an ``.fd`` file (``work/testsc_lib.fd``):

.. code-block:: text

    > vamos -c sas_c.vamosrc -- sc libcode nostackcheck objectname=work:testsc.o work:testsc.c
    SAS/C Amiga Compiler 6.58
    Copyright (c) 1988-1995 SAS Institute Inc.
    > vamos -c sas_c.vamosrc -- slink LIBFD work:testsc_lib.fd TO work:testsc.library SD NOICONS LIBVERSION 1 LIBREVISION 0 LIBPREFIX _LIB LIB lib:sc.lib FROM lib:libent.o lib:libinit.o work:testsc.o
    Slink - Version 6.58
    Copyright (c) 1988-1995 SAS Institute, Inc.  All Rights Reserved.


    SLINK Complete - Maximum code size = 468 ($000001d4) bytes

    Final output file size = 672 ($000002a0) bytes

The result is a real Amiga shared library: its first long word is the
``HUNK_LIB`` magic (``$000003F3``).  ``SD`` selects shared code, ``LIBVERSION``
and ``LIBREVISION`` set the library version, ``LIBPREFIX _LIB`` names the
``_LIB`` symbol the pragmas call through, and ``FROM lib:libent.o lib:libinit.o``
adds the SAS/C library entry and initialisation code.

Inspecting the result
~~~~~~~~~~~~~~~~~~~~~

``dumpobj`` prints the hunk records of an object module, which is handy when a
link fails:

.. code-block:: text

    > vamos -c sas_c.vamosrc -- dumpobj work:hello.o
    Amiga Object Module Dumper V6.50
    Copyright (c) 1988-1993 SAS Institute, Inc.  All Rights Reserved.
    H_UNIT record
    H_NAME record
        hello.c
    H_NAME record
        text
    H_CODE record - hunk #0   size = 16
    H_DREL16 record
        1 items for hunk 1
    H_EXT record
    H_EXT16 record    __writes
            6
    H_DEF record    _main = 0
    H_DEBUG record   size = 12
    H_END record
    H_NAME record
        __MERGED
    H_DATA record - hunk #1   size = 16
    H_END record

Other useful tools are ``fd2pragma`` (turn an ``.fd`` file into a C pragma
header) and ``mkmk`` (scan sources and write a ``smakefile``).

Tool versions
-------------

Running a tool with no (or a bogus) argument prints its banner:

.. list-table::
   :header-rows: 1

   * - Tool
     - Banner
   * - ``sc``
     - ``SAS/C Amiga Compiler 6.58``
   * - ``sc5``
     - ``SAS/C Amiga Compiler 6.55``
   * - ``asm``
     - ``SAS/C 680x0 Assembler V6.58 for AmigaDOS``
   * - ``smake``
     - ``SAS/C_SMAKE 6.58 (27.12.96)``
   * - ``slink``
     - ``Slink - Version 6.58``
   * - ``cpr``
     - ``Amiga SAS/CPR Source Debugger 6.58``
   * - ``dumpobj``
     - ``Amiga Object Module Dumper V6.50``

Limitations
-----------

* SAS/C is copyrighted and cannot be rebuilt from public downloads.  Populate
  the fixture from an installation you own (``extract-sas_c.py``) or restore it
  from the encrypted test blob.
* SAS/C links with a 2 MiB memory model; use ``ram_size=2048`` (or ``-m
  2048``), otherwise ``slink`` reports *Out of memory*.
* ``se`` and ``cpr`` are interactive; drive them with a mounted ``CON:``
  handler, and remember that ``cpr`` runs the program under the debugger and
  waits for commands.
* The examples use the plain 68000 build.  The ``Math=`` option and the
  ``cxxinclude`` headers are only needed for floating point and C++ code.
