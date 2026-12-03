#!/usr/bin/env python3
"""extract-sas_c.py - populate test/apps/sas_c with SAS/C 6.58.

SAS/C (formerly Lattice C) is a commercial Amiga C and C++ development system
from SAS Institute.  Its final release is 6.58; the compiler (``sc``), editor
(``se``), assembler (``asm``), linker (``slink``), make (``smake``), the
runtime libraries and the headers are all copyrighted SAS Institute material
and must never be committed.

The 6.50 -> 6.58 upgrade was shipped as a chain of Aminet binary patches
(``dev/c/sc655pch`` .. ``sc658pch``).  Applying them needs the *original*
six-disk SAS/C 6.50 set dated 1993-10-01, because the patches match the exact
bytes of that build.  Only disk 1 of that set survives in the public archives
(Planetemu/TOSEC); disks 2-6 were never dumped, and the fully available
1993-10-31 build does not match the patches.  The upgrade therefore cannot be
reproduced from public downloads alone.

This script instead populates the fixture from a complete SAS/C 6.58
installation tree -- the drawer that holds ``c/``, ``include/``, ``lib/``,
``libs/``, ... (the ``sc`` drawer of an Amiga hard-disk install).  The key
files are checked against known SHA-256 sums so a wrong or incomplete tree is
reported.

usage:
    python3 test/apps/sas_c/extract-sas_c.py <source-sc-drawer> [-o OUT]
"""

import argparse
import hashlib
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------------------
# key files of the final 6.58 release and their expected SHA-256 sums
# ---------------------------------------------------------------------------
KEY_SHA256 = {
    "c/sc": "a297925c34cd4e924cd5c70cde95facd7cd1a9172f6668ba4374590a7dad9c0a",
    "c/slink": "565c66691ed6121aa84fcf30385f690c8469efe50aee6407a1192aed1b2c61bd",
    "c/asm": "d11253f26eb647a1ea54dfc93b608d64143ef1e1ba1b6ab5f9cc8507eaf0de87",
    "c/smake": "70693b1659a8ad8e8061eb23dc3085b78d34a1c8630ba8ecec2fe1d7b0d5ce6c",
    "c/cpr": "1c1bee2ba54dc536e275be53944f7f4482696412b634b143a24626a6acf3dd8c",
    "c/gst": "6340a70fa2ef04a4f7171ca5a56c66a71f8ed21f6bf131687a2320882abee09c",
    "c/sc5": "9de3ec589060a7fcd326ea49e3bfd57b5b1a78765a58b1ab7091168502634354",
    "lib/sc.lib": "9c2d5aa3b116900bc1153fcce215139bcc97c908cfb0a59e754ffb4e5da0e8d0",
    "libs/sc1.library": (
        "e2eb4e333a0c9d3107a7ae592ad4ea7a7b5bf8f758af52f432fdf0368131228a"
    ),
    "libs/sc2.library": (
        "bae781ced9565039d5f14e5b6538d5ab7c31ea03ba2697ae48c16c262bc4dff0"
    ),
    "libs/scdebug.library": (
        "38f6802273abd11fd333b3995e6aaf97f5be1e02aae119a71f613860e7c13ce7"
    ),
    "libs/sccxx.library": (
        "9b04b72039652f02d7eb00ecd433bcf1e9efe257199c887228899985b9302991"
    ),
    "libs/schi.library": (
        "49be45de2001dafc6cbe5e8f571b3d2f0dc1cc6fbc5a74575de6bbe9a046502c"
    ),
    "libs/scgo.library": (
        "36c756b40bb655994532d7b9e8f8551584e357d09a463038436a3a98f23562d3"
    ),
    "include/stdio.h": (
        "ddb6c3d2279b0b260a628d3da1c88866188ac51f96f3fb959a5e5bee7fb026c7"
    ),
}

# a tree without these is not a SAS/C install at all
REQUIRED = (
    "c/sc",
    "c/slink",
    "c/smake",
    "include/stdio.h",
    "lib/sc.lib",
    "libs/sc1.library",
)

# SAS/C's own FSUAE ``.uaem`` metadata sidecars are host tooling artefacts and
# are dropped from the fixture.
UAEM_SUFFIX = ".uaem"


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def looks_like_install(src):
    return all(os.path.isfile(os.path.join(src, rel)) for rel in REQUIRED)


def check_key_files(src):
    """verify the known 6.58 files, returning (ok, bad, missing) counts"""
    ok = bad = missing = 0
    for rel, want in sorted(KEY_SHA256.items()):
        path = os.path.join(src, rel)
        if not os.path.isfile(path):
            print("  MISSING %s" % rel)
            missing += 1
            continue
        got = file_sha256(path)
        if got == want:
            ok += 1
        else:
            print("  WRONG   %s (got %s, want %s)" % (rel, got[:12], want[:12]))
            bad += 1
    return ok, bad, missing


def copy_tree(src, out_dir, keep_uaem=False, verbose=False):
    """copy every file, returning the count.

    The FSUAE ``.uaem`` sidecars are dropped unless ``keep_uaem`` is set.
    """
    count = 0
    for dirpath, dirnames, filenames in os.walk(src):
        dirnames.sort()
        rel_dir = os.path.relpath(dirpath, src)
        for fn in sorted(filenames):
            if fn.endswith(UAEM_SUFFIX) and not keep_uaem:
                continue
            src_file = os.path.join(dirpath, fn)
            if os.path.islink(src_file) or not os.path.isfile(src_file):
                continue
            rel = os.path.normpath(os.path.join(rel_dir, fn))
            dst_file = os.path.join(out_dir, rel)
            os.makedirs(os.path.dirname(dst_file), exist_ok=True)
            shutil.copyfile(src_file, dst_file)
            # tools live in c/; nothing here needs a host exec bit under vamos
            os.chmod(dst_file, 0o755 if rel.startswith("c" + os.sep) else 0o644)
            if verbose:
                print("  %s" % rel)
            count += 1
    return count


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "source",
        help="a SAS/C 6.58 installation drawer (the one holding c/, include/, ...)",
    )
    ap.add_argument(
        "-o",
        "--output",
        default=os.path.join(HERE, "sc"),
        help="output folder (default: test/apps/sas_c/sc)",
    )
    ap.add_argument(
        "--keep-uaem",
        action="store_true",
        help="keep the FSUAE .uaem metadata sidecars",
    )
    ap.add_argument("-v", "--verbose", action="store_true", help="list every file")
    args = ap.parse_args()

    src = os.path.abspath(args.source)
    out_dir = os.path.abspath(args.output)

    if not os.path.isdir(src):
        raise SystemExit("error: not a folder: %s" % src)
    if not looks_like_install(src):
        raise SystemExit(
            "error: %s does not look like a SAS/C install "
            "(expected %s)" % (src, ", ".join(REQUIRED))
        )

    print("checking: %s" % src)
    ok, bad, missing = check_key_files(src)
    print("  %d/%d key files match the 6.58 release" % (ok, len(KEY_SHA256)))
    if bad or missing:
        print(
            "warning: %d wrong and %d missing key file(s); the fixture will not "
            "be the expected 6.58 release" % (bad, missing)
        )

    print("copying: %s -> %s" % (src, out_dir))
    os.makedirs(out_dir, exist_ok=True)
    count = copy_tree(src, out_dir, args.keep_uaem, args.verbose)
    print("wrote %d files to %s" % (count, out_dir))

    if bad or missing:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
