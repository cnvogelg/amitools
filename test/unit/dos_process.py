"""DOS process classes: the ``self.proc`` dedup and the process subclasses.

Step 2 of the shell refactor folded the old ``self.this_task`` ProcessStruct
view into ``self.proc`` (the ``libtypes.Process`` allocated by ``DosProcess``)
and dropped the duplicated dir/var/cli accessors.  Step 3 added ``BinProcess``
for the single-binary path, Step 4 ``ShellProcess`` for the shell path and
Step 7 removed the ``this_task`` compat alias entirely.  These tests pin them
down without needing a full vamos context.
"""

from types import SimpleNamespace

from amitools.vamos.lib.dos.process import BinProcess, ProcessBase, ShellProcess
from amitools.vamos.lib.dos.bcpl import BcplGlobVec
from amitools.vamos.lib.lexec.port_manager import PortManager
from amitools.vamos.libcore.bcpl import BCPL_FRAME_SIZE
from amitools.vamos.libstructs import CLIStruct, DosPacketStruct, MessageStruct
from amitools.vamos.loader import BcplTable
from amitools.vamos.machine import (
    Machine,
    REG_A0,
    REG_A1,
    REG_A2,
    REG_A3,
    REG_A4,
    REG_A5,
    REG_A6,
    REG_D0,
    REG_D1,
    REG_D2,
)
from amitools.vamos.mem import MemoryAlloc
from amitools.vamos.task import DosProcess


class _Proc:
    def __init__(self):
        self.pr_CIS = SimpleNamespace(aptr=0)
        self.pr_COS = SimpleNamespace(aptr=0)
        self.pr_Arguments = SimpleNamespace(aptr=0)


class _FileMgr:
    def __init__(self):
        self.files = {0x10: "in", 0x20: "out"}

    def get_by_b_addr(self, b_addr):
        return self.files.get(b_addr)


def _make_process():
    proc = _Proc()
    file_mgr = _FileMgr()
    ctx = SimpleNamespace(dos_lib=SimpleNamespace(file_mgr=file_mgr))
    p = ProcessBase.__new__(ProcessBase)
    p.ctx = ctx
    p.proc = proc
    return p, proc, file_mgr


def dos_process_no_this_task_alias_test():
    # Step 7 dropped the old this_task compat alias: accessors use self.proc
    assert not hasattr(ProcessBase, "this_task")
    p, proc, _ = _make_process()
    assert p.proc is proc


def dos_process_stream_accessors_test():
    p, proc, file_mgr = _make_process()
    in_fh = SimpleNamespace(b_addr=0x10)
    out_fh = SimpleNamespace(b_addr=0x20)

    p.set_input(in_fh)
    assert proc.pr_CIS.aptr == 0x10 << 2
    p.set_output(out_fh)
    assert proc.pr_COS.aptr == 0x20 << 2

    assert p.get_input() == "in"
    assert p.get_output() == "out"

    # BNULL clears the field instead of writing a handle
    p.set_input(None)
    p.set_output(None)
    assert proc.pr_CIS.aptr == 0
    assert proc.pr_COS.aptr == 0


def dos_process_arg_str_accessors_test():
    p, proc, _ = _make_process()
    p.set_arg_str_ptr(0x1234)
    assert proc.pr_Arguments.aptr == 0x1234
    assert p.get_arg_str_ptr() == 0x1234


def dos_process_inherited_accessors_test():
    # the dir/var/cli accessors are no longer duplicated in ProcessBase
    for name in (
        "get_current_dir",
        "set_current_dir",
        "get_home_dir",
        "set_home_dir",
        "get_local_vars",
        "get_cli_struct",
    ):
        assert getattr(ProcessBase, name) is getattr(DosProcess, name)


# ----- BinProcess (single binary + uCLI) -----


class _FakeFH:
    def __init__(self, b_addr):
        self.b_addr = b_addr
        self.buf = None
        self.prebuf = None
        self.tail = None
        self.mem = SimpleNamespace(addr=b_addr << 2)

    def setbuf(self, data):
        self.buf = data

    def setprebuf(self, data):
        self.prebuf = data

    def settail(self, data):
        self.tail = data


