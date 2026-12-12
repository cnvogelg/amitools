# BCPL test files

This folder is a collection of original AmigaOS **1.3** BCPL binaries used for
testing `vamos`' old-DOS / BCPL runtime binding (see `vibe/OLD_DOS.md`).

The pre-C AmigaDOS programs are not ordinary C/assembler binaries. They are
BCPL programs whose entry point and library calls go through a **Global Vector
(GV)** that `dos.library` builds, and whose call/return convention is not
`jsr`/`rts`. On AmigaOS 1.0–1.3 almost all of the command-line utilities and
file system handlers were written in BCPL (AmigaDOS was ported from TRIPOS by
MetaComCo); Commodore rewrote them in C and assembly for 2.0.

The 1.3 binaries collected here cover both BCPL entry paths:

* **handlers** mounted with `GlobVec = 0` (`l/Newcon-Handler`, `l/Aux-Handler`,
  `l/Port-Handler`, `l/Ram-Handler`), entered through `GV[1]` with a startup
  `DosPacket` in D1;
* **`C:` commands** that are BCPL programs (`c/Echo`, `c/Type`), ordinary
  `GV[1]` processes started by the shell.

A BCPL `C:` command is a **two-segment** seglist: segment 0 is the shared BCPL
runtime (its first longword is code, so the binder skips it) and segment 1 is
the program, which installs `GV[1]`. The BCPL shell itself lives in
`../shell-seg/` (`Shell-Seg-1.3`).

## Copyright — do not commit

These files are **copyrighted AmigaOS binaries**. They are **never committed**
to this repository (`.gitignore` ignores them). Populate this folder locally
with the extraction script described below, or restore them from the encrypted
blob (see `../README.md`, "Copyrighted test fixtures").

## Populating the folder

Run `extract-bcpl.py` with a folder of Amiga disk images:

```sh
python3 test/bcpl/extract-bcpl.py ~/Documents/FS-UAE/Floppies
```

The script scans the sources recursively for the known file names, verifies
each one's SHA-1 against the expected value below, and warns about any that are
missing. By default the files are written next to the script; use `-o DIR` to
change that.

* **Disk images** (`.adf`, `.adz`, `.adf.gz`, `.hdf`, `.hdz`, `.hdf.gz`,
  `.rdb`, `.rdisk`) are scanned for the handler and command names.

The script exits with status `1` if any expected file is missing.

## Expected files

None of the 1.3 BCPL binaries carries a `$VER:` string, so they are named after
the release (like `Shell-Seg-1.3` in `../shell-seg/`). SHA-1 is used because
that is what the amitools tests already use.

| file                 | source                 | SHA-1                                      |
|----------------------|------------------------|--------------------------------------------|
| `Newcon-Handler-1.3` | `L/Newcon-Handler`     | `c530e2ce63f2c6203526345fb2d434f2d4a9f49d` |
| `Aux-Handler-1.3`    | `L/Aux-Handler`        | `2e621414176ce93959e066cacc86f16c70bb7f80` |
| `Port-Handler-1.3`   | `L/Port-Handler`       | `d7e4ddab8cbd94f751a6ffd4bc93cfe07cb4cae2` |
| `Ram-Handler-1.3`    | `L/Ram-Handler`        | `c0b036019fbffc46b417a72dd296f8d33b19a308` |
| `Echo-1.3`           | `C/Echo`               | `b43fc80f2fb23af7c3ee14c8e1b5eecfc3c587ee` |
| `Type-1.3`           | `C/Type`               | `afb53409c675bac58048e8e76d403d61e91c1fc9` |
| `EndCLI-1.3`         | `C/EndCLI`             | `24a5167194970a0188c00b234a12d2fba4308478` |

### Where each file lives

* All seven come from the Workbench 1.3 disk, and the same builds are also
  present on the 1.3.4 Workbench disk. `l/Newcon-Handler` and `l/Aux-Handler`
  do not exist before 1.3.

### Notes

