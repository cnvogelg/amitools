# Aztec C test files

This folder holds the original **Manx Aztec C 5.0a** toolchain used by the
`test/apps/aztec_c.py` tests.  It is a complete Amiga C development system:
the `cc` compiler driver, the `as` assembler, the `ln` linker, the C library,
the headers and a set of example sources.

Aztec C was a widely used commercial C compiler for the Amiga (and other
systems of the era).  The suite is distributed by the
[Aztec Museum](https://www.aztecmuseum.ca/) as a single zip holding the four
distribution floppies:

```
https://www.aztecmuseum.ca/aztecc50a.zip
```

The tests build small, self-contained programs from `src/` with the original
tools running under `vamos`, so they exercise the compiler/assembler/linker
and the executable format they produce.  For a hands-on guide to setting the
toolchain up and running it, see the [Aztec C use
case](../../../docs/vamos/user/usecases/aztec_c.rst) in the vamos User's
Manual.

## Copyright — do not commit

The compiler, assembler, linker, libraries and headers are **copyrighted Manx
Software Systems material**.  They are **never committed** to this repository
(`.gitignore` ignores them).  Populate this folder locally with the extraction
script below, or restore them from the encrypted blob (see
`../../README.md`, "Copyrighted test fixtures").

The small example sources in `src/` are original to this repository and are
committed.

## Populating the folder

Run `extract-aztec_c.py` with no arguments to download and unpack the suite:

```sh
python3 test/apps/aztec_c/extract-aztec_c.py
```

The script downloads `aztecc50a.zip`, verifies its SHA-256, unpacks the four
`AztecCv50a*.adf` floppies (each also SHA-256 checked) and merges their
top-level drawers into the layout of a hard-disk installation.  The drawers
are matched case-insensitively by name, so the floppy order does not matter.

A source may also be given explicitly, either the zip, a folder holding the
ADFs, or the ADFs themselves:

```sh
python3 test/apps/aztec_c/extract-aztec_c.py ~/Downloads/aztecc50a.zip
python3 test/apps/aztec_c/extract-aztec_c.py ~/amiga/AztecCv50a*.adf
```

Use `-o DIR` to write elsewhere, `--no-download` to forbid the automatic
download and `-v` to list every file written.

## Layout

The four floppies are merged into the drawers of the installed system:

| drawer      | contents                                                |
|-------------|---------------------------------------------------------|
| `bin/`      | the tools (`cc`, `as`, `ln`, `make`, ...)               |
| `lib/`      | the linker libraries (`c.lib`, `m.lib`, `mf.lib`, ...)  |
| `include/`  | the C headers (including the `exec`, `dos`, ... subdirs)|
| `asm/`      | the assembler include files (`exec/*.i`, ...)           |
| `crt_src/`  | the C runtime start-up sources                          |
| `arp/`      | the ARP (AmigaDOS Replacement Project) archive          |
| `res_lib/`  | the resident-library sources                            |
| `examples/` | the shipped example programs                            |

A few files on disk 3 are unreadable (bad blocks in the image); the extractor
reports them and continues.

## Status under `vamos`

The compiler pipeline runs: `cc` compiles C to an object, `as` assembles an
object, `ln` links objects with `-lc`/`-lmf`, and the linked program executes.

| tool                | status                                                        |
|---------------------|---------------------------------------------------------------|
| `bin/cc`            | runs (`test/apps/aztec_c.py`)                                 |
| `bin/as`            | runs (`test/apps/aztec_c.py`)                                 |
| `bin/ln`            | runs (`test/apps/aztec_c.py`)                                 |
| `bin/make`          | `-n` (dry run) works; executing recipes crashes (see below)   |
| `bin/set`           | `set NAME=value` runs (see "The `environment` library")       |

### `make`

The Aztec `make` resolves its dependency graph and prints the recipes with
`make -n`, but actually running a recipe crashes inside the program (an
invalid memory access in its own context-switch code, before any
`CreateProc`/`Execute`).  The test therefore only covers `make -n`; recipe
execution is a known limitation.

### The `environment` library

Aztec's `set`/`getenv` do **not** use the AmigaOS `environment.library` API.
They allocate a bare in-memory library node named exactly `environment` (no
`.library` extension) and call `AddLibrary` on it; no function vectors are
involved.  `vamos` used to reject such an extension-less name while looking up
its library configuration, so the minimal fix lets an unknown name fall back to
the library default instead of raising.  `set NAME=value` (which creates the
node) is exercised by `test/apps/aztec_c.py`; the unit test
`test/unit/libmgr_cfg.py::libmgr_cfg_mgr_unknown_name_test` covers the lookup
itself.