class _FakeLock:
    def __init__(self, b_addr, ami_path, mem_addr):
        self.b_addr = b_addr
        self.ami_path = ami_path
        self.mem = SimpleNamespace(addr=mem_addr)


class _FakeLockMgr:
    def __init__(self):
        self.released = []

    def create_lock(self, lock, name, exclusive):
        return _FakeLock(0x40, name, 0x7000)

    def release_lock(self, lock):
        self.released.append(lock)

    def get_by_b_addr(self, b_addr):
        return None


class _FakeSeglist:
    def __init__(self, start):
        self.start = start

    def get_segment(self):
        return SimpleNamespace(get_addr=lambda: self.start)

    def __iter__(self):
        return iter([SimpleNamespace(name="seg")])


class _FakeSegLoader:
    def __init__(self, start):
        self.start = start
        self.unloaded = []

    def load_ami_seglist(self, path, lock):
        return 0x5000

    def get_info(self, b_addr):
        return SimpleNamespace(seglist=_FakeSeglist(self.start))

    def unload_seglist(self, b_addr):
        self.unloaded.append(b_addr)


class _FakePathMgr:
    def ami_name_of_path(self, lock, path):
        return path.replace(":", "/").rsplit("/", 1)[-1]

    def ami_command_paths(self, lock, path):
        return [path]

    def ami_dir_of_path(self, lock, path):
        return "root:"

    def ami_volume_of_path(self, path):
        return "root"

    def get_cmd_paths(self):
        return ["C:", "work:"]


class _BinCtx:
    def __init__(self):
        self.machine = Machine()
        self.alloc = MemoryAlloc.for_machine(self.machine)
        self.mem = self.machine.get_mem()
        self.lock_mgr = _FakeLockMgr()
        self.seg_loader = _FakeSegLoader(0x5010)
        self.path_mgr = _FakePathMgr()
        self.dos_lib = SimpleNamespace(
            lock_mgr=self.lock_mgr,
            handler_mgr=None,
            file_mgr=None,
        )
        self.input_fh = _FakeFH(0x10)
        self.output_fh = _FakeFH(0x20)
        # minimal CLI process table (the real one lives in DosLibCtx)
        self.cli_procs = {}

    def register_cli_proc(self, proc):
        num = 1
        while num in self.cli_procs:
            num += 1
        self.cli_procs[num] = proc
        return num

    def unregister_cli_proc(self, num):
        self.cli_procs.pop(num, None)

    def cleanup(self):
        assert self.alloc.is_all_free()
        self.machine.cleanup()


def dos_bin_process_regs_and_cli_test():
    ctx = _BinCtx()
    arg_str = "arg1 arg2\n"
    proc = BinProcess(
        ctx,
        "root:prog",
        arg_str,
        input_fh=ctx.input_fh,
        output_fh=ctx.output_fh,
        stack_size=4096,
    )
    try:
        assert proc.ok
        assert proc.get_program_name() == "prog"
        assert proc.is_native_shell() is False
        # the non-shell path never builds the shell packet / entry offset
        assert not hasattr(proc, "shell_start")
        assert not hasattr(proc, "shell_packet")

        # args: D0=len, A0=arg buffer, string visible to ReadItem()
        assert proc.arg_len == len(arg_str)
        assert ctx.mem.r_cstr(proc.arg_base) == arg_str
        assert proc.get_arg_str_ptr() == proc.arg_base
        assert ctx.input_fh.buf == arg_str

        regs = proc.get_sched_task().get_code().set_regs
        assert regs[REG_D0] == proc.arg_len
        assert regs[REG_A0] == proc.arg_base
        assert regs[REG_D2] == 4096
        # the C path leaves the BCPL registers unset
        assert REG_A2 not in regs
        assert REG_A5 not in regs
        assert REG_A6 not in regs
        assert REG_D1 not in regs

        # uCLI fields
        cli = CLIStruct(ctx.mem, proc.get_cli_struct())
        assert cli.cli_DefaultStack.val == 4096 // 4
        assert cli.cli_FailLevel.val == 10
        assert cli.cli_StandardInput.aptr == 0x10 << 2
        assert cli.cli_CurrentInput.aptr == 0x10 << 2
        assert cli.cli_StandardOutput.aptr == 0x20 << 2
        assert cli.cli_CurrentOutput.aptr == 0x20 << 2
        assert ctx.mem.r_bstr(cli.cli_Prompt.aptr) == "%N.%S> "
        assert ctx.mem.r_bstr(cli.cli_SetName.aptr) == "SYS:"
        assert ctx.mem.r_bstr(cli.cli_CommandName.aptr) == "prog"
        # the command path chain is built (C: skipped, work: linked)
        assert cli.cli_CommandDir.aptr != 0

        # the Process struct points at the same CLI and streams
        assert proc.proc.pr_CLI.aptr == proc.get_cli_struct()
        assert proc.proc.pr_CIS.aptr == 0x10 << 2
        assert proc.proc.pr_COS.aptr == 0x20 << 2
        # cli_Module names the program's own seglist (RKRM AmigaDOS "Command
        # Line Interface"): LoadResource re-runs its module through
        # CreateNewProc(NP_SegList=cli_Module)
        assert proc.bin_seg_list == 0x5000
        assert cli.cli_Module.bptr == proc.bin_seg_list
    finally:
        proc.free()
        ctx.cleanup()