* The four handlers are the ones the 1.3 `devs/MountList` mounts **without** a
  `GlobVec` line, i.e. with the BCPL default `0` (system GV). `l/Port-Handler`
  and `l/Ram-Handler` are mounted by `dos.library` at init, also BCPL.
* The on-disk `l/FastFileSystem`, `l/Pipe-Handler` and `l/Speak-Handler` are
  **C/assembler** (their MountList entries set `GlobVec = -1`) and are *not*
  collected here; the BCPL file system is the OFS built into the Kickstart
  ROM, which is out of scope for these fixtures.
* Of the 63 `C:` commands on the 1.3 Workbench, **50 are BCPL** (they install
  `GV[1]`) and 13 are C/assembler (`Avail`, `Binddrivers`, `Ed`, `EndIf`,
  `EndSkip`, `FF`, `IconX`, `Lab`, `LoadWB`, `RemRAD`, `SetClock`, `SetPatch`,
  `Version`). `c/Echo` (output only) and `c/Type` (reads a file) are
  representative, small BCPL commands; `c/EndCLI` is the BCPL command the 1.3
  shell runs to leave its prompt loop (it has no built-in `EndCLI`).
* `l/Disk-Validator` is intentionally **not** collected: it is a BCPL *library*
  whose entry is `GV[198]`, not a standard `GV[1]` process, so it cannot be run
  as a plain BCPL program.

## Status under `vamos`

The BCPL runtime binding is implemented for both entry paths:

* **`proc`-mode**: a BCPL program is loaded through the DOS binder and entered
  at `GV[1]` with `A2` set to the system Global Vector, so the 1.3 BCPL `C:`
  commands run (see `test/extra/bcpl_cmds.py`);
* **the 1.3 shell**: it looks a command up in `C:`, loads it and runs it through
  `RunCommand` (`GV[121]`), which enters a BCPL command via the BCPL call-in
  (`test/extra/shell_seg.py::shell_seg_1_3_bcpl_command_test` drives
  `echo hello`);
* **native handlers**: a handler mounted with `dol_GlobVec` `0`/`-3` is not sent
  its startup packet with `PutMsg`; the manager enters `GV[1]` through the BCPL
  call-in with the startup `DosPacket` in `D1` and lets it block in `taskwait`
  (see `test/unit/handler_native_bcpl.py`).

| file                 | path under test          | status                       |
|----------------------|--------------------------|------------------------------|
| `Newcon-Handler-1.3` | native handler, GV=0     | needs Intuition (refuses startup) |
| `Aux-Handler-1.3`    | native handler, GV=0     | needs `serial.device` (refuses startup) |
| `Port-Handler-1.3`   | native handler, GV=0     | needs `serial.device` (refuses startup) |
| `Ram-Handler-1.3`    | native handler, GV=0     | starts (`test/unit/handler_native_bcpl.py`) |
| `Echo-1.3`           | `proc` mode (2-seg BCPL) | runs (`test/extra/bcpl_cmds.py`) |
| `Type-1.3`           | `proc` mode (2-seg BCPL) | runs (`test/extra/bcpl_cmds.py`) |
| `EndCLI-1.3`         | `C:` command under the 1.3 shell | ends the shell (`test/extra/shell_seg.py`) |

`Ram-Handler` is the self-contained handler target: it opens no device and
publishes its `RAM:` node, so it starts and serves packets with no extra
fixtures. The other three need a device `vamos` does not provide yet (`Aux`/
`Port` open `serial.device`; `Newcon` opens an Intuition window), so they stop
in their startup and are not used by the tests. A 1.x handler answers
`ACTION_DIE` with `ERROR_OBJECT_IN_USE` (it keeps its volume); the manager
forces the teardown, so the handler's internal buffers survive (the test pins
that footprint).

The BCPL `Exit` (`GV[2]`) and `remProcess` (`GV[34]`, AROS maps it to `Exit`)
slots are implemented, so a BCPL process ends through the machine exit trap
with its `D1` code. `readinput` (`GV[40]`), which reads up to a byte count from
the current input (`c/Type` carries a call to it), is implemented too.

