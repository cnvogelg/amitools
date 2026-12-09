"""Run original AmigaOS shells under ``vamos -x``.

The shells come from ``test/shell-seg``, one seg per shell version (see its
README).  ``shell_seg_variant_endcli_test`` runs each of them through the
``shell`` mode (``-x --shell-bin seg:<name>``); the AmigaOS 3.1.4 seg
(``Shell-Seg-46.10``) additionally drives the ``RunCommand``/``run`` argument
passing tests below.

The binaries are copyrighted AmigaOS files extracted locally with
``test/shell-seg/extract-shell-seg.py``, so every test skips when its seg is
missing.
"""

import os
import shutil
import stat
import subprocess

import pytest

from amitools.vamos.cmdcore.version import get_amitools_version

from bcpl_cmds import BCPL_DIR, ECHO_SHA1, ENDCLI_SHA1

SHELL_SEG_DIR = "shell-seg"
SHELL_SEG_VOL = "seg"
SHELL_SEG_VOL_ARG = "-V{}:{}".format(SHELL_SEG_VOL, SHELL_SEG_DIR)

# the AmigaOS 3.1.4 shell: a C shell that also exercises RunCommand()/run
# argument passing (see the tests below).  Its SHA-1 pins the fixture.
SHELL_SEG_46_10 = "Shell-Seg-46.10"
SHELL_SEG_46_10_SHA1 = "8609de3b11da6b5d40d375a8d383fa2513316b28"
SHELL_SEG_46_10_BIN = "{}:{}".format(SHELL_SEG_VOL, SHELL_SEG_46_10)

PROMPT = "\x0f0.SYS:> "
PROMPT_ENDING = PROMPT + "PROCESS 0 ENDING"

# the 1.3 shell is a BCPL program and has no built-in EndCLI: it runs the BCPL
# C:EndCLI command, which ends it by setting cli_Background.  The shell then
# leaves its prompt loop and prints its own BCPL wording for an interactive
# CLI (the trailing NUL is part of the BCPL prompt output).
SHELL_SEG_1_3_ENDING = "\x0f0.SYS:> \x00CLI process 0 ending"

# the return code the shell reports for its own "endcli" handling, per seg.
SHELL_SEG_ENDCLI_RETCODE = {
    # a genuine BCPL program (its first long-word is a BCPL GV init offset):
    # it runs through the BCPL call-in and, with the BCPL C:EndCLI command in
    # C:, leaves its prompt loop and ends through the BCPL Exit slot.
    "Shell-Seg-1.3": 128,
    # 37.69/39.13/40.2/45.7+ are C programs with a BCPL-compatible entry
    # stub at seg+8; the stub returns through A6 (the BCPL return address),
    # which ShellProcess now points at the machine exit trap.
    "Shell-Seg-37.69": 46,
    "Shell-Seg-39.13": 46,
    "Shell-Seg-40.2": 44,
    "Shell-Seg-45.7": 188,
    "Shell-Seg-46.10": 212,
    "Shell-Seg-47.47": 136,
    "Shell-Seg-47.48": 132,
}


def _add_shell_seg_volume(vrun):
    """expose test/shell-seg as the ``seg:`` volume (at most once)"""
    if SHELL_SEG_VOL_ARG not in vrun.vamos_args:
        vrun.add_volume_or_skip(SHELL_SEG_VOL, SHELL_SEG_DIR)


def check_shell_seg(vrun):
    """make the AmigaOS 3.1.4 shell available; skip when it is missing"""
    _add_shell_seg_volume(vrun)
    vrun.skip_if_prog_not_available(
        os.path.join(SHELL_SEG_DIR, SHELL_SEG_46_10), SHELL_SEG_46_10_SHA1
    )


def shell_seg_endcli_test(vrun):
    check_shell_seg(vrun)
    stdin = "endcli\n"
    retcode, stdout, stderr = vrun.run_prog(
        vargs=["-x", "--shell-bin", SHELL_SEG_46_10_BIN], stdin=stdin
    )
    assert stdout == ["\x0f0.SYS:> PROCESS 0 ENDING"]
    assert stderr == []
    assert retcode == 212