def dos_bin_process_free_test():
    ctx = _BinCtx()
    proc = BinProcess(
        ctx,
        "root:prog",
        "x\n",
        input_fh=ctx.input_fh,
        output_fh=ctx.output_fh,
    )
    proc.free()
    # free() released the home lock and unloaded the binary
    assert ctx.seg_loader.unloaded == [0x5000]
    assert ctx.lock_mgr.released
    # all allocated memory is back (cleanup asserts is_all_free)
    ctx.cleanup()


# ----- BinProcess console instance (step 3) -----


class _ConsoleInstance:
    """a minimal console handler instance: a handler plus its packet port."""

    def __init__(self, port):
        self.port = port
        self.handler = SimpleNamespace()


class _ConsoleFileMgr:
    """a file manager with the console-instance API, for the console plumbing."""

    def __init__(self, default_instance):
        self.default_instance = default_instance
        self.console_pairs = {}

    def get_console_instance(self, instance=None):
        if instance is not None:
            return instance
        return self.default_instance

    def console_handles(self, instance=None):
        return self.console_pairs[self.get_console_instance(instance)]


def dos_process_console_instance_test():
    default_inst = _ConsoleInstance(0xC0)
    ctx = _BinCtx()
    ctx.file_mgr = _ConsoleFileMgr(default_inst)
    ctx.dos_lib = SimpleNamespace(
        lock_mgr=ctx.lock_mgr, handler_mgr=None, file_mgr=ctx.file_mgr
    )
    std_in = _FakeFH(0x70)
    std_out = _FakeFH(0x80)
    ctx.file_mgr.console_pairs[default_inst] = (std_in, std_out)

    # no instance supplied: the process takes the file manager's default, and
    # its pr_ConsoleTask is that instance's packet port
    proc = BinProcess(ctx, "root:prog", "x\n")
    try:
        assert proc.ok
        assert proc.console_instance is default_inst
        assert proc.input_fh is std_in
        assert proc.output_fh is std_out
        assert proc.proc.pr_ConsoleTask.aptr == 0xC0
        assert proc.proc.pr_CIS.aptr == 0x70 << 2
        assert proc.proc.pr_COS.aptr == 0x80 << 2
    finally:
        proc.free()

    # a supplied instance overrides the default for the task port and handles
    other_inst = _ConsoleInstance(0xD0)
    other_in = _FakeFH(0x90)
    other_out = _FakeFH(0xA0)
    ctx.file_mgr.console_pairs[other_inst] = (other_in, other_out)
    proc2 = BinProcess(ctx, "root:prog", "x\n", console_instance=other_inst)
    try:
        assert proc2.ok
        assert proc2.console_instance is other_inst
        assert proc2.input_fh is other_in
        assert proc2.output_fh is other_out
        assert proc2.proc.pr_ConsoleTask.aptr == 0xD0
        assert proc2.proc.pr_CIS.aptr == 0x90 << 2
        assert proc2.proc.pr_COS.aptr == 0xA0 << 2
    finally:
        proc2.free()
    ctx.cleanup()


