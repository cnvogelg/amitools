# Vamos Utility Library Refactor

Track the work to split `utility.library` into topic packages (like
`exec.library`/`dos.library`, see `EXEC.md` and `HANDLER.md`) and to implement
the missing LVOs.

## Goal

`amitools/vamos/lib/UtilityLibrary.py` is a single class holding every
`utility.library` LVO. The `lib/util/` package already holds the date helpers
(`AmiDate.py`) and the flag enums (`flags.py`).

Two steps, mirroring the `exec.library` work:

1. **Group the existing functions into topics** under `lib/util/`, one
   `*Mixin` class per topic, and reduce `UtilityLibrary` to a lifecycle shell.
2. **Implement the missing functions** in the same mixins and add tests.

Only **AmigaOS 3.x** is targeted. AmigaOS 3.2 reports `V47`, so the five
`V47` LVOs added by the NDK 3.2 fd are in scope.

## Current state

`utility.library` implements **27 of the 43 non-std LVOs**:

- valid: 27
- missing: 16
- invalid/error: 0

The 16 missing functions:

| LVO | version | topic |
| --- | --- | --- |
| `SMult64`, `UMult64` | V39 | 64-bit math |
| `SDivMod64`, `UDivMod64` | V47 | 64-bit math |
| `Strncpy`, `Strncat` | V47 | strings |
| `VSNPrintf` | V47 | printf |
| `AddNamedObject`, `AllocNamedObjectA`, `AttemptRemNamedObject`, `FindNamedObject`, `FreeNamedObject`, `NamedObjectName`, `ReleaseNamedObject`, `RemNamedObject` | V39 | named objects |
| `GetUniqueID` | V39 | unique id |

Reference sources:

- **AmigaOS 3.2 autodocs** (`utility.doc`) — authoritative register
  conventions and return values.
- **AROS source** (`rom/utility/*.c`) — readable C implementation of the same
  API (named objects, `VSNPrintf`).
- In-tree: `amitools/data/fd/utility_lib.fd` (LVO list and registers),
  `libstructs/util.py` (structs), `libtypes/tag.py` (tag walking),
  `lib/dos/Printf.py` (`printf()` used by `VSNPrintf`).

## Design

### Mixin pattern (same as exec/dos)

Each topic module exposes a `*Mixin` class whose methods are named exactly
like the fd LVOs. `UtilityLibrary` inherits all mixins and `LibImpl`:

```python
class UtilityLibrary(
    IntMixin,
    StringMixin,
    TagMixin,
    DateMixin,
    HookMixin,
    NamedObjectMixin,
    MiscMixin,
    PrintfMixin,
    LibImpl,
):
    def __init__(self): ...            # registries usable without setup_lib()
    def setup_lib(self, ctx, base): ...  # lifecycle + shared state only
    def finish_lib(self, ctx): ...       # free tracked named objects
```

Mixins read shared state through `ctx` (the call context) so they keep working
in the unit tests that call methods directly without `setup_lib()`.

Planned modules under `amitools/vamos/lib/util/`:

- `intfunc.py` — `IntMixin`: `UDivMod32`, `SDivMod32`, `UMult32`, `SMult32`,
  `SMult64`, `UMult64`, `SDivMod64`, `UDivMod64`.
- `strfunc.py` — `StringMixin`: `ToUpper`, `ToLower`, `Stricmp`, `Strnicmp`,
  `Strncpy`, `Strncat`.
- `tagfunc.py` — `TagMixin`: all tag item / structure pack LVOs.
- `datefunc.py` — `DateMixin`: `Amiga2Date`, `Date2Amiga`, `CheckDate`.
- `hookfunc.py` — `HookMixin`: `CallHookPkt`.
- `namefunc.py` — `NamedObjectMixin`: the named-object LVOs.
- `miscfunc.py` — `MiscMixin`: `GetUniqueID`.
- `printffunc.py` — `PrintfMixin`: `VSNPrintf`.

### 64-bit math

- `SMult64`/`UMult64(arg1 D0, arg2 D1)` return the 64-bit product with the
  high word in `D0` and the low word in `D1`.
- `SDivMod64`/`UDivMod64(hi D1, lo D0, divisor D2)` divide the 64-bit
  dividend by the 32-bit divisor and return the quotient in `D0` and the
  remainder in `D1`. On overflow (quotient does not fit in 32 bits, or divisor
  is zero) the registers are left unchanged and the `V` flag is set.

### Strings

`Strncpy`/`Strncat(dst A1, src A0, size D0)` copy/append at most `size-1`
bytes, always NUL-terminate, and return a pointer to the terminating NUL — or
`NULL` when the result was truncated. `dst == NULL` or `size == 0` returns
`NULL`; `src == NULL` is treated as the empty string.

### Named objects

The public `struct NamedObject` is only `{ APTR no_Object; }` (see
`utility/name.h`). vamos keeps all bookkeeping (name, namespace membership,
use count, pending removal message) Python-side and allocates a small guest
block for `no_Object`. A new `NamedObjectStruct` is exported from
`libstructs/util.py`.

Tags (from `utility/name.h`): `ANO_NameSpace=4000`, `ANO_UserSpace=4001`,
`ANO_Priority=4002`, `ANO_Flags=4003`; namespace flags `NSF_NODUPS=1<<0`,
`NSF_CASE=1<<1`.

Semantics follow AROS `rom/utility`:

- a new object starts with use count 1;
- `FindNamedObject` increments the use count (except the `name == NULL`
  enumeration case);
- `ReleaseNamedObject` decrements it; when it reaches 0 and a removal message
  is pending, the object is removed and the message replied;
- `RemNamedObject` queues the message (setting `mn_Node.ln_Name` to the
  object) and removes/replies once the use count is 0;
- `AttemptRemNamedObject` fails when the use count is still > 1.

## Steps

1. Create the `lib/util/` mixins and reduce `UtilityLibrary` to a shell;
   keep the 27 existing implementations byte-for-byte. ✅
2. Implement the 16 missing functions with unit tests. ✅
3. Add a `test/unit/lib_utility_scan.py` guard (`STAGE2_VALID = 43`, no
   missing/invalid/error). ✅
4. Add `docs/vamos/dev/utility.rst` and link it from the dev index. ✅
