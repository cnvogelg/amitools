"""Run the original Manx Aztec C 5.0a toolchain under vamos.

The compiler (``cc``), assembler (``as``), linker (``ln``) and C library are
copyrighted Manx Software Systems material extracted into
``test/apps/aztec_c`` (see ``test/apps/aztec_c/README.md``).  They are never
committed, so every test skips cleanly when the fixture is absent.

The tools are ordinary Amiga binaries and run in ``proc`` mode.  Each test
builds a tiny program from the committed sources in ``test/apps/aztec_c/src``
inside a scratch ``work:`` volume; the tool drawer is put on the command
search path with ``-p az:bin``.  ``ln`` resolves ``-lc``/``-lmf`` relative to
the current directory, so the two linker libraries are copied into ``work:``
as well.
"""

import os
import shutil

import pytest

AZ_DIR = "apps/aztec_c"
AZ_VOL = "az"
AZ_VOL_ARG = "-V{}:{}".format(AZ_VOL, AZ_DIR)
AZ_BIN = "{}:bin".format(AZ_VOL)
AZ_INC = "{}:include".format(AZ_VOL)

SRC_DIR = os.path.join(AZ_DIR, "src")
LIB_DIR = os.path.join(AZ_DIR, "lib")

# the tools and libraries every test needs; the fixture is all-or-nothing
REQUIRED = (
    os.path.join(AZ_DIR, "bin", "cc"),
    os.path.join(AZ_DIR, "bin", "as"),
    os.path.join(AZ_DIR, "bin", "ln"),
    os.path.join(LIB_DIR, "c.lib"),
    os.path.join(LIB_DIR, "mf.lib"),
)

# the linker libraries ``ln`` looks up in the current directory
LINK_LIBS = ("c.lib", "mf.lib")


def _add_az_volume(vrun):
    """expose ``test/apps/aztec_c`` as the ``az:`` volume (at most once).

    ``add_volume_or_skip`` appends to the shared ``vamos_args`` and skips when
    the whole folder is missing; keep it idempotent for the module-scoped
    ``vrun`` fixture.
    """
    if AZ_VOL_ARG not in vrun.vamos_args:
        vrun.add_volume_or_skip(AZ_VOL, AZ_DIR)


def _skip_if_missing(vrun):
    _add_az_volume(vrun)
    for path in REQUIRED:
        vrun.skip_if_prog_not_available(path)


def _make_work(tmp_path, *sources):
    """copy the example sources and the linker libraries into ``work:``.

    returns the vamos ``-Vwork:...`` argument exposing the scratch folder.
    """
    for name in sources:
        shutil.copy(os.path.join(SRC_DIR, name), str(tmp_path / name))
    for name in LINK_LIBS:
        shutil.copy(os.path.join(LIB_DIR, name), str(tmp_path / name))
    return ["-Vwork:" + str(tmp_path)]


def _run_tool(vrun, work_vargs, tool, *args):
    """run ``az:bin/<tool>`` with ``work:`` as the current directory."""
    vargs = list(work_vargs) + ["--cwd", "work:", "-p", AZ_BIN, "--"]
    return vrun.run_prog(os.path.join(AZ_BIN, tool), *args, vargs=vargs)


def aztec_c_hello_test(vrun, tmp_path):
    """``cc`` compiles, ``ln`` links and the result prints a line."""
    _skip_if_missing(vrun)
    work = _make_work(tmp_path, "hello.c")

    rc, stdout, stderr = _run_tool(
        vrun, work, "cc", "-I" + AZ_INC, "-o", "work:hello.o", "work:hello.c"
    )
    assert rc == 0, "cc failed: %r" % (stdout,)
    assert (tmp_path / "hello.o").is_file()

    rc, stdout, stderr = _run_tool(
        vrun, work, "ln", "-o", "work:hello", "work:hello.o", "-lmf", "-lc"
    )
    assert rc == 0, "ln failed: %r" % (stdout,)
    assert (tmp_path / "hello").is_file()

    rc, stdout, stderr = vrun.run_prog("work:hello", vargs=work)
    assert rc == 0
    assert stdout == ["hello, aztec!"]
    assert stderr == []


def aztec_c_asm_link_test(vrun, tmp_path):
    """``as`` assembles a module that a C program then calls."""
    _skip_if_missing(vrun)
    work = _make_work(tmp_path, "azmain.c", "azlib.asm")

    rc, stdout, stderr = _run_tool(
        vrun, work, "as", "-o", "work:azlib.o", "work:azlib.asm"
    )
    assert rc == 0, "as failed: %r" % (stdout,)
    assert (tmp_path / "azlib.o").is_file()

    rc, stdout, stderr = _run_tool(
        vrun, work, "cc", "-I" + AZ_INC, "-o", "work:azmain.o", "work:azmain.c"
    )
    assert rc == 0, "cc failed: %r" % (stdout,)

    rc, stdout, stderr = _run_tool(
        vrun,
        work,
        "ln",
        "-o",
        "work:azmain",
        "work:azmain.o",
        "work:azlib.o",
        "-lmf",
        "-lc",
    )
    assert rc == 0, "ln failed: %r" % (stdout,)

    rc, stdout, stderr = vrun.run_prog("work:azmain", vargs=work)
    assert rc == 0
    assert stdout == ["az_value=42"]
    assert stderr == []


def aztec_c_set_environment_test(vrun, tmp_path):
    """``set NAME=value`` creates the bare ``environment`` library node.

    Aztec's ``set`` opens a library named exactly ``environment`` (no
    ``.library`` extension) and calls ``AddLibrary`` on it.  vamos used to
    reject such an extension-less name while looking up its library config and
    abort the emulation, so this pins the minimal fix.
    """
    _skip_if_missing(vrun)
    if not os.path.exists(os.path.join(AZ_DIR, "bin", "set")):
        pytest.skip("set not found")
    work = _make_work(tmp_path)

    rc, stdout, stderr = _run_tool(vrun, work, "set", "FOO=bar")
    assert rc == 0
    assert stderr == []


def aztec_c_make_dry_run_test(vrun, tmp_path):
    """``make -n`` resolves the dependency graph and prints the recipes.

    The real Aztec ``make`` does not run its recipes under vamos yet (it
    crashes), so only the dry run is exercised here.
    """
    _skip_if_missing(vrun)
    if not os.path.exists(os.path.join(AZ_DIR, "bin", "make")):
        pytest.skip("make not found")
    work = _make_work(tmp_path, "hello.c", "makefile")

    rc, stdout, stderr = _run_tool(vrun, work, "make", "-n")
    assert rc == 0, "make -n failed: %r" % (stdout,)
    # the recipes are echoed for the out-of-date targets
    assert [line.strip() for line in stdout] == [
        "cc -Iaz:include -o hello.o hello.c",
        "ln -o hello hello.o -lmf -lc",
    ]
    assert stderr == []
