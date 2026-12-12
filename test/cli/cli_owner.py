"""Run the original AmigaOS 3.2.3 ``Owner`` command (see test/cli/README.md).

``Owner <file> <uid>`` sets a file's AmigaDOS owner.  A hostfs volume cannot
store an owner or group, so the handler reports ``ERROR_NOT_IMPLEMENTED``; the
command prints the fault and returns ``20``.  This is the intended behaviour on
hostfs, so the test pins it rather than marking it ``xfail``.
"""

from cli_util import make_work_tree, run_cli_rc, skip_if_cmd_missing, work_vargs

OWNER_SHA1 = "54bafce8ee40e8bafa6dd3f11215cd1063745ecf"


def cli_owner_test(vrun, tmp_path):
    """``Owner work:in.txt 0`` reports ``ERROR_NOT_IMPLEMENTED`` on hostfs."""
    skip_if_cmd_missing(vrun, "Owner", OWNER_SHA1)
    make_work_tree(tmp_path)
    stdout, stderr = run_cli_rc(
        vrun,
        "Owner",
        "work:in.txt",
        "0",
        expect_rc=20,
        vargs=work_vargs(tmp_path),
    )
    assert stdout == ["in.txt: ERROR_NOT_IMPLEMENTED"]
    assert stderr == []
