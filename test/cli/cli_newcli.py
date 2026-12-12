"""Drive the original ``NewCLI`` command (AmigaOS 3.2 ``System/CLI``).

``NewCLI`` opens a *new* shell process.  It opens the ``FROM`` file (or
``S:Shell-Startup``) and calls

    SystemTagList(NULL, SYS_UserShell, SYS_Asynch,
                  SYS_CmdStream=<command file>, SYS_InName="CON:...")

vamos turns that into a fresh ``ShellProcess``
(``lib/dos/Cli.py:_run_user_shell``) that reads the command file as its
current input.  These tests exercise the ``SYS_UserShell`` / ``SYS_CmdStream``
/ ``SYS_Asynch`` path end to end with the original binary.

The command is the copyrighted ``System/CLI`` (cli 47.2); ``extract-cli.py``
stores it as ``cli:C/NewCLI``.  Both the command and the shell seg are
copyrighted and never committed, so each test skips cleanly when a fixture is
absent.  ``System/CLI`` has no command-line ``FROM`` parser (it reads ``FROM``
only from its Workbench icon), so run from the shell it always uses
``S:Shell-Startup`` as the command file -- which is exactly the
``SYS_CmdStream`` path we want to cover.
"""

import os

from cli_util import (
    CLI_PATH,
    CLI_PATH_ARG,
    CLI_TIMEOUT,
    add_cli_volume,
    ensure_cmd_executable,
    skip_if_cmd_missing,
)

from amitools.vamos.cmdcore.version import get_amitools_version

SHELL_SEG_DIR = "shell-seg"
SHELL_SEG_VOL = "seg"
SHELL_SEG_VOL_ARG = "-V{}:{}".format(SHELL_SEG_VOL, SHELL_SEG_DIR)
SHELL_SEG_NAME = "Shell-Seg-47.48"
SHELL_SEG_SHA1 = "2be0093a67cacf6efec1258d5bd91db4ee7f1f6f"
SHELL_SEG = "{}:{}".format(SHELL_SEG_VOL, SHELL_SEG_NAME)

# the return code the 47.48 shell reports for its own "endcli" handling
# (see shell_seg.py / cli_shell.py)
ENDCLI_RETCODE = 132

PROMPT = "\x0f1.SYS:> "
PROMPT_ENDING = PROMPT + "PROCESS 1 ENDING"


def _add_shell_seg_volume(vrun):
    """expose ``test/shell-seg`` as the ``seg:`` volume (at most once)"""
    if SHELL_SEG_VOL_ARG not in vrun.vamos_args:
        vrun.add_volume_or_skip(SHELL_SEG_VOL, SHELL_SEG_DIR)


def _run_newcli(vrun, stdin, extra_args=()):
    """run the shell and let it invoke ``cli:C/NewCLI`` from ``stdin``"""
    skip_if_cmd_missing(vrun, "NewCLI")
    _add_shell_seg_volume(vrun)
    vrun.skip_if_prog_not_available(
        os.path.join(SHELL_SEG_DIR, SHELL_SEG_NAME), SHELL_SEG_SHA1
    )
    ensure_cmd_executable("NewCLI")
    add_cli_volume(vrun)
    vargs = [
        "-x",
        "--shell-bin",
        SHELL_SEG,
        CLI_PATH_ARG,
        CLI_PATH,
    ] + list(extra_args)
    return vrun.run_prog(vargs=vargs, stdin=stdin, timeout=CLI_TIMEOUT)


def cli_newcli_startup_test(vrun, tmp_path):
    """``NewCLI`` opens an async shell that runs ``S:Shell-Startup``.

    ``System/CLI`` falls back to ``S:Shell-Startup`` and passes that file as
    ``SYS_CmdStream``; the new shell reads it and runs ``vamos version`` before
    it exits.  Both shells then print their ending.
    """
    s_dir = tmp_path / "s"
    s_dir.mkdir()
    (s_dir / "Shell-Startup").write_text("vamos version\n")
    retcode, stdout, stderr = _run_newcli(
        vrun,
        "cli:C/NewCLI\nendcli\n",
        extra_args=["-Vs:" + str(s_dir)],
    )
    # the new shell ran the startup file: the version appears on the console
    assert get_amitools_version() in stdout
    # the outer shell (CLI 1) and the new shell (CLI 2) both end
    assert any(line.endswith(PROMPT_ENDING) for line in stdout)
    assert any(line.endswith("\x0f2.SYS:> PROCESS 2 ENDING") for line in stdout)
    assert stderr == []
    assert retcode == ENDCLI_RETCODE


def cli_newcli_nil_test(vrun):
    """without ``S:Shell-Startup`` ``NewCLI`` reads ``NIL:`` and exits.

    ``System/CLI`` opens ``NIL:`` when the startup file is missing and passes
    it as ``SYS_CmdStream``; the new shell hits end-of-input at once, so it
    produces no command output.
    """
    retcode, stdout, stderr = _run_newcli(vrun, "cli:C/NewCLI\nendcli\n")
    assert get_amitools_version() not in stdout
    # the outer shell (CLI 1) and the new shell (CLI 2) both end
    assert any(line.endswith(PROMPT_ENDING) for line in stdout)
    assert any(line.endswith("\x0f2.SYS:> PROCESS 2 ENDING") for line in stdout)
    assert stderr == []
    assert retcode == ENDCLI_RETCODE