# ----- ShellProcess (shell seg + startup packet) -----


class _FakeFileMgr:
    def __init__(self, startup_fh=None):
        self.startup_fh = startup_fh
        self.nil_fh = _FakeFH(0x50)
        self.dup_fh = _FakeFH(0x60)
        self.opened = []
        self.handles = {}
        self.closed = []

    def register(self, fh):
        self.handles[fh.b_addr] = fh
        return fh

    def open(self, lock, name, mode):
        self.opened.append((name, mode))
        if name == "NIL:":
            return self.nil_fh
        return self.startup_fh

    def dup_input_handle(self, fh):
        return self.dup_fh

    def get_by_b_addr(self, b_addr):
        return self.handles.get(b_addr)

    def close(self, fh):
        self.closed.append(fh)
        self.handles.pop(fh.b_addr, None)


class _ShellCtx(_BinCtx):
    def __init__(self, startup_fh=None):
        super().__init__()
        self.file_mgr = _FakeFileMgr(startup_fh)
        self.dos_lib = SimpleNamespace(
            lock_mgr=self.lock_mgr,
            handler_mgr=None,
            file_mgr=self.file_mgr,
        )
        self.exec_lib = SimpleNamespace(port_mgr=PortManager(self.alloc))


def dos_shell_process_regs_packet_and_cli_test():
    startup_fh = _FakeFH(0x30)
    ctx = _ShellCtx(startup_fh=startup_fh)
    proc = ShellProcess(
        ctx,
        "root:shell-seg",
        input_fh=ctx.input_fh,
        output_fh=ctx.output_fh,
        stack_size=4096,
    )
    try:
        assert proc.ok
        assert proc.is_native_shell() is True
        # a shell is entered at the BCPL call-in, seglist start + 8
        assert proc.shell_start == 0x5010 + 8
        assert proc.prog_start == 0x5010 + 8

        # no argument string: the shell gets a startup packet instead
        assert proc.arg is None
        assert proc.arg_base == 0

        # D1 = BPTR(shell packet), no D0/A0 argument regs
        regs = proc.get_sched_task().get_code().set_regs
        assert regs[REG_D1] == proc.shell_packet.addr >> 2
        assert REG_D0 not in regs
        assert REG_A0 not in regs
        assert regs[REG_D2] == 4096
        # the C shell leaves A2/A5 unset and returns through A6
        assert REG_A2 not in regs
        assert REG_A5 not in regs
        # A6 is the BCPL return address the shell's entry stub returns through
        assert regs[REG_A6] == ctx.machine.get_run_exit_addr()

        # packet/message/port wiring
        packet = DosPacketStruct(ctx.mem, proc.shell_packet.addr)
        msg = MessageStruct(ctx.mem, proc.shell_message.addr)
        assert packet.dp_Type.val == 1  # RUN
        assert packet.dp_Res1.val == 0
        assert packet.dp_Res2.val == 0
        assert packet.dp_Link.aptr == proc.shell_message.addr
        assert packet.dp_Port.aptr == proc.shell_port
        assert msg.mn_Node.ln_Name.aptr == proc.shell_packet.addr

        # cli_CurrentInput is redirected to the startup file
        cli = CLIStruct(ctx.mem, proc.get_cli_struct())
        assert ctx.file_mgr.opened == [("S:Vamos-Startup", "rb+")]
        assert cli.cli_CurrentInput.aptr == startup_fh.mem.addr
        assert cli.cli_StandardInput.aptr == 0x10 << 2
        assert cli.cli_StandardOutput.aptr == 0x20 << 2
        assert cli.cli_CurrentOutput.aptr == 0x20 << 2
        assert ctx.mem.r_bstr(cli.cli_CommandName.aptr) == "shell-seg"
        # a shell is not the command it runs: its cli_Module stays 0, and
        # RunCommand fills it with the running command's seglist (RKRM
        # AmigaDOS "Command Line Interface")
        assert cli.cli_Module.bptr == 0
    finally:
        proc.free()
        ctx.cleanup()


