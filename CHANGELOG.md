# Change Log

## [Unreleased]

### vamos

* Fixed internal errors surfaced by the real AmigaOS 3.2.3 `C:` commands: a repeated `MatchEnd` on one anchor, oversized scalar writes into packet fields, locks without a volume, `BNULL`/stale file handles in the DOS file I/O calls, and a `CreateDir` whose parent is missing now reported as not found
* Fixed a double-registered `FileHandle` that leaked a struct on every open
* Added the missing `workbench.library`, `keymap.library` and `input.device` FDs (from the NDK 3.2) and stubbed `WorkbenchLibrary.WBInfo`, so a command that calls the real jump table no longer faults
* Folded both the string and the pattern in case-insensitive `MatchPatternNoCase`, so `Search` reports its matches
* Reported the base directory's lock for `ap_Current->an_Lock` during a recursive `DODIR` scan, so `Dir ALL` no longer aborts with a bogus "circular directory entry found"
* Set `APF_ITSWILD` in `MatchFirst` for wildcard patterns, so `Protect` reports each entry it changes
* Added a headless `null` display backend (`--display-backend null`) that tracks windows but opens no host window, starts no native event thread and writes no files

### tests

* Added a `test/cli` fixture with the AmigaOS 3.2.3 `C:` commands and per-command tests, plus a `Shell-Seg` session test that runs several commands in one shell
* Ran the CLI, suite and pytask tests with the headless `null` display backend so no SDL window (and its native event thread) breaks the pty tests, and restored the `Protect` wildcard test's directory modes so pytest can remove its scratch tree

## [0.9.1][10] (2026-11-19)

### global

