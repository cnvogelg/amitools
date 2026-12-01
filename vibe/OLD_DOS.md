# Old DOS / BCPL runtime binding in vamos

Plan for running the pre-C AmigaDOS programs under `vamos`: the 1.x
`CLI`/`Shell-Seg`, the BCPL file system handlers (e.g. `l/Ram-Handler`,
`l/Port-Handler`, `l/Newcon-Handler`), the BCPL `C:` commands (e.g. `c/Echo`,
`c/Type`) and the BCPL file system in the Kickstart ROM. These are not ordinary
C/assembler binaries. They are BCPL programs whose entry point and library
calls go through a **Global Vector (GV)** that `dos.library` is responsible for
building, and whose function call/return convention is not `jsr`/`rts`.

(On AmigaOS 1.0–1.3 almost all of the command-line utilities and handlers were
BCPL — 50 of the 63 1.3 `C:` commands install `GV[1]` — so the BCPL `C:`
commands are the natural `proc`-mode targets; see *Selecting the BCPL path*.)

The reference for the mechanism is the RKRM DOS section *Runtime binding of
BCPL programs* (§11.5.4, `\label{sec:bcplbinding}`) and the `GLOBVEC` mount
value table (§"GlobVec Values", `\label{table:gvvalues}`). AROS implements
the same thing in `rom/dos/bcpl.S`, `bcpl_support.c` and `bcpl_patches.c`
and is used here as the working reference model.

## Goal

* Build the `dos.library` BCPL Global Vector in `vamos`, populate it with the
  BCPL entry points the old programs expect, and publish it in
  `DosLibraryStruct.dl_GV` / `dl_A5` / `dl_A6`.
* Provide the two BCPL call/return trampolines (`BCPL_jsr` in A5,
  `BCPL_rts` in A6) so BCPL code can call GV entries and return.
* Detect a BCPL program from its loaded segments, run the runtime binder over
  them, and enter it through GV entry **#1** (`START`) with the BCPL registers
  set up, instead of entering the first byte of the first segment.
* Keep the existing C/assembler path untouched: WB 2.x–3.2.1 shells and 2.x+
  `C:` commands must keep entering at the current addresses.
* Turn the 1.3 `Shell-Seg` `xfail` in `test/extra/shell_seg.py` into a pass.

## Non-goals

* No BCPL compiler/assembler in `vamos`; we only bind already-built binaries.
* Not a general m68k emulator change: BCPL is modeled with the existing trap
  block / stub machinery, plus a small amount of native m68k for the two
  trampolines and the call-in.
* No Workbench GUI, no Intuition-driven BCPL programs (the 1.3 Workbench is a
  separate, much larger topic).
* Not aiming at bit-exact AROS behavior, only at what the real 1.x/2.x
  programs exercise.

## Assessment (current state)

`vamos` already has most of the *plumbing*, but nothing BCPL-specific is
wired up:

| Piece | State |
|-------|-------|
| `DosLibraryStruct.dl_GV` / `dl_A2` / `dl_A5` / `dl_A6` | fields exist (`libstructs/dos.py:275`), **never assigned** |
| `BCPL_jsr` / `BCPL_rts` trampolines | do not exist |
| Global Vector + runtime binder | do not exist |
| BCPL process detection | does not exist |
| `Process.glob_vec` (`pr_GlobVec`) | set to `0xFFFFFFFF` as a marker (`Cli.py:645`) |
| `ShellProcess` entry | hard-coded `prog_start += 8` (`Process.py:429`) |
| `BinProcess` entry | `prog_start` (first byte) (`Process.py:194`) |
| A2/A5/A6 guard | removed (step 10); the C path leaves them unset, BCPL sets real values |
| `old_dos_guard` config | removed (step 10) |
| BPTR/BSTR helpers | `astructs/pointer.py:181` (`BCPLPointerType`) already exists |

The 2.x–3.2.1 `Shell-Seg` binaries work today because they are C programs with
a BCPL-compatible startup stub at `seg+8` that ends in `jmp (a6)`, and
`ShellProcess` points A6 at the machine exit trap. That is a special case, not
the BCPL runtime binder. The 1.3 shell is a genuine BCPL program and is pinned
`xfail` (`test/extra/shell_seg.py:33`, `test/shell-seg/README.md`).

## Background: the BCPL calling convention

BCPL has no C stack frames. A program is a tree of routines that share a
**Global Vector** of function pointers and data. Registers carry the calling
state (AROS `bcpl.S`, RKRM §11.5.4):

```text
  A1 = BCPL frame pointer (FP)         args/results live at (A1)
  A2 = Global Vector base
  A3 = BCPL return address
  A4 = function to call (GV entry)
  A5 = BCPL_jsr   (call trampoline; +0x10 multiply, +0x12 div/mod)
  A6 = BCPL_rts   (return trampoline)
  D1..D4 = arguments; D1 = result
```

`BCPL_jsr` (from AROS, the canonical shape):

```text
BCPL_jsr:
    move.l  (sp)+,a3            ; caller's return address from the C stack
    movem.l a1/a3-a4,-12(a1,d0) ; stash old FP/ret/func at the new frame
    adda.l  d0,a1               ; A1 = next frame (d0 = frame size)
    movem.l d1-d4,(a1)          ; arguments into the new frame
    jmp     (a4)                ; enter the BCPL routine

BCPL_rts:
    movem.l -12(a1),a1/a3       ; restore old FP and return address
    move.l  -4(a1),a4           ; restore old A4
    jmp     (a3)                ; back to the BCPL caller
```

So a GV entry is reached with `jmp (a4)` and returns with `jmp (a6)`. This is
why a GV slot can be modeled as a 4-byte stub:

```text
        trap #tid        ; 2 bytes: enter Python
        jmp  (a6)        ; 2 bytes: BCPL return after Python ran
```

## Runtime binding (RKRM DOS §11.5.4)

The segment layout of a BCPL binary (paraphrasing the RKRM):

