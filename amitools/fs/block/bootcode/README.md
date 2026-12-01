# Amiga boot blocks

These files provide the boot code that `xdftool ... boot install` and the
`Imager` copy onto a freshly created volume.

The `.bin` files are the raw 68k boot block images that are actually
written to disk. The `.asm` files are clean-room vasm sources that
reproduce those images byte for byte, so the binaries can be rebuilt
instead of being treated as opaque blobs.

| binary          | source          | target           |
|-----------------|-----------------|------------------|
| `boot1x.bin`    | `boot1x.asm`    | AmigaOS 1.x      |
| `boot2x3x.bin`  | `boot2x3x.asm`  | AmigaOS 2.x/3.x  |

## Rebuilding

The sources target vasm's Motorola syntax module:

```sh
./build.sh          # assemble and update the .bin files
./build.sh --check  # verify the .bin files match the sources
```

If `vasmm68k_mot` is not on `PATH`, point the script at it:

```sh
VASM=/path/to/vasmm68k_mot ./build.sh
```
