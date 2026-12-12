"""Run the original AmigaOS 3.2.3 ``Filenote`` command (see test/cli/README.md).

``Filenote <file> <note>`` sets a file's AmigaDOS comment and ``Filenote
<file>`` (no note) clears it.  A host file system has no comment field, so the
``work:`` volume is mounted with ``?uaem``: the comment is kept in a
``<name>.uaem`` sidecar next to the file and ``List ... LFORMAT "%c"`` reads it
back.
"""

from cli_util import make_work_tree, run_cli_rc, skip_if_cmd_missing, work_vargs

FILENOTE_SHA1 = "43c8a7f8840539b44050a933280d2b56845a7812"
LIST_SHA1 = "bae8df6ae7ea1ed00965f10ba01289b061179452"


def _show_comment(vrun, tmp_path):
    """run ``List <file> LFORMAT "%c"`` and return its stdout lines"""
    skip_if_cmd_missing(vrun, "List", LIST_SHA1)
    return run_cli_rc(
        vrun,
        "List",
        "work:in.txt",
        "LFORMAT",
        "%c",
        vargs=work_vargs(tmp_path, uaem=True),
    )


def cli_filenote_set_test(vrun, tmp_path):
    """``Filenote <file> <note>`` sets a file's comment."""
    skip_if_cmd_missing(vrun, "Filenote", FILENOTE_SHA1)
    make_work_tree(tmp_path)
    stdout, stderr = run_cli_rc(
        vrun,
        "Filenote",
        "work:in.txt",
        "a note",
        vargs=work_vargs(tmp_path, uaem=True),
    )
    assert stdout == []
    assert stderr == []


def cli_filenote_missing_test(vrun, tmp_path):
    """A missing file is reported with the DOS error name."""
    skip_if_cmd_missing(vrun, "Filenote", FILENOTE_SHA1)
    make_work_tree(tmp_path)
    stdout, stderr = run_cli_rc(
        vrun,
        "Filenote",
        "work:missing.txt",
        "a note",
        expect_rc=20,
        vargs=work_vargs(tmp_path, uaem=True),
    )
    assert stdout == ["ERROR_OBJECT_NOT_FOUND"]
    assert stderr == []


def cli_filenote_roundtrip_test(vrun, tmp_path):
    """A note set by ``Filenote`` is readable back with ``List``."""
    skip_if_cmd_missing(vrun, "Filenote", FILENOTE_SHA1)
    make_work_tree(tmp_path)
    run_cli_rc(
        vrun,
        "Filenote",
        "work:in.txt",
        "a note",
        vargs=work_vargs(tmp_path, uaem=True),
    )
    stdout, stderr = _show_comment(vrun, tmp_path)
    assert stdout == ["a note"]
    assert stderr == []


def cli_filenote_clear_test(vrun, tmp_path):
    """``Filenote <file>`` with no note clears the comment."""
    skip_if_cmd_missing(vrun, "Filenote", FILENOTE_SHA1)
    make_work_tree(tmp_path)
    run_cli_rc(
        vrun,
        "Filenote",
        "work:in.txt",
        "a note",
        vargs=work_vargs(tmp_path, uaem=True),
    )
    run_cli_rc(vrun, "Filenote", "work:in.txt", vargs=work_vargs(tmp_path, uaem=True))
    stdout, stderr = _show_comment(vrun, tmp_path)
    assert stdout == [""]
    assert stderr == []
