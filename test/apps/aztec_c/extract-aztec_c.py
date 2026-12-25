#!/usr/bin/env python3
"""extract-aztec_c.py - populate test/apps/aztec_c with Manx Aztec C 5.0a.

The compiler, assembler, linker, libraries and headers extracted here are
copyrighted Manx Software Systems material and must never be committed.  The
script downloads the public Aztec C 5.0a disk images, merges the four
distribution floppies into the layout of a hard-disk installation and reports
what it wrote.

The suite is distributed by the Aztec Museum as a single zip holding the four
ADF floppies (plus a Kickstart 3.0 ROM, which is ignored):

    https://www.aztecmuseum.ca/aztecc50a.zip

usage:
    python3 test/apps/aztec_c/extract-aztec_c.py [<source> ...] [-o OUT]

With no source the zip is downloaded (and cached).  A source may be the zip, a
folder holding the ADFs, or individual ADFs.  The four floppies are merged by
their top-level drawers, so the disk order does not matter.
"""

import argparse
import hashlib
import os
import shutil
import sys
import urllib.request
import zipfile

# repo root is two levels above this script (test/apps/aztec_c/<script>)
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, os.pardir, os.pardir, os.pardir))
sys.path.insert(1, REPO)

from amitools.fs.adfs_volume import ADFSVolume  # noqa: E402
from amitools.fs.blkdev.blkdev_factory import BlkDevFactory  # noqa: E402

# ---------------------------------------------------------------------------
# the public download and the exact floppies it must contain
# ---------------------------------------------------------------------------
DEFAULT_URL = "https://www.aztecmuseum.ca/aztecc50a.zip"

ZIP_SHA256 = "983d0e6db077fce59aa74f7b1c608ec400da101c8ca56fafe95e72de1e5dfeb7"

ADF_SHA256 = {
    "AztecCv50a1.adf": (
        "8d3b34dd1a96ff335f15e6aef945476e45dffbecb10c886b5b052791c5f490d7"
    ),
    "AztecCv50a2.adf": (
        "0834c4c8a7a90500ccf05a9da3c265b6c3271b8ec8c7fb80e241bc65c6f1ff89"
    ),
    "AztecCv50a3.adf": (
        "1b0b21bb48bd6ec83472b579ba546ae06f05b9e2e636a9830be2ce7e32976829"
    ),
    "AztecCv50a4.adf": (
        "8dcf84d6f60c2581c15350b110cb0c1b628b64cff017777372d1a418149d4535"
    ),
}

# ---------------------------------------------------------------------------
# the top-level drawers of the floppies that make up a hard-disk installation
#
# ``hdinstall`` copies these drawers from the four floppies into a single
# tree: the C headers from disk 1, the tools from disks 2-4 (all merged into
# ``bin``), the linker libraries from disks 2-4 (all merged into ``lib``), the
# assembler include files, C runtime sources and the ARP archive from disk 3
# and the example sources and resident-library sources from disk 4.  The
# drawers are matched case-insensitively and written under their lowercase
# name, so the floppy order does not matter.
# ---------------------------------------------------------------------------
INSTALL_DIRS = (
    "include",
    "bin",
    "lib",
    "asm",
    "crt_src",
    "arp",
    "res_lib",
    "examples",
)

# host files under these drawers get the execute bit, as on the Amiga
EXEC_DIRS = ("bin",)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def default_cache_dir():
    """where the downloaded zip and the unpacked ADFs are cached"""
    base = os.environ.get("XDG_CACHE_HOME")
    if not base:
        base = os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "amitools", "aztec_c")


def download(url, dest):
    """download ``url`` to ``dest`` (atomically), returning the byte count"""
    print("downloading: %s" % url)
    tmp = dest + ".part"
    req = urllib.request.Request(url, headers={"User-Agent": "amitools-extract"})
    with urllib.request.urlopen(req) as src, open(tmp, "wb") as out:
        shutil.copyfileobj(src, out)
    os.replace(tmp, dest)
    return os.path.getsize(dest)


def extract_zip(zip_path, cache_dir, verbose=False):
    """extract the ``.adf`` members of a zip into ``cache_dir``"""
    adfs = []
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            if not info.filename.lower().endswith(".adf"):
                continue
            name = os.path.basename(info.filename)
            target = os.path.join(cache_dir, name)
            if not os.path.isfile(target) or os.path.getsize(target) != info.file_size:
                with zf.open(info) as src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out)
            adfs.append(target)
    return sorted(adfs)


def find_adfs(path, verbose=False):
    """return the ADFs referenced by a source (zip, folder or ADF file)"""
    if os.path.isdir(path):
        found = []
        for dirpath, dirnames, filenames in os.walk(path):
            dirnames.sort()
            for fn in sorted(filenames):
                if fn.lower().endswith(".adf"):
                    found.append(os.path.join(dirpath, fn))
        return found
    if path.lower().endswith(".zip"):
        return None  # handled by the caller (needs a cache dir)
    if path.lower().endswith(".adf"):
        return [path]
    print("warning: not a zip, folder or ADF: %s" % path)
    return []