def dos_shell_process_no_startup_file_test():
    # without S:Vamos-Startup the shell keeps reading from standard input
    ctx = _ShellCtx(startup_fh=None)
    proc = ShellProcess(
        ctx,
        "root:shell-seg",
        input_fh=ctx.input_fh,
        output_fh=ctx.output_fh,
    )
    try:
        cli = CLIStruct(ctx.mem, proc.get_cli_struct())
        assert ctx.file_mgr.opened == [("S:Vamos-Startup", "rb+")]
        assert cli.cli_CurrentInput.aptr == 0x10 << 2
    finally:
        proc.free()
        ctx.cleanup()


def dos_shell_process_custom_startup_file_test():
    # shell_from names the startup file the shell reads before going interactive
    startup_fh = _FakeFH(0x30)
    ctx = _ShellCtx(startup_fh=startup_fh)
    proc = ShellProcess(
        ctx,
        "root:shell-seg",
        input_fh=ctx.input_fh,
        output_fh=ctx.output_fh,
        shell_from="work:my-startup",
    )
    try:
        cli = CLIStruct(ctx.mem, proc.get_cli_struct())
        assert ctx.file_mgr.opened == [("work:my-startup", "rb+")]
        assert cli.cli_CurrentInput.aptr == startup_fh.mem.addr
    finally:
        proc.free()
        ctx.cleanup()


def dos_shell_process_no_startup_configured_test():
    # an empty/None shell_from disables the startup file: no file is opened
    ctx = _ShellCtx(startup_fh=_FakeFH(0x30))
    proc = ShellProcess(
        ctx,
        "root:shell-seg",
        input_fh=ctx.input_fh,
        output_fh=ctx.output_fh,
        shell_from=None,
    )
    try:
        cli = CLIStruct(ctx.mem, proc.get_cli_struct())
        assert ctx.file_mgr.opened == []
        assert cli.cli_CurrentInput.aptr == 0x10 << 2
    finally:
        proc.free()
        ctx.cleanup()


def dos_shell_process_cmd_stream_test():
    # SYS_CmdStream (C:NewCLI FROM=) is an already-open command file the shell
    # reads instead of the configured startup file; the shell owns it and closes
    # it on exit
    cmd_fh = _FakeFH(0x30)
    ctx = _ShellCtx(startup_fh=None)
    ctx.file_mgr.register(cmd_fh)
    proc = ShellProcess(
        ctx,
        "root:shell-seg",
        input_fh=ctx.input_fh,
        output_fh=ctx.output_fh,
        shell_from="work:startup",
        cmd_stream_fh=cmd_fh,
    )
    try:
        cli = CLIStruct(ctx.mem, proc.get_cli_struct())
        # the cmd stream wins: no startup file is opened
        assert ctx.file_mgr.opened == []
        assert cli.cli_CurrentInput.aptr == cmd_fh.mem.addr
        # the shell packet mirrors the current input (dp_Arg4)
        assert proc.shell_packet.dp_Arg4.val == cmd_fh.b_addr
    finally:
        proc.free()
        # the shell closed the command stream it owned
        assert ctx.file_mgr.closed == [cmd_fh]
        assert proc.cmd_stream_fh is None
        ctx.cleanup()


def dos_shell_process_cmd_stream_not_tracked_test():
    # a cmd stream the guest already closed is not closed a second time
    cmd_fh = _FakeFH(0x30)
    ctx = _ShellCtx(startup_fh=None)
    # not registered with the file manager: it was closed by the caller
    proc = ShellProcess(
        ctx,
        "root:shell-seg",
        input_fh=ctx.input_fh,
        output_fh=ctx.output_fh,
        cmd_stream_fh=cmd_fh,
    )
    try:
        cli = CLIStruct(ctx.mem, proc.get_cli_struct())
        assert cli.cli_CurrentInput.aptr == cmd_fh.mem.addr
    finally:
        proc.free()
        assert ctx.file_mgr.closed == []
        assert proc.cmd_stream_fh is None
        ctx.cleanup()


