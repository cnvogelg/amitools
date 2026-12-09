"""Drive the original AmigaOS 3.2.3 ``Shell-Seg`` as a stateful CLI session.

The per-command modules run one program per ``vamos`` process.  This module
instead runs the real AmigaOS shell (``Shell-Seg-47.48`` from ``test/shell-seg``)
through vamos' ``shell`` mode (``-x --shell-bin seg:...``) and feeds it a script
on stdin.  That exercises ``RunCommand``, the command search path and several
``test/cli`` commands inside one session, including the shell's own prompt and
error handling.

Two copyrighted fixtures are needed: the shell seg (``seg:``) and the commands
(``cli:``).  A hostfs file is only executable by AmigaDOS when its host mode has
the execute bit set, so the commands used below are marked executable
(``extract-cli.py`` does the same for the whole drawer).  The tests skip cleanly
when either fixture is absent.
"""

import os
import re
import stat

import pytest

from cli_util import (
    CLI_PATH,
    CLI_PATH_ARG,
    CLI_TIMEOUT,
    add_cli_volume,
    ensure_cmd_executable,
    make_work_tree,
)

SHELL_SEG_DIR = "shell-seg"
SHELL_SEG_VOL = "seg"
SHELL_SEG_VOL_ARG = "-V{}:{}".format(SHELL_SEG_VOL, SHELL_SEG_DIR)
SHELL_SEG_NAME = "Shell-Seg-47.48"
SHELL_SEG_SHA1 = "2be0093a67cacf6efec1258d5bd91db4ee7f1f6f"
SHELL_SEG = "{}:{}".format(SHELL_SEG_VOL, SHELL_SEG_NAME)

# the return code the shell reports for its own "endcli" handling; the same
# value is asserted by shell_seg.py for this seg
ENDCLI_RETCODE = 132

# the shell prints the process number and current directory before each prompt
PROMPT = "\x0f0.SYS:> "
WORK_PROMPT = "\x0f0.work:> "
PROMPT_ENDING = PROMPT + "PROCESS 0 ENDING"

_LIST_HEADER = re.compile(
    re.escape(PROMPT) + r'Directory "work:" on \w+ \d{2}-\w{3}-\d{2}'
)
_LIST_SUMMARY = re.compile(
    r"\d+ files? - \d+ bytes - (?:\d+ director(?:y|ies) - )?\d+ blocks used"
)


def _add_shell_seg_volume(vrun):
    """expose ``test/shell-seg`` as the ``seg:`` volume (at most once)"""
    if SHELL_SEG_VOL_ARG not in vrun.vamos_args:
        vrun.add_volume_or_skip(SHELL_SEG_VOL, SHELL_SEG_DIR)


def _run_shell(
    vrun, work_dir, script, *commands, shell_from=None, shell_exit=False, cmd_line=None
):
    """run one shell session and return ``(rc, stdout, stderr)``.

    ``commands`` are the ``cli:C`` programs the script runs; they are marked
    executable so the shell's ``LoadSeg`` check passes.  ``shell_from`` names
    the startup file the shell reads before the stdin script; ``shell_exit``
    makes the shell exit once that file is exhausted.  ``cmd_line`` is a list
    of positional arguments passed to vamos; they form the command line the
    shell runs before the stdin script.
    """
    add_cli_volume(vrun)
    _add_shell_seg_volume(vrun)
    vrun.skip_if_prog_not_available(
        os.path.join(SHELL_SEG_DIR, SHELL_SEG_NAME), SHELL_SEG_SHA1
    )
    for name in commands:
        ensure_cmd_executable(name)
    vargs = [
        "-x",
        "--shell-bin",
        SHELL_SEG,
        CLI_PATH_ARG,
        CLI_PATH,
        "-Vwork:" + str(work_dir),
    ]
    if shell_from is not None:
        vargs += ["--shell-from", shell_from]
    if shell_exit:
        vargs += ["--shell-exit"]
    if cmd_line is None:
        cmd_line = []
    return vrun.run_prog(*cmd_line, vargs=vargs, stdin=script, timeout=CLI_TIMEOUT)


def cli_shell_copy_type_test(vrun, tmp_path):
    """A session copies a file and then types the copy back."""
    make_work_tree(tmp_path)
    retcode, stdout, stderr = _run_shell(
        vrun,
        tmp_path,
        "copy work:in.txt work:out.txt\ntype work:out.txt\nendcli\n",
        "Copy",
        "Type",
    )
    # "copy" is silent, so its prompt is followed directly by the next prompt
    assert stdout == [PROMPT + PROMPT + "hello", "world", PROMPT_ENDING]
    assert stderr == []
    assert retcode == ENDCLI_RETCODE
    assert (tmp_path / "out.txt").read_text() == "hello\nworld\n"


def cli_shell_execute_test(vrun, tmp_path):
    """``execute`` runs a script file inside the current session."""
    make_work_tree(tmp_path)
    (tmp_path / "script.txt").write_text("type work:in.txt\n")
    retcode, stdout, stderr = _run_shell(
        vrun, tmp_path, "execute work:script.txt\nendcli\n", "Type"
    )
    # the script's output follows the first prompt, then the next prompt
    assert stdout == [PROMPT + "hello", "world", PROMPT_ENDING]
    assert stderr == []
    assert retcode == ENDCLI_RETCODE


