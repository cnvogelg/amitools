"""dos.library process/CLI functions (Step 18)."""

from types import SimpleNamespace

import pytest

from amitools.vamos.astructs import CSTR, LONG
from amitools.vamos.error import VamosInternalError
from amitools.vamos.lib.dos.error import (
    DOSFALSE,
    DOSTRUE,
    ERROR_LINE_TOO_LONG,
    ERROR_OBJECT_NOT_FOUND,
    ERROR_OBJECT_WRONG_TYPE,
)
from amitools.vamos.lib.dos_library import DosLibrary
from amitools.vamos.lib.dos import cli
from amitools.vamos.lib.dos.cli import (
    _new_proc_tags,
    _resolve_child_dir,
    _resolve_child_fh,
    _resolve_redirection,
)
from amitools.vamos.lib.dos.command_line import CommandLine
from amitools.vamos.libstructs import CLIStruct, ProcessFlags, ProcessStruct
from amitools.vamos.libtypes import DosPacket, DosTag, TagList
from amitools.vamos.machine import Code, Machine, Runtime
from amitools.vamos.machine.mock import MockCPU, MockMemory
from amitools.vamos.machine.regs import REG_D0, REG_D1, REG_D2, REG_D3, REG_D4
from amitools.vamos.mem import MemoryAlloc

PROC_ADDR = 0x2000
CLI_ADDR = 0x1000
SETNAME_ADDR = 0x3000
CMDNAME_ADDR = 0x3100
PROMPT_ADDR = 0x3200
DEST_ADDR = 0x3300


def _cstr(mem, cpu, reg, text, str_addr=0x400):
    cpu.w_reg(reg, str_addr)
    mem.w_cstr(str_addr, text)
    return CSTR(cpu=cpu, reg=reg, mem=mem)


def _long(mem, cpu, reg, value):
    cpu.w_reg(reg, value)
    return LONG(cpu=cpu, reg=reg, mem=mem)


def _make_cli(mem):
    cli = CLIStruct(mem, CLI_ADDR)
    cli.cli_SetName.aptr = SETNAME_ADDR
    cli.cli_CommandName.aptr = CMDNAME_ADDR
    cli.cli_Prompt.aptr = PROMPT_ADDR
    mem.w_bstr(SETNAME_ADDR, "work:dir")
    mem.w_bstr(CMDNAME_ADDR, "prog")
    mem.w_bstr(PROMPT_ADDR, "1.SYS:> ")
    return cli


def _make_ctx(mem, cpu, cli=True):
    proc = ProcessStruct(mem, PROC_ADDR)
    proc.pr_CurrentDir.bptr = 12
    proc.pr_HomeDir.bptr = 34
    proc.pr_ConsoleTask.aptr = 0x111
    proc.pr_Arguments.aptr = 0x222
    cli_struct = _make_cli(mem)
    return SimpleNamespace(
        mem=mem,
        cpu=cpu,
        alloc=MemoryAlloc(mem),
        machine=SimpleNamespace(get_run_exit_addr=lambda: 0x400),
        process=SimpleNamespace(
            get_ami_process=lambda: proc,
            get_cli_struct=lambda: cli_struct.addr if cli else 0,
            proc=proc,
            get_program_name=lambda: "myprog",
            get_home_dir=lambda: proc.pr_HomeDir.bptr,
        ),
    )


def lib_dos_cli_properties_test():
    mem = MockMemory()
    cpu = MockCPU()
    ctx = _make_ctx(mem, cpu)
    lib = DosLibrary()

    assert lib.GetConsoleTask(ctx) == 0x111
    old = lib.SetConsoleTask(ctx, _long(mem, cpu, REG_D1, 0x333))
    assert old == 0x111
    assert ctx.process.proc.pr_ConsoleTask.aptr == 0x333

    old = lib.SetArgStr(ctx, _cstr(mem, cpu, REG_D1, "arg1 arg2"))
    assert old == 0x222
    assert mem.r_cstr(ctx.process.proc.pr_Arguments.aptr) == "arg1 arg2"

    assert lib.GetCurrentDir(ctx) == 12
    old = lib.SetProgramDir(ctx, _long(mem, cpu, REG_D1, 56))
    assert old == 34
    assert ctx.process.proc.pr_HomeDir.bptr == 56


def lib_dos_cli_prompt_test():
    mem = MockMemory()
    cpu = MockCPU()
    ctx = _make_ctx(mem, cpu)
    lib = DosLibrary()

    # full string fits
    buf = _long(mem, cpu, REG_D1, DEST_ADDR)
    length = _long(mem, cpu, REG_D2, 64)
    assert lib.GetCurrentDirName(ctx, buf, length) == DOSTRUE
    assert mem.r_cstr(DEST_ADDR) == "work:dir"
    assert lib.io_err == 0

    # truncated string still succeeds but sets IoErr
    buf = _long(mem, cpu, REG_D1, DEST_ADDR)
    length = _long(mem, cpu, REG_D2, 5)
    assert lib.GetCurrentDirName(ctx, buf, length) == DOSTRUE
    assert mem.r_cstr(DEST_ADDR) == "work"
    assert lib.io_err == ERROR_LINE_TOO_LONG

    buf = _long(mem, cpu, REG_D1, DEST_ADDR)
    length = _long(mem, cpu, REG_D2, 64)
    assert lib.GetPrompt(ctx, buf, length) == DOSTRUE
    assert mem.r_cstr(DEST_ADDR) == "1.SYS:> "
    assert lib.io_err == 0


def lib_dos_cli_prompt_no_shell_test():
    mem = MockMemory()
    cpu = MockCPU()
    ctx = _make_ctx(mem, cpu, cli=False)
    lib = DosLibrary()

    buf = _long(mem, cpu, REG_D1, DEST_ADDR)
    length = _long(mem, cpu, REG_D2, 32)
    assert lib.GetPrompt(ctx, buf, length) == DOSFALSE
    assert lib.io_err == ERROR_OBJECT_WRONG_TYPE
    assert lib.GetCurrentDirName(ctx, buf, length) == DOSFALSE
    assert lib.io_err == ERROR_OBJECT_WRONG_TYPE


def lib_dos_cli_program_name_test():
    mem = MockMemory()
    cpu = MockCPU()
    ctx = _make_ctx(mem, cpu)
    lib = DosLibrary()

    long_name = "x" * 200
    assert lib.SetProgramName(ctx, _cstr(mem, cpu, REG_D1, long_name)) == DOSTRUE
    # cli_CommandName is limited to 104 bytes including the length byte
    assert mem.r_bstr(CMDNAME_ADDR) == "x" * 103
    assert lib.io_err == 0


def lib_dos_cli_find_and_max_test():
    lib = DosLibrary()
    lib.io_err = 17

    # a NULL context has no CLI process table
    assert lib.FindCliProc(None, _long(MockMemory(), MockCPU(), REG_D1, 3)) == 0
    # FindCliProc does not touch IoErr
    assert lib.io_err == 17
    assert lib.MaxCli(None) == 256

    # with a context the DOS lib registry is walked: FindCliProc returns the
    # Process pointer of the CLI with this number, or NULL
    proc = SimpleNamespace(proc=SimpleNamespace(addr=0x5000))
    ctx = SimpleNamespace(find_cli_proc=lambda num: proc if num == 1 else None)
    assert lib.FindCliProc(ctx, _long(MockMemory(), MockCPU(), REG_D1, 1)) == 0x5000
    assert lib.FindCliProc(ctx, _long(MockMemory(), MockCPU(), REG_D1, 2)) == 0
    assert lib.io_err == 17


def lib_dos_cli_process_table_test():
    from amitools.vamos.lib.dos.dos_lib_ctx import DosLibCtx

    machine = Machine(use_labels=False)
    try:
        ctx = DosLibCtx(
            machine, MemoryAlloc.for_machine(machine), None, None, None, None
        )
        assert ctx.cli_procs == {}
        assert ctx.find_cli_proc(1) is None
        assert ctx.alloc_cli_num() == 1

        p1 = SimpleNamespace()
        p2 = SimpleNamespace()
        assert ctx.register_cli_proc(p1) == 1
        assert ctx.register_cli_proc(p2) == 2
        assert ctx.find_cli_proc(1) is p1
        assert ctx.find_cli_proc(2) is p2
        assert ctx.find_cli_proc(3) is None
        # numbers are allocated lowest-first
        assert ctx.alloc_cli_num() == 3

        # a freed slot is reused
        ctx.unregister_cli_proc(1)
        assert ctx.find_cli_proc(1) is None
        assert ctx.alloc_cli_num() == 1
        # unregistering an unused number is a no-op
        ctx.unregister_cli_proc(9)
    finally:
        machine.cleanup()