def dos_shell_process_shell_exit_test():
    # shell_exit points standard input at the startup file so the shell exits
    # once it is exhausted instead of going interactive
    startup_fh = _FakeFH(0x30)
    ctx = _ShellCtx(startup_fh=startup_fh)
    proc = ShellProcess(
        ctx,
        "root:shell-seg",
        input_fh=ctx.input_fh,
        output_fh=ctx.output_fh,
        shell_from="work:startup",
        shell_exit=True,
    )
    try:
        cli = CLIStruct(ctx.mem, proc.get_cli_struct())
        assert ctx.file_mgr.opened == [("work:startup", "rb+")]
        assert cli.cli_CurrentInput.aptr == startup_fh.mem.addr
        assert cli.cli_StandardInput.aptr == startup_fh.mem.addr
    finally:
        proc.free()
        ctx.cleanup()


def dos_shell_process_shell_exit_no_startup_test():
    # without a startup file or a command line shell_exit has nothing to read:
    # the shell is pointed at an empty stream so it exits right away
    ctx = _ShellCtx(startup_fh=None)
    proc = ShellProcess(
        ctx,
        "root:shell-seg",
        input_fh=ctx.input_fh,
        output_fh=ctx.output_fh,
        shell_exit=True,
    )
    try:
        cli = CLIStruct(ctx.mem, proc.get_cli_struct())
        assert ctx.file_mgr.opened == [("S:Vamos-Startup", "rb+"), ("NIL:", "r")]
        assert cli.cli_CurrentInput.aptr == ctx.file_mgr.nil_fh.mem.addr
        assert cli.cli_StandardInput.aptr == ctx.file_mgr.nil_fh.mem.addr
    finally:
        proc.free()
        ctx.cleanup()


def dos_shell_process_cmd_line_test():
    # a command line with a startup file is appended to the startup handle as a
    # fixed suffix, so the shell reads it after the file; the shell stays
    # interactive afterwards (standard input is the real one)
    startup_fh = _FakeFH(0x30)
    ctx = _ShellCtx(startup_fh=startup_fh)
    proc = ShellProcess(
        ctx,
        "root:shell-seg",
        "dir work:opt\n",
        input_fh=ctx.input_fh,
        output_fh=ctx.output_fh,
        shell_from="work:startup",
    )
    try:
        cli = CLIStruct(ctx.mem, proc.get_cli_struct())
        assert ctx.file_mgr.opened == [("work:startup", "rb+")]
        assert cli.cli_CurrentInput.aptr == startup_fh.mem.addr
        assert cli.cli_StandardInput.aptr == ctx.input_fh.mem.addr
        assert startup_fh.tail == "dir work:opt\n"
    finally:
        proc.free()
        ctx.cleanup()


def dos_shell_process_cmd_line_no_startup_test():
    # without a startup file the command line is the first input, buffered on a
    # dedicated handle that falls back to the real standard input
    ctx = _ShellCtx(startup_fh=None)
    proc = ShellProcess(
        ctx,
        "root:shell-seg",
        "dir\n",
        input_fh=ctx.input_fh,
        output_fh=ctx.output_fh,
    )
    try:
        cli = CLIStruct(ctx.mem, proc.get_cli_struct())
        assert ctx.file_mgr.opened == [("S:Vamos-Startup", "rb+")]
        assert cli.cli_CurrentInput.aptr == ctx.file_mgr.dup_fh.mem.addr
        assert cli.cli_StandardInput.aptr == ctx.file_mgr.dup_fh.mem.addr
        assert ctx.file_mgr.dup_fh.prebuf == "dir\n"
    finally:
        proc.free()
        ctx.cleanup()


def dos_shell_process_cmd_line_exit_test():
    # with shell_exit the startup file is also the standard input and the
    # command line is appended to it, so the shell exits once both are read
    startup_fh = _FakeFH(0x30)
    ctx = _ShellCtx(startup_fh=startup_fh)
    proc = ShellProcess(
        ctx,
        "root:shell-seg",
        "dir\n",
        input_fh=ctx.input_fh,
        output_fh=ctx.output_fh,
        shell_from="work:startup",
        shell_exit=True,
    )
    try:
        cli = CLIStruct(ctx.mem, proc.get_cli_struct())
        assert ctx.file_mgr.opened == [("work:startup", "rb+")]
        assert cli.cli_CurrentInput.aptr == startup_fh.mem.addr
        assert cli.cli_StandardInput.aptr == startup_fh.mem.addr
        assert startup_fh.tail == "dir\n"
    finally:
        proc.free()
        ctx.cleanup()


