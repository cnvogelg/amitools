# AmigaDOS handler binaries

Real 68k AmigaDOS file system handlers used as fixtures by the native handler
tests (`test/unit/handler_native_e2e.py` and the CD-ROM test, HANDLER.md steps
23 and 28). The fixtures fall into two groups:

* **freely distributable** handlers (`pfs3aio`, `SmartFilesystem`,
  `FastFileSystem`): checked in so the tests run offline; `./download.sh`
  (re)creates and verifies them from their upstream sources.
* **copyrighted** handlers (`CDFileSystem`, from AmigaOS 3.2): **never
  committed**; `./extract.py` recreates it from original AmigaOS 3.2 media and
  the file is delivered on CI through the encrypted fixture blob
  (`../blob.tar.zstd.enc`, see section 4 of `../README.md`). Tests skip when it
  is absent.

Run `download.sh` after cloning or to refresh a freely distributable fixture:

```sh
test/handler/download.sh
```

It needs an LHA unpacker for the two Aminet archives: the `lha` command (on
`$PATH`, or set `$LHA` to its path) or Python's `lhafile`
(`pip install lhafile`).

Run `extract.py` to (re)create the copyrighted fixtures from an AmigaOS 3.2
source folder or disk image (see the CDFileSystem section below).

## pfs3aio

* url: https://aminet.net/package/disk/misc/pfs3aio
* version: 3.1
* sha256: `185fae785d0f6e15a1936ecb44e4cb18a21b6f701094c57edbd331e5f9a16047`
* dos type: `PFS\3` (`0x50465303`)

Used by `test/tools/rdbtool.py` (as the PFS3 file system to `fsadd`) and by the
native handler end-to-end test.

## SmartFilesystem

* url: https://aminet.net/disk/misc/SFS.lha
* version: 1.279 (`Smartfilesystem/AmigaOS3.x/L/SmartFilesystem` in the archive)
* sha256: `c7dd174131035a0f5845be1076fb5c55642f6aa2125d4b5d8c029b141dcc8205`
* dos type: `SFS\0` (`0x53465300`)
* requires a 68020 or better, so its test case runs on a 68020 machine
* does **not** implement `ACTION_DIE` (it replies `ERROR_ACTION_NOT_KNOWN` and
  stays in its main loop forever), so the manager force-tears it down and its
  test case skips the orphan-set assertion — see the note in
  `test/unit/handler_native_e2e.py`

## FastFileSystem

* url: https://github.com/reinauer/FastFileSystem (release `v0.2`, asset
  `FastFileSystem.OS3`)
* version: v0.2
* sha256: `2c66aeaa747a0ba3b4e40281663d5de2b99c1345987d510d5ce4a3d1453d0b7a`
* dos type: `DOS\3` (`0x444F5303`, FFS); supports DOS\0–DOS\5

## CDFileSystem

* source: AmigaOS 3.2 `Extras3.2.adf`, `L/CDFileSystem`
* version: `CDFileSystem 47.26 (24.11.2020)`
* sha1: `3d0698ee8794650be904a0764363856e4f8c0e80`
* **copyrighted AmigaOS binary — never committed.** It is delivered on CI
  through the encrypted fixture blob (`../blob.tar.zstd.enc`) and listed in
  `../blob_files.txt`; the `.gitignore` here keeps it out of the repository.

Unlike the handlers above it is *not* fetched by `download.sh` (there is no
upstream URL). Recreate it from original AmigaOS 3.2 media with `extract.py`:

```sh
python3 test/handler/extract.py \
    ~/Documents/FS-UAE/Floppies/AmigaOS3.2/Extras3.2.adf
```

A source may be a folder (scanned recursively) or an Amiga disk image
(`.adf`/`.adz`/`.hdf`/...); pointing it at the folder holding the AmigaOS 3.2
disk images also works. The script verifies the SHA-1 and exits with status `1`
if the file is missing. The 3.2.x update disks carry no `L:` drawer, so 47.26
from the base **AmigaOS 3.2** disk is the final version.

Used by the native-handler CD-ROM test (`test/unit/handler_native_cdrom.py`),
which mounts an ISO9660 image through `scsi.device` and drives the real 68k
handler. The test skips cleanly when this fixture is absent.