```text
 segment start (hunk data, = vamos Segment.addr = prog_start)
 +0  :  long  offset  -> longword distance to the GV init data
 +4  :  ...code...
 ...
                          GV init data (scanned backwards, high -> low):
 +0        long  GV size  (validity check only; public GV needs 150)
 -4        long  func offset 1     \
 -8        long  GV index 1         | pairs, higher address = function offset
 -12       long  func offset 2      | relative to segment start, lower address
 -16       long  GV index 2         | = GV index; offset 0 terminates
 ...                                /
 +N        long  0  (terminator)
```

The first longword of the segment is *not* executed for a BCPL process. The
runtime binder instead:

1. reads `offset` (longwords) from the segment start,
2. reads `GV size` at `segment + (offset-1)*4` (the longword just before
   `segment + offset*4`),
3. walks the pairs downwards, and for each writes
   `GV[index] = segment + func_offset`,
4. stops at a function offset of `0`.

The process is then entered through **`GV[1]`** (the `START` function), not
through the first byte of the segment. RKRM §11.5.4 is explicit: *"their
processes are not started from the first byte of the first segment, but
through the Global Vector entry #1, which contains the address of the START
function"*.

Registers that must be preserved across a BCPL routine are A0, A2, A4 and A5;
A6 is the BCPL return code. A BCPL handler/CLI receives its startup
`DosPacket` as a BPTR in **D1**, not via `pr_MsgPort`.

The RKRM gives a dual-use startup stub (`CStart` for `GLOBVEC=-1/-2`,
`BCPLStart` for `GLOBVEC=0/-3`) whose table is exactly this shape; its first
longword `(CodeEnd-CodeHeader)/4` is the offset and the table sits at the very
end of the segment, with `G_START, BCPLStart-CodeHeader` as the single pair.

## Concrete finding: the 1.3 `Shell-Seg`

`test/shell-seg/Shell-Seg-1.3` (present locally) is a genuine BCPL program.
Loading it with `BinFmtHunk().load_image(...)` and decoding the first segment
(`&segment[1]` = hunk data start = vamos `prog_start`):

```text
segment size field   : 0x1bb0 (7088 = 7080 data + 8 header)
first long (offset)  : 0x000006ea = 1770 longs = 7080 bytes
GV size @ offset-1   : 0x85 = 133 entries
table (high -> low)  : func offset 0x4, GV index 0x1, terminator 0x0
=> GV[1] = prog_start + 4
```

So for 1.3 the BCPL `START` entry is `prog_start + 4`. The current
`ShellProcess._setup_entry()` does `prog_start += 8`, which is **4 bytes too
far** for a real BCPL segment. For the C shells it is correct:

```text
Shell-Seg-37.69:  +0=00000000  +4=00000013  +8=48e700c2  <- code at +8
Shell-Seg-47.48:  +0=00000000  +4=0000000a  +8=4efa006a  <- code at +8
```

The first longword `0` is not a valid BCPL offset, so these are *not* BCPL and
must keep using the `+8` C stub. This is the detection problem the design has
to solve.

## Reference model: AROS

AROS is the best available reference because it is the only maintained
implementation of the binder:

* `bcpl_support.c:BCPL_AllocGlobVec` allocates `NegSize + PosSize`
  (`0xb0 + 0x21c = 0x2cc`), points the GV at the positive area, stores the slot
  count in `GV[0]` (`0x21c/4 = 135`) and calls `BCPL_InstallSeg` for each
  segment.
* `BCPL_InstallSeg` inserts the system entries (negative slots + DOSBase /
  IntuitionBase) and then, per segment, skips it when
  `segment[-1] < segment[1]` ("does not look like BCPL"), otherwise reads the
  table backwards exactly as above, with
  `GV[index] = &segment[1] + func_offset`.
* `BCPL_RunHandler` waits on `pr_MsgPort`, gets the `DosPacket`, builds the GV,
  and enters `GV[1]` with D1 = packet BPTR, A1 = `pr_Task.tc_SPLower`,
  A2 = GV, A3 = `&pr_ReturnAddr`, A4 = `GV[1]`.
* `bcpl_patches.c:PatchDOS` sets `dl_A5 = &BCPL_jsr`, `dl_A6 = &BCPL_rts`,
  `dl_GV = GV` (A2 is left alone), and patches the DOS jump table so that
  (a) the result is left in **both D0 and D1** and (b) the 1.x DOS functions
  can be called **without `DOSBase` in A6** — both are BCPL side effects that
  old programs rely on.
* The GV slot map (`bcpl.inc`): negative `-0x84..-0x04` are DOS functions
  (`Open`, `Read`, `Write`, `Seek`, `Lock`, `Examine`, `Info`, `IoErr`,
  `LoadSeg`, ...); positive `0x04` = `START`, `0x08` = `Exit`,
  `0x0c/0x10/0x14` = multiply/divide/mod, then the BCPL runtime string/IO
  helpers up to `0x218` (`findCLI`). `0x204` = `DOSBase` (a value, not a
  function), `0x170` = `IntuitionBase`.

## Design

### Overview

```text
                     DosLibrary.setup_lib()
                            |
              build system GV + native trampolines
                            |
     dl_GV = GV base   dl_A5 = &BCPL_jsr   dl_A6 = &BCPL_rts
                            |
     ProcessBase.load_binary() -> detect BCPL segment?
                            |
             yes -----------+----------- no
              |                          |
   per-process GV copy              unchanged path
   run binder over segments         (BinProcess: first byte)
   A2=GV A5=jsr A6=rts              (ShellProcess: +8)
   PC = call-in -> GV[1]
```

### Where the Global Vector lives

**The system GV is always built**, whether or not the program being run needs
it. It is `dos.library` state, not process state: build it unconditionally in
`DosLibrary.setup_lib()`, publish `dl_GV` / `dl_A5` / `dl_A6`, and free it in
`finish_lib()`. This mirrors AROS `PatchDOS`, which runs at `dos.library` init
and never looks at the caller. A C program that ignores BCPL simply never
touches `dl_GV`; a BCPL one finds it already there. The `--no-globvec` switch
(or `dos.globvec = off` in the config) skips the whole build for a run that
only uses C/assembler binaries. Add a small module, e.g.
`amitools/vamos/lib/dos/bcpl.py`, that:

