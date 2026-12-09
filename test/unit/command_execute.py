"""Unit tests for the built-in ``Execute`` command.

The command opens a shell script and points the calling shell's
``cli_CurrentInput`` at it (see ``amitools/vamos/command/Execute.py``).  The
end-to-end behaviour is covered by
``test/extra/shell_seg.py::shell_seg_script_test``; these tests pin the
argument parsing and the error paths.
"""

from amitools.vamos.command.Execute import (
    MODE_OLDFILE,
    RETURN_ERROR,
    main,
    parse_script_name,
)
from amitools.vamos.libstructs.dos import CLIStruct
from amitools.vamos.machine.mock import MockMemory
from amitools.vamos.mem import MemoryAlloc


class _Stream:
    def __init__(self):
        self.lines = []

    def writeln(self, text):
        self.lines.append(text)


class _Dos:
    """the dos.library bits Execute uses; records Open()/UnGetC() calls"""

    def __init__(self, fh_bptr=0, io_err=0, cli_addr=0):
        self.fh_bptr = fh_bptr
        self.io_err = io_err
        self.cli_addr = cli_addr
        self.opened = []
        self.unget = []

    def Open(self, name, mode):
        self.opened.append((name, mode))
        return self.fh_bptr

    def IoErr(self):
        return self.io_err

    def Cli(self):
        return self.cli_addr

    def UnGetC(self, fh_bptr, char):
        self.unget.append((fh_bptr, char))
        return char


class _Ctx:
    def __init__(self, dos, mem=None):
        self.dos = dos
        self.mem = mem
        self.stdout = _Stream()
        self.stderr = _Stream()


# ----- argument parsing -----


def command_execute_parse_plain_test():
    """a bare name is the first token"""
    assert parse_script_name("work:script") == "work:script"
    assert parse_script_name("work:script foo bar") == "work:script"


def command_execute_parse_quoted_test():
    """the shell quotes the script path; surrounding quotes are stripped"""
    assert parse_script_name('"work:script"') == "work:script"
    assert parse_script_name('"work:script" foo') == "work:script"


def command_execute_parse_empty_test():
    assert parse_script_name("") is None
    assert parse_script_name("   ") is None
    assert parse_script_name(None) is None


def command_execute_parse_unterminated_test():
    """an opening quote without a closing one names no script"""
    assert parse_script_name('"work:script') is None


# ----- main() -----


def command_execute_no_name_test():
    ctx = _Ctx(_Dos())
    assert main(ctx, "", "Execute") == RETURN_ERROR
    assert ctx.stderr.lines == ["Execute: no file specified"]


def command_execute_open_fail_test():
    ctx = _Ctx(_Dos(fh_bptr=0, io_err=205))
    assert main(ctx, "work:missing", "Execute") == RETURN_ERROR
    assert ctx.dos.opened == [("work:missing", MODE_OLDFILE)]
    assert ctx.stderr.lines == ['Execute: can\'t open "work:missing" (err=205)']


def command_execute_sets_current_input_test():
    """a successful open becomes the shell's cli_CurrentInput (BPTR) and a
    leading newline is pushed back so the 2.x-3.1 shells do not skip the
    script's first line"""
    mem = MockMemory()
    alloc = MemoryAlloc(mem)
    cli_mem = alloc.alloc_struct(CLIStruct, label="CLI")
    dos = _Dos(fh_bptr=0x1234, cli_addr=cli_mem.addr)
    ctx = _Ctx(dos, mem)
    assert main(ctx, '"work:script"', "Execute") == 0
    assert ctx.dos.opened == [("work:script", MODE_OLDFILE)]
    assert cli_mem.struct.cli_CurrentInput.aptr == 0x1234 << 2
    assert ctx.dos.unget == [(0x1234, 10)]
    assert ctx.stderr.lines == []


def command_execute_no_cli_test():
    """without a CLI the script still opens and the command succeeds"""
    mem = MockMemory()
    ctx = _Ctx(_Dos(fh_bptr=0x1234, cli_addr=0), mem)
    assert main(ctx, "work:script", "Execute") == 0
    assert ctx.dos.unget == []
    assert ctx.stderr.lines == []