def shell_seg_proc_args_test(vrun, vamos):
    check_shell_seg(vrun)
    vamos.make_prog("proc_args")
    cmd_name = vamos.get_prog_bin_name("proc_args")
    stdin = cmd_name + "\nendcli\n"
    retcode, stdout, stderr = vrun.run_prog(
        vargs=["-x", "--shell-bin", SHELL_SEG_46_10_BIN], stdin=stdin
    )
    # RunCommand() sets pr_Arguments to the rest of the command line, so
    # GetArgStr() returns the shell's argument string.  vc mangles it (see
    # suite/proc_args.py).
    arg_str = "" if vamos.flavor == "vc" else "\\n"
    assert stdout == [
        '\x0f0.SYS:> a0:"' + arg_str + '"',
        'in:"\\n"',
        "\x0f0.SYS:> PROCESS 0 ENDING",
    ]
    assert stderr == []
    assert retcode == 212


def _make_script(path, text, script_bit=True):
    """write a shell script; ``script_bit`` adds the Amiga ``s`` bit.

    hostfs maps the host sticky bit to ``FIBF_SCRIPT``, so the shell treats the
    file as a script when it is run directly by name.
    """
    with open(path, "w") as f:
        f.write(text)
    mode = os.stat(path).st_mode | 0o600
    if script_bit:
        mode |= stat.S_ISVTX
    os.chmod(path, mode)


# every C shell can run scripts; 1.3 is BCPL and has no Execute handling
SHELL_SEG_SCRIPT_VARIANTS = [
    "Shell-Seg-37.69",
    "Shell-Seg-39.13",
    "Shell-Seg-40.2",
    "Shell-Seg-45.7",
    SHELL_SEG_46_10,
    "Shell-Seg-47.47",
    "Shell-Seg-47.48",
]


@pytest.mark.parametrize("name", SHELL_SEG_SCRIPT_VARIANTS)
def shell_seg_script_test(vrun, tmp_path, name):
    """each shell runs a script directly by name and via ``execute``.

    The 2.x-3.1.4 shells predate the built-in ``Execute`` that AmigaOS 3.2
    added, so running a script relies on the internal ``Execute`` command
    (``amitools/vamos/command/Execute.py``), which opens the script and points
    the shell's ``cli_CurrentInput`` at it.  ``direct`` carries the ``s``
    (script) protection bit, which is what makes the shell treat it as a script
    when it is named directly; ``explicit`` is run through ``execute``.  Both
    scripts run the internal ``vamos`` command, so no other fixture is needed.
    """
    _add_shell_seg_volume(vrun)
    vrun.skip_if_prog_not_available(os.path.join(SHELL_SEG_DIR, name))
    _make_script(tmp_path / "direct", "vamos version\n", script_bit=True)
    _make_script(tmp_path / "explicit", "vamos version\n", script_bit=False)
    retcode, stdout, stderr = _run_shell_seg(
        vrun,
        name,
        "work:direct\nexecute work:explicit\nendcli\n",
        extra_args=["-Vwork:" + str(tmp_path)],
    )
    # each script runs without a prompt of its own; the shell prompts before
    # the direct name and before "execute", then for its final endcli
    assert stdout == [
        PROMPT + get_amitools_version(),
        PROMPT + get_amitools_version(),
        PROMPT_ENDING,
    ]
    assert stderr == []
    assert retcode == SHELL_SEG_ENDCLI_RETCODE[name]


def shell_seg_run_proc_args_test(vrun, vamos):
    check_shell_seg(vrun)
    vamos.make_prog("proc_args")
    cmd_name = vamos.get_prog_bin_name("proc_args")
    stdin = "run " + cmd_name + "\nendcli\n"
    retcode, stdout, stderr = vrun.run_prog(
        vargs=["-x", "--shell-bin", SHELL_SEG_46_10_BIN], stdin=stdin
    )
    # Run starts a nested shell that executes the command (the fake SYS_Input
    # handle carries the command line), so proc_args prints its argument
    # string.  The nested shell prints its prompt before that and the outer
    # shell prints its final prompt afterwards.
    arg_str = "" if vamos.flavor == "vc" else "\\n"
    assert stdout == [
        '\x0f0.SYS:> a0:"' + arg_str + '"',
        'in:"endcli\\n"',
        "\x0f0.SYS:> PROCESS 0 ENDING",
    ]
    assert stderr == []
    assert retcode == 212


# ----- the seg variants collected in test/shell-seg -----


def _run_shell_seg(vrun, name, stdin, extra_args=()):
    _add_shell_seg_volume(vrun)
    vrun.skip_if_prog_not_available(os.path.join(SHELL_SEG_DIR, name))
    seg = "{}:{}".format(SHELL_SEG_VOL, name)
    # the shell is named by --shell-bin so the run goes through ShellProcess,
    # not the binary path; no positional command line is given
    return vrun.run_prog(
        vargs=list(extra_args) + ["-x", "--shell-bin", seg], stdin=stdin
    )