* allocates the **system** GV, initialized to the slot count (`GV[0]`) and the
  DOSBase value slot, and stores it in `lib_struct.dl_GV`; the negative DOS
  function slots are bound to Python handlers as they are implemented (steps 6
  and 8), via the slot helper from step 2;
* allocates the two native trampolines and stores their addresses in
  `lib_struct.dl_A5` / `dl_A6`;
* frees both in `DosLibrary.finish_lib()`.

A per-process GV (a copy of the system GV extended with the segment's entries)
is what AROS builds in `BCPL_AllocGlobVec`. `vamos` keeps a **single shared
GV** instead, but sizes it with headroom: the public AmigaDOS 1.x GV has 150
positive slots (RKRM DOS §11.5.4) and AROS allocates 135, yet a 1.3 program may
use *private* globals beyond the public area and declares the total it needs in
its segment's GV-size field (e.g. `c/Type` uses slots 155–158 and declares
158). A shared GV must therefore be large enough for every program, so
`GV_SLOTS` is 256 (`GV_POS_SIZE = 0x400`) rather than AROS's 135; split into
per-process copies only if a program mutates its GV (some do — AROS keeps
`GV_DEBUG_Result2` etc.).

The GV data lives in machine memory so BCPL code can index it directly:

```text
   GV base (A2, dl_GV)  ->  [ GV[0] = slot count ]
   negative area        ->  GV[-1].. = DOS BCPL functions
   positive area        ->  GV[1] = START, GV[2] = Exit, ...
```

### Trampolines and GV slots

Two different kinds of stub:

1. **Native m68k** for `BCPL_jsr` and `BCPL_rts` (and the initial call-in).
   These are pure register/stack operations; hand-assembled bytes written into
   a machine memory block are simpler and faster than a Python round-trip, and
   match AROS. `BCPL_jsr+0x10` / `+0x12` must also be the multiply / divmod
   branches.

2. **Trap stubs** for the individual GV functions. Each implemented slot is
   `trap #tid; jmp (a6)` (4 bytes). The Python handler reads D1–D4, calls the
   existing `dos.library` implementation (or a BCPL-specific helper), writes
   the result to D1 (and D0, see the side-effect patch), and returns. The
   following `jmp (a6)` performs the BCPL return through `BCPL_rts`.

This is the same idea as `libcore/patch.py` (`LibPatcherMultiTrap`): allocate
a trap block, one trap id per slot, point the GV slot at it. `BcplSlotPatcher`
is a BCPL variant of it (4-byte `trap; jmp (a6)` stubs, GV indexing) rather
than a reuse of the FD/jump-table bound class.

### Selecting the BCPL path

The GV always exists, so "does this need a GV?" is not the question. The two
call sites answer it differently:

**Handlers — use `dol_GlobVec`, not a binary probe.** The mount value is
authoritative (`table:gvvalues`):

```text
  dol_GlobVec == -1/-2  -> new handler  (C/assembler startup, current path)
  dol_GlobVec ==  0/-3  -> old handler  (BCPL system GV; -3 is the shared list)
  dol_GlobVec  >  0     -> old handler  (BCPL custom GV, BPTR; deferred)
```

`vamos` already carries this: `handler/native/config.py` has
`GLOBVEC_C = -1` / `GLOBVEC_ASM = -2` and a `globvec` option, `dol_GlobVec` is
written into the device node, and `_driver_globvec()` even recovers it from an
RDB driver. So the native handler path
(`handler/native/manager.py:_load_program`) only has to branch on the value
(`startup.is_bcpl_globvec`):

```text
  -1/-2 : start_pc = seglist.get_start_pc()                 (unchanged)
  0/-3/>0: install the segments, start_pc = call-in, BCPL regs
```

The `>0` custom-GV case stays deferred.

The 1.3 `devs/MountList` confirms the split, and the binaries agree with it:

```text
  SPEAK:   Handler = L:Speak-Handler     GlobVec = -1   C/asm  (first long 2c79...)
  PIPE:    Handler = L:Pipe-Handler      GlobVec = -1   C/asm  (4e56...)
  FAST:    FileSystem = l:FastFileSystem GlobVec = -1   C/asm  (600e... "V63.03")
  NEWCON:  Handler = L:Newcon-Handler    (no GlobVec)   BCPL   (off=1874, GV1=+4)
  AUX:     Handler = L:Aux-Handler       (no GlobVec)   BCPL   (off=603,  GV1=+4)
```

So the concrete BCPL handler targets are the 1.x `l/` handlers mounted with
`GlobVec` `0`/`-3` — `l/Newcon-Handler`, `l/Aux-Handler`, and the
dos.library-mounted `l/Ram-Handler` (RAM:) / `l/Port-Handler` (PRT:). The
on-disk FFS (`l/FastFileSystem`) is *not* BCPL; the BCPL file system is the
OFS built into the Kickstart ROM.

**Processes — always run the binder, enter `GV[1]` if it bound one.** For the
shell, CLI and plain commands there is no mount value. Instead of a separate
"is it BCPL?" gate, run the runtime binder over the segments unconditionally:
it is a no-op for non-BCPL segments because the size/offset check rejects
them. Then:

```text
  binder installed GV[1] for this process -> enter GV[1]   (BCPL)
  otherwise                               -> C entry      (first byte / +8)
```

The binder's own recognition test is the same probe AROS uses: the first
longword `off` is a plausible offset (`off != 0`, `off*4 <= segment_size`),
the GV size at `prog_start + (off-1)*4` is `> 0`, and the table decodes cleanly
and terminates with a `0` function offset. This accepts 1.3 (`off=1770`,
size `133`) and rejects both the C shells (`off=0`) and normal C/assembler
binaries (first longword is an instruction, far larger than the size).

