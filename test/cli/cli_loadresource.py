"""Run the original AmigaOS 3.2.3 ``LoadResource`` command (see test/cli/README.md).

``LoadResource NAME=<name>`` creates a resident helper process with
``CreateNewProc(NP_SegList=<its own loaded module>, ...)``, taking the module
from ``pr_CLI->cli_Module``.  The running command's seglist is published in
``cli_Module`` (RKRM AmigaDOS "Command Line Interface"), so the helper runs and
reports a missing resource as ``'<name>' - ERROR_OBJECT_NOT_FOUND``; the
command then returns ``RETURN_FAIL`` (``20``).
"""

from cli_util import run_cli_rc, skip_if_cmd_missing

LOADRESOURCE_SHA1 = "5ed2503fe7e33b3c5b46ba4e7e2a952794248223"


def cli_loadresource_test(vrun):
    """``LoadResource NAME=x`` reports the missing resource and fails."""
    skip_if_cmd_missing(vrun, "LoadResource", LOADRESOURCE_SHA1)
    stdout, stderr = run_cli_rc(vrun, "LoadResource", "NAME=x", expect_rc=20)
    assert stdout == ["'x' - ERROR_OBJECT_NOT_FOUND"]
    assert stderr == []
