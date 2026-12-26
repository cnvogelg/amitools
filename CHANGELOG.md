# Change Log

## [Unreleased]

### global

* **Breaking change:** every Python module and package name is now PEP 8 `lower_case`, and the six `Math*Library` modules moved into a new `amitools.vamos.lib.math` sub-package: for example `amitools.fs.ADFSVolume` is now `amitools.fs.adfs_volume`, `amitools.vamos.lib.DosLibrary` is now `amitools.vamos.lib.dos_library`, `amitools.util.Math`/`amitools.util.Logging` are now `amitools.util.math_util`/`amitools.util.logging_util`, and `amitools.vamos.lib.MathFFPLibrary` is now `amitools.vamos.lib.math.ffp`. Class and function names are unchanged, and there are no compatibility aliases, so any code importing the old module paths must be updated

### vamos

* `dos.library` `Open()` now opens an existing file on a read-only volume (a hostfs `?ro` volume, an ADF/HDF image or a mounted CD-ROM) for reading when the AmigaOS mode is `MODE_OLDFILE` or `MODE_READWRITE`: the open used to be routed through the write path and failed with `ERROR_WRITE_PROTECTED` (223), so a command such as `Type` or `Copy` could not read from a read-only volume or from `CD0:`, even though reading is allowed. Only `MODE_NEWFILE` still requires write access
* added an "Installing AmigaOS 3.2" tutorial to the user manual that merges the AmigaOS 3.2 CD's OS disks into a host directory with the AmigaOS `Copy` command run by vamos, and boots the result with `vamos -x`

## [0.11.0][14] (2026-12-25)

### filesystem

* The RDB is now found in any of the first 16 blocks of a disk, as AmigaOS looks for it, and not only in block 0: `RDisk`, `rdbtool`, `xdftool` and the other `BlkDevFactory` users open such a disk, and an image is detected as an RDB image when a valid RDB is in blocks 0-15 (an `RDSK` id in block 0 still counts on its own, so a damaged RDB is reported rather than read as a plain HDF). `RDisk` never allocates the blocks before the RDB for partition or filesystem blocks, so e.g. an MBR in block 0 is kept, and `rdbtool map` shows the RDB where it is. The search and the reopening of the device at the RDB's block size are shared by all users: `RDBlock.find()` and `open_rdb_blkdev()`; an RDB declaring a block size that is not a power of two from 512 to 32768 is reported as an error

### vamos

