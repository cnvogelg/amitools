"""Run the original AmigaOS 3.2.3 ``Status`` command (see test/cli/README.md).

``Status`` with no argument lists the running CLI processes.  A command run
under vamos is itself a CLI (its own ``pr_TaskNum`` names its number), so the
process ``Status`` runs in is the only entry in the table.

The numeric form is covered too: ``Status 2`` reports the (non-existent)
second process, since only CLI 1 exists.
"""

from cli_util import run_cli_rc, skip_if_cmd_missing

STATUS_SHA1 = "065742381ef0308f2d574835d74aa217dbe30735"


def cli_status_list_test(vrun):
    """``Status`` lists the running CLI processes."""
    skip_if_cmd_missing(vrun, "Status", STATUS_SHA1)
    stdout, stderr = run_cli_rc(vrun, "Status")
    # the process Status runs in is CLI 1 and names the loaded command
    assert stdout == ["Process  1: Loaded as command: Status"]
    assert stderr == []


def cli_status_missing_proc_test(vrun):
    """``Status 2`` reports that process 2 does not exist."""
    skip_if_cmd_missing(vrun, "Status", STATUS_SHA1)
    stdout, stderr = run_cli_rc(vrun, "Status", "2", expect_rc=20)
    assert stdout == ["Process 2 does not exist"]
    assert stderr == []
