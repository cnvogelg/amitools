"""Scan files with the original VirusExecutor 2.31 under vamos.

VirusExecutor (VE) is a freeware Amiga virus scanner by Jan Erik Olausen.
During startup it reads the Kickstart version directly from the ROM window and
never executes ROM code, so the tests run it with ``--rom-fake`` on a 68020.
It also needs ``xvs.library`` (the external virus scanner library) and
``reqtools.library``; both are freely distributable.

The executable, the two libraries and their documentation are committed in
``test/apps/virusex`` (see ``test/apps/virusex/README.md``), so unlike the
copyrighted AmigaOS fixtures these tests never skip.  The scanner resolves
relative arguments against ``SYS:``, so the files are addressed through the
``ve:`` volume.

VE saves its settings next to the executable when it exits.  The tests run
against a scratch copy of the fixture so the committed folder stays clean.

For a hands-on guide to the setup see the VirusExecutor use case in the vamos
User's Manual (``docs/vamos/user/usecases/virusexecutor.rst``).
"""

import os
import shutil

import pytest

VE_DIR = "apps/virusex"
VE_VOL = "ve"
VE_BIN = "{}:VirusExecutor".format(VE_VOL)

# the exact committed fixtures; the tests run only against these versions
VE_SHA1 = "4de4315259703463fcb9bf22eab649d5942cafb1"
XVS_SHA1 = "5c373e03418a0693617147ef98989c714a534b69"
REQTOOLS_SHA1 = "7e1676f99faf137d0556a0f5ffe04ab9af96ca29"

# the fixture files copied into the scratch volume
VE_FILES = ("VirusExecutor", "eicar.com", "readme.txt")
VE_LIBS = ("xvs.library", "reqtools.library")

# VE needs a 68020, the libraries on LIBS: and a Kickstart version in the ROM
# window.  --rom-fake supplies the latter without a real ROM image.
VE_ARGS = [
    "-C",
    "68020",
    "--rom-fake",
    "-a",
    "libs:{}:Libs".format(VE_VOL),
]


def _check_ve(vrun):
    """skip (or fail) unless the committed fixture is present and unchanged."""
    vrun.skip_if_prog_not_available(os.path.join(VE_DIR, "VirusExecutor"), VE_SHA1)
    vrun.skip_if_prog_not_available(
        os.path.join(VE_DIR, "Libs", "xvs.library"), XVS_SHA1
    )
    vrun.skip_if_prog_not_available(
        os.path.join(VE_DIR, "Libs", "reqtools.library"), REQTOOLS_SHA1
    )


@pytest.fixture(scope="module")
def ve_dir(tmp_path_factory, vrun):
    """a scratch copy of the fixture exposed as the ``ve:`` volume.

    VE writes ``VirusExecutor.prefs`` next to its executable, so it must not
    run directly from the committed folder.
    """
    _check_ve(vrun)
    dst = tmp_path_factory.mktemp("virusex")
    (dst / "Libs").mkdir()
    for name in VE_FILES:
        shutil.copy(os.path.join(VE_DIR, name), str(dst / name))
    for name in VE_LIBS:
        shutil.copy(os.path.join(VE_DIR, "Libs", name), str(dst / "Libs" / name))
    return dst


def _run_ve(vrun, ve_dir, *args):
    """run ``ve:VirusExecutor`` against the scratch volume."""
    vargs = ["-V{}:{}".format(VE_VOL, ve_dir)] + VE_ARGS
    return vrun.run_prog(VE_BIN, *args, vargs=vargs)


def virusex_scan_virus_test(vrun, ve_dir):
    """a virus in a file is reported on stdout with its name and path."""
    retcode, stdout, stderr = _run_ve(vrun, ve_dir, "ve:eicar.com")
    # the EICAR test file is the canonical, harmless virus test pattern
    assert stdout == ["VIRUS: 'EICAR AV-Testfile'", " FILE: 've:eicar.com'", ""]
    assert stderr == []
    # VE returns 1 once it has completed a scan (clean or infected)
    assert retcode == 1


def virusex_scan_clean_test(vrun, ve_dir):
    """a clean, non-empty file is scanned without any output."""
    retcode, stdout, stderr = _run_ve(vrun, ve_dir, "ve:readme.txt")
    assert stdout == []
    assert stderr == []
    assert retcode == 1


def virusex_scan_missing_test(vrun, ve_dir):
    """a file that cannot be opened is reported."""
    retcode, stdout, stderr = _run_ve(vrun, ve_dir, "ve:missing.txt")
    assert stdout == ["ERROR: Opening 've:missing.txt'!", ""]
    assert stderr == []
    # a file that cannot be opened makes VE return 0
    assert retcode == 0