* new `serial.device` implementation and a repeatable `--serial SPEC` option (`units` list in the `serial` section): each occurrence configures one serial unit, whose number is the occurrence's position unless `?unit=N` overrides it, and without `--serial` the device is absent (`OpenDevice("serial.device")` fails). A unit's host transport is `loopback` (reads back what the guest wrote), `stdio` (the vamos process' stdin/stdout, `?raw=1` for raw keys), `uds:PATH` (a Unix domain socket), `tcp:[HOST:]PORT` (a listening socket, loopback by default, `?reconnect=0` to stop listening after the first client) or `serial:PORT` (a real host port via the optional `pyserial` package, the `serial` extra). `CMD_READ` completes with the first available bytes (so `io_Actual` may be below `io_Length`) and an empty read stays pending for async completion, driven by a scheduler idle callback; `SDCMD_QUERY`, `SDCMD_SETPARAMS`, `SDCMD_BREAK` and the New Style `NSCMD_DEVICEQUERY` are implemented, `SERF_SHARED` allows a second opener and a plain second open reports `SerErr_DevBusy`
* new `--cdrom IMAGE` option (`cdroms` list in the `disk` section) mounts an ISO9660 CD-ROM image as a read-only volume, auto-named `CD0`, `CD1`, ... (`?name=` overrides it): the image is parsed by a new pure-Python `amitools.fs.cdrom` reader (no 68k `CDFileSystem` binary and no external dependency) that honours Rock Ridge (SUSP/RRIP) and the Amiga `AS` entry (protection bits and comment), with `?backend=pycdlib` selecting the optional `pycdlib` package (the `cdrom` extra, `pip install amitools[cdrom]`) when it is installed; a CD-ROM is always read-only, so every mutating action is refused with a write-protect error and the volume reports itself write-protected. A volume whose source is a `.iso` file (or `?img=iso`) is backed by the new `cdrom` handler automatically, so it can also be declared as a normal volume (`-V CD0:disc.iso`)
* the `native` handler now publishes the device node's `dn_StackSize` (`dol_StackSize`) from its configured `stack`, which the real AmigaOS 3.2 `CDFileSystem` reads back at startup to size its per-client context stacks; with the previous `0` the read handler ran on a zero-length stack and clobbered the caller's `DosPacket`, so `ACTION_READ` never completed
* an `.hdf` image with its RDB after block 0 is now served by `--disk` as an RDB disk with its partitions, not as a raw HDF
* the console is now translated between the Amiga `console.device` control language and the host terminal instead of being forwarded byte for byte: a new `amitools.vamos.console` package, shared by the `CONSOLE:` handler, `console.device` and the remote client, parses the Amiga output stream and maps the control characters (BEL/BS/HT/LF/VT/FF/CR/SI/SO and the C1 `IND`/`NEL`/`HTS`/`RI`), the cursor and screen sequences (cursor movement and position, erase in line/display, insert/delete line and character, scroll, tabulation), the graphic renditions (the Amiga character/cell/background colours through a palette) and the newline/autowrap modes onto the host -- terminfo when available, otherwise a deterministic ANSI sequence, with a `dumb` fallback for a pipe or `TERM=dumb` -- accepts both the two-byte `ESC [` and the single-byte `0x9B` introducers and buffers an incomplete sequence across writes, and on input turns the host's special keys (arrows, Home/End, Insert, Page Up/Down, Delete, Shift+Tab, F1-F12, Pause) into the reports a real `console.device` emits, turns a typed escape sequence back into the single-byte form and emits a lone `ESC` after a short timeout; the console tracks its window geometry (live from the host tty, following `SIGWINCH`, with `CSI <n> t`/`CSI <n> u` overrides) and answers a window status request (`CSI 0 SP q`) and a device status request (`CSI 6 n`) in its read stream, so a `Write()`-then-`Read()` does not block
* the console options moved from the `dos` section to a new `[console]` section (`palette`, `backend`, `medium_mode`, `ctrl_signals`, `raw_console`, `scale`, `aspect`), and the new `--console-backend`/`-G` option selects the host backend: `auto` (terminfo/VT, then ANSI), `term`, `ansi`, `dumb`, `full` (a curses full-screen console that interprets the stream into an in-memory cell screen and repaints it on the host's alternate screen, so a program that addresses the screen directly renders correctly and a full-screen console that is interactive but has no host tty runs its own line editor, so the AmigaOS 3.2 shell's `SetMode(2)` works there too) or `sdl` (the same full-screen console drawn in a resizable SDL window with the bundled Topaz font, sized by the new `--console-scale` (default 2) and `--console-aspect` (default `4:3`) and snapped to whole cells on a resize); `--console-palette` maps the eight Amiga colour registers to host colours
* the `vamosd` server and `vamos-rcli` client can now require authentication and encrypt the transport, so a server that is not bound to loopback is safe to expose: a shared-secret token is presented during the framed handshake (`--auth-token`/`--auth-token-file` or the `VAMOS_TOKEN` environment variable on both sides, `auth_token`/`auth_token_file` in the `[server]`/`[client]` sections; command line, then environment, then config, and `--auth-token` and `--auth-token-file` are mutually exclusive) and the server rejects a session that does not present the matching token (`ERR_AUTH_REQUIRED`/`ERR_AUTH_FAILED`, compared in constant time), and TLS wraps the socket below the framing (`--tls-cert`/`--tls-key` on the server, `--tls`/`--tls-ca`/`--tls-no-verify`/`--tls-server-name` on the client, plus `--tls-ca` on the server and `--tls-cert`/`--tls-key` on the client for mutual TLS); both are off by default and enabling either forces the raw fallback off (a raw connection carries no handshake), the server warns when it binds a non-loopback address with a token but no TLS, and a missing or empty token file is a configuration error
* the remote wire protocol gained the `AUTH` message (`0x09`, the client's token) and the `ERR_AUTH_REQUIRED` (`7`) / `ERR_AUTH_FAILED` (`8`) error codes; `PROTO_VERSION` is unchanged, an auth-less server accepts and ignores an incoming `AUTH` (so a token-configured client can still talk to it) and a client that never sends `AUTH` against an auth-requiring server fails cleanly
* new `vamosd` server and `vamos-rcli` client run one emulated Amiga and serve a fresh shell (or, with `vamos-rcli --proc`, a single command) to each connection: `vamosd` builds a single `VamosRuntime` and serves one session per connection (TCP, bound to loopback by default, or a Unix socket), `vamos-rcli` connects and presents the same interactive console as `vamos -x` -- the console engine runs on the server, which runs the line editor (history, completion and the `Ctrl+C`/`D`/`E`/`F` break keys), while the client is a thin byte terminal that only moves bytes and keeps the local terminal raw -- and both take `-H`/`--host` and `-p`/`--port` with `VAMOS_HOST`/`VAMOS_PORT` environment fallbacks (command line, then environment, then the `[server]`/`[client]` config default; default port 6800). The machine is shared across sessions -- runtime mounts and assigns persist -- while every session starts in the server's initial current directory and has its own console; a connection that does not open with the protocol banner is served as a raw stream (`telnet`/`nc`) with the `[server] session` kind. The server has no authentication and binds loopback only; it allows shell or proc sessions by default (`allow_proc`, `allow_shell`) and, when shell sessions are allowed, checks at startup that the shell seg named by `command.shell_bin` (default `L:shell-seg`) can be loaded, so a missing seg is a configuration error instead of a failure on every connection, so do not expose the port unless a token or TLS is configured
* new `[server]` (`host`, `port`, `unix`, `backlog`, `session`, `allow_shell`, `allow_proc`, `raw_fallback`, `detect_timeout_ms`, `one_shot`, `idle_timeout`, `max_clients`, `max_frame`, `auth_token`, `auth_token_file`, `tls_cert`, `tls_key`, `tls_ca`) and `[client]` (`host`, `port`, `unix`, `proc`, `auth_token`, `auth_token_file`, `tls`, `tls_ca`, `tls_verify`, `tls_server_name`, `tls_cert`, `tls_key`) configuration sections, used by the two new tools; `vamosd` takes the full `vamos` machine/runtime configuration (volumes, assigns, cpu/memory, shell seg, disk/libs/dos, the shared logging options, ...) minus the run-mode options (`-M`/`-x`/`-X`/`-R` and the command), which come from each connection, and because its `-H`/`--host` and `-p`/`--port` take the short forms the runtime `--hw-access`/`--path` keep only their long form
* a server session has its own console: the server injects a console factory into the runtime and each connection gets a fresh console instance (backed by that session's remote stream) that its process talks to, so there is a 1:1 mapping between a session's process and its console and a session cannot leak console state into the next one; the server registers no default `CONSOLE:` and never engages the host tty, and `Open("*")`/`Open("CONSOLE:")` (in the session and in the commands it runs) resolves through the process's `pr_ConsoleTask` to that session's console instance
* `vamosd` now serves several clients concurrently on the one shared machine: each session's process runs as a task on the shared scheduler and its console I/O yields -- a read parks the task until the server loop feeds it, a write queues to a bounded per-session buffer that the loop flushes with non-blocking sends -- so a session waiting at a prompt or a slow client no longer stalls the others, and a break reaches only the session reading that console. New `[server] max_clients`/`--max-clients` caps the number of live sessions (a connection past the limit is refused with `ERROR`+`CLOSE`; `0` = unlimited) and `[server] idle_timeout`/`--idle-timeout` is now enforced: a session parked in `WAIT` whose client stopped pinging is reaped (`ERROR`+`CLOSE`) while a running session is kept. Sessions share the machine and the DOS state (assigns, mounts) but not the current directory; two sessions writing the same ADF/HDF/volume can still interleave at yield points (a documented race), and any blocking call (e.g. a native handler on a slow host file) still stalls every session
* intuition sends `IDCMP_INTUITICKS`: about ten times a second the active window gets a tick if it asked for one, and no new tick until the last one is replied, as in Intuition; ticks run in the display-independent event loop of an interactive backend (SDL), not in a headless or PNG run. For this vamos now tracks the active window: `WFLG_ACTIVATE`, the `WA_Activate` tag (which `OpenWindowTagList()` used to ignore), `ActivateWindow()` and a click into a window activate it, `WFLG_WINDOWACTIVE` follows it, and `IDCMP_ACTIVEWINDOW`/`IDCMP_INACTIVEWINDOW` are sent to windows that ask for them. Every IntuiMessage now carries the system time in `Seconds`/`Micros`
* the built-in `vamos` command can now insert and eject floppy images on the `trackdisk.device` units (`DF0:`..`DF3:`) at run time, at the block-device level: `vamos insert UNIT:IMAGE?OPTS` (`UNIT` is `dfN`/`N`, the image takes the `?rw`/`?ro`/`?name=` options of `--floppy`) puts an ADF/ADZ/HDF into a unit and `vamos eject UNIT[:?force]` removes it; the units always exist (empty by default), so a cold start with no `--floppy` can still `insert`, the unit's `DF<unit>:` node is published on the first insert, I/O on an empty drive reports `TDERR_NotSpecified`, `TD_CHANGENUM`/`TD_CHANGESTATE` report the disk-change counter and presence, and eject always succeeds (warning when the unit is still in use, `?force` silences it); a bare `vamos insert`/`vamos eject` lists the units
* new `--num-floppy-drives N` option (`num_floppy_drives` key in the `disk` section, default 4) sets how many `trackdisk.device` floppy drives exist, `0` to `4`: `0` removes `trackdisk.device` entirely (so `OpenDevice("trackdisk.device")` fails and no `DFx:` unit exists) and `N` exposes `DF0:` up to `DF<N-1>:`; a `--floppy` image or `vamos insert` unit outside the configured range is an error
* the built-in `vamos` command can now attach and detach hard-disk images on `scsi.device` at run time, at the block-device level: `vamos attach IMAGE?OPTS` takes the same spec as `--disk` (unit auto-assigned unless `?unit=N` pins it) and `vamos detach UNIT|NAME[:?force]` removes a unit by its scsi unit (`N`/`scsiN`) or a DOS device name it published (`DH0`), un-publishing the unit's DOS devices (with a warning when a lock/file is still open on it, silenced by `?force`); a bare `vamos attach`/`vamos detach` lists the scsi units. `scsi.device` is now always installed (even with no `--disk`) so `attach` works on a cold start
* new `--no-scsi-device` option (`scsi_device=false` in the `disk` section) does not install `scsi.device` at all, so `OpenDevice("scsi.device")` fails and `--disk`, `vamos attach` and `vamos detach` are unavailable (`--disk` together with `--no-scsi-device` is a configuration error)
* the built-in `vamos` command can now mount and unmount volumes and add/remove assigns while vamos is running: `vamos mount NAME:SOURCE?OPTS` takes the same spec as `-V`/`--volume` (host directory, `ram`, ADF/HDF/RDB image, `nil`/`console`, `?create`/`?ro`/`?handler=`), `vamos unmount NAME` (also `umount`/`dismount`) removes a volume and refuses while it is in use (an open lock/file, the current directory or an assign into it; `?force` bypasses the cwd/assign checks and warns about dangling assigns), and `vamos assign`/`vamos unassign` use the `-a`/`--assign` notation (a `+` multi-assign may be created from scratch; an auto-assign needs `?auto`). A bare `vamos mount`/`vamos assign` lists volumes/assigns in AmigaDOS `Assign` style. Only the in-process handlers are supported at run time; the `native`/`packet` transport handlers are rejected
* added an optional 32-bit high RAM ("hi RAM") block, exposing machine68k's himem region: the `machine` section gains `hiram_size` (KiB, default 0) and `hiram_base` (default `0x40000000`) with the `--hiram-size`/`--hiram-base` switches and a combined `-m KIB+HIKIB` notation; the block requires a 68020 or later, is published as a second Fast RAM `MemHeader` (`"vamos hi RAM"`) so the guest allocates low RAM first, reports the combined total in `ex_MaxLocMem`, and is rejected with a clear error when it is misaligned, overlaps low RAM or a fixed hardware range, or exceeds 1 GiB
* vamos now requires `machine68k >= 0.5.3`, the release that added the hi RAM block: the machine backend checks for the himem API and refuses to start with an older binding (rather than silently ignoring a configured hi RAM block), and the remote backend likewise requires `rmachine68k >= 0.2.0`
* `dos.library` `StrToLong()` now follows the AmigaOS specification: it skips leading spaces and tabs, returns -1 with a zeroed result when no digit is present, writes negative values correctly, detects a 32-bit signed overflow and no longer reads or writes through a NULL string or result pointer
* `exec.library` `Forbid()`/`Permit()` are a no-op when no scheduler task is active, so a native library's `LibExpunge` during shutdown no longer crashes with an `AttributeError`
* a DOS process now initializes `pr_ReturnAddr`, `pr_StackSize` and `pr_StackBase` from its stack, so code that computes a stack frame size from them (such as `ixemul.library`) no longer underflows to ~4 GiB and crashes
* the console teardown of a remote session no longer closes a guest's standard handles twice: the AmigaOS shell closes its own `<STDIN>`/`<STDOUT>` through `DOS Close()` as it exits, which already frees them, and the teardown now skips handles DOS no longer tracks

### Contributors

* Marcus Sundberg
* Stefan Reinauer

## [0.10.2][13] (2026-12-13)

### global

* Added a "Direct execution with binfmt_misc" chapter to the vamos user manual that explains how to run Amiga programs directly on Linux through the kernel's `binfmt_misc` (the `HUNK_HEADER` magic), covering the one-shot registration, the persistent `/etc/binfmt.d/` setup for systemd and OpenRC, the flags and the troubleshooting; added `contrib/binfmt` with `install.sh`/`uninstall.sh` helpers and a `binfmt.d` template
* Split the vamos user manual's "use cases" chapter into a parent page with a toctree and moved the ARexx and VirusExecutor walkthroughs into their own sub-documents; added an Aztec C use case that covers the file layout, host setup, vamos configuration and example `cc`/`as`/`ln`/`make`/`set` runs

### icontool

* `icontool` can now set or remove an icon's `DefaultTool` string with the new `--set-default-tool STRING` and `--delete-default-tool` options; the `amitools.icon` library gained `IconFile.set_default_tool()` and a settable `IconFile.default_tool`. This is the one capability the donated `infotool` had that `icontool` was missing (issue #213)

### romtool

* The global `-k`/`--rom-key` option is now honored: it was parsed but never used, so every ROM load assumed the default `rom.key` next to the image and an encrypted ROM whose key has another name could not be split or queried (`was not found in split database!`). The key is threaded through every load and `RomSplitter.find_rom()`, and defaults to `None` so the per-image `rom.key` fallback still applies (issue #200)
* Old-style BCPL relocations in pre-2.0 Kickstart ROMs are supported and the 256 KiB split/build is fixed (issue #131): a BCPL relocation holds a word address (`value = A >> 2`), so a split/build round-trip now cleans it by the module word base, rebases it by `delta/4` and carries it in the amitools extension block `HUNK_AMITOOLS_BCPLRELOC32`; `build` derives the default base address from the ROM size (`fc0000` for 256 KiB, `f80000` for 512 KiB), writes the 7-word signature for a 256 KiB ROM, and records and restores the ROM-specific word at `size-0x10` (e.g. `ffc0` in Kickstart 34.5), so a rebuilt 256 KiB ROM such as 33.124 is byte-exact

### rdbtool

* Documented that the `bs` option is the RDB block size (512 for AmigaOS) for `create`/`open`/`resize` but the file system block size for `add`/`addimg`/`change`/`fill`: added a "Block Sizes" section and cross-referenced it from the affected commands (issue #205)

### vamos

* `SystemTagList()`/`Execute()` from a program outside a shell now understand `Run`, which is a shell built-in with no file in `C:`: when no `Run` command is on the command path, the rest of the line is started as a background CLI process with Run's redirection or the `Execute()` handles as its input and output, `[CLI n]` is printed there, and the call returns 0 at once. The redirection handles are closed when the process ends. The Operation: Elimination BBS door starts its server with `Run >NIL: <NIL: OPELIM:Master` and failed with "Could not launch server" (issue #216)
* new `--raw-console` option (`raw_console` key in the `dos` section) runs BBS door programs that expect a raw connection and never call `SetMode()` (Grotte, Battle Grounds): a terminal starts raw and stays raw, and a pipe or socket on stdin/stdout is an interactive stream that `WaitForChar()` can poll, read unbuffered and passed through without the Latin-1 to UTF-8 conversion (issue #216)
* a `graphics.library` call on a RastPort that is NULL or lies outside RAM is now logged and ignored instead of aborting vamos with a memory error: on real hardware such a write just goes nowhere, and the Vampire's Castle BBS door calls `Move()` with a pointer that is no RastPort at all. This covers the RastPort functions vamos implements (`Move`, `Draw`, `RectFill`, `Text`, `TextLength`, `TextExtent`, `TextFit`, `SetAPen`/`SetBPen`/`SetDrMd`/`SetABPenDrMd`, `GetAPen`/`GetBPen`/`GetDrMd`, `SetFont`, `InitRastPort`, `EraseRect`, `WritePixel`, `BltTemplate`, `BltMaskBitMapRastPort`); a RastPort inside RAM is used as given (issue #216)
* a file handle now carries its `fh_Interactive` flag: `fh_Port`, "misnamed by tradition" in `dos/dosextens.h`, is `DOSTRUE` for an interactive handle, and vamos left it 0. SAS/C's `getch()` only sends its `ACTION_SCREEN_MODE` packet to the console when the flag is set, but waits for the reply either way, so a SAS/C program reading single keys (the Poker Squares BBS door) hung on its first keypress (issue #216)
* `timer.device` now answers `TR_GETSYSTIME` (command 10, `CMD_NONSTD+1` in `devices/timer.h`): vamos had it as 11, which is `TR_SETSYSTIME`, so a `DoIO()` system-time request came back untouched and a program timing itself with it (the Grotte BBS door's terminal speed check) measured nonsense. `TR_SETSYSTIME` is accepted and ignored (vamos follows the host clock), an unknown command reports `IOERR_NOCMD`, the system time (`TR_GETSYSTIME`, `GetSysTime()`, intuition's `CurrentTime()`) counts from the Amiga epoch 1978-01-01 like `DateStamp()` instead of the Unix epoch, and `SubTime()` no longer borrows a second when both microsecond values are equal (issue #216)
* the default display backend is now the headless `null` backend (it opens no host window, writes no files and needs no SDL), so a plain `vamos` run no longer requires the optional `graphics` extra; select `--display-backend sdl` (or `png`) to opt back into a host display; `-g` is a new short alias for `--display-backend` (e.g. `vamos -g sdl myprog`)
* a process that unlocks its own current-directory lock while running (the standard Amiga ``chdir`` idiom is ``UnLock(CurrentDir(new_lock))``) no longer crashes vamos with a ``KeyError`` on exit: the process teardown released the same lock again, and if its slot had since been reused it deleted another lock's entry (issue #299)
* `dos.library` `SetComment` is implemented (it was a no-op stub that never reached a handler) and a `hostfs` volume can now keep the AmigaDOS metadata a host directory cannot hold: a new `?uaem` option stores each object's comment, full protection mask and owner/group in a `<name>.uaem` sidecar next to it, using the FS-UAE format (so FS-UAE/WinUAE/Amiberry read the same files); the sidecar is authoritative, hidden from directory listings, created on demand, moved on rename and removed on delete, and the group/other/SUID bits and owner ids the FS-UAE record cannot carry are kept in a `#vamos` second line that the upstream readers ignore. Without `?uaem`, `SetComment`/`SetOwner` report `ERROR_NOT_IMPLEMENTED` and `SetProtect` rejects the flags the host mode cannot represent (the archive and set-user-id bits), so `C:Filenote`/`C:Owner`/`C:Group` round-trip on a `?uaem` volume and `List ... LFORMAT "%c"` reads the note back
* the `hostfs` `?uaem` option now also keeps the volume label: `dos.library` `Relabel` (ACTION_RENAME_DISK) stores the new name in the volume root's sidecar (the sibling `<root>.uaem`, FS-UAE's uniform rule applied to the root) in a `#vamos-label` line that the upstream readers ignore, and the next `?uaem` mount of the same directory comes up under that name; the volume root is now examined under the volume name instead of the host directory's name
* a device a program mounts with `dos.library` `MakeDosEntry`/`AddDosEntry` (for example `C:Mount` from a `DEVS:MountList` entry) now has its `FileSysStartupMsg` chain (the startup message, its device-name BSTR and the `DosEnvec`) reclaimed when the DOS list is torn down, so the mount no longer leaks those blocks
* the host file system now supports hard links (`dos.library` `MakeLink`): a hard link is created as a second host name for the target file (`os.link`), so `C:MakeLink` (whose default is a hard link) works on a host directory as well as a soft link, which is a host symlink
* `console.device`'s `RawKeyConvert` is now a full port of `keymap.library`'s `MapRawKey` (AROS `rom/keymap`): a caller-supplied `struct KeyMap` is honored (a NULL one uses the built-in US keymap), function and cursor keys expand to their ANSI escape sequences, Alt/dead-key composition and the keypad digits work, and the `InputEvent` chain is still followed; the conversion tables and the built-in keymap are shared in `lib/console_keymap.py`
* a command that a program running under the shell starts with `Execute()`/`SystemTagList()` now runs as its own process again instead of being forwarded to the shell's task: an ARexx client such as `Rexxc/RX` can launch `RexxMast` and find the `REXX` port, so `RX` works from the interactive shell (`-x`) instead of reporting `ARexx server not active`; the same applies to a `SYS_UserShell` request, so SAS/C `smake` running its recipes under `-x` no longer feeds them into the shell's own input and no longer aborts with `Invalid File Handle` when the shell exits
* the BCPL runtime library (`Global Vector`) now implements `readinput` (`GV[40]`), which reads up to a byte count from the current input (AROS `BCPL_readinput`: `Input()` then `Read()`); a 1.x program such as the 1.3 `C:Type` that calls it no longer faults
* `dos.library` now keeps a CLI process table: every loaded process registers under its own CLI number in `pr_TaskNum` (RKRM AmigaDOS "Processes"), so `FindCliProc()`/`MaxCli()` work and `Status` lists the running CLI instead of reporting it missing; `Break` can reach the current process and the shell prompt shows its CLI number (`1.SYS:>`)
* `SystemTagList()` now opens a new shell for a `SYS_UserShell` request, so `C:NewCLI`/`NewShell` (and the Workbench `System/CLI`) start a fresh shell process: it reads the `SYS_CmdStream` command file first (the `FROM` file, else `S:Shell-Startup`), opens the `SYS_InName` console when it is one vamos supports, and with `SYS_Asynch` returns at once and runs the shell in the background; added the missing `SYS_CmdStream`/`SYS_InName` tags. When no user shell seglist is available (`L:shell-seg` is not mounted in a plain `proc` run) a request that carries a command warns and falls back to running that command as an ordinary process, so a tool that passes `SYS_UserShell` only to get shell semantics, such as SAS/C `smake` running its recipes, still works; only an interactive new shell has to fail without the seglist
* `SystemTagList(cmd, SYS_UserShell)` now runs the command through the user shell seglist whenever one is available, so a program's request (it passes a command string, unlike the shell's own `Run`/`Execute` built-ins) gets full shell semantics -- redirection and the shell's built-ins -- instead of running as an ordinary process; the call also returns the command's return code (from the shell's `RC`) rather than the shell process's own exit status, so a SAS/C `smake` recipe under `-x` no longer aborts with `Error return from child process` and the build completes
* `pr_CLI->cli_Module` now names the running program's seglist (`BinProcess`'s loaded seglist, and `RunCommand()` fills it with the command's seglist for the duration), so a command that re-runs its own module through `CreateNewProc(NP_SegList=cli_Module)`, such as `C:LoadResource`, spawns its resident helper instead of a process with `NP_SegList=0`; `UnLoadSeg()` of a seglist vamos did not book (a middle segment of the caller's own module) is reported and ignored instead of aborting
* `exec.library`'s `FindName()` now defaults a `NULL` list to `SysBase->PortList`, as the AmigaOS and AROS implementations do, so a caller that probes an interrupt-server chain vamos leaves `NULL` (the `SetPatch` chipset check) reports "not found" instead of aborting
* dos.library's stdout helpers (`PutStr()`/`WriteChars()`/`PrintFault()`/`VPrintf()`) now read `pr_COS` from the Amiga process struct, so a `CreateNewProc` child (which has no `ProcessBase`) writes to its inherited output and a null/stale handle is reported instead of crashing
* the `CONSOLE:` handler now accepts the AmigaOS 3.2 (V47) shell's "medium mode": `SetMode(2)`/`ACTION_SCREEN_MODE` mode 2 succeeds, `ACTION_DISK_INFO` reports the `CON\0` disk type the shell compares against, and the console file is named `CON`, so the shell runs its own read loop; the full medium-mode console (a raw tty with a line editor that emits the TAB Report sequences) is engaged on demand the first time a reader asks for medium mode, giving the V47 shell working command history and TAB completion, while a program or shell that never uses medium mode keeps the host tty's cooked line editing; `--no-medium-mode` (`dos.medium_mode=off`) answers `SetMode(2)` as unsupported so the shell falls back to the cooked console and the reported disk type is a plain 0
* pressing Ctrl+C, Ctrl+D, Ctrl+E or Ctrl+F on the console now raises the matching Amiga break signal (`SIGBREAKF_CTRL_C/D/E/F`) on the reading process like a real con-handler, and `dos.library CheckSignal` returns and clears it; because a raw host tty turns Ctrl+C into SIGINT and Ctrl+D into end-of-input, the console takes over interactive input and runs its own line editor in every mode while `ctrl_signals` is on (the default), disabling `ISIG`/`IXON`; `--no-ctrl-signals` keeps the old behaviour where the host tty owns the input
* the shell now runs a script through an internal `Execute` command: the 2.x-3.1.4 shells have no built-in `Execute` and look for an external `C:Execute` to run a script (a file with the `s` protection bit, named directly or via `execute`), so an internal one opens the script and points the calling shell's `cli_CurrentInput` at it -- pushing one newline in front so the 2.x-3.1 shells' line skip does not eat the script's first line -- and the shell reads and runs the script and restores its standard input at end of file; on 3.2 the shell registers its own built-in `Execute` and shadows this one, unchanged
* the interactive shell now leaves its prompt loop after the built-in `endcli` (`EndShell`) fakes end-of-file by clearing `fh_End` of its console input handle: `FileHandle.getc` honors the cleared flag, so every character reader (`FGetC`/`FGetS`/`ReadItem`) sees it, and `run_command` no longer restores a cleared `fh_End`
* `WaitForChar()` and `ACTION_WAIT_CHAR` now keep their timeout in microseconds throughout the handler API (RKRM Dos): the LVO path no longer converted it to seconds before calling the handler, so the direct packet path passed the microsecond `dp_Arg1` to `select()` as seconds (a 500000 us timeout blocked for days) and the packet transport put handler seconds on the wire as microseconds; the conversion to seconds happens only in `Terminal.wait_for_char`, where `select()` needs them
* `OpenLibrary()` now accepts a name with neither a known library extension (`.library`, `.mui`, `.mcc`, `.mcp`) nor `.device`: Manx Aztec C 5.0a's `set`/`getenv` create a bare in-memory node named `environment`, which aborted the emulation with a `ValueError`; such a name is now skipped and falls back to the library default

### tests

* Added per-app fixtures that run original toolchains under vamos: the freely distributable VirusExecutor 2.31 scanner (with its `xvs.library` and `reqtools.library`, committed directly), the SAS/C 6.58 compiler/assembler/linker/make/debugger (restored from the encrypted blob) and the Manx Aztec C 5.0a toolchain (downloaded from the Aztec Museum), each with tests and a use case
* Moved the CLI command tests under `test/cli` and the ARexx fixture and tests under `test/apps`, and moved the shell-seg tests onto the committed `test/shell-seg` binary and dropped the unused `test/volumes`
* Added a test that the console converts the 8-bit `CSI` escape introducer to the 7-bit `ESC [` form (#166)

### Contributors

* Stefan Reinauer

## [0.10.1][12] (2026-12-02)

### global

* Added a "use cases" chapter to the vamos user manual that walks through complete setups for real applications, starting with an ARexx environment
* Added a `lint` make target that runs `ruff check --fix` and `ruff format`

### vamos

* Added support for old AmigaDOS (BCPL) programs: `dos.library` now builds the system Global Vector and the BCPL call/return trampolines, so the 1.3 BCPL `Shell-Seg`, BCPL `C:` commands (`Echo`, `Type`, `EndCLI`) and BCPL `l/` handlers mounted with `GlobVec = 0` (e.g. `Ram-Handler`) run unmodified; added `--no-globvec` to skip the Global Vector, and removed the obsolete `--old-dos-guard`
* Added `--shell-from` (also `-f`) to name the file the `-x`/`-M shell` shell reads its startup commands from (default `S:Vamos-Startup`); Amiga and host paths are accepted
* Added `--shell-exit` (also `-X`) to exit the shell after the `--shell-from` file has been read instead of going interactive
* `-x`/`-M shell` now parses positional arguments like the process mode and feeds them to the shell as a command line, read after the `--shell-from` file (or as the only input) and before the interactive shell; `-R`/`--raw-arg` is supported too
* Implemented the V47 shell interface: `ExtendedCli()` and `DoShellMethod()`/`DoShellMethodTagList()` let a program run from an AmigaOS 3.2 shell call the shell's `cle_Hook`, and `AllocDosObject(DOS_CLI)` and the CLI builders now create the extended CLI (`cle_Hook`/`cle_This`/`cle_Version`) the shell looks for
* Fixed the shell's `Execute` and `Run` built-ins: `UnGetC(fh, EOF)` no longer drops the pushed character (so `Execute` keeps the first byte of its script), and `RunCommand()`/`SystemTagList()` now read a command line from the process input handle's `fh_Buf`, so `Run` executes its command
* Added `-F`/`--floppy` to expose floppy images (ADF/ADZ) as `DF0:`..`DF3:` through `trackdisk.device`, with per-image `unit=`, `rw`/`ro`, `name=` and raw geometry options; floppies are read-only by default and a native handler can mount `DFx:` too
* Added a `?ro` option to `hostfs` volumes to mount them read-only: reads work as usual, but every mutating operation fails with `ERROR_WRITE_PROTECTED` and the volume reports itself as write protected
* Added `--rom`/`--rom-fake` to serve a Kickstart image (or a synthetic version-only Kickstart) from the ROM window at `$F80000`, so programs and native libraries that read the Kickstart version from ROM during init, such as `xvs.library`/VirusExecutor, start up; added a `trackdisk.device` stub published in the boot `DeviceList` and the standard Boopsi public classes
* Implemented the remaining `utility.library` LVOs: 64-bit math (`SMult64`/`UMult64` and the V47 `SDivMod64`/`UDivMod64`), the V47 `Strncpy`/`Strncat`, the V47 `VSNPrintf`, the V39 named-object functions and `GetUniqueID`
* Fixed `SameLock()` to return `LOCK_SAME`, `LOCK_SAME_VOLUME` or `LOCK_DIFFERENT` instead of a `DOSTRUE`/`DOSFALSE` boolean, which read inverted (`DOSTRUE` is `LOCK_DIFFERENT`), and `MatchNext()` to report the directory that holds each entry of an `APF_DODIR` scan in `ap_Current->an_Lock`: `C:Copy ALL` no longer stops with *Infinite loop* and now copies files below the first level, and `C:Dir ALL` no longer needs the scan's base directory lock there
* Fixed `utility.library` `ToUpper()` for Latin-1: `ß` crashed it (Python upper-cases it to `"SS"`) and `ÿ` and `µ` returned characters above 255; like `ToLower()` it now maps only `a`-`z` and `à`-`þ` (not `÷`)
* Fixed opening a relative name in a current directory taken through an assign (`CurrentDir()` to a lock on `my:dir`, then `Open("file")`): the joined path kept the unresolved assign and named no handler, so it failed with `ERROR_OBJECT_NOT_FOUND`. Programs that `CurrentDir()` to the lock `MatchFirst()` reports, such as `C:Copy my:file`, now read files given through an assign
* The `adfs` image handler now opens PFS3 volumes as well as OFS/FFS, recognized by the boot block, so a PFS3 hardfile or RDB partition can be mounted with `-V` without the native `pfs3aio` handler. Soft links are followed as on OFS/FFS, and `Format` without a DOS type keeps a PFS3 volume PFS3

### vamos internal

* Split `utility.library` into topic mixins (`intfunc`, `strfunc`, `tagfunc`, `datefunc`, `hookfunc`, `namefunc`, `miscfunc`, `printffunc`) like `exec.library`/`dos.library`, leaving `UtilityLibrary` as the lifecycle shell
* `DosPktHandler` now sends AmigaOS 4's 64-bit packets (`ACTION_CHANGE_FILE_POSITION64`, `ACTION_GET_FILE_POSITION64`, `ACTION_CHANGE_FILE_SIZE64`, `ACTION_GET_FILE_SIZE64`) through `do_packet64()`, and both packet kinds share one packet pool (#295)

### filesystem

* Added clean-room vasm sources and a build script for the shipped boot blocks, so the binary blobs can be rebuilt byte-exact

### rdbtool

* `init` now reserves at least 512 KiB for the RDB area (like HDToolBox/AmiPart) instead of a single cylinder, so a file system driver such as `pfs3aio` fits with the small default geometries chosen for images below ~4 GiB; an explicit `rdb_cyls` still overrides the default (#296)

### tests

* Allowed pytest 9.2

### Contributors

* Christer Solskogen
* Matt Harlum
* Stefan Reinauer

## [0.10.0][11] (2026-11-28)

### global

* Added an optional `graphics` extra (`pip install 'amitools[vamos,graphics]'`) that pulls in PySDL2 for the new SDL display backend
* Split the vamos documentation into a user manual (configuration, options, running, commands, graphics, debugging) and a developer manual (architecture, handlers, exec, library API), and added manuals for the `fdtool`, `geotool`, `hunktool`, `typetool`, `vamospath` and `vamostool` command-line tools

### vamos

* Added a handler-based file system layer: `dos.library` now reaches every file system through an AmigaDOS-style `ACTION_*` packet API. Handlers cover host directories, an in-memory volume, the `NIL:`/`CONSOLE:` devices, image-backed AmigaDOS volumes and a real DOS packet port
* Added a native 68k handler transport, so an original handler such as `pfs3aio` can mount a `--disk` partition or an image volume (`?handler=native,binary=...,device=...`)
* Added `-D`/`--disk` to expose disk images through `scsi.device`: RDB images publish their partitions, raw ADF/HDF (and gzip-compressed `.adz`/`.hdz`) images become a whole-disk device, with per-image options `rw`/`ro`, `part=`, `name=` and raw geometry overrides
* Completed the DOS process and CLI layer: `CreateNewProc`/`CreateProc`/`Execute`/`RunCommand`/`SystemTagList` now follow the RKRM/NDK/AROS semantics, including child CLI setup (`NP_Cli`/`NP_Path`/`NP_CommandName`), `NP_CurrentDir`/`NP_HomeDir` locks, `NP_CopyVars`, `NP_WindowPtr`, `NP_Synchronous`, `NP_Affinity` and command-line redirection
* Added an Amiga Shell mode (`-x`/`--shell`, `-M shell`, `--shell-bin`)
* Added Python commands: a `*.py` file with a Python shebang runs like an Amiga program, with built-in internal commands, resident command directories (`--resident-dir`) and `--no-internal-commands`
* Ran the native ARexx environment end-to-end
* Split `exec.library` into topic mixins and implemented the remaining public LVOs; added `Cause()` and `PA_SOFTINT` message ports (#293), and only signal guest-owned ports in `PutMsg()`
* Added native Intuition and graphics support through a new SDL display backend: host-backed windows, indexed bitmap planes, text, lines, filled rectangles, regions, clipping, IDCMP messages, classic gadget rendering and BOOPSI method dispatch to guest classes (#268, #282, #285)
* Added offline PNG and headless `null` display backends (`--display-backend sdl|png|null`), plus `--display-scale`/`--display-aspect` and headless raw-key conversion for the console (#284)
* Fixed internal errors surfaced by the real AmigaOS 3.2.3 `C:` commands: a repeated `MatchEnd` on one anchor, oversized scalar writes into packet fields, locks without a volume, `BNULL`/stale file handles in the DOS file I/O calls, and a `CreateDir` whose parent is missing now reported as not found
* Fixed a double-registered `FileHandle` that leaked a struct on every open
* Added the missing `workbench.library`, `keymap.library` and `input.device` FDs (from the NDK 3.2) and stubbed `WorkbenchLibrary.WBInfo`, so a command that calls the real jump table no longer faults
* Folded both the string and the pattern in case-insensitive `MatchPatternNoCase`, so `Search` reports its matches
* Reported the base directory's lock for `ap_Current->an_Lock` during a recursive `DODIR` scan, so `Dir ALL` no longer aborts with a bogus "circular directory entry found"
* Set `APF_ITSWILD` in `MatchFirst` for wildcard patterns, so `Protect` reports each entry it changes

### vamos internal

* Reorganized `dos.library` into focused modules (`dos/Cli`, `dos/FileIO`, `dos/Lock`, ...) behind a typed-argument contract, and separated the handler layer from the DOS layer
* Sped up Exec list, tag and struct handling by walking list links and tag lists directly in memory, returning the real tag from `NextTagItem()` and building cheaper struct wrappers (#290, #291, #292)
* Registered implementations only for libraries that are not already loaded (#287), released the memory-header mirror when the memory map is cleaned up (#286), and delivered DOS packets with the AmigaDOS argument layout and late replies (#288, #289)

### filesystem

* Added read/write support for *Professional File System 3* (PFS3) as written by `pfs3aio`, on whole images and RDB partitions, including long file names, hard/soft links, rollover files and owner metadata (#294)
* Added soft links, hard links (including read-only directory hard links), a full protection mask and owner (UID/GID) metadata to the AmigaDOS file system and its handler
* Added multi-block read/write to the ADF/HDF block devices

### xdftool

* Added PFS3 volumes: open, `format pfs3`, list, read, write, delete, rename, `makelink`/`readlink`, `chown`, `fsck` and `bitmap info` (#294)
* Added `rename` to rename or move entries, and `makelink`/`readlink` for soft and hard links
* Can write gzip-compressed floppy images (`.adz`) and create `adf_hd` images

### binfmt

* Detect Python commands through a shebang and synthesize a stub, so a `*.py` file loads like an Amiga binary

### tests

* Added a `test/cli` fixture with the AmigaOS 3.2.3 `C:` commands and per-command tests, plus a `Shell-Seg` session test that runs several commands in one shell
* Ran the CLI, suite and pytask tests with the headless `null` display backend so no SDL window (and its native event thread) breaks the pty tests, and restored the `Protect` wildcard test's directory modes so pytest can remove its scratch tree
* Ran copyrighted fixtures (ARexx and shell-seg) on CI from an encrypted blob

### Contributors

* bebbo
* Bernie Innocenti
* Matt Harlum
* Stefan Franke
* Stefan Reinauer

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
* Amiga console output now converts the 8-bit ``CSI`` escape introducer to the 7-bit ``ESC [`` form on a terminal, so an Amiga program's screen/cursor/color sequences work on a modern UTF-8 terminal; redirected output keeps the original bytes (#166)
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
[11]: https://github.com/cnvogelg/amitools/releases/tag/v0.10.0
[12]: https://github.com/cnvogelg/amitools/releases/tag/v0.10.1
[13]: https://github.com/cnvogelg/amitools/releases/tag/v0.10.2
[14]: https://github.com/cnvogelg/amitools/releases/tag/v0.11.0
