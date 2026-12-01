import pytest


def dos_shellmethod_test(vamos):
    """A program not started from an extended shell has no shell hook.

    ``DoShellMethodTagList()`` (dos.library V47) then returns NULL and sets
    ``ERROR_OBJECT_WRONG_TYPE`` (212) in ``IoErr()``, as the RKRM describes.
    """
    if vamos.flavor in ("agcc", "sc"):
        pytest.skip("the test program needs the NDK 3.2 dos/shell.h")
    rc, stdout, stderr = vamos.run_prog("dos_shellmethod")
    assert rc == 1
    assert stderr == []
    assert stdout == ["methods: none (IoErr=212)"]
