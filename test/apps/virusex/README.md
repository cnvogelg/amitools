# VirusExecutor test files

This folder holds the original **VirusExecutor 2.31** Amiga virus scanner
together with the libraries it needs, used by the `test/apps/virusex.py`
tests. Unlike the copyrighted AmigaOS fixtures, these files are freely
distributable, so they are **committed directly** to the repository instead of
being stored in the encrypted blob.

## Contents

| path                     | what it is                                        | version |
|--------------------------|---------------------------------------------------|---------|
| `VirusExecutor`          | the scanner itself                                | 2.31    |
| `VirusExecutor.readme`   | release notes (documentation)                     | 2.31    |
| `Docs/VirusExecutor.guide` | the program's AmigaGuide manual                 | 2.31    |
| `Libs/xvs.library`       | external virus scanner library (ships with VE)    | 33.40   |
| `Libs/reqtools.library`  | request/GUI toolkit used by VE                    | 39.3    |
| `Libs/reqtools.LICENSE`  | license of `reqtools.library`                     |         |
| `Libs/reqtools.README`   | release notes of `reqtools.library`               |         |
| `eicar.com`              | EICAR AV test file (harmless virus test pattern)  |         |
| `readme.txt`             | a clean, non-empty test file                      |         |

The layout mirrors the host layout of the
[VirusExecutor use case](../../../docs/vamos/user/usecases/virusexecutor.rst):
the folder root is exposed as the `ve:` volume, `VirusExecutor` sits at its
root and the libraries are found on `LIBS:` via the `ve:Libs` assign.

## Origin

* `VirusExecutor`, `Libs/xvs.library`, `VirusExecutor.readme` and
  `Docs/VirusExecutor.guide` come from the VE archive on Aminet:

  ```
  https://aminet.net/util/virus/VirusExecutor.lha
  sha256 85c7d040cc86e67278393e60e2477be0c6badf2378d3994868093bb1cf796dd8
  ```

* `Libs/reqtools.library`, its `LICENSE` and `README` come from the ReqTools
  archive on Aminet:

  ```
  https://aminet.net/util/libs/ReqToolsLib.lha
  sha256 2859744a8642f20fdfe843a41c5bdf487dfc8e440e31ccc633dbbc0539cc148b
  ```

The optional `xfdmaster.library`/`xadmaster.library` archive decrunchers are
not included; VE scans plain files without them.

## Copyright and licenses

* **VirusExecutor** is copyrighted 1982-2001 by Jan Erik Olausen and is
  **freeware**. It may be freely distributed as long as the executable and the
  documentation remain unchanged and are included in the distribution. Both
  are kept here (`VirusExecutor`, `VirusExecutor.readme`,
  `Docs/VirusExecutor.guide`).

* **`xvs.library`** is copyright Georg Hörmann and Alex van Niel and is
  included, unchanged, in the VE archive.

* **`reqtools.library`** is distributed under the AROS Public License (APL)
  v1.1; the license text is kept next to it in `Libs/reqtools.LICENSE`.

The EICAR test file (`eicar.com`) is the standard, intentionally harmless
anti-virus test pattern and is not a virus.

## Expected binaries

SHA-256 of the committed Amiga binaries (the tests pin the same files by their
SHA-1 sums in `test/apps/virusex.py`):

| file                    | SHA-256                                                            |
|-------------------------|--------------------------------------------------------------------|
| `VirusExecutor`         | `e4f47e544b6a61d25af46d277ee73775a72ab2f8733545a5b6cc6a471a3660aa` |
| `Libs/xvs.library`      | `daad34ebac4a80cb6e82efe25250b9293272c32ba2382bf3c4c1b09c39cd9924` |
| `Libs/reqtools.library` | `9b8318a57a1a87f667a1f999e454bdb08a0a95398f582bad6c1e43d3c930945a` |

## Updating

The `VirusExecutor` version is pinned by the SHA-1 sums in
`test/apps/virusex.py`. To update the fixture, download the archives above,
extract the files, replace them here and update the hashes in both files
(and the versions in the table above).