* Use Ruff for source code formatting and linting
* Publish distributions to PyPI and TestPyPI from release tags (#260)
* Updated GitHub Actions runtimes and added a Ruff lint job (#261)
* Added the missing Read the Docs requirements file

### vamos

* Added IPv4 `bsdsocket` support: sockets and descriptor readiness, `WaitSelect` with fd sets, timeouts and signals, socket options and shutdown entry points, host error translation, and hostname resolution (#269)
* Implemented bulk directory enumeration with `ExAll`, including filtering hooks and isolated scans
* Loaded native MUI class libraries (#279) and scheduled native library shutdown with helper tasks (#281)
* Read directory locks from live process structures (#280)
* Resolved embedded AmigaDOS parent directory steps (#264)
* Isolated temporary volumes between vamos instances (#262)
* Added a synthetic VHPOSR counter and honored hardware-access modes for VHPOSR reads (#265)
* Preserved process stack bounds across `RunCommand` calls (#266)
* Exposed the DOS timer request through `DOSBase` (#267)
* Allowed short reads from buffered input streams and retained raw-stream support on partial reads (#263)
* Returned an error when a file position cannot be queried
* Corrected the `ExecBase` layout and published PAL clock frequencies (#273)
* Exposed allocator memory through `MemList` (#274)
* Enumerated host mounts and reported filesystem space (#275)
* Ran Supervisor callbacks with an RTE frame (#276)
* Let `Wait()` sleep inside `Forbid()` and honored SysFlags reschedule requests in `Permit()`
* Added `SetTaskPri()` and `SplitName()`
* Provided deterministic defaults for hardware probes (#277)
* Fixed `MatchFirst` parent locks for assign-relative deletes

### binfmt

* Decoded overlay tables and fixed `HUNK_OVERLAY` parsing
* Added overlay handling to the segment loader
* Showed overlay table details in `hunktool` info

### Contributors

* Bernie Innocenti
* Christian Vogelgsang
* Stefan Reinauer
* bebbo

## [0.9.0][9] (2026-11-05)

### global

* Support Python 3.11 through 3.15
* Require machine68k 0.5.0 or newer for vamos

### xdftool

* Added in-place defragmentation and interleaved file list blocks with file data (#252)

### rdbtool

* Added configurable RDB disk identification strings

### filesystem

* Added fsck repair and salvage modes (#243)
* Hardened directory cache, comments, and metadata updates, including DOS type and used-block handling (#223, #254)
* Fixed RDB checksums, partition deletion, and circular block lists (#230, #244, #251, #258)

### romtool

* Fixed relocation across multiple segments (#217)
* Fixed kickety split ROM rebuilding (#235)
* Show resident sizes in ROM scans

### icontool

* Added icon file support, including GlowIcons and transparency (#226)

### vamos

* Added scheduler support for tasks, including CreateNewProc children and cycle-budgeted run_until_idle() (#255, #256, #257)
* Added DOS variable support (#247) and Latin-1 console output (#237)
* Added PROGDIR: path handling, NameFromFH(), SetVBuf(), and additional Exec, DOS, timer, and utility functions
* Added RDB disk exposure, backend-routed scsi.device, expansion.library, and a minimal graphics.library
* Fixed Exec list operations on uninitialized lists (#253)

### Contributors

* Adrian Matoga
* Bernie Innocenti
* Erik Hemming
* Irmen de Jong
* Jaroslav Pulchart
* Jusii
* Matt Harlum
* metaneutrons
* Richard Downer
* Stefan Reinauer
* Thomas Dye

## [0.8.0][8] (2024-03-03)

### global

* moved native part with CPU emulation to own project: machine68k
* moved to cython 3.x

### xdftool

* compute checksum correctly for large bootblocks (#199)
* 'add' option for read and write commands
* fixed bitmap dump
* fixed reading ffs+dircache images
* fixed 'time' command

### rdbtool

* only increase DosEnv size in PartitionBlock if needed

### romtool

* issue an error/warning if ROM was not written
* fixed build with kickety split

### hunktool

* show hunk allocation size memory attributes (#182)

### vamos

* handle holes in fd tables of libraries and set a dummy func
* added 68040 to doc
* fixed output after running sub shells


## [0.7.0][7] (2023-01-17)

### global

* Python 3.7 up to 3.11 supported and tested
* simplified install docs in README (#173)
* moved project to modern pyproject.toml setup
* use git version for project and docs
* typo fixes, cosmetics (#175) (#167) (#156) @reinauer

### xdftool

* improved bitmap allocation in writes significantly

### rdbtool

* added json output
* added `list` command
* in new rdbs: fixed the dos env size to honor the boot_blocks field

### romtool

* added padding when imported partition file is smaller than partition
* ext rom images can be 512/1536/3584KiB (#163) @reinauer
* Add support for 4MB ROMs (#160) @reinauer
* Fix 1mb_rom patch on 3.1.4 A500 (#154) @reinauer
* Update splitdata to ROMSplit 1.30 (23.12.2021) (#168) @reinauer
* Update splitdata from ROMsplit 1.28 (#162) @reinauer
* Update splitdata from Remus Datafiles Update 1.78u2 (#157) @reinauer

### vamos

* added RELRELOC32 support in hunk loader
* fixed AllocPooled when allocating larger chunks (Frank Wille)

### vamos internal

* alloc: cleaned up labels in API
* improved lock key handling
* improved ExNext keys
* updated musashi from upstream fc7a6fc6
* added proxy mgr to libctx
* do not expose lib_mgr to all lib ctx
* allow to use atypes in libcalls
* reworked vamos type system


## [0.6.0][6] (2021-04-13)

### global

* Requires Python 3.6 minimum
* Added Python 3.9 support
* Update README to py3 (#153)

### rdbtool

* added 'addimg', 'remap', and 'adjust' command

### xdftool

* py3 fix for delete with wipe

### vamos

* allow fd arguments in func impls
* added ctx func support for testing
* Allocate()/Deallocate() fixes (#152)
* dos.library fixes (@bebbo #151)
* import fixes (@bebbo #151)
* added ReadEClock in timer.device (@bebbo #151)
* added locale.library (@bebbo #151)
* fixed ExNext()
* fixed WriteChars()
* fixed closing console
* added support for 'endcli'
* dos ReadArgs() allow empty key (fixes 'echo')
* trace BADDR fixes
* updated Musashi to 4.10
* dos pattern match: fixed not-any patterns e.g. ~(#?.o)


## [0.5.0][5] (2020-06-13)

### global

* Requires Python 3.5 minimum
* Python 3.8 compatible (#132)
* Lots of Python 3 fixes
* vamos-test: renamed -V switch to -A
* xdf/rdbtool: allow to call main() with custom args and defaults
* use black for source code formatting
* introduced full test suite to limit tests in normal runs
* fixed reading HUNK_INDEX with empty unit names
* switched disasm to machine DisAsm

### xdftool

* added support for HD disk images
* in DOS5 (DirCache) fixed creating empty directories
* allow multiple open part commands in a single command list

### vamos

* fixed internal mem trace with -T
* use unbuffered I/O on ttys
* dos:ReadArgs: fixed prompt with '?'
* dos:Seek now sets IoErr correctly


## [0.4.0][4] (2019-11-2)

### global

* Moved to Python 3 (>= 3.4) (#86, #95)

### xdftool

* Fixed `read`/`write` with directories (#121)
* Fixed file name hashing when block size > 512 (#116)

### vamos

* Musashi m68k CPU emulator updated to v3.32 (@bebbo)
* Fixed `.ini` format detection if it starts with a comment ()


## [0.3.0][3] (2019-11-01)

### xdftool

* Filesystem bitmaps are cached now to speed up packing
* Pack/Unpack/Repack support for block size > 512 and DOS 6/7
* Use a new notation for timestamp ticks `.00`
* Auto open first partition when using a RDB image
* Added `ln`/`longname` as alias for DOS 6/7 when formatting
* Allow to unpack/pack with meta info stored in FS-UAE .uaem files
* Fixed packing of files with decomposed unicode names (#106)

### rdbtool

* Fixed geometry setup of large (>4GiB) images

### romtool

* Added new option to fix kick sum when copying (@daleking)


## [0.2.0][2] (2019-06-27)

### vamos

* Re-implemented dos ReadArgs() to be more compatible (#80)
* Re-implemented dos ReadItem() to be more compatible
* Fix exception when running in Vim (#77) (@zedr)
* added more tests to vamos-test suite
* Allow to SelectInput()/SelectOutput() with BNULL
* truncate inodes to 32 bit for fl_Key in Lock (workround for 64bit fs) (#72, #35)
* added dummy OpenResource() (@selco)
* added Uitlity's Amiga2Date(), Date2Amiga(), CheckDate() (@selco)
* added full math library support (double, single and ffp precision) (@selco)
* Added ExamineFH() (@bebbo)
* fix SDivMod32 (@bebbo)
* added Docker based toolchains for building test programs with vc, gcc6 and AROS gcc
* added profiling support
* machine: run code in user mode
* machine: do not pulse reset on every run
* allow to create temp volumes
* allow to auto create assign dirs
* machine: removed obsolete Trampoline (replaced by machine sub runs)
* complete rewrite of config infrastructure. added .json configs
* rewrote lib handling and support creation via MakeLibrary()
* replaced VamosRun with a machine layer
* honor cwd and progdir in OpenLibrary() calls
* added GetProgramDir()
* do not split command line args when parsing. fixed args with comma, parentheses.

### hunktool

* fixed loading of short relocations

### romtool

* fixed romtool to allow splitting ext ROMs
* updated split files to ROMsplit 1.25
* fixed scanning residents without name

### xdftool

* allow to format/work with partitions of arbitrary block size (>512 bytes) (>4GB FFS)
* fixed relabel command (@Zalewa)

### rdbtool

* added import/export partition image
* fixed init of empty disk

### misc

* started moving the docs to RST and ReadTheDocs
* added vamostool and refactored typetool and vamospath


## [0.1.0][1] (2017-08-03)

* First public release


[1]: https://github.com/cnvogelg/amitools/tree/v0.1.0
[2]: https://github.com/cnvogelg/amitools/tree/v0.2.0
[3]: https://github.com/cnvogelg/amitools/tree/v0.3.0
[4]: https://github.com/cnvogelg/amitools/tree/v0.4.0
[5]: https://github.com/cnvogelg/amitools/tree/v0.5.0
[6]: https://github.com/cnvogelg/amitools/tree/v0.6.0
[7]: https://github.com/cnvogelg/amitools/tree/v0.7.0
[8]: https://github.com/cnvogelg/amitools/tree/v0.8.0
[9]: https://github.com/cnvogelg/amitools/releases/tag/v0.9.0
[10]: https://github.com/cnvogelg/amitools/releases/tag/v0.9.1
