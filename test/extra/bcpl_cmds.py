"""Run the original AmigaOS 1.3 BCPL ``C:`` commands in ``proc`` mode.

``c/Echo`` and ``c/Type`` are two-segment BCPL programs: segment 0 is the
shared BCPL runtime, segment 1 installs ``GV[1]`` (the ``START`` function).
They are driven like any other command::

    vamos -c test.vamosrc -Vbcpl:bcpl -- bcpl:Echo-1.3 hello

The binaries are copyrighted AmigaOS files extracted locally (see
``test/bcpl/README.md``), so every test skips when its command is missing.

The return code of a BCPL program is whatever ``START`` left in ``D1``, or the
code it passes to the BCPL ``Exit``/``remProcess`` slot; either way vamos ends
the run through the machine exit trap.  These tests assert the console output
rather than the process return code.
"""

import os

BCPL_DIR = "bcpl"
BCPL_VOL = "bcpl"
BCPL_VOL_ARG = "-V{}:{}".format(BCPL_VOL, BCPL_DIR)

ECHO_SHA1 = "b43fc80f2fb23af7c3ee14c8e1b5eecfc3c587ee"
TYPE_SHA1 = "afb53409c675bac58048e8e76d403d61e91c1fc9"
ENDCLI_SHA1 = "24a5167194970a0188c00b234a12d2fba4308478"


def _add_bcpl_volume(vrun):
    """expose ``test/bcpl`` as the ``bcpl:`` volume (at most once)."""
    if BCPL_VOL_ARG not in vrun.vamos_args:
        vrun.add_volume_or_skip(BCPL_VOL, BCPL_DIR)


def _skip_if_missing(vrun, name, sha1=None):
    _add_bcpl_volume(vrun)
    vrun.skip_if_prog_not_available(os.path.join(BCPL_DIR, name), sha1)


def _run_bcpl(vrun, name, *args, vargs=()):
    """run ``bcpl:<name>`` with ``args`` and return ``(rc, stdout, stderr)``."""
    _add_bcpl_volume(vrun)
    prog = "{}:{}".format(BCPL_VOL, name)
    # the trailing "--" keeps the command's own arguments out of vamos' parser
    return vrun.run_prog(prog, *args, vargs=list(vargs) + ["--"])


def _run_echo(vrun, *args):
    _skip_if_missing(vrun, "Echo-1.3", ECHO_SHA1)
    return _run_bcpl(vrun, "Echo-1.3", *args)


def bcpl_echo_arg_test(vrun):
    """``Echo hello`` prints its single positional argument."""
    rc, stdout, stderr = _run_echo(vrun, "hello")
    assert stdout == ["hello"]
    assert stderr == []


def bcpl_echo_quoted_test(vrun):
    """a quoted argument is one positional value (``Echo "hello world"``)."""
    rc, stdout, stderr = _run_echo(vrun, "hello world")
    assert stdout == ["hello world"]
    assert stderr == []


def bcpl_echo_too_many_test(vrun):
    """two positional tokens overflow the single positional field."""
    rc, stdout, stderr = _run_echo(vrun, "hello", "world")
    assert stdout == ["Invalid argument to ECHO"]
    assert stderr == []


def bcpl_echo_keywords_test(vrun):
    """``FIRST``/``LEN`` select a substring of the positional argument."""
    rc, stdout, stderr = _run_echo(vrun, "hello world", "FIRST=7", "LEN=5")
    assert stdout == ["world"]
    assert stderr == []


def bcpl_echo_noline_test(vrun):
    """``NOLINE`` suppresses the trailing newline (still one output line)."""
    rc, stdout, stderr = _run_echo(vrun, "hello", "NOLINE")
    assert stdout == ["hello"]
    assert stderr == []


def bcpl_type_file_test(vrun, tmp_path):
    """``Type <file>`` copies the file to the current output."""
    _skip_if_missing(vrun, "Type-1.3", TYPE_SHA1)
    (tmp_path / "in.txt").write_text("hello\nworld\n")
    rc, stdout, stderr = _run_bcpl(
        vrun, "Type-1.3", "work:in.txt", vargs=["-Vwork:" + str(tmp_path)]
    )
    assert stdout == ["hello", "world"]
    assert stderr == []


def bcpl_type_missing_test(vrun, tmp_path):
    """a missing file is reported on the output stream."""
    _skip_if_missing(vrun, "Type-1.3", TYPE_SHA1)
    rc, stdout, stderr = _run_bcpl(
        vrun, "Type-1.3", "work:nope.txt", vargs=["-Vwork:" + str(tmp_path)]
    )
    assert stdout == ["Can't open work:nope.txt"]
    assert stderr == []
