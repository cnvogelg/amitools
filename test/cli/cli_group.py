"""Run the original AmigaOS 3.2.3 ``Group`` command (see test/cli/README.md).

``Group <file> <gid>`` sets a file's AmigaDOS group.  A hostfs volume cannot
store an owner or group, so the handler reports ``ERROR_NOT_IMPLEMENTED``; the
command prints the fault and returns ``20``.  This is the intended behaviour on
hostfs, so the test pins it rather than marking it ``xfail``.
"""

from cli_util import make_work_tree, run_cli_rc, skip_if_cmd_missing, work_vargs

GROUP_SHA1 = "6451090722636d3d9e69a975b8c8d1455cc7b0b0"


def cli_group_test(vrun, tmp_path):
    """``Group work:in.txt 0`` reports ``ERROR_NOT_IMPLEMENTED`` on hostfs."""
    skip_if_cmd_missing(vrun, "Group", GROUP_SHA1)
    make_work_tree(tmp_path)
    stdout, stderr = run_cli_rc(
        vrun,
        "Group",
        "work:in.txt",
        "0",
        expect_rc=20,
        vargs=work_vargs(tmp_path),
    )
    assert stdout == ["in.txt: ERROR_NOT_IMPLEMENTED"]
    assert stderr == []