The one place a role is known up front is the resident set: the legacy `CLI`
resident is BCPL, `shell` / `BootShell` are C/assembler. Those can be tagged
explicitly rather than probed. Note that in 1.3 the `CLI` resident *is*
`L:Shell-Seg` (`s/Startup-Sequence`: `Resident CLI L:Shell-Seg SYSTEM PURE
ADD`), so the 1.3 CLI and shell are the same BCPL binary.

**The 1.x `C:` commands are mostly BCPL.** A probe of the 1.3 Workbench `C:`
finds 63 commands, of which **50 install `GV[1]`** (BCPL) and only 13 are
C/assembler (`Avail`, `Binddrivers`, `Ed`, `EndIf`, `EndSkip`, `FF`, `IconX`,
`Lab`, `LoadWB`, `RemRAD`, `SetClock`, `SetPatch`, `Version`); 1.0–1.2 are
similar. They are **two-segment** BCPL binaries:

```text
  segment 0  shared BCPL runtime   first long is code   -> binder skips it
  segment 1  the program           first long = offset  -> installs GV[1]=+4
```

(An earlier probe only looked at segment 0 — whose first longword is code, not
an offset — and wrongly concluded the whole set was C.) So the BCPL `C:`
commands are the natural `proc`-mode targets, and `C:Run`/`C:NewCLI`/`C:NewShell`
— which create BCPL processes from a seglist (AROS `BCPL_CreateProcBCPL`) —
exercise the same path.

### Entering a BCPL process

For a BCPL segment, set (AROS `BCPL_RunHandler`):

```text
  A0 = 0                (base for BCPL absolute addressing (A0,Dn.l))
  A1 = initial BCPL frame (process stack lower area)
  A2 = GV base
  A3 = address of a return slot (points at the exit trap)
  A4 = GV[1]            (the START routine)
  A5 = BCPL_jsr
  A6 = BCPL_rts
  D1 = startup DosPacket BPTR (handlers/CLI), 0 for a plain command
  D2..D4 = 0
  PC = native call-in stub that performs the BCPL_jsr into A4
```

The call-in stub is the analog of AROS `BCPL_thunk`: it builds the initial
frame at A1 and jumps to A4. The initial frame is pre-seeded so the first
`BCPL_rts` returns to the exit trap (via A3), giving a clean process end.