def cli_shell_script_test(vrun, tmp_path):
    """A script file with the ``s`` bit runs when named directly.

    AmigaDOS treats a file whose ``s`` (script) protection bit is set as a
    script; the shell runs it through ``Execute``.  The host sticky bit maps to
    the Amiga ``s`` bit on hostfs.
    """
    make_work_tree(tmp_path)
    script = tmp_path / "script"
    script.write_text("type work:in.txt\n")
    os.chmod(script, os.stat(script).st_mode | stat.S_ISVTX)
    retcode, stdout, stderr = _run_shell(
        vrun, tmp_path, "work:script\nendcli\n", "Type"
    )
    assert stdout == [PROMPT + "hello", "world", PROMPT_ENDING]
    assert stderr == []
    assert retcode == ENDCLI_RETCODE


def cli_shell_shell_from_test(vrun, tmp_path):
    """``--shell-from`` reads commands from a file before the interactive shell.

    The shell runs the startup file's command and then continues with the
    stdin script, so ``endcli`` still ends the session.
    """
    make_work_tree(tmp_path)
    (tmp_path / "startup.txt").write_text("type work:in.txt\n")
    retcode, stdout, stderr = _run_shell(
        vrun,
        tmp_path,
        "endcli\n",
        "Type",
        shell_from="work:startup.txt",
    )
    # the shell reads the startup file without a prompt, then continues with
    # stdin: the prompt precedes the endcli output
    assert stdout == ["hello", "world", PROMPT_ENDING]
    assert stderr == []
    assert retcode == ENDCLI_RETCODE


def cli_shell_shell_from_host_path_test(vrun, tmp_path):
    """``--shell-from`` accepts a host path and maps it to an Amiga path."""
    make_work_tree(tmp_path)
    startup = tmp_path / "startup.txt"
    startup.write_text("type work:in.txt\n")
    retcode, stdout, stderr = _run_shell(
        vrun,
        tmp_path,
        "endcli\n",
        "Type",
        shell_from=str(startup),
    )
    assert stdout == ["hello", "world", PROMPT_ENDING]
    assert stderr == []
    assert retcode == ENDCLI_RETCODE


def cli_shell_shell_exit_test(vrun, tmp_path):
    """``--shell-exit`` ends the session after ``--shell-from``, ignoring stdin.

    The stdin script would report an unknown command; with ``--shell-exit`` the
    shell has already exited after the startup file, so it is never read.  The
    startup file is also the standard input, so the shell stays in its
    interactive prompt loop while reading it.
    """
    make_work_tree(tmp_path)
    (tmp_path / "startup.txt").write_text("type work:in.txt\n")
    retcode, stdout, stderr = _run_shell(
        vrun,
        tmp_path,
        "nosuchcmd\n",
        "Type",
        shell_from="work:startup.txt",
        shell_exit=True,
    )
    assert stdout == [PROMPT + "hello", "world", PROMPT_ENDING]
    assert stderr == []
    assert retcode == ENDCLI_RETCODE


def cli_shell_cmd_line_test(vrun, tmp_path):
    """Positional arguments form a command line the shell runs first.

    The command line is read before the interactive shell, so ``endcli`` from
    stdin still ends the session.
    """
    make_work_tree(tmp_path)
    retcode, stdout, stderr = _run_shell(
        vrun, tmp_path, "endcli\n", "Type", cmd_line=["type", "work:a.txt"]
    )
    assert stdout == [PROMPT + "banana", "apple", "cherry", PROMPT_ENDING]
    assert stderr == []
    assert retcode == ENDCLI_RETCODE


def cli_shell_cmd_line_shell_from_test(vrun, tmp_path):
    """The command line is read after the ``--shell-from`` startup file."""
    make_work_tree(tmp_path)
    (tmp_path / "startup.txt").write_text("type work:in.txt\n")
    retcode, stdout, stderr = _run_shell(
        vrun,
        tmp_path,
        "endcli\n",
        "Type",
        shell_from="work:startup.txt",
        cmd_line=["type", "work:a.txt"],
    )
    # both the startup file and the command line are script input (no prompt);
    # the prompt only appears for the interactive stdin afterwards
    assert stdout == [
        "hello",
        "world",
        "banana",
        "apple",
        "cherry",
        PROMPT_ENDING,
    ]
    assert stderr == []
    assert retcode == ENDCLI_RETCODE


def cli_shell_cmd_line_shell_exit_test(vrun, tmp_path):
    """``--shell-exit`` leaves the shell after the command line has run.

    The stdin script would report an unknown command; the shell has already
    exited after the command line, so it is never read.
    """
    make_work_tree(tmp_path)
    retcode, stdout, stderr = _run_shell(
        vrun,
        tmp_path,
        "nosuchcmd\n",
        "Type",
        shell_exit=True,
        cmd_line=["type", "work:a.txt"],
    )
    assert stdout == [PROMPT + "banana", "apple", "cherry", PROMPT_ENDING]
    assert stderr == []
    assert retcode == ENDCLI_RETCODE


