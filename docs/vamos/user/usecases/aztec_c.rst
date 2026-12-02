Aztec C
=======

Manx Aztec C 5.0a is a complete m68k C development system: the ``cc`` compiler
driver, the ``as`` assembler, the ``ln`` linker, the C library and the headers.
``vamos`` does not reimplement it; it runs the original tools as native m68k
code, so you can build real Amiga executables with them.

Aztec C is not part of AmigaOS. It is a commercial third-party suite that is
now distributed by the Aztec Museum, so the files are not covered by the
AmigaOS version numbers used by the other use cases.

Files
-----

A hard-disk installation is a tree of drawers:

.. list-table::
   :header-rows: 1

   * - Drawer
     - What it is
   * - ``bin/``
     - the tools (``cc``, ``as``, ``ln``, ``make``, ``set``, ...)
   * - ``lib/``
     - the linker libraries (``c.lib``, ``m.lib``/``mf.lib``, ...)
   * - ``include/``
     - the C headers
   * - ``asm/``
     - the assembler include files (``exec/*.i``, ...)
   * - ``crt_src/``
     - the C runtime start-up sources
   * - ``arp/``
     - the ARP (AmigaDOS Replacement Project) archive
   * - ``res_lib/``
     - the resident-library sources
   * - ``examples/``
     - the shipped example programs

Where the files come from:

* The suite is distributed by the Aztec Museum as a zip of the four
  distribution floppies (``AztecCv50a1.adf`` ... ``AztecCv50a4.adf``):
  ``https://www.aztecmuseum.ca/aztecc50a.zip``.
* The amitools test suite ships an extractor that downloads the zip, checks it
  and merges the floppies into the layout above:

  .. code-block:: text

      python3 test/apps/aztec_c/extract-aztec_c.py

  The tests skip when the folder is absent, and the same tree can be restored
  from the encrypted test blob (see ``test/README.md``).

Host layout
-----------

Mirror the installed layout in a host directory, for example
``$HOME/amiga/aztec_c``, and keep your sources in a scratch directory:

.. code-block:: text

    aztec_c/
      bin/        cc as ln make set ...
      lib/        c.lib mf.lib ...
      include/    stdio.h ...
      asm/        exec/ graphics/ ...
    work/
      hello.c

Configuring vamos
-----------------

Two volumes make the tools run: ``az:`` for the installation and ``work:`` for
the sources. The tool drawer goes on the command search path and ``work:`` is
the current directory:

.. code-block:: text

    vamos \
        -V az:$HOME/amiga/aztec_c \
        -V work:$PWD/work \
        --cwd work: \
        -p az:bin \
        -q \
        -- az:bin/cc -Iaz:include -o work:hello.o work:hello.c

The same setup as a configuration file (``aztec_c.vamosrc``):

.. code-block:: ini

    [volumes]
    az=$HOME/amiga/aztec_c
    work=$PWD/work

    [path]
    cwd=work:
    path=az:bin

    [vamos]
    quiet=True

Then run the tools with ``-c``:

.. code-block:: text

    vamos -c aztec_c.vamosrc -- az:bin/cc -Iaz:include -o work:hello.o work:hello.c

Example runs
------------

Hello, world
~~~~~~~~~~~~

A minimal program (``work/hello.c``):

.. code-block:: c

    #include <stdio.h>

    int main(void)
    {
    	puts("hello, aztec!");
    	return 0;
    }

Compile it with ``cc``. The C headers live in ``az:include``, so pass that as
an include directory. Without ``-o`` the object is written as ``hello.o`` in
the current directory:

.. code-block:: text

    > vamos -c aztec_c.vamosrc -- az:bin/cc -Iaz:include -o work:hello.o work:hello.c
    Aztec C Version 5.0a  Jan  9 1990  7:57:19
            Copyright 1989 by Manx Software Systems, Inc.

Link the object with ``ln``. ``-lc`` selects the C library and ``-lmf`` the
math library; ``ln`` looks both up in the *current directory*, so copy them
into ``work/`` first:

.. code-block:: text

    > cp $HOME/amiga/aztec_c/lib/c.lib $HOME/amiga/aztec_c/lib/mf.lib work/
    > vamos -c aztec_c.vamosrc -- az:bin/ln -o work:hello work:hello.o -lmf -lc
    Aztec C68K Linker Version 5.0a  Jan  9 1990  8:06:09
    Base: 000000   Code: 000f68  Data: 0001c4  Udata: 00005c  Total: 001188

Run the linked program:

.. code-block:: text

    > vamos -c aztec_c.vamosrc -- work:hello
    hello, aztec!

Mixing C and assembler
~~~~~~~~~~~~~~~~~~~~~~

A hand-written assembler module (``work/azlib.asm``):

.. code-block:: none

        public  _az_value

    _az_value:
        moveq   #42,d0
        rts

        end

C symbols are underscore-prefixed (``az_value`` becomes ``_az_value``) and an
``int`` return value is left in ``D0``. A C program calls it (``work/azmain.c``):

.. code-block:: c

    #include <stdio.h>

    extern int az_value(void);

    int main(void)
    {
    	printf("az_value=%d\n", az_value());
    	return 0;
    }

Build and run the two modules:

.. code-block:: text

    > vamos -c aztec_c.vamosrc -- az:bin/as -o work:azlib.o  work:azlib.asm
    > vamos -c aztec_c.vamosrc -- az:bin/cc -Iaz:include -o work:azmain.o work:azmain.c
    > vamos -c aztec_c.vamosrc -- az:bin/ln -o work:azmain work:azmain.o work:azlib.o -lmf -lc
    > vamos -c aztec_c.vamosrc -- work:azmain
    az_value=42

Assembler source that uses the Amiga include files (``exec/types.i``, ...)
finds them in ``az:asm`` with ``-I``:

.. code-block:: text

    > vamos -c aztec_c.vamosrc -- az:bin/as -Iaz:asm -o work:t.o work:t.asm

Linking without copying the libraries
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Instead of copying ``c.lib``/``mf.lib`` into ``work/``, name them by path.
Aztec assigns such as ``lib:`` do **not** work for the linker, but explicit
library files do:

.. code-block:: text

    > vamos -c aztec_c.vamosrc -- az:bin/ln -o work:hello work:hello.o az:lib/mf.lib az:lib/c.lib

This keeps the scratch directory free of library copies and is convenient when
several builds share one installation.

Building with make
~~~~~~~~~~~~~~~~~~

Aztec ``make`` resolves the dependency graph. A ``work/makefile`` for the
hello build:

.. code-block:: make

    CFLAGS=-Iaz:include

    hello: hello.o
    	ln -o hello hello.o -lmf -lc

    hello.o: hello.c
    	cc $(CFLAGS) -o hello.o hello.c

Use ``-n`` to print what it would do:

.. code-block:: text

    > vamos -c aztec_c.vamosrc -- az:bin/make -n
            cc -Iaz:include -o hello.o hello.c
            ln -o hello hello.o -lmf -lc

The Aztec environment
~~~~~~~~~~~~~~~~~~~~~

Aztec's ``set`` does not use the AmigaOS ``environment.library`` API: it
allocates a bare library node named exactly ``environment`` (no ``.library``
extension). ``vamos`` handles that name, so a variable can be set for the
duration of one process:

.. code-block:: text

    > vamos -c aztec_c.vamosrc -- az:bin/set FOO=bar

``set`` with no arguments reports ``unable to open environment``, because the
variable store only lives for the duration of one process.

Limitations
-----------

* ``make`` resolves its dependency graph and prints the recipes with ``make
  -n``, but executing a recipe crashes inside Aztec ``make`` (an invalid
  memory access in its own context-switch code, before it calls
  ``CreateProc``/``Execute``). Drive ``cc``/``as``/``ln`` yourself until that
  is fixed.
* Four assembler include files on the distribution's disk 3 are unreadable
  (bad blocks in the image): ``asm/exec/exec_lib.i``, ``libraries.i``,
  ``execbase.i`` and ``alerts.i``. The extractor reports them and continues.
* ``cc`` is a compiler only; use ``ln`` to produce an executable.
