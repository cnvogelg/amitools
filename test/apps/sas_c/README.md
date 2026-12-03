# SAS/C test files

This folder holds an original **SAS/C 6.58** Amiga installation used by the
`test/apps/sas_c.py` tests.  SAS/C (formerly Lattice C) is a commercial C and
C++ development system for the Amiga from SAS Institute.  Its final release is
6.58 and it ships the `sc` compiler, the `se` editor, the `asm` assembler, the
`slink` linker, the `smake` make tool, the `cpr` debugger and the runtime
libraries and headers.

The tests run the original tools under `vamos`, so they exercise the compiler,
linker, make and the executable/shared-library formats they produce.  For a
hands-on guide to setting the toolchain up and running it, see the [SAS/C use
case](../../../docs/vamos/user/usecases/sas_c.rst) in the vamos User's Manual.

## Copyright — do not commit

The compiler, tools, libraries and headers are **copyrighted SAS Institute
material**.  They are **never committed** to this repository (`.gitignore`
ignores them).  Populate this folder locally with the extraction script below,
or restore them from the encrypted blob (see `../../README.md`, "Copyrighted
test fixtures").

## Why there is no download script

SAS/C 6.50 → 6.58 was distributed as a chain of Aminet binary patches
(`dev/c/sc655pch`, `sc656pch`, `sc657pch`, `sc658pch`).  The patches match the
exact bytes of the **original 1993-10-01 six-disk SAS/C 6.50 set**.  Only disk
1 of that set survives in the public archives (Planetemu/TOSEC); disks 2–6
were never dumped, and the fully available 1993-10-31 build does **not** match
the patches.  The upgrade therefore cannot be reproduced from public downloads
alone, and the fixture is instead populated from a complete 6.58 installation.

## Populating the folder

Point `extract-sas_c.py` at a SAS/C 6.58 installation drawer — the folder that
holds `c/`, `include/`, `lib/`, `libs/`, ... (the `sc` drawer of an Amiga
hard-disk install):

```sh
python3 test/apps/sas_c/extract-sas_c.py <source-sc-drawer>
```

The script verifies the key files against their known SHA-256 sums, copies the
tree into `test/apps/sas_c/sc` and drops the FSUAE `.uaem` metadata sidecars
(host tooling artefacts).  Use `-o DIR` to write elsewhere, `--keep-uaem` to
keep the sidecars and `-v` to list every file written.

## Layout

The fixture is the installed system:

| drawer        | contents                                                    |
|---------------|-------------------------------------------------------------|
| `c/`          | the tools (`sc`, `se`, `asm`, `slink`, `smake`, `cpr`, ...) |
| `include/`    | the C headers                                               |
| `lib/`        | the linker libraries (`sc.lib`, `libinit.o`, ...)           |
| `libs/`       | the shared libraries (`sc1.library`, `sc2.library`, ...)    |
| `cxxinclude/` | the C++ headers                                             |
| `help/`, `extras/`, `examples/`, `source/` | the shipped documentation, add-ons, examples and sources |

## Status under `vamos`

The toolchain runs end to end.  The SAS/C tools open a console
(`CON:`) on startup, so the tests mount `CON:?handler=console` and expose the
drawer as `sc:`.

| tool                  | status                                                       |
|-----------------------|--------------------------------------------------------------|
| `c/sc`                | compiles and links (`test/apps/sas_c.py`)                    |
| `c/slink`             | links programs and shared libraries                          |
| `c/asm`               | runs (`-V` banner)                                           |
| `c/smake`             | runs recipes that invoke `sc`/`slink`                        |
| `c/cpr`, `c/gst`      | run                                                          |

## Using it from the `Makefile`

The `test/Makefile` builds the `sc` flavor of the test suite from this
fixture.  `SASC_INSTALL_DIR` defaults to `apps/sas_c/sc` and the `sc=` volume
in `test/sasc.vamosrc` is derived from it, so `make sasc` works out of the
box once the fixture is populated.
