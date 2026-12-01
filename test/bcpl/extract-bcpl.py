#!/usr/bin/env python3
"""extract-bcpl.py - populate test/bcpl from AmigaOS 1.3 sources.

The extracted files are copyrighted AmigaOS binaries and must never be
committed.  The script scans the given sources for the known BCPL binaries of
AmigaOS 1.3, verifies each one's SHA-1 and warns about any that are missing.

These are the pre-C AmigaDOS BCPL binaries used by the old-DOS / BCPL runtime
binding tests (see ``vibe/OLD_DOS.md``): the file system handlers that are
mounted with ``GlobVec = 0`` (``l/Newcon-Handler``, ``l/Aux-Handler``,
``l/Port-Handler``, ``l/Ram-Handler``) and the ``C:`` commands that are BCPL
programs (``c/Echo``, ``c/Type``).  None of them carries a ``$VER:`` string, so
they are named after the release, like ``Shell-Seg-1.3`` in ``test/shell-seg``.

Sources may be directories (scanned recursively) or Amiga disk images
(``.adf``/``.adz``/``.hdf``/...).  The simplest way is to point it at the
folder holding the Workbench 1.3 disk images.

usage:
    python3 test/bcpl/extract-bcpl.py <source> [<source> ...] [-o OUT]
"""

import argparse
import os
import sys

# repo root is two levels above this script (test/bcpl/<script>); the shared
# helpers live one level up in test/.
HERE = os.path.dirname(os.path.abspath(__file__))
TEST = os.path.dirname(HERE)
REPO = os.path.dirname(TEST)
sys.path.insert(1, REPO)
sys.path.insert(1, TEST)

import extract_util  # noqa: E402  (needs the path set up above)

# ---------------------------------------------------------------------------
# the known AmigaOS 1.3 BCPL binaries: name, SHA-1, where it lives
# ---------------------------------------------------------------------------
BCPL_FILES = [
    (
        "Newcon-Handler-1.3",
        "c530e2ce63f2c6203526345fb2d434f2d4a9f49d",
        "Workbench 1.3, L/Newcon-Handler",
    ),
    (
        "Aux-Handler-1.3",
        "2e621414176ce93959e066cacc86f16c70bb7f80",
        "Workbench 1.3, L/Aux-Handler",
    ),
    (
        "Port-Handler-1.3",
        "d7e4ddab8cbd94f751a6ffd4bc93cfe07cb4cae2",
        "Workbench 1.3, L/Port-Handler",
    ),
    (
        "Ram-Handler-1.3",
        "c0b036019fbffc46b417a72dd296f8d33b19a308",
        "Workbench 1.3, L/Ram-Handler",
    ),
    (
        "Echo-1.3",
        "b43fc80f2fb23af7c3ee14c8e1b5eecfc3c587ee",
        "Workbench 1.3, C/Echo",
    ),
    (
        "Type-1.3",
        "afb53409c675bac58048e8e76d403d61e91c1fc9",
        "Workbench 1.3, C/Type",
    ),
    (
        "EndCLI-1.3",
        "24a5167194970a0188c00b234a12d2fba4308478",
        "Workbench 1.3, C/EndCLI",
    ),
]


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "sources",
        nargs="+",
        help="folders and/or Amiga disk images (scanned recursively)",
    )
    ap.add_argument(
        "-o",
        "--output",
        default=HERE,
        help="output folder (default: this script's folder)",
    )
    ap.add_argument("-v", "--verbose", action="store_true", help="show extra detail")
    args = ap.parse_args()

    for s in args.sources:
        if not os.path.exists(s):
            ap.error("not a folder or file: %s" % s)
    out_dir = os.path.abspath(args.output)
    os.makedirs(out_dir, exist_ok=True)

    names = {name.rsplit("-", 1)[0].lower() for name, _, _ in BCPL_FILES}
    want = {sha: (name, where) for name, sha, where in BCPL_FILES}

    found, unknown = extract_util.scan_sources(args.sources, names, want, args.verbose)

    print("\n%-22s %-26s %s" % ("file", "source", "status"))
    print("-" * 78)
    missing = []
    ok = 0
    for name, sha, where in BCPL_FILES:
        out_path = os.path.join(out_dir, name)
        if os.path.isfile(out_path) and extract_util.file_sha1(out_path) == sha:
            print("%-22s %-26s present" % (name, where))
            ok += 1
        elif sha in found:
            blob, source, logical = found[sha]
            with open(out_path, "wb") as f:
                f.write(blob)
            print("%-22s %-26s extracted <- %s" % (name, where, source))
            ok += 1
        else:
            print("%-22s %-26s MISSING" % (name, where))
            missing.append((name, where))
            continue
        # all of these are AmigaDOS executables (handlers and C: commands):
        # the shell refuses to run a file whose Amiga execute protection bit is
        # set, which vamos derives from the host mode.  Mark them executable.
        os.chmod(out_path, 0o755)

    if missing:
        print("\nWARNING: %d file(s) missing:" % len(missing))
        for name, where in missing:
            print("  - %s: expected %s" % (name, where))
    if unknown:
        print(
            "\nnote: %d matching-named file(s) did not match a known SHA-1 "
            "(run with -v to list)" % len(unknown)
        )

    print("\n%d/%d BCPL binaries available in %s" % (ok, len(BCPL_FILES), out_dir))
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
