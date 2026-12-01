#!/bin/sh
#
# Rebuild the boot block binaries shipped in this directory from their
# vasm sources.  The .bin files are what amitools actually installs onto
# a disk; the .asm files are the clean-room sources used to recreate them.
#
# Usage:
#   ./build.sh           assemble the .asm files and update the .bin files
#   ./build.sh --check   verify the .bin files are up to date, don't write
#
# vasm is looked up as vasmm68k_mot, vasm_mot or vasm on PATH, or can be
# pointed at explicitly:
#   VASM=/path/to/vasmm68k_mot ./build.sh

set -eu

cd "$(dirname "$0")"

if [ -z "${VASM:-}" ]; then
    for candidate in vasmm68k_mot vasm_mot vasm; do
        if command -v "$candidate" >/dev/null 2>&1; then
            VASM="$candidate"
            break
        fi
    done
fi

if [ -z "${VASM:-}" ]; then
    echo "error: vasm not found." >&2
    echo "       install vasm or set VASM=/path/to/vasmm68k_mot" >&2
    exit 1
fi

check=0
if [ "${1:-}" = "--check" ]; then
    check=1
elif [ $# -gt 0 ]; then
    echo "usage: $0 [--check]" >&2
    exit 2
fi

rc=0
for name in boot1x boot2x3x; do
    tmp="$(mktemp "${TMPDIR:-/tmp}/$name.XXXXXX")"
    trap 'rm -f "$tmp"' EXIT INT TERM

    "$VASM" -Fbin -quiet -o "$tmp" "$name.asm"

    if cmp -s "$tmp" "$name.bin"; then
        echo "ok:       $name.bin"
    elif [ "$check" = 1 ]; then
        echo "FAIL:     $name.bin differs from $name.asm" >&2
        rc=1
    else
        mv "$tmp" "$name.bin"
        echo "rebuilt:  $name.bin"
    fi

    rm -f "$tmp"
    trap - EXIT INT TERM
done

exit "$rc"
