# binfmt_misc helpers for vamos

Register the Amiga executable format with the Linux kernel's `binfmt_misc` so
that Amiga HUNK programs run through `vamos` directly, like a native program:

```sh
> ./my_program
```

No `vamos` prefix and no `--`. The full explanation, the manual setup for
systemd and OpenRC, the flags and the troubleshooting notes are in the
User's Manual: [`docs/vamos/user/binfmt.rst`](../../docs/vamos/user/binfmt.rst).

## Quick start

```sh
# find vamos (must be in PATH, or pass -v /path/to/vamos)
command -v vamos

# install: writes /etc/binfmt.d/vamos.conf, registers now, restarts the
# binfmt service (systemd or OpenRC) and creates a wrapper if the vamos
# path is too long for the 127-character interpreter limit
sudo ./install.sh

# run an Amiga program
chmod +x my_program
./my_program

# remove everything again
sudo ./uninstall.sh
```

## Files

| File | Purpose |
|------|---------|
| `install.sh` | locate `vamos`, write the `binfmt.d` config, register now, restart the service |
| `uninstall.sh` | remove the entry, the config file and the wrapper |
| `vamos-binfmt.conf.in` | template of the `binfmt.d` file (`@VAMOS@` is the interpreter) |

## install.sh options

```
-n, --name NAME     binfmt entry name (default: Amiga)
-v, --vamos PATH    interpreter, absolute path to vamos
                    (default: the vamos found in PATH)
-f, --flags FLAGS   binfmt flags (default: none; do not use P)
-w, --wrapper PATH  register this wrapper as the interpreter instead of
                    vamos; created automatically if the vamos path is
                    longer than 127 characters
    --no-persist    do not write /etc/binfmt.d/NAME.conf
    --no-register   only write the config, do not register now
```

The interpreter is registered without flags. In particular `P` must **not**
be used: it makes the kernel pass the original `argv[0]` as an extra argument,
which `vamos` would see as a stray program argument.

## The entry

```ini
:Amiga:M::\x00\x00\x03\xf3::/path/to/vamos:
```

* `Amiga` -- entry name, also the `/proc/sys/fs/binfmt_misc/Amiga` file
* `M` -- magic matching, at offset 0
* `\x00\x00\x03\xf3` -- the Amiga `HUNK_HEADER` long word `$000003F3`
* no mask, no flags
* `/path/to/vamos` -- the interpreter, an absolute path

## Notes

* Root is required to register the format; the programs themselves run as
  your user afterwards.
* The kernel passes the **full path** of the binary to `vamos` and `vamos`
  converts it to an Amiga path, so `./my_program` works from any directory.
* `vamos` starts with the host working directory as its Amiga current
  directory, but the volumes, assigns and libraries a program expects come
  from a `.vamosrc` (see `docs/vamos/user/config.rst`).
* Only executables (`HUNK_HEADER`) are matched; object modules and libraries
  use other magics.
* Upgrading `vamos` in place is fine for the default (no `F` flag); re-run
  `install.sh` if you changed its path.