def collect_adfs(sources, cache_dir, url, allow_download, verbose=False):
    """resolve every source to a list of ADF paths"""
    os.makedirs(cache_dir, exist_ok=True)
    adfs = []
    zips = []
    for src in sources:
        if not os.path.exists(src):
            raise SystemExit("error: not a file or folder: %s" % src)
        found = find_adfs(src, verbose)
        if found is None:
            zips.append(src)
        else:
            adfs.extend(found)

    if not sources:
        zip_path = os.path.join(cache_dir, os.path.basename(DEFAULT_URL))
        if not os.path.isfile(zip_path):
            if not allow_download:
                raise SystemExit(
                    "error: no source given and downloading is disabled; "
                    "expected %s" % zip_path
                )
            download(url, zip_path)
        zips.append(zip_path)

    for zp in zips:
        if os.path.isfile(zp) and os.path.basename(zp) == os.path.basename(DEFAULT_URL):
            digest = file_sha256(zp)
            if digest != ZIP_SHA256:
                print(
                    "warning: %s has an unexpected SHA-256 (got %s, want %s)"
                    % (zp, digest, ZIP_SHA256)
                )
        adfs.extend(extract_zip(zp, cache_dir, verbose))

    # keep only known floppies and report an unknown image
    known = []
    for adf in adfs:
        name = os.path.basename(adf)
        digest = file_sha256(adf)
        want = ADF_SHA256.get(name)
        if want is None:
            print("warning: skipping unknown ADF: %s" % name)
            continue
        if digest != want:
            print(
                "warning: %s has an unexpected SHA-256 (got %s, want %s)"
                % (name, digest, want)
            )
        known.append(adf)
    return sorted(set(known))


def ami_name(node):
    return node.name.name.get_ami_str().decode("latin-1")


def copy_node(node, dest, exec_bit, verbose=False):
    """recursively copy an Amiga FS node into the host tree, returning the
    number of files written"""
    if node.is_dir():
        os.makedirs(dest, exist_ok=True)
        count = 0
        for child in node.get_entries():
            name = ami_name(child)
            count += copy_node(child, os.path.join(dest, name), exec_bit, verbose)
        return count
    if not node.is_file():
        return 0
    try:
        data = bytes(node.get_file_data())
    except Exception as e:  # a single unreadable file must not abort the merge
        print("  ! cannot read %s: %s" % (dest, e))
        return 0
    with open(dest, "wb") as f:
        f.write(data)
    os.chmod(dest, 0o755 if exec_bit else 0o644)
    if verbose:
        print("  %s" % dest)
    return 1


def merge_adf(adf_path, out_dir, verbose=False):
    """merge the install drawers of one ADF into the installed tree.

    returns a mapping ``drawer -> file count``.
    """
    factory = BlkDevFactory()
    blkdev = factory.open(adf_path, read_only=True)
    counts = {}
    try:
        vol = ADFSVolume(blkdev)
        vol.open()
        root = vol.get_root_dir()
        root.read(recursive=True)
        for child in root.get_entries():
            name = ami_name(child)
            canonical = name.lower()
            if canonical not in INSTALL_DIRS:
                continue
            if not child.is_dir():
                continue
            dest = os.path.join(out_dir, canonical)
            exec_bit = canonical in EXEC_DIRS
            counts[canonical] = copy_node(child, dest, exec_bit, verbose)
    finally:
        blkdev.close()
    return counts


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "sources",
        nargs="*",
        help="the Aztec zip, a folder with the ADFs, or the ADFs themselves",
    )
    ap.add_argument(
        "-o",
        "--output",
        default=HERE,
        help="output folder (default: this script's folder)",
    )
    ap.add_argument("--url", default=DEFAULT_URL, help="download URL for the Aztec zip")
    ap.add_argument(
        "--cache",
        default=default_cache_dir(),
        help="folder for the downloaded zip and unpacked ADFs",
    )
    ap.add_argument(
        "--no-download",
        action="store_true",
        help="fail instead of downloading a missing zip",
    )
    ap.add_argument("-v", "--verbose", action="store_true", help="show extra detail")
    args = ap.parse_args()

    out_dir = os.path.abspath(args.output)
    os.makedirs(out_dir, exist_ok=True)

    adfs = collect_adfs(
        args.sources,
        os.path.abspath(args.cache),
        args.url,
        not args.no_download,
        args.verbose,
    )
    if not adfs:
        raise SystemExit("error: no Aztec ADF found")

    total = {}
    for adf in adfs:
        print("merging: %s" % os.path.basename(adf))
        counts = merge_adf(adf, out_dir, args.verbose)
        for drawer, n in counts.items():
            total[drawer] = total.get(drawer, 0) + n

    print("\n%-10s %s" % ("drawer", "files"))
    print("-" * 30)
    for drawer in INSTALL_DIRS:
        n = total.get(drawer)
        if n:
            print("%-10s %d" % (drawer + "/", n))
    print(
        "\nwrote %d files from %d ADFs to %s"
        % (sum(total.values()), len(adfs), out_dir)
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
