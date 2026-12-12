"""Run the original AmigaOS 3.2.3 ``Break`` command (see test/cli/README.md).

``Break <process>`` sends a break signal to a CLI process.  A command run under
vamos is itself a CLI (number 1), so ``Break 1`` reaches the process it runs in;
a number that is not in the table exercises the command's error path.  Breaking
a *different* real task needs a shell session (see the optional ``cli_shell.py``).
"""

from cli_util import run_cli_rc, skip_if_cmd_missing

BREAK_SHA1 = "04c35975cbf7a0790a90bd7d7927c2cdbdb8d233"


def cli_break_current_proc_test(vrun):
    """``Break 1`` breaks the current process (it is CLI 1)."""
    skip_if_cmd_missing(vrun, "Break", BREAK_SHA1)
    stdout, stderr = run_cli_rc(vrun, "Break", "1")
    assert stdout == []
    assert stderr == []


def cli_break_missing_proc_test(vrun):
    """``Break 2`` reports that process 2 does not exist."""
    skip_if_cmd_missing(vrun, "Break", BREAK_SHA1)
    stdout, stderr = run_cli_rc(vrun, "Break", "2", expect_rc=20)
    assert stdout == ["Process 2 does not exist", "ERROR_OBJECT_NOT_FOUND"]
    assert stderr == []


def cli_break_missing_name_test(vrun):
    """``Break NAME=foo`` reports that task ``foo`` does not exist."""
    skip_if_cmd_missing(vrun, "Break", BREAK_SHA1)
    stdout, stderr = run_cli_rc(vrun, "Break", "NAME=foo", expect_rc=20)
    assert stdout == ["Process foo does not exist", "ERROR_OBJECT_NOT_FOUND"]
    assert stderr == []