`A0` must be zeroed explicitly: BCPL uses it as the base of absolute
addressing, and unlike A2/A4/A5/A6 it is not otherwise touched by the call-in,
so a value left over from a previously run process leaks through and makes the
program read the wrong memory (the 1.3 `c/Echo` then returns 84 without
printing). AROS relies on the same invariant ("A0 is 0, as BCPL code expects
it", `rom/dos/bcpl.S`).

`ShellProcess` then no longer hard-codes `+8`; the entry is chosen from the
binder result:

```text
if binder bound this process:  # 1.3 shell, 1.3 C:, BCPL handlers ...
    enter GV[1]                (BCPL registers)
else:                          # C shells 2.x+ / normal binaries
    C entry                    (BinProcess: first byte; ShellProcess: +8)
```

`BinProcess` / `proc` mode gets the same treatment so a plain BCPL `C:`
command runs from the command line. `Cli.run_sub_command` and `Cli._spawn`
(the `RunCommand` / `CreateNewProc` paths) likewise no longer set
A2/A5/A6 (step 10). The native handler path
(`handler/native/manager.py:_load_program`) branches on the `dol_GlobVec`
sign as described above.

**Registers are set per path, not globally.** Always building the GV does not
mean always loading A2/A5/A6 with it:

* the C shells' `+8` stub ends in `jmp (a6)`, so A6 has meaning for them —
  today `ShellProcess` points it at the machine exit trap. If we wanted to
  unify, A6 would have to point at `BCPL_rts` with a pre-seeded frame (A1/A3)
  so that same `jmp (a6)` exits cleanly; that is an optional refinement of the
  C path, not a prerequisite;
* the C path leaves A2/A5/A6 unset (step 10). The old `old_dos_guard`
  diagnostic that used to hold a guard region in those registers is gone now
  that a BCPL process gets real BCPL values instead.

### DOS side-effect patches

Old BCPL programs call DOS through the negative GV slots and expect the
original 1.x side effects. Two are needed (AROS `PatchDOS`):

* **result in D0 *and* D1** — the BCPL ABI returns in D1, but the same code
  often inspects D0;
* **callable without `DOSBase` in A6** — the 1.x DOS functions must not
  dereference A6.

In `vamos` the DOS functions are Python, so the simplest faithful approach is
to make the *BCPL GV slot* handler normalize the result (D1, mirrored to D0)
and never read A6, rather than patching the C-visible DOS jump table.

### `GLOBVEC` mount values

`table:gvvalues` defines the handler startup types:

```text
  -1  C/assembler handler, exclusive device list
  -2  C/assembler handler, shared device list
   0  BCPL handler using the system GV, exclusive
  -3  BCPL handler using the system GV, shared
  >0  BCPL handler with a custom GV (BPTR), exclusive
```

For a first cut, `0`/`-3` map to "build/use the system GV and enter GV[1]",
and `-1`/`-2` map to the existing C path. `>0` (custom GV) can be deferred.

### Package / file layout (proposed)

```text
amitools/vamos/lib/dos/bcpl.py        # system GV, slot map, binder, call-in
amitools/vamos/libcore/bcpl.py        # native BCPL_jsr/BCPL_rts + trap-slot helper
amitools/vamos/lib/DosLibrary.py      # setup_lib/finish_lib build & free the GV
amitools/vamos/lib/dos/Process.py     # BCPL detection + entry in ProcessBase
amitools/vamos/lib/dos/Cli.py         # CreateProc/CreateNewProc/RunCommand paths
amitools/vamos/loader/seglist.py      # SegList.is_bcpl() / probe helper
```

## Step plan

1. **System GV + trampolines.** Build the GV in `DosLibrary.setup_lib()`, set
   the slot count (`GV[0]`) and the DOSBase value slot, allocate native
   `BCPL_jsr`/`BCPL_rts`, publish `dl_GV`/`dl_A5`/`dl_A6`. No behavior change
   yet. Test: the fields are non-zero and the trampolines disassemble.
2. **GV slot trap helper.** A helper (`BcplSlotPatcher`) that turns a GV index
   into a `trap; jmp (a6)` stub bound to a Python callable. It mirrors
   `LibPatcherMultiTrap` but writes BCPL return stubs and indexes the GV
   instead of a library jump table (the existing class is FD/jump-table bound
   and emits `trap; rts`). Test: a synthetic call through a slot returns the
   right D1.
3. **Binder.** `Segment.is_bcpl()` / `SegList.is_bcpl()` and
   `decode_bcpl_table()` in `loader/seglist.py`, plus
   `BcplGlobVec.install_segments(seglist)` in `lib/dos/bcpl.py`. The probe
   requires `off != 0`, `off*4 <= segment_size`, a non-zero GV size and a
   table that terminates with a `0` function offset; the binder installs the
   `(index, func_addr)` pairs and reports whether `GV[1]` (`START`) was bound.
   Out-of-range indices (e.g. `l/Ram-Handler` seg 0's `GV[156]`, above the
   public area) are skipped — but the shared GV is sized with headroom (see
   *Where the Global Vector lives*) so a program's real private globals
   (`c/Type` slots 155–158) fit. Test: on `Shell-Seg-1.3` it yields exactly
   `GV[1] = prog_start + 4`, GV size 133, and rejects the C shells; a
   regression over the `test/shell-seg` set.
4. **BCPL process entry.** *(done)* `ProcessBase._setup_entry()` runs
   `BcplGlobVec.install_segments()` over `bin_seg_info.seglist`; when it binds
   `GV[1]` the process is BCPL and `prog_start` becomes the native call-in
   (`BcplTrampolines.call_in_addr`) instead of the first byte. The call-in is a
   copy of the `BCPL_jsr` prologue minus the return-address pop, followed by an
   exit stub (`move.l d1,d0 ; jmp (exit_addr).l`) modeled on AROS
   `BCPL_thunk`; both live in the trampoline block. `_get_start_regs()` gains a
   BCPL branch (`D0=BCPL_FRAME_SIZE`, `D1`=startup packet, `D2-D4=0`,
   `A2=gv_base`, `A3=exit_stub`, `A4=GV[1]`, `A5=BCPL_jsr`, `A6=BCPL_rts`); the
   C path leaves A2/A5/A6 unset (the `old_dos_guard` was removed in step 10).
   `A1` (the initial frame pointer) is set
   to `stack.lower + 4` once `ExecTask` has allocated the stack, leaving room
   for the caller's `A4` slot the outermost `BCPL_rts` reads back at
   `[A1-4]`. `ShellProcess` skips its C-only `+8` stub for BCPL and passes the
   startup `DosPacket` BPTR in `D1`; `shell_start` is set in both cases. The
   C/assembler path is unchanged. Tests: `test/unit/libcore_bcpl.py`
   (`call_in_enter_test` runs a synthetic BCPL routine through the call-in on a
   real `Machine`/`Runtime`) and `test/unit/dos_process.py`
   (`dos_bin_process_bcpl_entry_test`, `dos_shell_process_bcpl_entry_test`).
5. **`test/bcpl` fixtures.** *(scaffolding done)* `extract-bcpl.py`,
   `README.md` and `.gitignore` exist following `test/shell-seg`, and the 1.3
   handlers and BCPL `C:` commands (`c/Echo`, `c/Type`) are listed in
   `test/blob_files.txt`. The maintainer still runs the extractor and
   `BLOB_PASSPHRASE=… test/blob_encode.sh` to add the encrypted blob; the tests
   skip while the files are absent. Prerequisite for steps 7 and 9.
6. **1.3 shell.** *(prompt done; exit deferred)* `Shell-Seg-1.3` now runs
   through the BCPL call-in and prints its interactive prompt
   (`\x0f0.SYS:> `). The subset of the BCPL runtime library it takes from
   `dos.library` is ported into `lib/dos/bcpl_runtime.py` (`writef`, `writes`,
   `wrch`, `rdch`, `unrdch`, `readn`, `rditem`, `newline`, the
   `find`/`select`/`end` I/O slots, the string/vector helpers, `res2`,
   `findtask`, `findrootnode`, `setsignals`/`clearsignals`, `sendpacket`,
   `execute`, `load`/`unloadseg`, `deviceproc`, `lock`/`unlock`, `runcommand`,
   `cliinit`, …), together with the negative DOS slots (`tobstr`, `tocstr`,
   `isinteractive`, `clearvec`, `copyvec`). The startup packet's `dp_Type`
   points at `GV[133]` (`CliInit`), which seeds the shell-built CLI's stream
   fields and prompt from the process CLI, following AROS
   `internal_CliInitAny`. The 1.3 shell has no built-in `EndCLI`: it runs the
   BCPL `C:EndCLI` command, which ends the shell by setting `cli_Background`
   through the Global Vector (step 7), so its `test/extra/shell_seg.py` case
   now runs to completion and asserts the shell's own BCPL exit wording. The
   C/assembler path is unchanged.
   Tests: `test/unit/lib_dos_bcpl_runtime.py`.
7. **Plain BCPL programs (`proc` mode) and the shell.** *(done)* A BCPL `C:`
   command (`c/Echo` first, then `c/Type`) runs as a real two-segment `GV[1]`
   process through the existing `BinProcess` path; the shared GV is enlarged so
   a program's private globals (`c/Type` 155–158) fit. `BcplRuntime` gains
   `rdargs` (`GV[78]`), which parses the BSTR template through the DOS
   `ReadArgs` and rewrites the C-string results into BSTRs in the caller's
   vector tail, skipping `/N`/`/S`/`/T` fields. `TemplateArgList.parse_string`
   counts empty fields (``,NOLINE/S`` has two), and `ReadArgs` no longer
   converts the template BSTR in place (the byte after it is live data in
   `Echo`). `run_command()` (`GV[121]`/`RunCommand`) now also runs a BCPL
   command: it resolves the seglist, runs the binder over its segments and,
   when they bound `GV[1]`, passes that `START` entry to `run_sub_command()`,
   which enters through the BCPL call-in with the BCPL registers. Because the
   1.3 shell passes `stacklongs=0`, a BCPL command's stack is clamped to
   `PROC_STACKSIZE` (AROS `RunCommand`) so its initial frame and local
   workspace stay inside the stack. In 1.x the CLI is addressed through the GV
   (`GV[134+i]` are the leading `cli_*` fields), so `run_command` mirrors the
   CLI into the GV before a BCPL command and copies back the fields the command
   changed afterwards. `C:EndCLI` ends the shell by setting `cli_Background`
   through `GV[145]`; the shell leaves its prompt loop on EOF and calls
   `remProcess` (`GV[34]`), which AROS maps to BCPL `Exit`. Both `Exit`
   (`GV[2]`) and `remProcess` are now implemented, so a BCPL process ends
   through the machine exit trap with its `D1` code (the 1.3 shell exits with
   rc 128). Tests: `test/extra/bcpl_cmds.py` (in-process and `--run-subproc`),
   `test/extra/shell_seg.py` (`shell_seg_1_3_bcpl_command_test` and the
   `endcli` variant), plus unit coverage of `rdargs`/empty fields, the
   `run_command` BCPL/C split and the `Exit`/`remProcess` slots.
8. **DOS side effects.** *(done)* D1/D0 mirroring and no-A6 handling for the
   negative slots. `BcplRuntime._ret` normalizes every slot result to D1 and D0;
   the negative DOS slots convert the BSTR arguments to C strings and call the
   existing Python DOS functions directly (never through `DOSBase`/A6).
9. **Handlers / `GLOBVEC`.** *(done)* `handler/native/manager.py` branches on
   the mount's `dol_GlobVec` (`0`/`-3`/`>0` = BCPL via `startup.is_bcpl_globvec`,
   `-1`/`-2` = the C path). A BCPL handler is loaded like any other seglist, its
   segments are installed into the system GV and it is entered through the BCPL
   call-in with the startup `DosPacket` in `D1` (`_start_bcpl`); the startup
   reply is drained from a Python queue port, then the handler blocks in
   `taskwait` (`GV[41]`) on its real `pr_MsgPort`. The runtime slots the 1.3
   handlers need (`setIO`/`doIO`/`sendIO`, `getvec`/`freevec`,
   `openDevice`/`closeDevice`, `parentDir`, `taskwait`, `putPkt`,
   `returnPacket`, `addDevice`, `datestamp`, `extractDeviceName`) are ported into
   `lib/dos/bcpl_runtime.py` from AROS. `l/Ram-Handler` is the self-contained
   target (it needs no device); `Aux`/`Port` stop in startup because `vamos` has
   no `serial.device` and `Newcon` needs Intuition. A 1.x handler replies
   `ERROR_OBJECT_IN_USE` to `ACTION_DIE`; the manager forces the teardown for a
   BCPL handler (there is no caller-side object to close and retry), so shutdown
   stays clean. Test: `test/unit/handler_native_bcpl.py`.
