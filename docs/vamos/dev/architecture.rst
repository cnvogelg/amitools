Architecture
============

Building blocks
---------------

vamos uses the native Musashi m68k CPU emulator (written in C) to emulate m68k
code. A simple memory interface provides RAM for the program code, and an
interface for Python to trap library calls and emulate their behaviour.

Every call to a library is trapped during execution and realized with our own
Python code, or simply ignored if no trap is defined. All public in-memory
structures (e.g. ``ExecBase``) are provided too. vamos implements a memory
handler to allocate and free the structures used in the heap of a program or for
library data exchange.

Data flow
---------

A library call runs from the emulated program, through the Python library
emulation, and -- for file systems -- through the handler layer down to a host
directory, an image file or an in-memory volume:

.. code-block:: text

        m68k program
             │  library call (trapped)
             ▼
        ExecLibrary / DosLibrary            Python emulation of the OS API
             │
        LibraryManager ──► native m68k libs / vamos libs / fake libs
             │
        dos.library ──► Handler API ──► HandlerManager
                                            ├── hostfs   (host directory)
                                            ├── ram      (in-memory volume)
                                            ├── nil / console (devices)
                                            ├── adfs     (image file: ADF/HDF/RDB)
                                            ├── packet   (real DOS packet port)
                                            └── native   (original 68k handler)

The handler layer is the boundary between ``dos.library`` and a file-system
implementation: the DOS layer only sees opaque handles and results, never a host
path. It is described in :doc:`handler`.

Old AmigaDOS (BCPL)
-------------------

AmigaDOS 1.x programs are BCPL programs. They do not ``jsr`` into a library;
they call through a *Global Vector* (GV) of function pointers that
``dos.library`` owns, and they use the BCPL register convention for
``jsr``/``rts``. ``DosLibrary`` builds that GV (``libcore/bcpl.py`` and
``lib/dos/bcpl.py``) together with the ``BCPL_jsr``/``BCPL_rts`` trampolines and
publishes them in ``dl_GV``/``dl_A2``/``dl_A5``/``dl_A6``. The binder in
``loader`` recognises a BCPL seglist from its first longword, installs its
segments and reports the ``GV[1]`` entry; a BCPL process is then entered through
a native call-in stub instead of its first byte. The BCPL runtime slots that the
1.3 shell and the old handlers need are ported from AROS in
``lib/dos/bcpl_runtime.py``. A native file system handler selects the BCPL path
from its ``dol_GlobVec``. The full design is in ``vibe/OLD_DOS.md`` in the
source tree.

Remote console
--------------

``vamosd`` builds one :class:`~amitools.vamos.runtime.VamosRuntime` and serves a
session per connection; ``vamos-rcli`` connects to it and presents the console.
The pieces live in ``vamos/remote``: ``protocol.py`` (the length-prefixed frame
format and the ``MAGIC`` banner), ``channel.py`` (the socket wrapper both sides
share), ``server/`` (the accept loop, the per-connection session that builds a
``ShellProcess``/``BinProcess`` from the shared runtime, and the
``RemoteBackend`` that backs that session's ``CONSOLE:``) and ``client/`` (the
thin byte terminal and the console client).

The console **engine runs on the server**: the session wraps its socket in a
``RemoteBackend`` and asks the runtime for a per-session console instance over
it, so the whole :class:`~amitools.vamos.console.device.ConsoleUnit` -- the
buffer modes, the ESC/CSI and Latin-1 conversions and the line editor -- runs
server-side and the process's ``pr_ConsoleTask`` and standard handles point at
that console. The client only moves bytes and applies the server's
``SET_MODE`` to its own tty. A connection that does not open with the ``MAGIC``
banner is treated as a *raw* stream (``telnet``/``nc``) and runs the server's
default session kind over a byte passthrough backend.

The server runs every session on the one shared scheduler: it accepts new
connections between slices and services the session sockets between them
(``Server.poll_once``), so several clients are live at once. A session's console
I/O yields rather than blocking the thread -- a read parks the reading task on a
private signal bit that the loop wakes when input or EOF arrives, a write queues
to a bounded per-session buffer the loop flushes with non-blocking sends -- and a
``BREAK`` frame is routed to the task reading that console (not the scheduler's
current task). ``[server] max_clients`` refuses a connection past the limit and
``[server] idle_timeout`` reaps a session parked in ``WAIT`` whose client stopped
sending. See :doc:`../user/running` for the user-facing workflow and
:doc:`remote` for the wire protocol.

Packages
--------

The ``amitools.vamos`` package is split into the following sub-packages:

.. list-table::
   :header-rows: 1

   * - Package
     - Responsibility
   * - ``machine``
     - the m68k CPU, the memory interface, traps, registers and disassembly
   * - ``mem``
     - emulated RAM and the memory allocator
   * - ``lib``
     - the Python emulation of the Amiga libraries (Exec, DOS, ...)
   * - ``libcore``
     - the machinery behind a library: stub generation, function scanning,
       profiling and the fd-based dispatch
   * - ``libmgr``
     - library loading, opening, closing and expunging (the LibraryManager)
   * - ``libnative``
     - loading and using original m68k libraries
   * - ``libtypes`` / ``libstructs`` / ``astructs``
     - the in-memory structures and their Python wrappers
   * - ``dos``
     - the ``dos.library`` implementation, split into focused modules
   * - ``lexec``
     - the ``exec.library`` implementation, split into topic mixins
   * - ``handler``
     - the file-system handler API, the manager and the built-in handlers
   * - ``path``
     - Amiga path resolution: volumes, assigns and the command path
   * - ``disk``
     - disk images (RDB and raw ADF/HDF) exposed through ``scsi.device``
   * - ``loader``
     - loading Amiga binaries (hunks, segments, relocations)
   * - ``cfg`` / ``cfgcore``
     - the configuration model shared by the CLI, INI and JSON parsers.
       ``VamosRuntimeParser`` holds the machine/runtime sections; the
       ``vamos``/``vamosd``/``vamos-rcli`` tool parsers build on it (or on the
       bare model) and add their own section
   * - ``runtime``
     - ``VamosRuntime``: the reusable core of ``main()`` (machine, handlers,
       libraries) that ``vamos`` and ``vamosd`` build on, including the
       per-session console instances the server hands out
   * - ``profiler``
     - the profiling framework and the JSON profile data file
   * - ``trace``
     - instruction and memory tracing
   * - ``label``
     - the memory label manager used by traces
   * - ``task`` / ``schedule``
     - emulated tasks and the scheduler
   * - ``mode``
     - the execution modes (``proc``, ``shell``, ``test``)
   * - ``remote``
     - the server/client remote console (``vamosd``/``vamos-rcli``): the wire
       protocol, the framed channel, the server session driver and the client

See :doc:`api` for the Python reference and examples.
