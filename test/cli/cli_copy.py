"""Run the original AmigaOS 3.2.3 ``Copy`` command (see test/cli/README.md)."""

from cli_util import make_work_tree, run_cli_rc, skip_if_cmd_missing, work_vargs

COPY_SHA1 = "8d17b03b0cb92608e31c3da203d1afdf5d6c0a61"


def cli_copy_file_test(vrun, tmp_path):
    """``Copy <src> <dst>`` duplicates a file."""
    skip_if_cmd_missing(vrun, "Copy", COPY_SHA1)
    make_work_tree(tmp_path)
    stdout, stderr = run_cli_rc(
        vrun, "Copy", "work:in.txt", "work:copy.txt", vargs=work_vargs(tmp_path)
    )
    assert stdout == []
    assert stderr == []
    assert (tmp_path / "copy.txt").read_text() == "hello\nworld\n"


def cli_copy_into_subdir_test(vrun, tmp_path):
    """``Copy`` accepts a destination inside a subdirectory."""
    skip_if_cmd_missing(vrun, "Copy", COPY_SHA1)
    make_work_tree(tmp_path)
    stdout, stderr = run_cli_rc(
        vrun, "Copy", "work:in.txt", "work:sub/copy.txt", vargs=work_vargs(tmp_path)
    )
    assert stdout == []
    assert stderr == []
    assert (tmp_path / "sub" / "copy.txt").read_text() == "hello\nworld\n"


def cli_copy_missing_test(vrun, tmp_path):
    """A missing source file is reported, and fails the command."""
    skip_if_cmd_missing(vrun, "Copy", COPY_SHA1)
    make_work_tree(tmp_path)
    stdout, stderr = run_cli_rc(
        vrun,
        "Copy",
        "work:missing.txt",
        "work:copy.txt",
        expect_rc=20,
        vargs=work_vargs(tmp_path),
    )
    assert stdout == ["Can't open missing.txt for input - ERROR_OBJECT_NOT_FOUND"]
    assert stderr == []


def cli_copy_missing_in_c_test(vrun, tmp_path):
    """A source missing from ``C:`` is only a warning.

    Copy compares the source's directory with ``C:`` using ``SameLock()``.
    """
    skip_if_cmd_missing(vrun, "Copy", COPY_SHA1)
    make_work_tree(tmp_path)
    stdout, stderr = run_cli_rc(
        vrun,
        "Copy",
        "work:missing.txt",
        "work:copy.txt",
        expect_rc=5,
        vargs=work_vargs(tmp_path) + ["-a", "c:work:"],
    )
    assert stdout == ["Can't open missing.txt for input - ERROR_OBJECT_NOT_FOUND"]
    assert stderr == []


# three levels, so the recursion goes below the first subdirectory
_TREE = {
    "src/top.txt": "top\n",
    "src/sub/mid.txt": "mid\n",
    "src/sub/deeper/low.txt": "low\n",
}


def _make_tree(work_dir):
    for rel, data in _TREE.items():
        path = work_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data)


def cli_copy_all_test(vrun, tmp_path):
    """``Copy ALL`` copies a whole tree.

    For each directory it enters, Copy compares the lock with ``SameLock()`` to
    rule out a loop, and it opens each file in the directory ``MatchNext()``
    reports in ``ap_Current->an_Lock``.
    """
    skip_if_cmd_missing(vrun, "Copy", COPY_SHA1)
    _make_tree(tmp_path)
    stdout, stderr = run_cli_rc(
        vrun, "Copy", "work:src", "work:dst", "ALL", "QUIET", vargs=work_vargs(tmp_path)
    )
    assert stdout == []
    assert stderr == []
    for rel, data in _TREE.items():
        assert (tmp_path / "dst" / rel[len("src/") :]).read_text() == data


def cli_copy_through_assign_test(vrun, tmp_path):
    """``Copy`` reads sources given through an assign.

    Copy CurrentDir()s to the lock ``MatchFirst()`` reports in
    ``ap_Current->an_Lock``, a lock taken through the assign, and opens
    ``fib_FileName`` relative to it.
    """
    skip_if_cmd_missing(vrun, "Copy", COPY_SHA1)
    _make_tree(tmp_path)
    vargs = work_vargs(tmp_path) + ["-a", "pkg:work:src"]
    stdout, stderr = run_cli_rc(
        vrun, "Copy", "pkg:sub/mid.txt", "work:mid.txt", vargs=vargs
    )
    assert stdout == []
    assert stderr == []
    assert (tmp_path / "mid.txt").read_text() == "mid\n"
    stdout, stderr = run_cli_rc(
        vrun, "Copy", "pkg:", "work:dst", "ALL", "QUIET", vargs=vargs
    )
    assert stdout == []
    assert stderr == []
    for rel, data in _TREE.items():
        assert (tmp_path / "dst" / rel[len("src/") :]).read_text() == data
