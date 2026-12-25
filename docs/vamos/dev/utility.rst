vamos - Utility Library
=======================

``utility.library`` is the AmigaOS toolbox: tag lists and tag-driven
structure packing, the date conversion helpers, the international string
routines, the hook callback dispatcher, the 32/64-bit integer math helpers and
the V39 named-object name spaces.

vamos implements the ``utility.library`` API in Python. The entry point is
:class:`amitools.vamos.lib.utility_library.UtilityLibrary`; the actual LVOs are
grouped by topic into mixin classes in :mod:`amitools.vamos.lib.util`. This
page describes that layout. For how a library call is trapped and dispatched in
general, see :doc:`architecture` and :doc:`lib`, and :doc:`exec` for the same
pattern applied to ``exec.library``.


Mixin layout
------------

``UtilityLibrary`` itself is only a lifecycle shell. It initialises the shared
state in ``setup_lib`` and frees it in ``finish_lib``; every LVO lives in one
of the topic mixins it inherits from. The split follows the comment banners of
``amitools/data/fd/utility_lib.fd``:

.. list-table::
   :header-rows: 1

   * - fd banner
     - module
     - mixin
   * - tag item functions
     - ``tagfunc.py``
     - ``TagMixin``
   * - hook functions
     - ``hookfunc.py``
     - ``HookMixin``
   * - date functions
     - ``datefunc.py``
     - ``DateMixin``
   * - 32/64 bit integer math
     - ``intfunc.py``
     - ``IntMixin``
   * - international strings
     - ``strfunc.py``
     - ``StringMixin``
   * - structure to tag / tag to structure
     - ``tagfunc.py``
     - ``TagMixin``
   * - name spaces
     - ``namefunc.py``
     - ``NamedObjectMixin``
   * - unique ID generator
     - ``miscfunc.py``
     - ``MiscMixin``
   * - formatted output
     - ``printffunc.py``
     - ``PrintfMixin``

The ``UtilityLibrary`` MRO places all mixins before ``LibImpl``, so the scanner
in :mod:`amitools.vamos.libcore.impl` sees each LVO as a normal method of the
library. The date helpers (``ami_date.py``) and the flag enums (``flags.py``)
live next to the mixins; they are not mixins themselves.

The tag LVOs accept ``TagList`` / ``TagArray`` / ``TagItem`` wrappers from
:mod:`amitools.vamos.libtypes.tag`; the fd type hints make the lib stub convert
the register arguments for us. The integer math LVOs instead read ``ctx.cpu``
by hand: they follow the unusual utility.library convention that does not load
``A6`` and preserves the address registers.


Shared state
------------

``UtilityLibrary.setup_lib`` owns the little state the mixins read back through
``self``:

- ``last_unique_id`` -- the counter behind ``GetUniqueID``.
- ``named_objects`` -- maps a guest ``NamedObject`` address to its private
  bookkeeping object.
- ``root_namespace`` -- the implicit name space used when a caller passes
  ``NULL`` as the name space.

``__init__`` also initialises this state, so the mixins can be exercised
directly (without ``setup_lib``) as the unit tests do.


Named objects
-------------

The public ``struct NamedObject`` is only ``{ APTR no_Object; }`` (see
``utility/name.h``); everything else is private to the library. vamos therefore
keeps the name, namespace membership, use count and pending removal message in
Python and allocates a small guest block for ``no_Object``
(``NamedObjectStruct`` in :mod:`amitools.vamos.libstructs.util`).

The semantics follow AROS ``rom/utility``: a new object starts with use count
1, ``FindNamedObject`` increments it, ``ReleaseNamedObject`` decrements it and
replies/removes when the count reaches 0 with a removal message pending,
``RemNamedObject`` queues the message in ``mn_Node.ln_Name`` and
``AttemptRemNamedObject`` fails while the count is greater than 1. Names are
compared case-insensitively unless the name space was created with
``NSF_CASE``; ``NSF_NODUPS`` rejects duplicate names in ``AddNamedObject``.


Function coverage
-----------------

vamos implements every public ``utility.library`` LVO, including the five
``V47`` (AmigaOS 3.2) functions ``VSNPrintf``, ``Strncpy``, ``Strncat``,
``SDivMod64`` and ``UDivMod64``.

- The 64-bit multiply LVOs return the high word in ``D0`` and the low word in
  ``D1``; the 64-bit divide LVOs return the quotient in ``D0`` and the
  remainder in ``D1``, and set the ``V`` flag (leaving the registers unchanged)
  on overflow.
- ``Strncpy`` / ``Strncat`` always NUL-terminate and return a pointer to the
  terminator, or ``NULL`` when the buffer was too small (a partial copy is
  still made).
- ``VSNPrintf`` reuses the ``printf()`` helper from
  :mod:`amitools.vamos.lib.dos.printf` and returns the required buffer size
  including the trailing NUL.

The split is reported by ``test/unit/lib_utility_scan.py``, which scans
``UtilityLibrary`` against ``utility_lib.fd``. The test fails on an
*invalid*/*error* function (a method whose signature no longer matches its fd
entry), on any missing function, or if the implemented set shrinks.


Adding an LVO
-------------

1. Put the method in the mixin for its fd banner (add a new module + mixin, and
   inherit it in ``UtilityLibrary``, when the banner has none yet).
2. Keep the ``(self, ctx, ...)`` signature and the fd type hints.
3. Read shared state from ``self`` and call-time state from ``ctx``.
4. Add a unit test that drives the mixin with a ``SimpleNamespace`` ctx (see
   ``test/unit/lib_utility_missing.py``).
