#!/usr/bin/env python3
"""extract.py - populate test/handler from the AmigaOS 3.2 sources.

Most handler fixtures in this folder are freely distributable and fetched by
``download.sh``.  The AmigaOS 3.2 ``CDFileSystem`` handler is **copyrighted**,
so it is never committed: this script extracts it from original AmigaOS 3.2
media and verifies its SHA-1.  The file is delivered on CI through the
encrypted fixture blob (``../blob.tar.zstd.enc``).

Sources may be directories (scanned recursively), Amiga disk images
(``.adf``/``.adz``/``.hdf``/...) or any mix of both.  Point it at the folder
holding the original AmigaOS 3.2 disk images (the handler lives on the
``Extras3.2.adf`` disk):

usage:
    python3 test/handler/extract.py <source> [<source> ...] [-o OUT]
"""

import argparse
import os
import sys

# repo root is two levels above this script (test/handler/<script>); the shared
# helpers live one level up in test/.
HERE = os.path.dirname(os.path.abspath(__file__))
TEST = os.path.dirname(HERE)
REPO = os.path.dirname(TEST)
sys.path.insert(1, REPO)
sys.path.insert(1, TEST)

import extract_util  # noqa: E402  (needs the path set up above)

# ---------------------------------------------------------------------------
# the copyrighted handler fixtures: name, version ($VER: string), SHA-1 and
# where the file lives in AmigaOS 3.2.  The 3.2.x updates carry no ``L:``
# drawer, so 47.26 from the base Extras 3.2 disk is the final version.
# ---------------------------------------------------------------------------
HANDLER_FILES = [
    (
        "CDFileSystem",
        "CDFileSystem 47.26 (24.11.2020)",
        "3d0698ee8794650be904a0764363856e4f8c0e80",
        "AmigaOS 3.2 Extras, L/",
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

    names = {entry[0].lower() for entry in HANDLER_FILES}
    want = {entry[2]: (entry[0], entry[1], entry[3]) for entry in HANDLER_FILES}

    found, unknown = extract_util.scan_sources(args.sources, names, want, args.verbose)

    print("\n%-16s %-28s %s" % ("file", "version", "status"))
    print("-" * 78)
    missing = []
    ok = 0
    for name, ver, sha, where in HANDLER_FILES:
        out_path = os.path.join(out_dir, name)
        if os.path.isfile(out_path) and extract_util.file_sha1(out_path) == sha:
            print("%-16s %-28s present" % (name, ver))
            ok += 1
        elif sha in found:
            blob, source, logical = found[sha]
            with open(out_path, "wb") as f:
                f.write(blob)
            print("%-16s %-28s extracted <- %s" % (name, ver, source))
            ok += 1
        else:
            print("%-16s %-28s MISSING" % (name, ver))
            missing.append((name, ver, where))

    if missing:
        print("\nWARNING: %d file(s) missing:" % len(missing))
        for name, ver, where in missing:
            print("  - %s (%s): expected %s" % (name, ver, where))
    if unknown:
        print(
            "\nnote: %d matching-named file(s) did not match a known SHA-1 "
            "(run with -v to list)" % len(unknown)
        )

    print("\n%d/%d handler file(s) available in %s" % (ok, len(HANDLER_FILES), out_dir))
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