10. **Remove `old_dos_guard`.** *(done)* Dropped the config option and the
    `odg_base` plumbing (`cfg/machine.py`, `memmap.py`, `libmgr/setup.py`,
    `DosLibCtx`, `Process`, `Cli`) now that A2/A5/A6 carry real BCPL values;
    the C path leaves them unset.
11. **Docs.** *(done)* Updated the user manual (new *Old AmigaDOS (BCPL)
    programs* section, `--no-globvec`, shell note), the developer manual
    (`architecture.rst`, handler `globvec`), and `test/shell-seg/README.md` /
    `test/bcpl/README.md` (with steps 6/9).

## Testing

* `test/extra/shell_seg.py::shell_seg_variant_endcli_test[Shell-Seg-1.3]`:
  the BCPL shell runs the BCPL `C:EndCLI` command, which sets
  `cli_Background` through the Global Vector; the shell leaves its prompt loop,
  prints its own BCPL wording for an interactive CLI (`CLI process 0 ending`)
  and ends through `remProcess` with rc 128. The test provides `C:EndCLI` from
  the `test/bcpl` fixtures and asserts the same prompt/exit shape as the other
  shells.
* Step 1–2 unit tests: `test/unit/libcore_bcpl.py` (trampoline layout/block,
  multiply/divmod helpers, the `trap ; jmp (a6)` slot patcher) and
  `test/unit/lib_dos_bcpl.py` (`BcplGlobVec` and the real
  `DosLibrary.setup_lib()` publishing `dl_GV`/`dl_A5`/`dl_A6`).
* Step 3 unit tests: `test/unit/loader_bcpl.py` decodes a synthetic table and
  the real fixtures (asserting `GV[1] = prog_start + 4`, GV size `133`), and
  rejects the C shells (37.69/39.13/40.2/45.7/46.10/47.47/47.48) and the
  two-segment BCPL `C:` command layout; `test/unit/lib_dos_bcpl.py` covers
  `BcplGlobVec.install_segments()` (in-range install, out-of-range skip, the
  real shell, a C shell and a two-segment command).
* Step 4 unit tests: `test/unit/libcore_bcpl.py::call_in_enter_test` enters a
  synthetic BCPL routine through the native call-in on a real
  `Machine`/`Runtime` and checks the frame and the D1->D0 exit mirroring;
  `test/unit/dos_process.py` pins the BCPL `BinProcess`/`ShellProcess`
  registers and the call-in `prog_start`.
* Step 6 unit tests: `test/unit/lib_dos_bcpl_runtime.py` drives the
  `BcplRuntime` slot handlers directly (mock CPU/memory plus a tiny fake DOS
  context): the output primitives (`writef`, `write_base`, the
  `write*`/`wrch`/`writet` slots), the I/O slots (`rdch`/`unrdch`/`readn`/
  `rditem`, `input`/`output`, `select*`/`end*`, `find*`), the string/vector
  helpers, `res2`, `findtask`/`findrootnode`, the signal slots, `sendpacket`
  and `cliinit` (stream fields and prompt seeding from the process CLI).