def lib_dos_cli_execute_test():
    mem = MockMemory()
    cpu = MockCPU()
    ctx = _make_ctx(mem, cpu)
    lib = DosLibrary()
    proc = ctx.process.proc
    proc.pr_CIS.bptr = 11
    proc.pr_COS.bptr = 22
    seen = {}

    def run(call_ctx, cmd, tags):
        seen["cmd"] = cmd
        if tags:
            seen["tags"] = dict(tags.to_list(map_enum=DosTag, do_map=True))
        else:
            seen["tags"] = None
        seen["cis"] = proc.pr_CIS.bptr
        seen["cos"] = proc.pr_COS.bptr
        return seen.get("ret", 0)

    lib._system_tag_list = run
    cmd = _cstr(mem, cpu, REG_D1, "echo hi")
    file = _long(mem, cpu, REG_D2, 33)
    file2 = _long(mem, cpu, REG_D3, 44)
    # a zero result means the command could be started -> DOSTRUE
    assert lib.Execute(ctx, cmd, file, file2) == DOSTRUE
    assert seen == {
        "cmd": "echo hi",
        "tags": {DosTag.SYS_Input: 33, DosTag.SYS_Output: 44},
        "cis": 33,
        "cos": 44,
    }
    # the caller's handles are restored
    assert proc.pr_CIS.bptr == 11
    assert proc.pr_COS.bptr == 22

    # a non-zero result (command not found) -> DOSFALSE
    seen["ret"] = 5
    cmd = _cstr(mem, cpu, REG_D1, "echo hi")
    file = _long(mem, cpu, REG_D2, 0)
    file2 = _long(mem, cpu, REG_D3, 0)
    assert lib.Execute(ctx, cmd, file, file2) == DOSFALSE
    # zero handles keep the current input/output and add no tags
    assert seen == {"cmd": "echo hi", "tags": None, "cis": 11, "cos": 22, "ret": 5}

    # an empty command with no handles opens a new interactive shell
    del seen["ret"]
    cmd = _cstr(mem, cpu, REG_D1, "")
    file = _long(mem, cpu, REG_D2, 0)
    file2 = _long(mem, cpu, REG_D3, 0)
    assert lib.Execute(ctx, cmd, file, file2) == DOSTRUE
    assert seen["cmd"] == "Run NewShell"
    assert seen["tags"] is None
    assert ctx.alloc.is_all_free()


def lib_dos_cli_createproc_test():
    mem = MockMemory()
    cpu = MockCPU()
    alloc = MemoryAlloc(mem)
    lib = DosLibrary()
    parent = ProcessStruct(mem, PROC_ADDR)
    parent.window_ptr.aptr = 0x44
    ctx = SimpleNamespace(
        mem=mem,
        cpu=cpu,
        alloc=alloc,
        process=SimpleNamespace(proc=SimpleNamespace(addr=PROC_ADDR)),
    )
    captured = {}

    def create_new_proc(call_ctx, tag_list):
        captured["tags"] = dict(tag_list.to_list(map_enum=DosTag, do_map=True))
        return 0x1234

    lib.CreateNewProc = create_new_proc
    name = _cstr(mem, cpu, REG_D1, "child")
    pri = _long(mem, cpu, REG_D2, 5)
    seglist = _long(mem, cpu, REG_D3, 0x2222)
    stack = _long(mem, cpu, REG_D4, 8192)
    # CreateProc returns the process's pr_MsgPort, not the Process struct
    assert lib.CreateProc(ctx, name, pri, seglist, stack) == (
        ProcessStruct(mem, 0x1234).msg_port.addr
    )
    tags = captured["tags"]
    assert tags[DosTag.NP_SegList] == 0x2222
    assert tags[DosTag.NP_StackSize] == 8192
    assert tags[DosTag.NP_Priority] == 5
    assert mem.r_cstr(tags[DosTag.NP_Name]) == "child"
    # RKRM: CreateProc copies the caller's pr_WindowPtr unconditionally (it
    # does not use CreateNewProc's NULL/-1 default rule)
    assert tags[DosTag.NP_WindowPtr] == 0x44
    # AOS 3.x compat: keep the seglist, the dirs and the inherited handles
    assert tags[DosTag.NP_FreeSegList] == 0
    assert tags[DosTag.NP_CurrentDir] == 0
    assert tags[DosTag.NP_HomeDir] == 0
    assert tags[DosTag.NP_Input] == 0
    assert tags[DosTag.NP_Output] == 0
    assert tags[DosTag.NP_CloseInput] == 0
    assert tags[DosTag.NP_CloseOutput] == 0

    # a failing CreateNewProc yields a NULL msg port
    lib.CreateNewProc = lambda call_ctx, tag_list: 0
    name = _cstr(mem, cpu, REG_D1, "child")
    pri = _long(mem, cpu, REG_D2, 5)
    seglist = _long(mem, cpu, REG_D3, 0x2222)
    stack = _long(mem, cpu, REG_D4, 8192)
    assert lib.CreateProc(ctx, name, pri, seglist, stack) == 0
    assert alloc.is_all_free()

    # NULL seglist cannot create a process
    name = _cstr(mem, cpu, REG_D1, "child")
    pri = _long(mem, cpu, REG_D2, 5)
    seglist = _long(mem, cpu, REG_D3, 0)
    stack = _long(mem, cpu, REG_D4, 8192)
    assert lib.CreateProc(ctx, name, pri, seglist, stack) == 0
    assert alloc.is_all_free()


def lib_dos_cli_exit_test():
    machine = Machine(use_labels=False)
    try:
        mem = machine.get_mem()
        cpu = machine.get_cpu()
        alloc = MemoryAlloc.for_machine(machine)
        runtime = Runtime(machine)
        lib = DosLibrary()
        ctx = SimpleNamespace(machine=machine, mem=mem, cpu=cpu, alloc=alloc)

        code = _long(mem, cpu, REG_D1, 7)
        lib.Exit(ctx, code)
        assert cpu.r_pc() == machine.get_run_exit_addr()
        assert cpu.r_reg(REG_D0) == 7

        # entering the exit trap ends the run and keeps the return code in D0
        run_state = runtime.run(Code(pc=cpu.r_pc(), sp=0x2000, get_regs=[REG_D0]))
        assert run_state.exit is True
        assert run_state.regs[REG_D0] == 7
        assert run_state.mach_error is None
    finally:
        machine.cleanup()


def lib_dos_cli_deviceproc_test():
    mem = MockMemory()
    cpu = MockCPU()
    ctx = SimpleNamespace(mem=mem, cpu=cpu, process=None)
    lib = DosLibrary()
    lib.path_mgr = SimpleNamespace(
        ami_abs_path=lambda lock, name: "work:",
        ami_volume_of_path=lambda path: "work",
    )
    lib.get_current_dir = lambda call_ctx: None
    lib.handler_mgr = SimpleNamespace(
        get_dispatcher=lambda name: SimpleNamespace(port=0x4321)
    )

    assert lib.DeviceProc(ctx, _cstr(mem, cpu, REG_D1, "work:")) == 0x4321

    # unknown handler
    lib.handler_mgr = SimpleNamespace(get_dispatcher=lambda name: None)
    assert lib.DeviceProc(ctx, _cstr(mem, cpu, REG_D1, "work:")) == 0
    assert lib.io_err == ERROR_OBJECT_NOT_FOUND

    # NULL name
    cpu.w_reg(REG_D1, 0)
    assert lib.DeviceProc(ctx, CSTR(cpu=cpu, reg=REG_D1, mem=mem)) == 0


def lib_dos_cli_file_sys_task_test():
    mem = MockMemory()
    cpu = MockCPU()
    ctx = _make_ctx(mem, cpu)
    lib = DosLibrary()

    # an unset file system task reads back as NULL
    assert lib.GetFileSysTask(ctx) == 0

    # SetFileSysTask is a void call but updates the process field
    assert lib.SetFileSysTask(ctx, 0x1234) is None
    assert ctx.process.proc.pr_FileSystemTask.aptr == 0x1234
    assert lib.GetFileSysTask(ctx) == 0x1234

    # and it can be cleared again
    lib.SetFileSysTask(ctx, 0)
    assert ctx.process.proc.pr_FileSystemTask.aptr == 0
    assert lib.GetFileSysTask(ctx) == 0


def lib_dos_cli_get_program_name_test():
    mem = MockMemory()
    cpu = MockCPU()
    ctx = _make_ctx(mem, cpu)
    lib = DosLibrary()
    lib.io_err = 0

    # name fits into the buffer
    assert lib.GetProgramName(ctx, DEST_ADDR, 32) == DOSTRUE
    assert mem.r_cstr(DEST_ADDR) == "myprog"
    assert lib.io_err == 0

    # a too small buffer truncates and reports IoErr
    assert lib.GetProgramName(ctx, DEST_ADDR, 4) == DOSFALSE
    assert mem.r_cstr(DEST_ADDR) == "mypr"
    assert lib.io_err == ERROR_LINE_TOO_LONG

    # an empty program name is copied as an empty string and leaves IoErr alone
    ctx.process.get_program_name = lambda: ""
    lib.io_err = 0
    assert lib.GetProgramName(ctx, DEST_ADDR, 32) == DOSTRUE
    assert mem.r_cstr(DEST_ADDR) == ""
    assert lib.io_err == 0

    # a missing (None) program name is not handled by the library
    ctx.process.get_program_name = lambda: None
    with pytest.raises(TypeError):
        lib.GetProgramName(ctx, DEST_ADDR, 32)