def _make_c_dir(tmp_path, src, name):
    """expose a copied BCPL command as ``C:<name>`` (with the execute bit)."""
    c_dir = tmp_path / "c"
    c_dir.mkdir(exist_ok=True)
    cmd = c_dir / name
    shutil.copy(src, cmd)
    os.chmod(cmd, 0o755)
    return c_dir


def _run_shell_seg_bounded(vrun, name, stdin, timeout, extra_args=()):
    """run a shell seg in a subprocess for at most ``timeout`` seconds.

    An in-process run cannot be interrupted, and the 1.3 BCPL shell loops
    forever at end-of-input (it has no built-in EndCLI), so its test must not
    go through ``vrun.run_prog``.  This launches vamos directly and returns
    whatever the shell printed before the timeout killed it.
    """
    _add_shell_seg_volume(vrun)
    vrun.skip_if_prog_not_available(os.path.join(SHELL_SEG_DIR, name))
    seg = "{}:{}".format(SHELL_SEG_VOL, name)
    args = (
        [vrun.vamos_bin]
        + list(vrun.vamos_args)
        + list(extra_args)
        + ["--no-ts", "-x", "--shell-bin", seg]
    )
    proc = subprocess.Popen(
        args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    try:
        stdout, stderr = proc.communicate(stdin.encode("latin-1"), timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        proc.kill()
        proc.communicate()
        stdout, stderr = exc.output, exc.stderr
    return stdout.decode("latin-1"), (stderr or b"").decode("latin-1")


def shell_seg_1_3_bcpl_command_test(vrun, tmp_path):
    """the 1.3 BCPL shell runs a BCPL ``C:`` command.

    ``echo hello`` is looked up in ``C:``, loaded and run through the shell's
    ``runCommand`` (``GV[121]``), which enters the command via the BCPL
    call-in instead of the C ``D0/A0`` convention.  The shell itself has no
    built-in EndCLI (that is the separate ``C:EndCLI`` command, see
    ``shell_seg_variant_endcli_test``), so this run is bounded: once the
    command has produced its output the shell loops at end-of-input and is
    killed.
    """
    _add_shell_seg_volume(vrun)
    vrun.skip_if_prog_not_available(os.path.join(SHELL_SEG_DIR, "Shell-Seg-1.3"))
    vrun.skip_if_prog_not_available(os.path.join(BCPL_DIR, "Echo-1.3"), ECHO_SHA1)
    # the shell looks commands up in C:; expose the BCPL command there (with
    # the execute bit set so the shell does not reject it)
    c_dir = tmp_path / "c"
    c_dir.mkdir()
    cmd = c_dir / "Echo"
    shutil.copy(os.path.join(BCPL_DIR, "Echo-1.3"), cmd)
    os.chmod(cmd, 0o755)
    stdout, stderr = _run_shell_seg_bounded(
        vrun,
        "Shell-Seg-1.3",
        "echo hello\n",
        timeout=5,
        extra_args=["-Vc:" + str(c_dir)],
    )
    assert "\x0f0.SYS:> " in stdout
    assert "hello\n" in stdout
    assert stderr == ""


@pytest.mark.parametrize("name", sorted(SHELL_SEG_ENDCLI_RETCODE))
def shell_seg_variant_endcli_test(vrun, tmp_path, name):
    if name == "Shell-Seg-1.3":
        # the 1.3 shell is a BCPL program with no built-in EndCLI: give it the
        # BCPL C:EndCLI command, which ends the shell by setting
        # cli_Background through the Global Vector.
        vrun.skip_if_prog_not_available(
            os.path.join(BCPL_DIR, "EndCLI-1.3"), ENDCLI_SHA1
        )
        c_dir = _make_c_dir(tmp_path, os.path.join(BCPL_DIR, "EndCLI-1.3"), "EndCLI")
        retcode, stdout, stderr = _run_shell_seg(
            vrun, name, "endcli\n", extra_args=["-Vc:" + str(c_dir)]
        )
        assert stdout == [SHELL_SEG_1_3_ENDING]
        assert stderr == []
        assert retcode == SHELL_SEG_ENDCLI_RETCODE[name]
        return
    retcode, stdout, stderr = _run_shell_seg(vrun, name, "endcli\n")
    assert stdout == [PROMPT_ENDING]
    assert stderr == []
    assert retcode == SHELL_SEG_ENDCLI_RETCODE[name]