* Step 7 unit tests: `test/unit/lib_dos_bcpl_runtime.py` covers `rdargs`
  (string conversion into the vector tail, the switch/keyword slots, the `/N`
  skip and the out-of-space `ERROR_NO_FREE_STORE` path);
  `test/unit/lib_dos_args.py` covers the empty-template-field case;
  `test/unit/lib_dos_bcpl.py` pins the GV headroom (a private slot `GV[156]`
  installs) and the out-of-range skip. `test/unit/lib_dos_cli.py` pins the
  `run_command` split (a C command gets `bcpl_entry=None`, a BCPL seglist is
  bound and its `START` entry passed through). `test/extra/bcpl_cmds.py` runs
  `bcpl:Echo-1.3`/`bcpl:Type-1.3` in `proc` mode (in-process and
  `--run-subproc`); `test/extra/shell_seg.py::shell_seg_1_3_bcpl_command_test`
  drives the 1.3 shell running `echo hello` from a `C:` volume (bounded, since
  that test does not provide `C:EndCLI`), and
  `shell_seg_variant_endcli_test[Shell-Seg-1.3]` provides `C:EndCLI` and
  asserts the shell exits. `test/unit/lib_dos_bcpl_runtime.py::bcpl_runtime_exit_test`
  drives the `Exit`/`remProcess` slot (D1 -> D0 and the run-exit trap).
* Step 8 unit tests: `test/unit/lib_dos_bcpl_runtime.py` drives the negative
  DOS slots and asserts the BSTR-to-C-string conversion and the D0/D1 mirroring.
* Step 9 unit test: `test/unit/handler_native_bcpl.py` mounts
  `l/Ram-Handler` with `globvec=0`, asserts the device node and that the program
  took the BCPL call-in (`is_bcpl`, a non-zero `bcpl_entry`), then that the
  forced `ACTION_DIE` teardown frees the session (its internal buffers are the
  pinned leftovers); a second case pins the `globvec` gate (`0`/`-3` BCPL,
  `-1` C). `test/unit/lib_dos_bcpl_runtime.py` drives the new IO-request slots
  (`setIO`, `getvec`/`freevec`, `extractDeviceName`). The C-handler path stays
  covered by `test/unit/handler_native_e2e.py`.
* A trap-slot test: enter a synthetic BCPL routine via `BCPL_jsr` and confirm
  the frame/return behavior and the D1 result.
* A native-handler test using a `test/bcpl` BCPL `l/` handler mounted
  `GlobVec = 0` (`l/Newcon-Handler` or `l/Aux-Handler`), plus a regression
  that the C handlers (`l/FastFileSystem`, `l/Pipe-Handler`,
  `l/Speak-Handler`) stay on the C path.
* A `proc`-mode test of a BCPL `C:` command (`c/Echo`, then `c/Type`), plus
  the shell seglist via `RunCommand`/`NewCLI`. *(done: `test/extra/bcpl_cmds.py`
  and `test/extra/shell_seg.py::shell_seg_1_3_bcpl_command_test`)*
* A binder regression over every binary in the WB fixtures: only the known
  BCPL set (the shell, `l/Newcon-Handler`, `l/Aux-Handler`, `l/Ram-Handler`,
  `l/Port-Handler`, and the 50 BCPL `C:` commands) binds; the C handlers and
  the 13 non-BCPL `C:` commands do not.

## Decisions

* Follow RKRM DOS §11.5.4 for the segment/table layout; use AROS for the
  register-level behavior (it is the only maintained implementation).
* Model BCPL GV slots with the existing trap-block machinery; use native m68k
  only for `BCPL_jsr`/`BCPL_rts` and the call-in.
* **The system GV and trampolines are always built** by `DosLibrary` and
  published via `dl_GV`/`dl_A5`/`dl_A6`; a program that does not need them
  simply ignores them.
* **Handlers pick the path from `dol_GlobVec`** (`-1`/`-2` = new C/assembler,
  `0`/`-3` = old BCPL system GV, `>0` = BCPL custom GV, deferred), not from a
  binary probe; the value is already tracked in the native handler config and
  the device node. The 1.3 `MountList` and the binaries agree on this split.
* **Processes always run the binder**, and enter `GV[1]` only if it bound the
  segments; the binder's recognition test is the only "detection" and it is
  the same one AROS uses.
* BCPL registers are loaded per path; the C `+8` stub keeps A6 = exit trap
  (or `BCPL_rts` with a pre-seeded frame, as an optional unification).
* **GV function set: implement only what the 1.3 shell actually calls** and
  grow from there, with the negative DOS slots forwarding to the existing
  Python DOS implementations.
* **Start with a single shared GV, sized with headroom**; add per-process
  copies only when a target mutates its GV. `GV_SLOTS` is 256 (the public GV
  is 150, AROS uses 135) so a program's private globals — `c/Type` uses slots
  155–158 — stay inside the allocation instead of spilling into the stub block
  allocated right after it.
* **Initial frame follows AROS** (`A1 = tc_SPLower`, `A3 = &pr_ReturnAddr`);
  the trampolines are a `DosLibrary`-owned machine memory block.
* **Reuse `BCPLPointerType`** for BSTR/BPTR conversion in GV slot signatures.
* **DOS side effects are handled in the GV slot handler** (mirror D1 to D0,
  never read A6), not by patching the C-visible DOS jump table.
* **`>0` custom GV is deferred.**
* **`old_dos_guard` is dropped.** It was a workaround for the missing GV: with
  real BCPL A2/A5/A6 there is nothing to guard, so `odg_base` and the
  `old_dos_guard` config option were removed (step 10).