def lib_dos_cli_get_program_dir_test():
    mem = MockMemory()
    cpu = MockCPU()
    ctx = _make_ctx(mem, cpu)
    lib = DosLibrary()

    # pr_HomeDir is bptr 34 -> b_addr 8, so the lock manager is asked for 8
    lock = SimpleNamespace(b_addr=8)
    asked = []

    def get_by_b_addr(b_addr):
        asked.append(b_addr)
        return lock if b_addr == 8 else None

    lib.lock_mgr = SimpleNamespace(get_by_b_addr=get_by_b_addr)
    assert lib.GetProgramDir(ctx) == 8
    assert asked == [8]

    # no matching lock yields a NULL dir
    lib.lock_mgr = SimpleNamespace(get_by_b_addr=lambda b_addr: None)
    assert lib.GetProgramDir(ctx) == 0


def lib_dos_cli_set_prompt_test():
    mem = MockMemory()
    cpu = MockCPU()
    ctx = _make_ctx(mem, cpu)
    lib = DosLibrary()

    mem.w_cstr(DEST_ADDR, "new prompt> ")
    assert lib.SetPrompt(ctx, DEST_ADDR) == DOSTRUE
    assert mem.r_bstr(PROMPT_ADDR) == "new prompt> "

    # cli_Prompt is limited to 59 characters
    mem.w_cstr(DEST_ADDR, "p" * 100)
    assert lib.SetPrompt(ctx, DEST_ADDR) == DOSTRUE
    assert mem.r_bstr(PROMPT_ADDR) == "p" * 59


def lib_dos_cli_system_tag_list_test():
    mem = MockMemory()
    cpu = MockCPU()
    ctx = _make_ctx(mem, cpu)
    lib = DosLibrary()
    seen = {}

    def run(call_ctx, cmd, tags):
        seen["ctx"] = call_ctx
        seen["cmd"] = cmd
        seen["tags"] = tags
        return 0x80000001

    lib._system_tag_list = run
    mem.w32(0x3900, 0)  # TAG_DONE
    tag_list = TagList(mem, 0x3900)

    cmd = _cstr(mem, cpu, REG_D1, "dir work:")
    assert lib.SystemTagList(ctx, cmd, tag_list) == 0x80000001
    assert seen["ctx"] is ctx
    assert seen["cmd"] == "dir work:"
    assert seen["tags"] is tag_list

    # an empty command is decoded to "" and forwarded unchanged
    cmd = _cstr(mem, cpu, REG_D1, "")
    assert lib.SystemTagList(ctx, cmd, tag_list) == 0x80000001
    assert seen["cmd"] == ""


def lib_dos_cli_init_test():
    mem = MockMemory()
    cpu = MockCPU()
    ctx = _make_ctx(mem, cpu)
    lib = DosLibrary()

    dp = DosPacket(mem, 0x3800)
    dp.type.val = 1
    dp.res1.val = 0
    dp.res2.val = 0

    # CliInit (boot CLI, AROS private) and CliInitNewcli are no-ops: vamos
    # builds the CLI in ShellProcess before the shell runs and presents a
    # Run-style packet, so the supported shells reach CliInitRun instead
    assert lib.CliInit(ctx, dp) == 0
    assert lib.CliInitNewcli(ctx, dp) == 0
    # the packet is left untouched
    assert dp.type.val == 1
    assert dp.res1.val == 0
    assert dp.res2.val == 0


def lib_dos_cli_init_run_test():
    mem = MockMemory()
    cpu = MockCPU()
    ctx = _make_ctx(mem, cpu)
    lib = DosLibrary()

    dp = DosPacket(mem, 0x3800)

    # RUN style: type != 0 and res1/res2 zero -> async Run call
    dp.type.val = 1
    dp.res1.val = 0
    dp.res2.val = 0
    assert lib.CliInitRun(ctx, dp) == 0x80000008

    # res1 set -> unsupported
    dp.res1.val = 1
    assert lib.CliInitRun(ctx, dp) == 0

    # res2 set -> unsupported
    dp.res1.val = 0
    dp.res2.val = 1
    assert lib.CliInitRun(ctx, dp) == 0

    # type 0 (system/nil packet) -> unsupported
    dp.type.val = 0
    dp.res2.val = 0
    assert lib.CliInitRun(ctx, dp) == 0


def lib_dos_cli_extended_test():
    mem = MockMemory()
    cpu = MockCPU()
    ctx = _make_ctx(mem, cpu)
    lib = DosLibrary()

    # ExtendedCli is accepted but ignored
    assert lib.ExtendedCli(ctx) == 0


def lib_dos_cli_check_signal_test():
    mem = MockMemory()
    cpu = MockCPU()
    ctx = _make_ctx(mem, cpu)
    lib = DosLibrary()

    # without a scheduler task no break is ever pending
    assert lib.CheckSignal(ctx, 0) == 0
    assert lib.CheckSignal(ctx, 0x00000001) == 0
    assert lib.CheckSignal(ctx, 0xFFFFFFFF) == 0

    # with a task the set break signals are returned and cleared (AmigaDOS
    # CheckSignal clears every signal in the mask)
    class _Task:
        def __init__(self, signals):
            self.signals = signals

        def get_signal(self):
            return self.signals

        def set_signal(self, new_signals, sigmask):
            self.signals = new_signals | (self.signals & ~sigmask)

    task = _Task(0x1000 | 0x0001)
    ctx.process = SimpleNamespace(get_sched_task=lambda: task)
    assert lib.CheckSignal(ctx, 0x1000) == 0x1000
    # only the requested mask is cleared, the other signal stays set
    assert task.get_signal() == 0x0001
    assert lib.CheckSignal(ctx, 0x1000) == 0


def lib_dos_cli_struct_test():
    mem = MockMemory()
    cpu = MockCPU()
    ctx = _make_ctx(mem, cpu)
    lib = DosLibrary()

    # Cli() returns the CLI structure of the process
    assert lib.Cli(ctx) == CLI_ADDR


def lib_dos_cli_set_current_dir_name_test():
    mem = MockMemory()
    cpu = MockCPU()
    ctx = _make_ctx(mem, cpu)
    lib = DosLibrary()

    mem.w_cstr(DEST_ADDR, "newdir")
    assert lib.SetCurrentDirName(ctx, DEST_ADDR) == DOSTRUE
    assert mem.r_bstr(SETNAME_ADDR) == "newdir"

    # cli_SetName is limited to 79 characters
    mem.w_cstr(DEST_ADDR, "d" * 100)
    assert lib.SetCurrentDirName(ctx, DEST_ADDR) == DOSTRUE
    assert mem.r_bstr(SETNAME_ADDR) == "d" * 79


def lib_dos_cli_run_command_test(monkeypatch):
    mem = MockMemory()
    cpu = MockCPU()
    ctx = _make_ctx(mem, cpu)
    lib = DosLibrary()
    lib.seg_lists = {0x10: "prog"}

    input_fh = SimpleNamespace(buf=None)
    input_fh.setbuf = lambda s: setattr(input_fh, "buf", s)
    ctx.process.get_input = lambda: input_fh
    mem.w_cstr(DEST_ADDR, "arg1")

    calls = []

    def fake_run(proc, prog_start, args, length, stack, bcpl_entry=None):
        ami_proc = ctx.process.get_ami_process()
        calls.append(
            (
                proc,
                prog_start,
                args,
                length,
                stack,
                ami_proc.pr_Arguments.aptr,
                ami_proc.pr_ReturnAddr.aptr,
                bcpl_entry,
            )
        )
        # the command sets its own IoErr; the flush must preserve it
        lib.io_err = 42
        return 7

    monkeypatch.setattr("amitools.vamos.lib.dos.cli.run_sub_command", fake_run)
    assert lib.RunCommand(ctx, 0x10, 8, DEST_ADDR, 4) == 7
    # the stack is rounded up and the seglist is resolved to its program start;
    # pr_Arguments/pr_ReturnAddr are set while the command runs, and a plain C
    # command is not entered through the BCPL call-in
    assert calls == [
        (ctx.process, (0x10 << 2) + 4, DEST_ADDR, 4, 8, DEST_ADDR, 0x400, None)
    ]
    # the command line is pushed and cleared again
    assert input_fh.buf == ""
    # both process fields are restored, the command's IoErr survives the flush
    assert ctx.process.proc.pr_Arguments.aptr == 0x222
    assert ctx.process.proc.pr_ReturnAddr.aptr == 0
    assert lib.io_err == 42


def lib_dos_cli_run_command_cli_module_test(monkeypatch):
    mem = MockMemory()
    cpu = MockCPU()
    ctx = _make_ctx(mem, cpu)
    lib = DosLibrary()
    lib.seg_lists = {0x10: "prog"}

    input_fh = SimpleNamespace(buf=None)
    input_fh.setbuf = lambda s: setattr(input_fh, "buf", s)
    ctx.process.get_input = lambda: input_fh
    mem.w_cstr(DEST_ADDR, "arg1")

    cli = CLIStruct(mem, ctx.process.get_cli_struct())
    cli.cli_Module.bptr = 0x42  # a shell keeps whatever value it had

    seen = []

    def fake_run(proc, prog_start, args, length, stack, bcpl_entry=None):
        # while the command runs cli_Module names its seglist (RKRM AmigaDOS
        # "Command Line Interface"), so CreateNewProc(NP_SegList=cli_Module)
        # re-runs the command's module (C:LoadResource)
        seen.append(cli.cli_Module.bptr)
        return 0

    monkeypatch.setattr("amitools.vamos.lib.dos.cli.run_sub_command", fake_run)
    assert lib.RunCommand(ctx, 0x10, 0, DEST_ADDR, 4) == 0
    assert seen == [0x10]
    # the previous value is restored afterwards
    assert cli.cli_Module.bptr == 0x42


