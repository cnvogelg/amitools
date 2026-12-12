"""Run the original AmigaOS 3.2.3 ``SetPatch`` command (see test/cli/README.md).

``SetPatch`` applies Kickstart patches.  It scans its own seglist
(``pr_CLI->cli_Module``, the module the shell runs it from) for the embedded
patch descriptors and applies those whose version conditions match the emulated
libraries, so ``vamos`` reports the workarounds it applies.  ``QUIET``
suppresses the message and ``CONTENTS`` only prints the header of the patch
list.
"""

from cli_util import run_cli_rc, skip_if_cmd_missing

SETPATCH_SHA1 = "93dfc11808dcec0aaa0a8fc164c7cbb6f3cd7466"


def cli_setpatch_test(vrun):
    """``SetPatch`` applies and reports its embedded patches."""
    skip_if_cmd_missing(vrun, "SetPatch", SETPATCH_SHA1)
    stdout, stderr = run_cli_rc(vrun, "SetPatch")
    # SetPatch reads its patch descriptors from its own seglist
    # (pr_CLI->cli_Module) and applies the ones whose conditions match the
    # emulated libraries: exec.library V47 (CheckIO/AllocEntry workarounds) and
    # intuition/graphics V39+ (advanced graphics modes).  The "Moved CIA
    # handlers" patch needs a ciaa/ciab interrupt server, which vamos has none
    # of, so it is not listed.
    assert stdout[-4] == "SetPatch (V47.4) has been installed.  Patch list:"
    assert stdout[-3:] == [
        "\tBOOL CheckIO() workaround",
        "\tAllocEntry() result code workaround",
        "\tEnabled Advanced Graphics Modes",
    ]
    assert stderr == []


def cli_setpatch_quiet_test(vrun):
    """``SetPatch QUIET`` applies the patches without printing anything."""
    skip_if_cmd_missing(vrun, "SetPatch", SETPATCH_SHA1)
    stdout, stderr = run_cli_rc(vrun, "SetPatch", "QUIET")
    assert stdout == []
    assert stderr == []


def cli_setpatch_contents_test(vrun):
    """``SetPatch CONTENTS`` lists the patches it *would* apply."""
    skip_if_cmd_missing(vrun, "SetPatch", SETPATCH_SHA1)
    stdout, stderr = run_cli_rc(vrun, "SetPatch", "CONTENTS", expect_rc=20)
    assert stdout[0] == "SetPatch (V47.4) contains the following patches:"
    assert stderr == []