* **First handler target: `l/Ram-Handler`.** `l/Newcon-Handler` / `l/Aux-Handler`
  were the design targets, but `Aux`/`Port` open `serial.device` and `Newcon`
  needs an Intuition window, so neither starts under `vamos` yet.
  `l/Ram-Handler` (also `GlobVec = 0`, mounted by `dos.library`) is
  self-contained — it opens no device and publishes its `RAM:` node — so it is
  the fixture the step-9 test drives. `l/Port-Handler` stays deferred for the
  same `serial.device` reason.
* **A BCPL handler's `ACTION_DIE` refusal forces the teardown.** A 1.x handler
  answers `ACTION_DIE` with `ERROR_OBJECT_IN_USE` (it keeps its volume). Unlike
  the C path there is no caller-side handle to release and retry with, so the
  manager logs and forces the teardown like the SFS
  `ERROR_ACTION_NOT_KNOWN` case. The handler's internal buffers survive and are
  pinned by the test.
* **Step 9 uses the single shared GV.** Installing a BCPL handler's segments
  overwrites `GV[1]` and its private slots, so only one BCPL handler can be
  active at a time; the manager captures the entry at start. Multi-BCPL-handler
  coexistence needs a per-handler GV copy and is a known limitation.
* **ROM OFS is out of scope.** The BCPL file system inside the Kickstart ROM
  would need ROM-resident extraction; the `l/` handlers cover the handler path.
* **`l/Disk-Validator` is dropped.** It is a BCPL *library* whose entry is
  `GV[198]`, not a standard `GV[1]` process, so it cannot be run as a plain
  BCPL program; its 1.x startup is tied to the file-system protocol. It is
  neither a fixture nor a target.
* **BCPL `C:` commands are the `proc`-mode fixtures.** `c/Echo` and `c/Type`
  (1.3) are two-segment BCPL binaries; the binder skips the shared runtime
  segment 0 and binds segment 1's `GV[1]`. `c/Echo`'s template
  (`,NOLINE/S,FIRST/K,LEN/K`) has an **empty leading positional field**, so
  `TemplateArgList.parse_string` counts empty fields (AmigaDOS `',' + 1`) and
  the BCPL `rdargs` slot rewrites the results into BSTRs in the vector tail.
  Running the shell seglist through `RunCommand`/`NewCLI` exercises the same
  process path.
* **BCPL process creation is triggered by `NP_SegList`** (plus the binder
  result); `NP_Entry` stays a raw entry. `C:Run`/`C:NewCLI`/`C:NewShell` are
  the drivers.
* **The BCPL runtime library is ported from AROS.** The 1.3 shell takes its
  `writef`/`wrch`/`rdch`/`readn`/… from `dos.library`'s GV, so the needed
  subset of `bcpl_support.c` is ported (grown as the shell demands).
* **The 1.3 shell's exit path goes through the GV.** The shell stays
  interactive (its `cli_Background` is 0) until a command sets it; the BCPL
  `C:EndCLI` command does so through `GV[145]`, the shell leaves its prompt loop
  on EOF and ends through `remProcess` (`GV[34]`), which AROS maps to BCPL
  `Exit` (`GV[2]`). Both slots enter the machine's run-exit trap with the code
  in `D1`, so the shell's test runs to completion with rc 128.
* **Copyrighted BCPL fixtures live in `test/bcpl`**, following the
  `test/shell-seg` pattern: an `extract-bcpl.py` extractor, a `README.md`, a
  `.gitignore`, and entries in `test/blob_files.txt`; the encrypted blob is
  regenerated by the maintainer with `test/blob_encode.sh`.

## Open questions

None at the design level — the remaining items are implementation details
settled in the step plan:

* **Binder recognition edge cases** — keep the always-run binder conservative
  and add a regression over every WB fixture (only the known BCPL set binds).

## Status

- [x] Investigate RKRM DOS §11.5.4 and `table:gvvalues`
- [x] Probe the 1.3 `Shell-Seg` (GV[1] = `prog_start + 4`, GV size 133)
- [x] Review AROS BCPL reference implementation
- [x] Map the current `vamos` integration points
- [x] Confirm the 1.x BCPL targets (shell, `l/` handlers, BCPL `C:` commands, CLI resident, ROM OFS)
- [x] Write this architecture overview
- [x] Decide the design questions (see *Decisions*)
- [x] Decide the `test/bcpl` fixture inventory (1.3 set: handlers +
      `c/Echo`/`c/Type`/`c/EndCLI`)
- [x] Add the `test/bcpl` scaffolding (extractor/README/.gitignore + manifest)
- [x] Populate the blob (maintainer: extractor + `blob_encode.sh`)
- [ ] Implement (steps 1–11)
  - [x] Step 1: system GV + trampolines (`libcore/bcpl.py`, `lib/dos/bcpl.py`,
        `DosLibrary` wiring; `test/unit/libcore_bcpl.py`)
  - [x] Step 2: GV slot trap helper (`BcplSlotPatcher`; `trap #tid ; jmp (a6)`)
  - [x] Step 3: binder (`SegList.is_bcpl()` + `install_segments`)
  - [x] Step 4: BCPL process entry
  - [x] Step 5: `test/bcpl` fixtures (scaffolding + extractor; the 1.3 set incl.
        `c/EndCLI` is listed in `blob_files.txt` and packed into the blob)
  - [x] Step 6: 1.3 shell (interactive prompt + GV runtime; exits via the BCPL
        `C:EndCLI` command through `remProcess`/`Exit`)
  - [x] Step 7: plain BCPL programs (`proc` mode) — `c/Echo`/`c/Type` run;
        `rdargs` + GV headroom; the shell runs `C:EndCLI` and exits (CLI<->GV
        mirror, `Exit`/`remProcess`)
  - [x] Step 8: DOS side effects
  - [x] Step 9: handlers / `GLOBVEC` (native BCPL handler startup; target is
        `l/Ram-Handler`, see *Decisions*)
  - [x] Step 10: remove `old_dos_guard`
  - [x] Step 11: docs (user manual *Old AmigaDOS (BCPL) programs*, dev
        architecture/handler notes; `test/shell-seg/README.md` and
        `test/bcpl/README.md` were updated with steps 6/9)