class _FhField:
    def __init__(self, val):
        self.val = val


class _FhStruct:
    """the FileHandleStruct fields run_command saves and restores"""

    def __init__(self):
        self.fh_Buf = _FhField(0x1234)
        self.fh_Pos = _FhField(3)
        self.fh_End = _FhField(1)


def _make_run_command_ctx(mem, cpu, input_fh):
    ctx = _make_ctx(mem, cpu)
    input_fh.setbuf = lambda s: setattr(input_fh, "buf", s)
    ctx.process.get_input = lambda: input_fh
    mem.w_cstr(DEST_ADDR, "arg1")
    return ctx


def lib_dos_cli_run_command_fh_restore_test(monkeypatch):
    mem = MockMemory()
    cpu = MockCPU()
    input_fh = SimpleNamespace(buf=None, struct=_FhStruct())
    ctx = _make_run_command_ctx(mem, cpu, input_fh)
    lib = DosLibrary()
    lib.seg_lists = {0x10: "prog"}

    seen = []

    def fake_run(proc, prog_start, args, length, stack, bcpl_entry=None):
        # while the command runs the handle carries the command line
        seen.append(
            (
                input_fh.struct.fh_Buf.val,
                input_fh.struct.fh_Pos.val,
                input_fh.struct.fh_End.val,
            )
        )
        return 0

    monkeypatch.setattr("amitools.vamos.lib.dos.cli.run_sub_command", fake_run)
    assert lib.RunCommand(ctx, 0x10, 0, DEST_ADDR, 4) == 0
    assert seen == [(DEST_ADDR >> 2, 0, 4)]
    # a command that leaves fh_End alone gets the original buffer state back
    assert (input_fh.struct.fh_Buf.val, input_fh.struct.fh_Pos.val) == (0x1234, 3)
    assert input_fh.struct.fh_End.val == 1


def lib_dos_cli_run_command_faked_eof_test(monkeypatch):
    mem = MockMemory()
    cpu = MockCPU()
    input_fh = SimpleNamespace(buf=None, struct=_FhStruct())
    ctx = _make_run_command_ctx(mem, cpu, input_fh)
    lib = DosLibrary()
    lib.seg_lists = {0x10: "prog"}

    def fake_run(proc, prog_start, args, length, stack, bcpl_entry=None):
        # the shell's EndShell fakes EOF by clearing fh_End of its input
        input_fh.struct.fh_End.val = 0
        return 0

    monkeypatch.setattr("amitools.vamos.lib.dos.cli.run_sub_command", fake_run)
    assert lib.RunCommand(ctx, 0x10, 0, DEST_ADDR, 4) == 0
    # the faked EOF survives the buffer restore, so the shell sees EOF next
    assert input_fh.struct.fh_End.val == 0


def lib_dos_cli_run_command_bcpl_test(monkeypatch):
    mem = MockMemory()
    cpu = MockCPU()
    ctx = _make_ctx(mem, cpu)
    lib = DosLibrary()
    lib.seg_lists = {0x10: "prog"}

    input_fh = SimpleNamespace(buf=None)
    input_fh.setbuf = lambda s: setattr(input_fh, "buf", s)
    ctx.process.get_input = lambda: input_fh
    mem.w_cstr(DEST_ADDR, "arg1")

    # a BCPL command's segments bind GV[1]; the shell must run the binder and
    # enter the command through the BCPL call-in, not at its first byte
    seglist = object()
    ctx.seg_loader = SimpleNamespace(
        get_info=lambda b_addr: SimpleNamespace(command=None, seglist=seglist)
    )
    bound = []

    def install_segments(sl):
        bound.append(sl)
        return True

    # run_command mirrors the CLI fields into the GV around a BCPL command
    gv = {}

    ctx.dos_lib = SimpleNamespace(
        bcpl=SimpleNamespace(
            install_segments=install_segments,
            get_start=lambda: 0x500,
            set_slot=lambda index, val: gv.__setitem__(index, val),
            get_slot=lambda index: gv.get(index, 0),
        )
    )

    calls = []

    def fake_run(proc, prog_start, args, length, stack, bcpl_entry=None):
        calls.append(bcpl_entry)
        # a BCPL command that backgrounds the CLI (like C:EndCLI) writes
        # cli_Background through the Global Vector
        gv[145] = 1
        return 7

    monkeypatch.setattr("amitools.vamos.lib.dos.cli.run_sub_command", fake_run)
    assert lib.RunCommand(ctx, 0x10, 0, DEST_ADDR, 4) == 7
    # the binder saw the command's seglist and the runner got its START entry
    assert bound == [seglist]
    assert calls == [0x500]
    # the GV write reached the CLI struct (cli_Background is CLI long 11)
    cli = CLIStruct(mem, ctx.process.get_cli_struct())
    assert cli.cli_Background.val == 1


def lib_dos_cli_run_command_unknown_test():
    mem = MockMemory()
    cpu = MockCPU()
    ctx = _make_ctx(mem, cpu)
    lib = DosLibrary()
    lib.seg_lists = {}

    with pytest.raises(VamosInternalError):
        lib.RunCommand(ctx, 0x10, 0, DEST_ADDR, 0)


def _new_proc_ctx(mem, alloc, parent_addr=0):
    if parent_addr:
        exec_lib = SimpleNamespace(
            exec_lib=SimpleNamespace(
                this_task=SimpleNamespace(aptr=parent_addr),
            ),
        )
    else:
        exec_lib = None
    return SimpleNamespace(mem=mem, alloc=alloc, exec_lib=exec_lib, process=None)


def lib_dos_cli_new_proc_defaults_test():
    mem = MockMemory()
    alloc = MemoryAlloc(mem)
    ctx = _new_proc_ctx(mem, alloc)

    tags = TagList.alloc(alloc, (DosTag.NP_Entry, 0x4000))
    p = _new_proc_tags(ctx, tags)
    assert p["name"] == "New Process"
    assert p["entry_pc"] == 0x4000
    assert p["seglist_bptr"] == 0
    assert p["stack_size"] == 4000
    assert p["priority"] == 0
    # absent dir tags stay None: _spawn resolves them by duplicating the
    # caller's locks (or ZERO for a task)
    assert p["current_dir"] is None
    assert p["home_dir"] is None
    assert p["console_task"] == 0
    # a task (no parent) gets a NULL window pointer (RKRM)
    assert p["window_ptr"] == 0
    # handles are not resolved here: _spawn opens the NIL: defaults
    assert p["input_fh"] is None
    assert p["output_fh"] is None
    assert p["error_fh"] is None
    assert p["arguments"] is None
    # close input/output default to TRUE; error and free-seglist to FALSE
    assert p["flags"] & ProcessFlags.PRF_CLOSEINPUT
    assert p["flags"] & ProcessFlags.PRF_CLOSEOUTPUT
    assert not (p["flags"] & ProcessFlags.PRF_CLOSEERROR)
    assert not (p["flags"] & ProcessFlags.PRF_FREESEGLIST)
    assert not (p["flags"] & ProcessFlags.PRF_NOTIFYONDEATH)
    assert not (p["flags"] & ProcessFlags.PRF_FREEARGS)
    tags.free()


