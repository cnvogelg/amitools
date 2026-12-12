"""Run the original AmigaOS 3.2.3 ``Mount`` command (see test/cli/README.md).

``Mount <device>`` reads a mount definition from ``DEVS:MountList`` (or from a
``DEVS:DOSDrivers/<device>`` file), adds a DOS device entry for it and exits.
The fixture exposes a ``DEVS:`` volume whose ``MountList`` defines a fresh
device, so the command mounts it and returns cleanly.
"""

import os

from cli_util import run_cli_rc, skip_if_cmd_missing

MOUNT_SHA1 = "2d0a52eea75b0014ec88303947ebebf658e50a2d"

# a mount definition for a device that is not already present.  The body is
# the ``key = value`` form ``Mount`` accepts (RKRM: ``DEVS:MountList``).
MOUNTLIST = """\
Foo:
        Device = "mfm.device"
        Unit = 0
        DosType = 0x444f5300
"""


def make_devs_tree(base_dir):
    """expose ``base_dir`` as ``DEVS:`` with a ``MountList`` defining ``Foo:``."""
    devs = os.path.join(str(base_dir), "devs")
    os.makedirs(devs, exist_ok=True)
    with open(os.path.join(devs, "MountList"), "w") as f:
        f.write(MOUNTLIST)
    return devs


def cli_mount_test(vrun, tmp_path):
    """``Mount foo:`` mounts the device defined in ``DEVS:MountList``."""
    skip_if_cmd_missing(vrun, "Mount", MOUNT_SHA1)
    devs = make_devs_tree(tmp_path)
    stdout, stderr = run_cli_rc(vrun, "Mount", "foo:", vargs=["-VDEVS:" + devs])
    assert stdout == []
    assert stderr == []