def dos_shell_process_cmd_line_exit_no_startup_test():
    # no startup file: the command line is the only input, then EOF
    ctx = _ShellCtx(startup_fh=None)
    proc = ShellProcess(
        ctx,
        "root:shell-seg",
        "dir\n",
        input_fh=ctx.input_fh,
        output_fh=ctx.output_fh,
        shell_exit=True,
    )
    try:
        cli = CLIStruct(ctx.mem, proc.get_cli_struct())
        assert ctx.file_mgr.opened == [("S:Vamos-Startup", "rb+"), ("NIL:", "r")]
        assert cli.cli_CurrentInput.aptr == ctx.file_mgr.nil_fh.mem.addr
        assert cli.cli_StandardInput.aptr == ctx.file_mgr.nil_fh.mem.addr
        assert ctx.file_mgr.nil_fh.prebuf == "dir\n"
    finally:
        proc.free()
        ctx.cleanup()


def dos_shell_process_run_system_test():
    ctx = _ShellCtx(startup_fh=_FakeFH(0x30))
    proc = ShellProcess(
        ctx,
        "root:shell-seg",
        input_fh=ctx.input_fh,
        output_fh=ctx.output_fh,
    )
    try:
        port_mgr = ctx.exec_lib.port_mgr
        # run_system drains any pending messages and returns the packet
        port_mgr.put_msg(proc.shell_port, 0xABBA)
        assert port_mgr.has_msg(proc.shell_port)
        assert proc.run_system() == proc.shell_packet.addr
        assert not port_mgr.has_msg(proc.shell_port)
    finally:
        proc.free()
        ctx.cleanup()


def dos_shell_process_free_test():
    ctx = _ShellCtx(startup_fh=_FakeFH(0x30))
    proc = ShellProcess(
        ctx,
        "root:shell-seg",
        input_fh=ctx.input_fh,
        output_fh=ctx.output_fh,
    )
    proc.free()
    # free() unloaded the binary and released the home lock
    assert ctx.seg_loader.unloaded == [0x5000]
    assert ctx.lock_mgr.released
    # the shell startup packet/message/port were released
    assert proc.shell_packet is None
    assert proc.shell_message is None
    assert proc.shell_port is None
    # all allocated memory is back (cleanup asserts is_all_free)
    ctx.cleanup()


# ----- BCPL process entry (OLD_DOS.md step 4) -----


class _FakeBcplSeg:
    def __init__(self, table):
        self.table = table

    def get_bcpl_table(self):
        return self.table


class _FakeBcplSeglist:
    """a seglist whose single segment installs GV[1] = start + 4"""

    def __init__(self, start):
        self.start = start

    def get_segment(self):
        return SimpleNamespace(get_addr=lambda: self.start)

    def __iter__(self):
        table = BcplTable(133, [(1, self.start + 4)])
        return iter([_FakeBcplSeg(table)])


class _BcplSegLoader(_FakeSegLoader):
    def get_info(self, b_addr):
        return SimpleNamespace(seglist=_FakeBcplSeglist(self.start))


class _BcplBinCtx(_BinCtx):
    """a bin context with a real dos.library BCPL Global Vector"""

    def __init__(self):
        super().__init__()
        self.bcpl = BcplGlobVec(
            self.alloc, self.machine.get_traps(), self.machine.get_cpu()
        )
        self.bcpl.setup(0x20000, self.machine.get_run_exit_addr())
        self.dos_lib = SimpleNamespace(
            lock_mgr=self.lock_mgr,
            handler_mgr=None,
            file_mgr=None,
            bcpl=self.bcpl,
        )
        self.seg_loader = _BcplSegLoader(0x5010)

    def cleanup(self):
        self.bcpl.free()
        super().cleanup()