def lib_dos_cli_new_proc_tags_test():
    mem = MockMemory()
    alloc = MemoryAlloc(mem)
    ctx = _new_proc_ctx(mem, alloc)

    name = alloc.alloc_cstr("myproc")
    args = alloc.alloc_cstr("arg1 arg2")
    tags = TagList.alloc(
        alloc,
        (DosTag.NP_Entry, 0x4000),
        (DosTag.NP_Name, name.addr),
        (DosTag.NP_StackSize, 8192),
        (DosTag.NP_Priority, 7),
        (DosTag.NP_CurrentDir, 0x11),
        (DosTag.NP_HomeDir, 0x22),
        (DosTag.NP_Input, 0x33),
        (DosTag.NP_Output, 0x44),
        (DosTag.NP_Error, 0x55),
        (DosTag.NP_ConsoleTask, 0x66),
        (DosTag.NP_WindowPtr, 0x77),
        (DosTag.NP_Arguments, args.addr),
        (DosTag.NP_NotifyOnDeath, 1),
        (DosTag.NP_ExitCode, 0x88),
        (DosTag.NP_ExitData, 0x99),
        (DosTag.NP_FreeSegList, 0),
        (DosTag.NP_CloseInput, 0),
        (DosTag.NP_CloseOutput, 0),
        (DosTag.NP_CloseError, 0),
        (DosTag.NP_UserData, 0xAA),
        (DosTag.NP_Synchronous, 1),
    )
    p = _new_proc_tags(ctx, tags)
    assert p["name"] == "myproc"
    assert p["entry_pc"] == 0x4000
    assert p["stack_size"] == 8192
    assert p["priority"] == 7
    assert p["current_dir"] == 0x11
    assert p["home_dir"] == 0x22
    assert p["input_fh"] == 0x33
    assert p["output_fh"] == 0x44
    assert p["error_fh"] == 0x55
    assert p["console_task"] == 0x66
    assert p["window_ptr"] == 0x77
    assert p["arguments"] == "arg1 arg2"
    assert p["exit_code"] == 0x88
    assert p["exit_data"] == 0x99
    assert p["user_data"] == 0xAA
    assert p["notify_on_death"] == 1
    assert p["synchronous"] is True
    # the explicit close/seglist/arguments flags are honored
    assert not (p["flags"] & ProcessFlags.PRF_CLOSEINPUT)
    assert not (p["flags"] & ProcessFlags.PRF_CLOSEOUTPUT)
    assert not (p["flags"] & ProcessFlags.PRF_CLOSEERROR)
    assert not (p["flags"] & ProcessFlags.PRF_FREESEGLIST)
    assert p["flags"] & ProcessFlags.PRF_NOTIFYONDEATH
    assert p["flags"] & ProcessFlags.PRF_SYNCHRONOUS
    assert p["flags"] & ProcessFlags.PRF_FREEARGS
    tags.free()
    ctx.alloc.free_cstr(name)
    ctx.alloc.free_cstr(args)


def lib_dos_cli_new_proc_copy_vars_test():
    mem = MockMemory()
    alloc = MemoryAlloc(mem)
    ctx = _new_proc_ctx(mem, alloc)

    # NP_CopyVars defaults to TRUE
    tags = TagList.alloc(alloc, (DosTag.NP_Entry, 0x4000))
    assert _new_proc_tags(ctx, tags)["copy_vars"] is True
    tags.free()

    # an explicit 0 turns the copy off
    tags = TagList.alloc(alloc, (DosTag.NP_Entry, 0x4000), (DosTag.NP_CopyVars, 0))
    assert _new_proc_tags(ctx, tags)["copy_vars"] is False
    tags.free()

    # a non-zero value keeps it on
    tags = TagList.alloc(alloc, (DosTag.NP_Entry, 0x4000), (DosTag.NP_CopyVars, 1))
    assert _new_proc_tags(ctx, tags)["copy_vars"] is True
    tags.free()


def lib_dos_cli_new_proc_synchronous_test():
    mem = MockMemory()
    alloc = MemoryAlloc(mem)
    ctx = _new_proc_ctx(mem, alloc)

    # NP_Synchronous defaults to FALSE: no PRF_SYNCHRONOUS
    tags = TagList.alloc(alloc, (DosTag.NP_Entry, 0x4000))
    p = _new_proc_tags(ctx, tags)
    assert p["synchronous"] is False
    assert not (p["flags"] & ProcessFlags.PRF_SYNCHRONOUS)
    tags.free()

    # a non-zero value requests the synchronous wait
    tags = TagList.alloc(alloc, (DosTag.NP_Entry, 0x4000), (DosTag.NP_Synchronous, 1))
    p = _new_proc_tags(ctx, tags)
    assert p["synchronous"] is True
    assert p["flags"] & ProcessFlags.PRF_SYNCHRONOUS
    tags.free()


def lib_dos_cli_new_proc_cli_tags_test():
    mem = MockMemory()
    alloc = MemoryAlloc(mem)
    ctx = _new_proc_ctx(mem, alloc)

    # NP_Cli defaults to FALSE: no CLI, no PRF_FREECLI
    tags = TagList.alloc(alloc, (DosTag.NP_Entry, 0x4000))
    p = _new_proc_tags(ctx, tags)
    assert p["cli"] is False
    assert not (p["flags"] & ProcessFlags.PRF_FREECLI)
    assert p["path"] is None
    assert p["command_name"] is None
    tags.free()

    # NP_Cli requests a shell environment; NP_Path/NP_CommandName are read
    cname = alloc.alloc_cstr("mycmd")
    tags = TagList.alloc(
        alloc,
        (DosTag.NP_Entry, 0x4000),
        (DosTag.NP_Cli, 1),
        (DosTag.NP_Path, 0x1234),
        (DosTag.NP_CommandName, cname.addr),
    )
    p = _new_proc_tags(ctx, tags)
    assert p["cli"] is True
    assert p["flags"] & ProcessFlags.PRF_FREECLI
    assert p["path"] == 0x1234
    assert p["command_name"] == "mycmd"
    tags.free()
    alloc.free_cstr(cname)


def lib_dos_cli_new_proc_affinity_test():
    mem = MockMemory()
    alloc = MemoryAlloc(mem)
    ctx = _new_proc_ctx(mem, alloc)

    # NP_Affinity is an SMP-only tag: accepted and ignored on this single-CPU
    # emulation (AROS: "elsewhere it is accepted and ignored")
    tags = TagList.alloc(alloc, (DosTag.NP_Entry, 0x4000))
    base = _new_proc_tags(ctx, tags)
    tags.free()

    tags = TagList.alloc(
        alloc,
        (DosTag.NP_Entry, 0x4000),
        (DosTag.NP_Affinity, 0xFF),
    )
    p = _new_proc_tags(ctx, tags)
    tags.free()

    # parsing succeeds and the ignored tag changes nothing
    assert p == base


def lib_dos_cli_new_proc_seglist_test():
    mem = MockMemory()
    alloc = MemoryAlloc(mem)
    ctx = _new_proc_ctx(mem, alloc)

    tags = TagList.alloc(alloc, (DosTag.NP_SegList, 0x1234))
    p = _new_proc_tags(ctx, tags)
    # the entry is the first segment of the seglist
    assert p["entry_pc"] == (0x1234 << 2) + 4
    assert p["seglist_bptr"] == 0x1234
    tags.free()


def lib_dos_cli_new_proc_missing_entry_test():
    mem = MockMemory()
    alloc = MemoryAlloc(mem)
    ctx = _new_proc_ctx(mem, alloc)

    tags = TagList.alloc(alloc, (DosTag.NP_StackSize, 4096))
    assert _new_proc_tags(ctx, tags) is None
    tags.free()


def lib_dos_cli_new_proc_inherit_test():
    mem = MockMemory()
    alloc = MemoryAlloc(mem)
    parent = ProcessStruct(mem, PROC_ADDR)
    parent.task.node.pri.val = 9
    parent.current_dir.bptr = 0x11
    parent.home_dir.bptr = 0x22
    parent.console_task.aptr = 0x33
    parent.window_ptr.aptr = 0x44
    ctx = _new_proc_ctx(mem, alloc, parent_addr=PROC_ADDR)

    tags = TagList.alloc(alloc, (DosTag.NP_Entry, 0x4000))
    p = _new_proc_tags(ctx, tags)
    assert p["parent_addr"] == PROC_ADDR
    # priority defaults to 0 (RKRM); the console task is inherited from the
    # parent, while the absent dir tags stay None and are duplicated from the
    # parent by _spawn()
    assert p["priority"] == 0
    assert p["current_dir"] is None
    assert p["home_dir"] is None
    assert p["console_task"] == 0x33
    # the parent's window pointer is neither NULL nor -1, so the child gets NULL
    assert p["window_ptr"] == 0
    tags.free()


def lib_dos_cli_new_proc_window_ptr_test():
    mem = MockMemory()
    alloc = MemoryAlloc(mem)
    parent = ProcessStruct(mem, PROC_ADDR)
    ctx = _new_proc_ctx(mem, alloc, parent_addr=PROC_ADDR)

    # absent tag, parent window NULL -> copied
    parent.window_ptr.aptr = 0
    tags = TagList.alloc(alloc, (DosTag.NP_Entry, 0x4000))
    assert _new_proc_tags(ctx, tags)["window_ptr"] == 0
    tags.free()

    # absent tag, parent window -1 -> copied
    parent.window_ptr.aptr = 0xFFFFFFFF
    tags = TagList.alloc(alloc, (DosTag.NP_Entry, 0x4000))
    assert _new_proc_tags(ctx, tags)["window_ptr"] == 0xFFFFFFFF
    tags.free()

    # absent tag, parent window other -> NULL
    parent.window_ptr.aptr = 0x44
    tags = TagList.alloc(alloc, (DosTag.NP_Entry, 0x4000))
    assert _new_proc_tags(ctx, tags)["window_ptr"] == 0
    tags.free()

    # an explicit tag is installed as-is (even a real window pointer)
    tags = TagList.alloc(alloc, (DosTag.NP_Entry, 0x4000), (DosTag.NP_WindowPtr, 0x44))
    assert _new_proc_tags(ctx, tags)["window_ptr"] == 0x44
    tags.free()