def cli_shell_cmd_line_shell_from_exit_test(vrun, tmp_path):
    """``--shell-exit`` runs the startup file and then the command line."""
    make_work_tree(tmp_path)
    (tmp_path / "startup.txt").write_text("type work:in.txt\n")
    retcode, stdout, stderr = _run_shell(
        vrun,
        tmp_path,
        "nosuchcmd\n",
        "Type",
        shell_from="work:startup.txt",
        shell_exit=True,
        cmd_line=["type", "work:a.txt"],
    )
    # the startup file is also the standard input, so the shell prompts before
    # each of its commands (the file's line and the appended command line)
    assert stdout == [
        PROMPT + "hello",
        "world",
        PROMPT + "banana",
        "apple",
        "cherry",
        PROMPT_ENDING,
    ]
    assert stderr == []
    assert retcode == ENDCLI_RETCODE


def cli_shell_cmd_line_raw_test(vrun, tmp_path):
    """``-R`` parses the single positional as an Amiga command line."""
    make_work_tree(tmp_path)
    retcode, stdout, stderr = _run_shell(
        vrun, tmp_path, "endcli\n", "Type", cmd_line=["-R", "type work:a.txt"]
    )
    assert stdout == [PROMPT + "banana", "apple", "cherry", PROMPT_ENDING]
    assert stderr == []
    assert retcode == ENDCLI_RETCODE


def cli_shell_run_test(vrun, tmp_path):
    """``run`` executes a command in a nested shell.

    ``Run`` hands a hand-crafted ``SYS_Input`` handle to ``System()``; the
    nested shell runs the command (here a silent ``copy``), so the only trace
    on the console is its own prompt before the outer prompt.
    """
    make_work_tree(tmp_path)
    retcode, stdout, stderr = _run_shell(
        vrun, tmp_path, "run copy work:in.txt work:out.txt\nendcli\n", "Copy"
    )
    assert stdout == [PROMPT + PROMPT_ENDING]
    assert stderr == []
    assert retcode == ENDCLI_RETCODE
    assert (tmp_path / "out.txt").read_text() == "hello\nworld\n"


def cli_shell_cd_test(vrun, tmp_path):
    """``cd`` changes the current directory and the prompt, and relative
    paths are then resolved against it."""
    make_work_tree(tmp_path)
    retcode, stdout, stderr = _run_shell(
        vrun, tmp_path, "cd work:\ntype in.txt\nendcli\n", "Type"
    )
    assert stdout == [
        PROMPT + WORK_PROMPT + "hello",
        "world",
        WORK_PROMPT + "PROCESS 0 ENDING",
    ]
    assert stderr == []
    assert retcode == ENDCLI_RETCODE


def cli_shell_list_test(vrun, tmp_path):
    """A session runs the ``List`` command on the scratch volume."""
    make_work_tree(tmp_path)
    retcode, stdout, stderr = _run_shell(vrun, tmp_path, "list work:\nendcli\n", "List")
    assert _LIST_HEADER.fullmatch(stdout[0]), stdout[0]
    assert any(line.startswith("in.txt ") for line in stdout)
    assert _LIST_SUMMARY.fullmatch(stdout[-2]), stdout[-2]
    assert stdout[-1] == PROMPT_ENDING
    assert stderr == []
    assert retcode == ENDCLI_RETCODE


def cli_shell_unknown_command_test(vrun, tmp_path):
    """An unknown command is reported by the shell and the session continues."""
    retcode, stdout, stderr = _run_shell(vrun, tmp_path, "nosuchcmd\nendcli\n")
    assert stdout == [PROMPT + "nosuchcmd: Unknown command", PROMPT_ENDING]
    assert stderr == []
    assert retcode == ENDCLI_RETCODE


def cli_shell_method_test(vrun, vamos, tmp_path):
    """``DoShellMethodTagList()`` runs the shell's V47 interface hook.

    ``dos_shellmethod`` is executed by the real OS 3.2 shell, which installs
    ``cle_Hook`` into its CLI.  The program asks the shell for its supported
    methods and then adds to, reads back and erases the command history
    through the hook.
    """
    # the program includes <dos/shell.h>; only the gcc NDK ships it here
    if vamos.flavor != "gcc":
        pytest.skip("the shell-method test program needs the NDK 3.2 dos/shell.h")
    vamos.make_prog("dos_shellmethod")
    prog = vamos.get_prog_bin_name("dos_shellmethod")
    retcode, stdout, stderr = _run_shell(vrun, tmp_path, prog + "\nendcli\n")
    # the shell's method list is fixed for this seg; the history starts empty
    # (it is cleared first), holds the two added lines and is empty again
    assert stdout == [
        PROMPT + "methods: GETH CLRH ADDH GETS LIST",
        "clear: yes",
        "add-one: yes",
        "add-two: yes",
        "count: 2",
        "has-one: yes",
        "has-two: yes",
        "clear-again: yes",
        "count-again: 0",
        PROMPT_ENDING,
    ]
    assert stderr == []
    assert retcode == ENDCLI_RETCODE
