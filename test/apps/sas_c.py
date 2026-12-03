"""Run the original SAS/C 6.58 toolchain under vamos.

The compiler (``sc``), assembler (``asm``), linker (``slink``), make
(``smake``), debugger (``cpr``) and the runtime libraries are copyrighted SAS
Institute material extracted into ``test/apps/sas_c`` (see
``test/apps/sas_c/README.md``).  They are never committed, so every test skips
cleanly when the fixture is absent.

The tools open a console (``CON:``) on startup, so the tests mount
``CON:?handler=console`` and expose the drawer as ``sc:`` with the
``include:``/``lib:`` assigns the tools expect.  Each test builds a tiny
program from the committed sources in ``test/apps/sas_c/src`` inside a scratch
``work:`` volume.
"""

import os
import shutil


SC_DIR = "apps/sas_c/sc"
SC_SRC = "apps/sas_c/src"
SC_VOL = "sc"
SC_VOL_ARG = "-V{}:{}".format(SC_VOL, SC_DIR)

# the assigns the compiler and linker look up (see test/sasc.vamosrc); the
# value is an Amiga path, so the CLI form is "name:value" (first colon splits)
SC_ASSIGNS = [
    "-a",
    "include:sc:include",
    "-a",
    "includeasm:sc:include",
    "-a",
    "lib:sc:lib",
]

# SAS/C tools open CON: during startup and otherwise exit silently (rc 20)
SC_CON = "-VCON:?handler=console"

# the files every test needs; the fixture is all-or-nothing
REQUIRED = (
    os.path.join(SC_DIR, "c", "sc"),
    os.path.join(SC_DIR, "c", "slink"),
    os.path.join(SC_DIR, "c", "smake"),
    os.path.join(SC_DIR, "include", "stdio.h"),
    os.path.join(SC_DIR, "lib", "sc.lib"),
    os.path.join(SC_DIR, "libs", "sc1.library"),
)

# the shared-library sources live with the rest of the suite
LIB_SRC = os.path.join("src", "libs", "testsc.c")
LIB_FD = os.path.join("..", "amitools", "data", "fd", "testsc_lib.fd")

# HUNK_LIB: the first long word of a SAS/C shared library
HUNK_LIB = b"\x00\x00\x03\xf3"


def _add_sc_volume(vrun):
    """expose ``test/apps/sas_c/sc`` as the ``sc:`` volume (at most once).

    ``add_volume_or_skip`` appends to the shared ``vamos_args`` and skips when
    the whole folder is missing; keep it idempotent for the module-scoped
    ``vrun`` fixture.
    """
    if SC_VOL_ARG not in vrun.vamos_args:
        vrun.add_volume_or_skip(SC_VOL, SC_DIR)


def _skip_if_missing(vrun):
    _add_sc_volume(vrun)
    for path in REQUIRED:
        vrun.skip_if_prog_not_available(path)


def _make_work(tmp_path, *sources):
    """copy the given repo files into ``work:``.

    A source may be a path relative to the fixture sources
    (``apps/sas_c/src``) or, when it contains a separator, relative to the
    test directory.  returns the vamos ``-Vwork:...`` argument.
    """
    for name in sources:
        if os.sep in name:
            src = name
        else:
            src = os.path.join(SC_SRC, name)
        shutil.copy(src, str(tmp_path / os.path.basename(name)))
    return ["-Vwork:" + str(tmp_path)]


def _run_tool(vrun, work_vargs, tool, *args):
    """run ``sc:c/<tool>`` with ``work:`` as the current directory."""
    vargs = (
        list(work_vargs)
        + SC_ASSIGNS
        + [
            "-p",
            "sc:c",
            "--cwd",
            "work:",
            SC_CON,
            "--",
        ]
    )
    return vrun.run_prog(os.path.join(SC_VOL + ":c", tool), *args, vargs=vargs)


def sas_c_hello_test(vrun, tmp_path):
    """``sc`` compiles and links a program that then prints a line."""
    _skip_if_missing(vrun)
    work = _make_work(tmp_path, "hello.c")

    rc, stdout, stderr = _run_tool(
        vrun, work, "sc", "LINK", "TO", "work:hello", "work:hello.c"
    )
    assert rc == 0, "sc failed: %r" % (stdout,)
    assert (tmp_path / "hello").is_file()

    rc, stdout, stderr = vrun.run_prog("work:hello", vargs=work)
    assert rc == 0
    assert stdout == ["hello, sas/c!"]
    assert stderr == []


def sas_c_tool_banners_test(vrun, tmp_path):
    """the tools identify themselves with their 6.58 banner."""
    _skip_if_missing(vrun)
    work = _make_work(tmp_path)

    cases = (
        ("sc", [], "SAS/C Amiga Compiler 6.58"),
        ("asm", [], "SAS/C 680x0 Assembler V6.58 for AmigaDOS"),
        ("smake", [], "SAS/C_SMAKE 6.58 (27.12.96)"),
        ("cpr", [], "Amiga SAS/CPR Source Debugger 6.58"),
        ("slink", ["BOGUS"], "Slink - Version 6.58"),
    )
    for tool, args, banner in cases:
        rc, stdout, stderr = _run_tool(vrun, work, tool, *args)
        assert stdout and stdout[0] == banner, (tool, stdout)
        assert stderr == []


def sas_c_smake_test(vrun, tmp_path):
    """``smake`` runs the compile and link recipes of a smakefile."""
    _skip_if_missing(vrun)
    work = _make_work(tmp_path, "smakefile", "hello.c")

    rc, stdout, stderr = _run_tool(vrun, work, "smake")
    assert rc == 0, "smake failed: %r" % (stdout,)
    assert (tmp_path / "hello.o").is_file()
    assert (tmp_path / "hello").is_file()

    rc, stdout, stderr = vrun.run_prog("work:hello", vargs=work)
    assert rc == 0
    assert stdout == ["hello, sas/c!"]
    assert stderr == []


def sas_c_slink_shared_lib_test(vrun, tmp_path):
    """``sc`` builds a library object and ``slink`` links a shared library."""
    _skip_if_missing(vrun)
    work = _make_work(tmp_path, LIB_SRC, LIB_FD)

    rc, stdout, stderr = _run_tool(
        vrun,
        work,
        "sc",
        "libcode",
        "nostackcheck",
        "objectname=work:testsc.o",
        "work:testsc.c",
    )
    assert rc == 0, "sc failed: %r" % (stdout,)
    assert (tmp_path / "testsc.o").is_file()

    rc, stdout, stderr = _run_tool(
        vrun,
        work,
        "slink",
        "LIBFD",
        "work:testsc_lib.fd",
        "TO",
        "work:testsc.library",
        "SD",
        "NOICONS",
        "LIBVERSION",
        "1",
        "LIBREVISION",
        "0",
        "LIBPREFIX",
        "_LIB",
        "LIB",
        "lib:sc.lib",
        "FROM",
        "lib:libent.o",
        "lib:libinit.o",
        "work:testsc.o",
    )
    assert rc == 0, "slink failed: %r" % (stdout,)

    lib = tmp_path / "testsc.library"
    assert lib.is_file()
    assert lib.read_bytes()[:4] == HUNK_LIB