def lib_dos_cli_new_proc_resolve_dir_test():
    class FakeLock:
        def __init__(self, b_addr):
            self.b_addr = b_addr

    class FakeLockMgr:
        def __init__(self, parent_lock=None, dup_addr=0x99):
            self.parent_lock = parent_lock
            self.dup_addr = dup_addr
            self.dups = 0

        def get_by_b_addr(self, b_addr):
            return self.parent_lock

        def dup_lock(self, lock):
            self.dups += 1
            return FakeLock(self.dup_addr) if self.dup_addr is not None else None

    # an explicit tag lock is absorbed by the child (no dup)
    mgr = FakeLockMgr()
    dos = SimpleNamespace(lock_mgr=mgr)
    assert _resolve_child_dir(dos, 0x11, 0x22, "current dir") == (0x11, True)
    assert mgr.dups == 0

    # an explicit ZERO is kept and owns nothing
    assert _resolve_child_dir(dos, 0, 0x22, "current dir") == (0, False)

    # an absent tag duplicates the caller's lock
    mgr = FakeLockMgr(parent_lock=FakeLock(0x22))
    dos = SimpleNamespace(lock_mgr=mgr)
    assert _resolve_child_dir(dos, None, 0x22, "current dir") == (0x99, True)
    assert mgr.dups == 1

    # no caller lock (a task) -> ZERO
    mgr = FakeLockMgr()
    dos = SimpleNamespace(lock_mgr=mgr)
    assert _resolve_child_dir(dos, None, 0, "current dir") == (0, False)
    assert mgr.dups == 0

    # a failed DupLock also yields ZERO and owns nothing
    mgr = FakeLockMgr(parent_lock=FakeLock(0x22), dup_addr=None)
    dos = SimpleNamespace(lock_mgr=mgr)
    assert _resolve_child_dir(dos, None, 0x22, "current dir") == (0, False)
    assert mgr.dups == 1


def lib_dos_cli_new_proc_resolve_fh_test():
    class FakeFH:
        b_addr = 0x99

    class FakeFileMgr:
        def __init__(self):
            self.opened = []

        def open(self, lock, path, mode):
            self.opened.append((path, mode))
            return FakeFH()

    dos = SimpleNamespace(file_mgr=FakeFileMgr())
    # an absent tag opens the NIL: default
    assert _resolve_child_fh(dos, None, "r", "input") == 0x99
    assert dos.file_mgr.opened == [("NIL:", "r")]
    # an explicit 0 (BNULL) is kept: no NIL: open (AROS behaviour)
    assert _resolve_child_fh(dos, 0, "r", "input") == 0
    assert dos.file_mgr.opened == [("NIL:", "r")]
    # a caller supplied handle is kept
    assert _resolve_child_fh(dos, 0x33, "r", "input") == 0x33
    assert dos.file_mgr.opened == [("NIL:", "r")]


# ----- SystemTagList redirection (Step 3) -----


class _RedirFH:
    def __init__(self, b_addr, mode):
        self.b_addr = b_addr
        self.mode = mode
        self.seeks = []

    def seek(self, pos, whence):
        self.seeks.append((pos, whence))


class _RedirFileMgr:
    """a file manager that records the redirection opens"""

    def __init__(self, fail=()):
        self.fail = set(fail)
        self.opened = []
        self.closed = []
        self.by_b = {}

    def open(self, lock, path, mode):
        if path in self.fail:
            return None
        fh = _RedirFH(0x100 + len(self.opened), mode)
        self.opened.append((lock, path, mode))
        self.by_b[fh.b_addr] = fh
        return fh

    def close(self, fh):
        self.closed.append(fh)

    def get_by_b_addr(self, b_addr):
        return self.by_b.get(b_addr)


def _parse_cmd(line):
    cl = CommandLine()
    assert cl.parse_line(line) == cl.LINE_OK
    return cl


def lib_dos_cli_resolve_redirection_test():
    # no redirection and no SYS tags -> nothing is resolved
    fm = _RedirFileMgr()
    dos = SimpleNamespace(file_mgr=fm)
    assert _resolve_redirection(dos, "LOCK", _parse_cmd("dir"), None) == (
        None,
        None,
        [],
    )
    assert fm.opened == []

    # '<' opens the input file read-only and owns it
    fm = _RedirFileMgr()
    dos = SimpleNamespace(file_mgr=fm)
    in_fh, out_fh, owned = _resolve_redirection(
        dos, "LOCK", _parse_cmd("type foo <in.txt"), None
    )
    assert fm.opened == [("LOCK", "in.txt", "r")]
    assert in_fh is owned[0]
    assert out_fh is None
    assert fm.closed == []

    # '>' truncates the output file
    fm = _RedirFileMgr()
    dos = SimpleNamespace(file_mgr=fm)
    in_fh, out_fh, owned = _resolve_redirection(
        dos, "LOCK", _parse_cmd("echo hi >out.txt"), None
    )
    assert fm.opened == [("LOCK", "out.txt", "w")]
    assert in_fh is None
    assert out_fh is owned[0]
    assert out_fh.seeks == []

    # '>>' opens read/write and seeks to the end so writes append
    fm = _RedirFileMgr()
    dos = SimpleNamespace(file_mgr=fm)
    in_fh, out_fh, owned = _resolve_redirection(
        dos, "LOCK", _parse_cmd("echo hi >>out.txt"), None
    )
    assert fm.opened == [("LOCK", "out.txt", "rw")]
    assert out_fh.seeks == [(0, 2)]

    # both redirections in one line
    fm = _RedirFileMgr()
    dos = SimpleNamespace(file_mgr=fm)
    in_fh, out_fh, owned = _resolve_redirection(
        dos, "LOCK", _parse_cmd("type foo <in.txt >out.txt"), None
    )
    assert fm.opened == [("LOCK", "in.txt", "r"), ("LOCK", "out.txt", "w")]
    assert owned == [in_fh, out_fh]

    # a failed input open yields None
    fm = _RedirFileMgr(fail=("in.txt",))
    dos = SimpleNamespace(file_mgr=fm)
    assert (
        _resolve_redirection(dos, "LOCK", _parse_cmd("type foo <in.txt"), None) is None
    )
    assert fm.closed == []

    # a failed output open yields None and closes the input already opened
    fm = _RedirFileMgr(fail=("out.txt",))
    dos = SimpleNamespace(file_mgr=fm)
    assert (
        _resolve_redirection(dos, "LOCK", _parse_cmd("type foo <in.txt >out.txt"), None)
        is None
    )
    assert len(fm.closed) == 1


def lib_dos_cli_resolve_redirection_sys_tags_test():
    mem = MockMemory()
    alloc = MemoryAlloc(mem)

    # SYS_Input/SYS_Output are used when the command line has no redirection
    fm = _RedirFileMgr()
    fm.by_b[0x55] = "IN"
    fm.by_b[0x66] = "OUT"
    dos = SimpleNamespace(file_mgr=fm)
    tag_list = TagList.alloc(alloc, (DosTag.SYS_Input, 0x55), (DosTag.SYS_Output, 0x66))
    assert _resolve_redirection(dos, "LOCK", _parse_cmd("dir"), tag_list) == (
        "IN",
        "OUT",
        [],
    )
    # the SYS handles are not opened here, so nothing is owned
    assert fm.opened == []

    # a command line redirection wins over the SYS tags
    fm = _RedirFileMgr()
    fm.by_b[0x55] = "IN"
    fm.by_b[0x66] = "OUT"
    dos = SimpleNamespace(file_mgr=fm)
    in_fh, out_fh, owned = _resolve_redirection(
        dos, "LOCK", _parse_cmd("type foo <in.txt >out.txt"), tag_list
    )
    assert fm.opened == [("LOCK", "in.txt", "r"), ("LOCK", "out.txt", "w")]
    assert in_fh is owned[0] and out_fh is owned[1]
    tag_list.free()


def lib_dos_cli_system_tag_list_redir_test(monkeypatch):
    from amitools.vamos.lib.dos import cli

    mem = MockMemory()
    fm = _RedirFileMgr()
    ctx = SimpleNamespace(
        mem=mem,
        process=SimpleNamespace(
            is_native_shell=lambda: False,
            cwd_lock="LOCK",
            cwd="root:",
        ),
        scheduler="SCHED",
        runner="RUNNER",
    )
    dos = SimpleNamespace(file_mgr=fm)
    captured = {}

    class FakeProcess:
        def __init__(
            self,
            call_ctx,
            binary,
            arg_str,
            input_fh=None,
            output_fh=None,
            cwd=None,
            cwd_lock=None,
        ):
            self.ok = True
            captured.update(
                binary=binary,
                arg_str=arg_str,
                input_fh=input_fh,
                output_fh=output_fh,
                cwd=cwd,
                cwd_lock=cwd_lock,
            )

        def free(self):
            pass

    monkeypatch.setattr(cli, "BinProcess", FakeProcess)
    monkeypatch.setattr(
        cli, "run_sub_process", lambda sched, runner, proc, on_exit=None: 0
    )

    # '<in >out' opens both files, passes them to the process and closes them
    assert cli.system_tag_list(dos, ctx, "type foo <in.txt >out.txt", None) == 0
    assert fm.opened == [("LOCK", "in.txt", "r"), ("LOCK", "out.txt", "w")]
    assert captured["binary"] == "type"
    assert captured["arg_str"].strip() == "foo"
    assert captured["input_fh"].mode == "r"
    assert captured["output_fh"].mode == "w"
    assert fm.closed == [captured["input_fh"], captured["output_fh"]]

    # a failing redirection aborts before the process is created
    captured.clear()
    fm.opened.clear()
    fm.closed.clear()
    fm.fail = {"in.txt"}
    assert cli.system_tag_list(dos, ctx, "type foo <in.txt", None) == 10
    assert captured == {}

    # a SYS_Output tag is passed through and not closed by SystemTagList
    alloc = MemoryAlloc(mem)
    fm.fail = set()
    fm.by_b[0x77] = "OUT"
    tag_list = TagList.alloc(alloc, (DosTag.SYS_Output, 0x77))
    captured.clear()
    fm.closed.clear()
    assert cli.system_tag_list(dos, ctx, "dir", tag_list) == 0
    assert captured["input_fh"] is None
    assert captured["output_fh"] == "OUT"
    assert fm.closed == []
    tag_list.free()


