"""Run the original AmigaOS 3.2.3 ``Relabel`` command (see test/cli/README.md).

``Relabel <volume> <name>`` renames a volume.  On a plain hostfs volume the
rename is only kept for the duration of the run (the host directory is not
renamed).  With the ``?uaem`` volume option the new name is stored in the
volume root's sidecar (the sibling ``<root>.uaem``) and restored on the next
mount.
"""

from cli_util import make_work_tree, run_cli_rc, skip_if_cmd_missing, work_vargs

RELABEL_SHA1 = "b1ddad5f18df7c6abb81e77d17ee6159cccf4bf6"


def cli_relabel_test(vrun, tmp_path):
    """``Relabel <volume> <name>`` succeeds."""
    skip_if_cmd_missing(vrun, "Relabel", RELABEL_SHA1)
    stdout, stderr = run_cli_rc(
        vrun, "Relabel", "work:", "newname", vargs=work_vargs(tmp_path)
    )
    assert stdout == []
    assert stderr == []


def cli_relabel_uaem_test(vrun, tmp_path):
    """With ``?uaem`` the new name is kept in the root's sidecar."""
    skip_if_cmd_missing(vrun, "Relabel", RELABEL_SHA1)
    make_work_tree(tmp_path)
    stdout, stderr = run_cli_rc(
        vrun, "Relabel", "work:", "newname", vargs=work_vargs(tmp_path, uaem=True)
    )
    assert stdout == []
    assert stderr == []
    # the volume root is ``tmp_path``, so its sidecar is the sibling
    # ``<tmp_path>.uaem`` holding the label line
    meta = tmp_path.parent / (tmp_path.name + ".uaem")
    assert "#vamos-label newname" in meta.read_text()
