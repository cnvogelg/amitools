"""Run the original AmigaOS 3.2.3 ``MakeLink`` command (see test/cli/README.md).

The AmigaOS 3.2.3 template is ``FROM/A,TO/A,SOFT/S,FORCE/S``: ``FROM`` is the
link to create and ``TO`` its target, and without ``SOFT`` the link is hard.
Both forms work on hostfs: a soft link is a host symlink, a hard link a second
host name for the same file.
"""

import os

from cli_util import make_work_tree, run_cli_rc, skip_if_cmd_missing, work_vargs

MAKELINK_SHA1 = "f1d8d6e57c3942cc61a6603038084abc1d3652e1"


def cli_makelink_hard_test(vrun, tmp_path):
    """``MakeLink <from> <to>`` creates a hard link named ``from``."""
    skip_if_cmd_missing(vrun, "MakeLink", MAKELINK_SHA1)
    make_work_tree(tmp_path)
    stdout, stderr = run_cli_rc(
        vrun, "MakeLink", "work:link", "work:in.txt", vargs=work_vargs(tmp_path)
    )
    assert stdout == []
    assert stderr == []
    # both names hold the same data
    assert (tmp_path / "link").read_text() == "hello\nworld\n"
    assert (tmp_path / "in.txt").read_text() == "hello\nworld\n"


def cli_makelink_soft_test(vrun, tmp_path):
    """``MakeLink <from> <to> SOFT`` creates a soft link named ``from``."""
    skip_if_cmd_missing(vrun, "MakeLink", MAKELINK_SHA1)
    make_work_tree(tmp_path)
    stdout, stderr = run_cli_rc(
        vrun,
        "MakeLink",
        "work:soft",
        "work:in.txt",
        "SOFT",
        vargs=work_vargs(tmp_path),
    )
    assert stdout == []
    assert stderr == []
    assert os.path.islink(str(tmp_path / "soft"))