# ----- SystemTagList SYS_UserShell (NewCLI/NewShell) -----


class _AsyncScheduler:
    """a scheduler stub that records the tasks added to it"""

    def __init__(self):
        self.added = []

    def add_task(self, task):
        self.added.append(task)


def _user_shell_ctx():
    return SimpleNamespace(
        scheduler=_AsyncScheduler(),
        runner="RUNNER",
        shell_bin="wb:l/Shell-Seg",
        shell_from="work:startup",
        shell_exit=False,
        process=SimpleNamespace(
            is_native_shell=lambda: False,
            cwd="root:",
            cwd_lock="LOCK",
        ),
    )


class _FakeShellProcess:
    """capture how run_user_shell builds the shell process"""

    captured = {}

    def __init__(
        self,
        ctx,
        binary,
        arg_str,
        input_fh=None,
        output_fh=None,
        cwd=None,
        cwd_lock=None,
        shell_from=None,
        shell_exit=False,
        cmd_stream_fh=None,
        load_error=True,
    ):
        self.ok = True
        _FakeShellProcess.captured = dict(
            ctx=ctx,
            binary=binary,
            arg_str=arg_str,
            input_fh=input_fh,
            output_fh=output_fh,
            cwd=cwd,
            cwd_lock=cwd_lock,
            shell_from=shell_from,
            shell_exit=shell_exit,
            cmd_stream_fh=cmd_stream_fh,
        )

    def get_sched_task(self):
        return "SHELL_TASK"

    def get_local_vars(self):
        return None

    def free(self):
        pass


def lib_dos_cli_user_shell_sync_test(monkeypatch):
    mem = MockMemory()
    alloc = MemoryAlloc(mem)
    ctx = _user_shell_ctx()
    dos = SimpleNamespace(file_mgr=_RedirFileMgr(), local_vars={})
    calls = []

    monkeypatch.setattr(cli, "ShellProcess", _FakeShellProcess)
    monkeypatch.setattr(
        cli,
        "run_sub_process",
        lambda sched, runner, proc, on_exit=None: calls.append(proc) or 7,
    )

    # a command string runs through the shell, which then exits
    tag_list = TagList.alloc(alloc, (DosTag.SYS_UserShell, 1))
    assert cli.system_tag_list(dos, ctx, "dir work:", tag_list) == 7
    cap = _FakeShellProcess.captured
    assert cap["binary"] == "wb:l/Shell-Seg"
    assert cap["arg_str"] == "dir work:"
    assert cap["cwd"] == "root:"
    # running a command through the shell does not read the startup file
    assert cap["shell_from"] is None
    assert cap["shell_exit"] is True
    assert len(calls) == 1
    tag_list.free()

    # a NULL command opens an interactive shell using the configured startup
    tag_list = TagList.alloc(alloc, (DosTag.SYS_UserShell, 1))
    assert cli.system_tag_list(dos, ctx, "", tag_list) == 7
    cap = _FakeShellProcess.captured
    assert cap["arg_str"] == ""
    assert cap["shell_from"] == "work:startup"
    assert cap["shell_exit"] is False
    tag_list.free()


def lib_dos_cli_user_shell_cmd_stream_test(monkeypatch):
    mem = MockMemory()
    alloc = MemoryAlloc(mem)
    ctx = _user_shell_ctx()
    ctx.mem = mem
    fm = _RedirFileMgr()
    fm.by_b[0x44] = "CMDSTREAM"
    fm.by_b[0x55] = "OUT"
    dos = SimpleNamespace(file_mgr=fm, local_vars={})

    monkeypatch.setattr(cli, "ShellProcess", _FakeShellProcess)
    monkeypatch.setattr(
        cli, "run_sub_process", lambda sched, runner, proc, on_exit=None: 0
    )

    name = alloc.alloc_cstr("CONSOLE:")
    tag_list = TagList.alloc(
        alloc,
        (DosTag.SYS_UserShell, 1),
        (DosTag.SYS_CmdStream, 0x44),
        (DosTag.SYS_Output, 0x55),
        (DosTag.SYS_InName, name.addr),
    )
    assert cli.system_tag_list(dos, ctx, "", tag_list) == 0
    cap = _FakeShellProcess.captured
    # SYS_CmdStream becomes the shell's command file, SYS_Output its output
    assert cap["cmd_stream_fh"] == "CMDSTREAM"
    assert cap["output_fh"] == "OUT"
    # an openable SYS_InName (CONSOLE:) becomes the shell's input
    assert cap["input_fh"] is not None
    tag_list.free()
    alloc.free_cstr(name)

    # a window-spec SYS_InName (CON:0/...) cannot be opened: inherit the input
    fm.fail = {"CON:0/50//130/Shell/CLOSE"}
    name = alloc.alloc_cstr("CON:0/50//130/Shell/CLOSE")
    tag_list = TagList.alloc(
        alloc, (DosTag.SYS_UserShell, 1), (DosTag.SYS_InName, name.addr)
    )
    assert cli.system_tag_list(dos, ctx, "", tag_list) == 0
    assert _FakeShellProcess.captured["input_fh"] is None
    tag_list.free()
    alloc.free_cstr(name)


def lib_dos_cli_user_shell_flag_zero_test(monkeypatch):
    mem = MockMemory()
    alloc = MemoryAlloc(mem)
    ctx = _user_shell_ctx()
    dos = SimpleNamespace(file_mgr=_RedirFileMgr())
    built = {"shell": False, "bin": False}

    class _FakeShellProcess:
        def __init__(self, *a, **k):
            built["shell"] = True

    class _FakeBinProcess:
        def __init__(self, *a, **k):
            built["bin"] = True
            self.ok = True

    monkeypatch.setattr(cli, "ShellProcess", _FakeShellProcess)
    monkeypatch.setattr(cli, "BinProcess", _FakeBinProcess)
    monkeypatch.setattr(
        cli, "run_sub_process", lambda sched, runner, proc, on_exit=None: 0
    )

    # SYS_UserShell=0 is not a user shell request: the normal binary path runs
    tag_list = TagList.alloc(alloc, (DosTag.SYS_UserShell, 0))
    assert cli.system_tag_list(dos, ctx, "dir", tag_list) == 0
    assert built == {"shell": False, "bin": True}
    tag_list.free()


def lib_dos_cli_user_shell_missing_fallback_test(monkeypatch):
    # a plain program that passes SYS_UserShell only to get shell semantics
    # (e.g. SAS/C smake running its recipes) must still run its command when no
    # user shell seglist is configured: the request falls back to the ordinary
    # binary path. A new interactive shell (no command) cannot fall back.
    mem = MockMemory()
    alloc = MemoryAlloc(mem)
    ctx = _user_shell_ctx()
    dos = SimpleNamespace(file_mgr=_RedirFileMgr())
    built = {"shell": False, "bin": False}

    class _FailingShellProcess:
        def __init__(self, *a, **k):
            built["shell"] = True
            self.ok = False

    class _FakeBinProcess:
        def __init__(self, *a, **k):
            built["bin"] = True
            self.ok = True

    monkeypatch.setattr(cli, "ShellProcess", _FailingShellProcess)
    monkeypatch.setattr(cli, "BinProcess", _FakeBinProcess)
    monkeypatch.setattr(
        cli, "run_sub_process", lambda sched, runner, proc, on_exit=None: 0
    )

    # a command runs as an ordinary process when the shell cannot be opened
    tag_list = TagList.alloc(alloc, (DosTag.SYS_UserShell, 1))
    assert cli.system_tag_list(dos, ctx, "dir work:", tag_list) == 0
    assert built == {"shell": True, "bin": True}
    tag_list.free()

    # an interactive new shell (NULL command) has no fallback: RETURN_ERROR
    built.update(shell=False, bin=False)
    tag_list = TagList.alloc(alloc, (DosTag.SYS_UserShell, 1))
    assert cli.system_tag_list(dos, ctx, "", tag_list) == 10
    assert built == {"shell": True, "bin": False}
    tag_list.free()