class _BcplShellCtx(_BcplBinCtx):
    def __init__(self, startup_fh=None):
        super().__init__()
        self.file_mgr = _FakeFileMgr(startup_fh)
        self.dos_lib = SimpleNamespace(
            lock_mgr=self.lock_mgr,
            handler_mgr=None,
            file_mgr=self.file_mgr,
            bcpl=self.bcpl,
        )
        self.exec_lib = SimpleNamespace(port_mgr=PortManager(self.alloc))


def dos_bin_process_bcpl_entry_test():
    ctx = _BcplBinCtx()
    proc = BinProcess(
        ctx,
        "root:prog",
        "x\n",
        input_fh=ctx.input_fh,
        output_fh=ctx.output_fh,
        stack_size=4096,
    )
    try:
        assert proc.ok
        assert proc.is_bcpl is True
        assert proc.bcpl_entry == 0x5010 + 4
        # entered through the native call-in, not the first byte
        assert proc.prog_start == ctx.bcpl.call_in_addr

        regs = proc.get_sched_task().get_code().set_regs
        assert regs[REG_D0] == BCPL_FRAME_SIZE  # BCPL_jsr frame size
        assert regs[REG_D1] == 0  # a plain command gets no startup packet
        assert regs[REG_D2] == 0
        # the initial frame sits just above the bottom of the process stack
        assert regs[REG_A1] == proc.get_stack().get_lower() + 4
        assert regs[REG_A2] == ctx.bcpl.gv_base
        assert regs[REG_A3] == ctx.bcpl.exit_stub_addr
        assert regs[REG_A4] == 0x5010 + 4
        assert regs[REG_A5] == ctx.bcpl.jsr_addr
        assert regs[REG_A6] == ctx.bcpl.rts_addr
        # A0 is the zero base BCPL absolute addressing (A0,Dn.l) relies on;
        # it must not leak in from a previously run process
        assert regs[REG_A0] == 0
        # the binder wrote the START entry into the shared GV
        assert ctx.bcpl.get_start() == 0x5010 + 4
    finally:
        proc.free()
        ctx.cleanup()


def dos_shell_process_bcpl_entry_test():
    ctx = _BcplShellCtx(startup_fh=_FakeFH(0x30))
    proc = ShellProcess(
        ctx,
        "root:shell-seg",
        input_fh=ctx.input_fh,
        output_fh=ctx.output_fh,
        stack_size=4096,
    )
    try:
        assert proc.is_bcpl is True
        # a BCPL shell uses the call-in; the C-only +8 stub is skipped
        assert proc.prog_start == ctx.bcpl.call_in_addr
        assert proc.shell_start == ctx.bcpl.call_in_addr

        regs = proc.get_sched_task().get_code().set_regs
        assert regs[REG_D0] == BCPL_FRAME_SIZE
        # the startup DosPacket BPTR travels in D1
        assert regs[REG_D1] == proc.shell_packet.addr >> 2
        assert regs[REG_A4] == 0x5010 + 4
        assert regs[REG_A5] == ctx.bcpl.jsr_addr
        assert regs[REG_A6] == ctx.bcpl.rts_addr
        # the zero base for BCPL absolute addressing
        assert regs[REG_A0] == 0
    finally:
        proc.free()
        ctx.cleanup()


def dos_bin_process_bcpl_entry_a0_no_leak_test():
    """A BCPL process must start with A0 = 0.

    BCPL indexes absolute memory as ``(A0,Dn.l)``; if A0 leaked from a
    previously run process the program reads the wrong address (the 1.3
    ``c/Echo`` then returns 84 without printing anything).  Seed the CPU's A0
    with garbage first and check the process still forces it to zero.
    """
    ctx = _BcplBinCtx()
    # a prior process may have left a stale A0 behind
    ctx.machine.get_cpu().w_reg(REG_A0, 0x62F0)
    proc = BinProcess(
        ctx,
        "root:prog",
        "x\n",
        input_fh=ctx.input_fh,
        output_fh=ctx.output_fh,
        stack_size=4096,
    )
    try:
        assert proc.is_bcpl is True
        regs = proc.get_sched_task().get_code().set_regs
        assert regs[REG_A0] == 0
    finally:
        proc.free()
        ctx.cleanup()
