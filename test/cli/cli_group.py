"""Run the original AmigaOS 3.2.3 ``Group`` command (see test/cli/README.md).

``Group <file> <gid>`` sets a file's AmigaDOS group.  A plain hostfs volume
cannot store an owner or group, so the handler reports
``ERROR_NOT_IMPLEMENTED``; the command prints the fault and returns ``20``.
With the ``?uaem`` volume option the group is kept in a ``<name>.uaem`` sidecar
instead, so the command succeeds.
"""

from cli_util import (
    make_work_tree,
    run_cli_rc,
    skip_if_cmd_missing,
    uaem_owner,
    work_vargs,
)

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


def cli_group_uaem_test(vrun, tmp_path):
    """With ``?uaem`` the group is stored in the file's sidecar."""
    skip_if_cmd_missing(vrun, "Group", GROUP_SHA1)
    make_work_tree(tmp_path)
    stdout, stderr = run_cli_rc(
        vrun,
        "Group",
        "work:in.txt",
        "7",
        vargs=work_vargs(tmp_path, uaem=True),
    )
    assert stdout == []
    assert stderr == []
    assert uaem_owner(tmp_path / "in.txt.uaem") == (0, 7)