def lib_dos_cli_user_shell_native_run_test(monkeypatch):
    # the shell's Run/Execute built-ins call SystemTagList with SYS_UserShell,
    # a NULL command and a hand-crafted SYS_Input handle (no NewCLI tags).
    # Those must run through the *current* shell, not open a new shell process:
    # the new-shell predicate must be False even though SYS_UserShell is set.
    mem = MockMemory()
    alloc = MemoryAlloc(mem)
    ctx = _user_shell_ctx()
    tag_list = TagList.alloc(alloc, (DosTag.SYS_UserShell, 1), (DosTag.SYS_Input, 0x99))
    # a plain (non-shell) caller always gets a new shell
    assert cli._user_shell_requested(tag_list) is True
    assert cli._new_shell_launch(ctx, None, tag_list) is True
    # a native shell caller with only a SYS_Input handle runs through the
    # current shell instead
    ctx.process = SimpleNamespace(is_native_shell=lambda: True)
    assert cli._new_shell_launch(ctx, None, tag_list) is False
    # ... but a command string marks a *program* the shell runs inline (the
    # RunCommand overload keeps is_native_shell() true): that gets a real shell
    assert cli._new_shell_launch(ctx, "dir work:", tag_list) is True
    tag_list.free()

    # any NewCLI/NewShell tag makes a native shell open a new shell process
    for tag in (DosTag.SYS_Asynch, DosTag.SYS_CmdStream, DosTag.SYS_InName):
        tag_list = TagList.alloc(alloc, (DosTag.SYS_UserShell, 1), (tag, 1))
        assert cli._new_shell_launch(ctx, None, tag_list) is True
        tag_list.free()
    # no tag list is never a user-shell request
    assert cli._new_shell_launch(ctx, None, None) is False


def lib_dos_cli_user_shell_native_command_shell_test(monkeypatch):
    # a *program* the shell's task runs (RunCommand overloads the shell's task,
    # so is_native_shell() is still true) that passes SYS_UserShell with a
    # command string is not a shell built-in: like a plain program it must get
    # a real user shell, so the command runs with full shell semantics (built-
    # ins, redirection, ...). That is how SAS/C smake runs a recipe.
    mem = MockMemory()
    alloc = MemoryAlloc(mem)
    ctx = _user_shell_ctx()
    ctx.mem = mem
    ctx.process = SimpleNamespace(
        is_native_shell=lambda: True,
        cwd="root:",
        cwd_lock="LOCK",
    )
    dos = SimpleNamespace(file_mgr=_RedirFileMgr(), local_vars={})
    built = {"shell": False}

    class _TrackingShellProcess(_FakeShellProcess):
        def __init__(self, *a, **k):
            built["shell"] = True
            super().__init__(*a, **k)

    monkeypatch.setattr(cli, "ShellProcess", _TrackingShellProcess)
    monkeypatch.setattr(
        cli, "run_sub_process", lambda sched, runner, proc, on_exit=None: 7
    )

    tag_list = TagList.alloc(alloc, (DosTag.SYS_UserShell, 1))
    assert cli.system_tag_list(dos, ctx, "dir work:", tag_list) == 7
    assert built["shell"] is True
    assert _FakeShellProcess.captured["arg_str"] == "dir work:"
    tag_list.free()


def lib_dos_cli_user_shell_return_code_test(monkeypatch):
    # _run_user_shell reports the command's return code, which a user shell
    # stores in its RC variable -- *not* the shell process's own exit code
    # (the 3.9 shell leaves its endcli status, e.g. 132/3972).  The shell keeps
    # its variables in its own table (proc._local_vars), which is read here.
    mem = MockMemory()
    alloc = MemoryAlloc(mem)
    ctx = _user_shell_ctx()
    ctx.mem = mem
    proc = SimpleNamespace(_local_vars={})
    node = SimpleNamespace(lv_Value=SimpleNamespace(aptr=0))
    # no RC variable: fall back to the shell's own exit code
    assert cli._shell_rc(ctx, proc, 3972) == 3972
    # an RC variable holds the command's code as a string
    value = alloc.alloc_cstr("10")
    node.lv_Value.aptr = value.addr
    proc._local_vars[("rc", 0)] = node
    assert cli._shell_rc(ctx, proc, 3972) == 10
    # a non-numeric RC is ignored
    alloc.free_cstr(value)
    value = alloc.alloc_cstr("nope")
    node.lv_Value.aptr = value.addr
    assert cli._shell_rc(ctx, proc, 3972) == 3972
    alloc.free_cstr(value)


def lib_dos_cli_run_sub_process_on_exit_test():
    # run_sub_process calls on_exit(proc, ret_code) just before freeing the
    # process and reports the value it returns: a shell reads its RC variable
    # and releases its variable table there.
    events = []

    class _Scheduler:
        cur_task = "CUR"

        def get_running_task(self):
            return None

        def _report_event(self, *args):
            events.append(args)

    class _Proc:
        def __init__(self):
            self.freed = False

        def get_sched_task(self):
            return SimpleNamespace(get_code=lambda: "CODE")

        def free(self):
            self.freed = True

    proc = _Proc()
    seen = []

    def on_exit(p, ret_code):
        seen.append((p, ret_code))
        return 42

    rc = cli.run_sub_process(
        _Scheduler(),
        lambda code: SimpleNamespace(regs={REG_D0: 5}),
        proc,
        on_exit=on_exit,
    )
    assert rc == 42
    assert seen == [(proc, 5)]
    assert proc.freed is True


def lib_dos_cli_user_shell_native_newcli_test(monkeypatch):
    # the same caller *with* a NewCLI tag (SYS_Asynch) opens a new shell
    mem = MockMemory()
    alloc = MemoryAlloc(mem)
    ctx = _user_shell_ctx()
    ctx.process = SimpleNamespace(is_native_shell=lambda: True, cwd="root:")
    dos = SimpleNamespace(file_mgr=_RedirFileMgr(), child_procs={})

    monkeypatch.setattr(cli, "ShellProcess", _FakeShellProcess)

    tag_list = TagList.alloc(alloc, (DosTag.SYS_UserShell, 1), (DosTag.SYS_Asynch, 1))
    assert cli.system_tag_list(dos, ctx, "", tag_list) == 0
    assert _FakeShellProcess.captured["binary"] == "wb:l/Shell-Seg"
    assert ctx.scheduler.added == ["SHELL_TASK"]
    tag_list.free()

    mem = MockMemory()
    alloc = MemoryAlloc(mem)
    ctx = _user_shell_ctx()
    dos = SimpleNamespace(file_mgr=_RedirFileMgr(), child_procs={})

    monkeypatch.setattr(cli, "ShellProcess", _FakeShellProcess)

    tag_list = TagList.alloc(alloc, (DosTag.SYS_UserShell, 1), (DosTag.SYS_Asynch, 1))
    # SYS_Asynch returns immediately (0 = success) without blocking
    assert cli.system_tag_list(dos, ctx, "", tag_list) == 0
    # the shell process is registered for child_proc_event and scheduled
    assert isinstance(dos.child_procs["SHELL_TASK"], _FakeShellProcess)
    assert ctx.scheduler.added == ["SHELL_TASK"]
    tag_list.free()


def lib_dos_cli_user_shell_no_scheduler_test(monkeypatch):
    mem = MockMemory()
    alloc = MemoryAlloc(mem)
    ctx = _user_shell_ctx()
    ctx.scheduler = None
    dos = SimpleNamespace(file_mgr=_RedirFileMgr(), child_procs={})

    monkeypatch.setattr(cli, "ShellProcess", _FakeShellProcess)

    tag_list = TagList.alloc(alloc, (DosTag.SYS_UserShell, 1), (DosTag.SYS_Asynch, 1))
    # without a scheduler the async request cannot be honored
    assert cli.system_tag_list(dos, ctx, "", tag_list) == 10
    assert dos.child_procs == {}
    tag_list.free()


# ----- the shell's Run built-in outside a shell (issue #216) -----


def _run_ctx(existing):
    """a ctx whose command path holds only the commands in ``existing``"""
    opened = []

    class _Opener:
        def open(self, path, lock):
            if path.split(":")[-1].lower() in existing:
                fobj = SimpleNamespace(close=lambda: opened.append(path))
                return fobj
            return None

    path_mgr = SimpleNamespace(
        ami_command_paths=lambda lock, name: ["c:" + name, "sys:" + name]
    )
    seg_loader = SimpleNamespace(file_opener=_Opener())
    return SimpleNamespace(path_mgr=path_mgr, seg_loader=seg_loader), opened


@pytest.mark.parametrize("name", ["Run", "run", "RUN"])
def dos_cli_run_builtin_without_command_test(name):
    # the 2.0+ shell builds Run in: there is no C:Run to load
    ctx, _ = _run_ctx(existing=())
    assert cli._is_run_builtin(ctx, None, name) is True


def dos_cli_run_command_on_path_test():
    # a real Run command (the 1.3 C:Run) is run like any other command
    ctx, opened = _run_ctx(existing=("run",))
    assert cli._is_run_builtin(ctx, None, "Run") is False
    # the probe does not leave the file open
    assert opened == ["c:Run"]


def dos_cli_run_builtin_other_command_test():
    ctx, _ = _run_ctx(existing=())
    assert cli._is_run_builtin(ctx, None, "Runner") is False
    assert cli._is_run_builtin(ctx, None, "c:list") is False
