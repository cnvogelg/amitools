"""Run the original AmigaOS ARexx environment (rexxsyslib + RexxMast + RX).

The ARexx binaries are copyrighted AmigaOS files and are never committed; the
tests skip unless the fixtures were extracted into ``test/apps/arexx`` (see
``test/apps/arexx/README.md``).
"""

import os

AREX_DIR = "apps/arexx"
AREX_VOL = "arexx"
AREX_VOL_ARG = "-V{}:{}".format(AREX_VOL, AREX_DIR)

REXXSYSLIB_SHA1 = "54982a5e9919097050c3fe56cb319e20763e6326"
REXXMAST_SHA1 = "c5ff779e18ea2d15275f62ccab5746b2d66d2d5d"
RX_SHA1 = "cb62bb549d954f889b46faf00e8655975eea3a89"

# The ARexx runtime: the library via LIBS:, the REXX: assign points at S:, and
# the Rexxc commands are on the command path.
AREX_ARGS = [
    "-alibs:arexx:Libs",
    "-a",
    "REXX:arexx:S",
    "-p",
    "arexx:System,arexx:Rexxc",
]

# rexxsyslib prints its banner during init. The console handler emits UTF-8, so
# the (c) sign shows up as its two UTF-8 bytes when stdout is read as latin-1.
COPYRIGHT = "Copyright \u00a9 1987 by William S. Hawes".encode("utf-8").decode(
    "latin-1"
)
BANNER = [
    "ARexx Version 1.15",
    COPYRIGHT,
    "All Rights Reserved",
]

# The interactive shell (``-x``) that runs a command under test. The shell seg
# is a copyrighted AmigaOS file (see ``test/shell-seg/README.md``); the test
# skips when it was not extracted locally.
SHELL_SEG_DIR = "shell-seg"
SHELL_SEG_NAME = "Shell-Seg-47.48"
SHELL_SEG_SHA1 = "2be0093a67cacf6efec1258d5bd91db4ee7f1f6f"
SHELL_SEG_VOL = "seg"
SHELL_SEG_VOL_ARG = "-V{}:{}".format(SHELL_SEG_VOL, SHELL_SEG_DIR)
SHELL_SEG_BIN = "{}:{}".format(SHELL_SEG_VOL, SHELL_SEG_NAME)
# the stock shell's own endcli return code
SHELL_SEG_RETCODE = 132
PROMPT = "\x0f1.SYS:> "


def _check_arexx(vrun):
    # add_volume_or_skip appends to the shared vamos args; keep it idempotent
    if AREX_VOL_ARG not in vrun.vamos_args:
        vrun.add_volume_or_skip(AREX_VOL, AREX_DIR)
    vrun.skip_if_prog_not_available(
        os.path.join(AREX_DIR, "Libs", "rexxsyslib.library"), REXXSYSLIB_SHA1
    )
    vrun.skip_if_prog_not_available(
        os.path.join(AREX_DIR, "System", "RexxMast"), REXXMAST_SHA1
    )
    vrun.skip_if_prog_not_available(os.path.join(AREX_DIR, "Rexxc", "RX"), RX_SHA1)


def _check_shell(vrun):
    """make the stock shell available for ``-x``; skip when it is missing"""
    if SHELL_SEG_VOL_ARG not in vrun.vamos_args:
        vrun.add_volume_or_skip(SHELL_SEG_VOL, SHELL_SEG_DIR)
    vrun.skip_if_prog_not_available(
        os.path.join(SHELL_SEG_DIR, SHELL_SEG_NAME), SHELL_SEG_SHA1
    )


def _make_rexxc_executable():
    """set the execute bit on the Rexxc commands for a hostfs shell run.

    AmigaDOS only runs a hostfs file whose host mode has the execute bit set
    (the shell checks ``fib_Protection`` before ``LoadSeg``), so a shell
    ``RunCommand`` would refuse ``RX`` without it. The extractor does not set
    the bit, so enforce it here.
    """
    rexxc = os.path.join(AREX_DIR, "Rexxc")
    for name in os.listdir(rexxc):
        path = os.path.join(rexxc, name)
        mode = os.stat(path).st_mode
        if not mode & 0o111:
            os.chmod(path, mode | 0o111)


def arexx_rx_script_test(vrun):
    """RX finds/launches RexxMast and runs a REXX script to completion"""
    _check_arexx(vrun)
    retcode, stdout, stderr = vrun.run_prog(
        "arexx:Rexxc/RX",
        "SCRIPT=hello.rexx",
        vargs=list(AREX_ARGS),
    )
    assert stdout == BANNER + ["Hello from ARexx", "1+2= 3"]
    assert stderr == []
    assert retcode == 0


def arexx_rx_missing_script_test(vrun):
    """a script that cannot be found reports 'Program not found' (rc 5)"""
    _check_arexx(vrun)
    retcode, stdout, stderr = vrun.run_prog(
        "arexx:Rexxc/RX",
        "SCRIPT=does-not-exist.rexx",
        vargs=list(AREX_ARGS),
    )
    # RX reports the ARexx error code and the interpreter's error text on a
    # single line: "Command returned <rc>/<index>: <error text>"
    assert stdout[: len(BANNER)] == BANNER
    assert "Command returned 5/1: Program not found" in stdout
    assert retcode == 5


def arexx_rx_script_from_shell_test(vrun):
    """RX also runs from the interactive shell (``-x``).

    A command the shell starts with ``RunCommand()`` runs in the shell's own
    task, so when RX calls ``Execute()`` to launch RexxMast the launcher must
    not run in that same task: the RexxMast process has to be scheduled while
    RX waits, or the ``REXX`` port is not up yet and RX reports "ARexx server
    not active".
    """
    _check_arexx(vrun)
    _check_shell(vrun)
    _make_rexxc_executable()
    retcode, stdout, stderr = vrun.run_prog(
        vargs=list(AREX_ARGS) + ["-x", "--shell-bin", SHELL_SEG_BIN],
        stdin="RX SCRIPT=hello.rexx\nendcli\n",
    )
    assert stdout == (
        [PROMPT + BANNER[0]]
        + BANNER[1:]
        + ["Hello from ARexx", "1+2= 3", PROMPT + "PROCESS 1 ENDING"]
    )
    assert not any("ARexx server not active" in line for line in stdout)
    assert stderr == []
    assert retcode == SHELL_SEG_RETCODE
