"""dos.library process and CLI functions (RKRM AmigaDOS 3, "Process
Properties Accessor Functions" and "Creating and Terminating Processes").

Vamos gives every DOS process a CLI structure, so these accessors always
operate on a real shell context. ``CreateProc`` is a thin tag-list wrapper
around ``CreateNewProc`` and ``Exit`` ends the current m68k run through the
machine's normal exit trap. ``Execute`` reuses the ``SystemTagList`` command
runner.
"""

from amitools.vamos.astructs import CSTR, LONG
from amitools.vamos.error import VamosInternalError
from amitools.vamos.libstructs import (
    CLIStruct,
    FileHandleStruct,
    MsgPortFlags,
    PathListStruct,
    ProcessFlags,
    ProcessStruct,
    TaskState,
)
from amitools.vamos.libtypes import DosPacket, DosTag, TagList
from amitools.vamos.log import log_dos, log_proc
from amitools.vamos.libcore.bcpl import BCPL_FRAME_SIZE
from amitools.vamos.machine import Code
from amitools.vamos.machine.regs import (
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
    REG_D3,
    REG_D4,
)
from amitools.vamos.schedule import SchedulerEvent
from amitools.vamos.task import Stack

from .command_line import CommandLine
from .error import (
    DOSFALSE,
    DOSTRUE,
    DOSTRUE_S,
    ERROR_LINE_TOO_LONG,
    ERROR_NOT_IMPLEMENTED,
    ERROR_OBJECT_WRONG_TYPE,
)
from .process import (
    SHELL_FROM_DEFAULT,
    SHELL_SEG_DEFAULT,
    BinProcess,
    ShellProcess,
)
from .var import copy_local_vars, free_local_vars
from .ucli import CLI_EXTENDED_VERSION

# the AmigaDOS V36 process table size returned by MaxCli()
MAX_CLI = 256

# the minimum stack RunCommand() gives a command (AROS ``PROC_STACKSIZE``);
# the old BCPL CLI passes a stack of 0, but a BCPL command needs its initial
# frame and local workspace at the bottom of a real stack
PROC_STACKSIZE = 4096

# the exec signal a dying child sends its parent (NP_NotifyOnDeath)
SIGF_CHILD = 1 << 1

# the exec signal a synchronous child sends its waiting parent (NP_Synchronous).
# SIGB_SINGLE is a reserved per-task signal bit (Task.new_task marks 0..15 as
# allocated), so AllocSignal() never hands it out to the guest.
SIGF_SINGLE = 1 << 4

# the shell environment a CreateNewProc() child gets with NP_Cli (RKRM
# "Creating and Terminating Processes", dos/dosextens.h). cli_DefaultStack is
# counted in 4-byte longs and the buffer sizes match a real CLI.
CLI_DEFAULTSTACK_UNIT = 4
CLI_DEFAULT_PROMPT = "%N.%S> "
# the stack size (bytes) AllocDosObject(DOS_CLI) puts in cli_DefaultStack when
# the caller does not set one; matches the CreateNewProc() NP_StackSize default
CLI_DEFAULT_STACK_SIZE = 4000
CLI_PROMPT_SIZE = 60
CLI_COMMANDNAME_SIZE = 104
CLI_COMMANDFILE_SIZE = 40
CLI_SETNAME_SIZE = 80

# In AmigaOS 1.x the CLI is addressed through the Global Vector: the GV
# globals starting at index 134 (byte 0x218) are the leading CLI fields
# (cli_Result2 .. cli_Background).  The old BCPL shells and C: commands read
# and write them -- C:EndCLI, for instance, ends the shell by setting
# cli_Background through GV[145].  vamos keeps the CLI in its own struct, so
# the two views are mirrored around a BCPL command (see ``run_command``).
GV_CLI_FIRST = 134
GV_CLI_COUNT = 12  # cli_Result2, cli_SetName, ... cli_Background


def _cli_to_gv(ctx, bcpl):
    """seed the GV CLI globals from the CLI; return a restore snapshot"""
    cli_addr = ctx.process.get_cli_struct()
    if not cli_addr:
        return None
    before = []
    for i in range(GV_CLI_COUNT):
        val = ctx.mem.r32(cli_addr + i * 4)
        before.append(val)
        bcpl.set_slot(GV_CLI_FIRST + i, val)
    return (cli_addr, before)


def _gv_to_cli(ctx, bcpl, snapshot):
    """copy CLI globals a BCPL command changed back into the CLI struct"""
    if snapshot is None:
        return
    cli_addr, before = snapshot
    for i in range(GV_CLI_COUNT):
        val = bcpl.get_slot(GV_CLI_FIRST + i)
        if val != before[i]:
            ctx.mem.w32(cli_addr + i * 4, val)


def _ami_proc(ctx):
    process = ctx.process
    if process is None:
        return None
    get_proc = getattr(process, "get_ami_process", None)
    if get_proc is not None:
        return get_proc()
    return getattr(process, "proc", None)


def _cli(ctx):
    process = ctx.process
    if process is None:
        return None
    cli_addr = process.get_cli_struct()
    if cli_addr == 0:
        return None
    return CLIStruct(ctx.mem, cli_addr)


def _copy_out(ctx, buf, max_len, text):
    """copy text as C string, return the resulting IoErr code"""
    text = text or ""
    if max_len <= 0:
        return ERROR_LINE_TOO_LONG if text else 0
    if len(text) >= max_len:
        ctx.mem.w_cstr(buf, text[: max_len - 1])
        return ERROR_LINE_TOO_LONG
    ctx.mem.w_cstr(buf, text)
    return 0


# ----- process creation/termination -----


def create_proc(dos, ctx, name, pri, seglist, stack_size):
    """CreateProc(): legacy NP_SegList based process creation"""
    if seglist == 0:
        log_dos.warning("CreateProc: no seglist")
        return 0
    # RKRM: CreateProc() copies pr_ConsoleTask and pr_WindowPtr from the caller
    # unconditionally (NULL/0 for a task), unlike CreateNewProc's NP_WindowPtr
    # default rule. pr_WindowPtr must therefore be passed explicitly.
    parent_addr = _current_proc_addr(ctx)
    parent = ProcessStruct(ctx.mem, parent_addr) if parent_addr else None
    window_ptr = parent.window_ptr.aptr if parent else 0
    tags = [
        (DosTag.NP_SegList, seglist & 0xFFFFFFFF),
        (DosTag.NP_StackSize, stack_size & 0xFFFFFFFF),
        (DosTag.NP_Priority, pri & 0xFFFFFFFF),
        (DosTag.NP_WindowPtr, window_ptr),
        # AOS 3.x compat (AROS createproc.c): CreateProc must not free the
        # caller's seglist, must not close the inherited handles and must not
        # break Forbid() locking, so it passes 0 for the dirs/handles.
        (DosTag.NP_FreeSegList, 0),
        (DosTag.NP_CurrentDir, 0),
        (DosTag.NP_HomeDir, 0),
        (DosTag.NP_Input, 0),
        (DosTag.NP_Output, 0),
        (DosTag.NP_CloseInput, 0),
        (DosTag.NP_CloseOutput, 0),
    ]
    name_mem = None
    if name:
        name_mem = ctx.alloc.alloc_cstr(name, label="CreateProcName")
        tags.append((DosTag.NP_Name, name_mem.addr))
    tag_list = TagList.alloc(ctx.alloc, *tags)
    try:
        proc_addr = dos.CreateNewProc(ctx, tag_list)
    finally:
        tag_list.free()
        if name_mem is not None:
            ctx.alloc.free_cstr(name_mem)
    if proc_addr == 0:
        log_dos.info("CreateProc(%s, pri=%d) -> failed", name, pri)
        return 0
    # CreateProc() returns the process's pr_MsgPort, not the Process struct
    msg_port_addr = ProcessStruct(ctx.mem, proc_addr).msg_port.addr
    log_dos.info(
        "CreateProc(%s, pri=%d) -> msg_port=%08x (proc=%08x)",
        name,
        pri,
        msg_port_addr,
        proc_addr,
    )
    return msg_port_addr


# sentinel to tell "tag not given" apart from an explicit zero value
_UNSET = object()


def _tag_data(tags, tag):
    """tag value or ``None`` when the tag is absent (an explicit 0 is kept)"""
    val = tags.get_tag_data(tag, _UNSET)
    return None if val is _UNSET else val


def _current_proc_addr(ctx):
    """address of the DOS process currently running (0 if none)"""
    # exec's ThisTask variable is the canonical current process
    exec_lib = getattr(ctx, "exec_lib", None)
    if exec_lib is not None:
        el = getattr(exec_lib, "exec_lib", None)
        if el is not None:
            addr = el.this_task.aptr
            if addr:
                return addr
    process = getattr(ctx, "process", None)
    if process is not None:
        proc = getattr(process, "proc", None)
        if proc is not None:
            return proc.addr
    return 0


def _new_proc_tags(ctx, tags):
    """read the ``NP_*`` tag list into a parameter set (``None`` on error)"""
    tag_list = tags.to_list(map_enum=DosTag, do_map=True)
    log_dos.info("CreateNewProc: tags=%s", tag_list)

    entry_pc = _tag_data(tags, DosTag.NP_Entry)
    seglist_bptr = _tag_data(tags, DosTag.NP_SegList)
    stack_size = _tag_data(tags, DosTag.NP_StackSize)
    name_ptr = _tag_data(tags, DosTag.NP_Name)
    priority = _tag_data(tags, DosTag.NP_Priority)
    current_dir = _tag_data(tags, DosTag.NP_CurrentDir)
    home_dir = _tag_data(tags, DosTag.NP_HomeDir)
    input_fh = _tag_data(tags, DosTag.NP_Input)
    output_fh = _tag_data(tags, DosTag.NP_Output)
    error_fh = _tag_data(tags, DosTag.NP_Error)
    close_input = _tag_data(tags, DosTag.NP_CloseInput)
    close_output = _tag_data(tags, DosTag.NP_CloseOutput)
    close_error = _tag_data(tags, DosTag.NP_CloseError)
    console_task = _tag_data(tags, DosTag.NP_ConsoleTask)
    window_ptr = _tag_data(tags, DosTag.NP_WindowPtr)
    arguments_ptr = _tag_data(tags, DosTag.NP_Arguments)
    notify_on_death = _tag_data(tags, DosTag.NP_NotifyOnDeath)
    exit_code = _tag_data(tags, DosTag.NP_ExitCode)
    exit_data = _tag_data(tags, DosTag.NP_ExitData)
    free_seglist = _tag_data(tags, DosTag.NP_FreeSegList)
    user_data = _tag_data(tags, DosTag.NP_UserData)
    copy_vars = _tag_data(tags, DosTag.NP_CopyVars)
    synchronous = _tag_data(tags, DosTag.NP_Synchronous)
    cli = _tag_data(tags, DosTag.NP_Cli)
    path = _tag_data(tags, DosTag.NP_Path)
    command_name_ptr = _tag_data(tags, DosTag.NP_CommandName)

    if entry_pc is None and seglist_bptr is None:
        log_dos.warning("CreateNewProc: no NP_Entry or NP_SegList")
        return None
    if entry_pc is None:
        entry_pc = (seglist_bptr << 2) + 4

    parent_addr = _current_proc_addr(ctx)
    parent = ProcessStruct(ctx.mem, parent_addr) if parent_addr else None

    # RKRM AmigaDOS defaults: name "New Process", stack 4000, priority 0;
    # input/output default to NIL: (see _spawn) and the error stream to ZERO.
    # Current/home dir are resolved in _spawn (they need the lock manager to
    # DupLock the caller's locks); the console task is inherited here.
    if stack_size is None:
        stack_size = 4000
    if name_ptr:
        name = ctx.mem.r_cstr(name_ptr)
    else:
        name = "New Process"
    if priority is None:
        priority = 0
    if console_task is None:
        console_task = parent.console_task.aptr if parent else 0
    if window_ptr is None:
        # RKRM: copy the caller's window pointer only if it is NULL or -1,
        # otherwise use NULL; a task (no parent) gets NULL
        if parent is None:
            window_ptr = 0
        else:
            parent_window = parent.window_ptr.aptr
            window_ptr = parent_window if parent_window in (0, 0xFFFFFFFF) else 0
    if user_data is None:
        user_data = 0
    # NP_CopyVars defaults to TRUE: the child gets a deep copy of the caller's
    # local shell variables and aliases (RKRM "Creating and Terminating
    # Processes"). An explicit 0 leaves the child with no variables.
    if copy_vars is None:
        copy_vars = 1

    # input/output are closed on exit by default; the error stream is *not*
    # (RKRM and the NDK dos/dostags.h agree on this asymmetric default)
    if close_input is None:
        close_input = 1
    if close_output is None:
        close_output = 1
    if close_error is None:
        close_error = 0

    # NP_Arguments is copied into DOS memory and pushed into the input
    # buffer so that ReadArgs() works in the child
    arguments = None
    if arguments_ptr is not None:
        arguments = ctx.mem.r_cstr(arguments_ptr) if arguments_ptr else ""

    # NP_CommandName is copied into the child's CLI (_alloc_child_cli); an
    # absent tag means "copy the caller's command name" (see below)
    command_name = None
    if command_name_ptr is not None:
        command_name = ctx.mem.r_cstr(command_name_ptr) if command_name_ptr else ""

    flags = 0
    if close_input:
        flags |= ProcessFlags.PRF_CLOSEINPUT
    if close_output:
        flags |= ProcessFlags.PRF_CLOSEOUTPUT
    if close_error:
        flags |= ProcessFlags.PRF_CLOSEERROR
    if free_seglist:
        flags |= ProcessFlags.PRF_FREESEGLIST
    if notify_on_death:
        flags |= ProcessFlags.PRF_NOTIFYONDEATH
    if synchronous:
        flags |= ProcessFlags.PRF_SYNCHRONOUS
    if cli:
        flags |= ProcessFlags.PRF_FREECLI
    if arguments is not None:
        flags |= ProcessFlags.PRF_FREEARGS

    log_dos.info(
        "CreateNewProc: name=%s entry=%08x stack=%d pri=%d flags=%x",
        name,
        entry_pc,
        stack_size,
        priority,
        int(flags),
    )
    return {
        "name": name,
        "entry_pc": entry_pc,
        "seglist_bptr": seglist_bptr if seglist_bptr is not None else 0,
        "stack_size": stack_size,
        "priority": priority,
        "current_dir": current_dir,
        "home_dir": home_dir,
        "input_fh": input_fh,
        "output_fh": output_fh,
        "error_fh": error_fh,
        "console_task": console_task,
        "window_ptr": window_ptr,
        "user_data": user_data,
        "arguments": arguments,
        "flags": flags,
        "exit_code": exit_code or 0,
        "exit_data": exit_data or 0,
        "notify_on_death": 1 if notify_on_death else 0,
        "parent_addr": parent_addr,
        "copy_vars": bool(copy_vars),
        "synchronous": bool(synchronous),
        "cli": bool(cli),
        "path": path,
        "command_name": command_name,
    }


def _open_nil_fh(dos, mode, label):
    """open the ``NIL:`` handle a missing NP_Input/NP_Output needs"""
    fh = dos.file_mgr.open(None, "NIL:", mode)
    if fh is None:
        log_dos.warning("CreateNewProc: cannot open NIL: for %s", label)
    return fh


def _resolve_child_fh(dos, bptr, mode, label):
    """the caller's handle, or the NIL: default when the tag was absent

    An explicit ``0`` (BNULL) is kept: it means "no handle", not "NIL:"
    (AROS only opens NIL: for a tag that was not specified at all).
    """
    if bptr is not None:
        return bptr
    fh = _open_nil_fh(dos, mode, label)
    return fh.b_addr if fh is not None else 0


def _resolve_child_dir(dos, explicit_bptr, parent_bptr, label):
    """the child's current/home dir lock BPTR (RKRM ``NP_CurrentDir``)

    An explicit tag lock is absorbed by the child; an absent tag duplicates
    the caller's lock (``ZERO`` for a task). Returns ``(bptr, owned)`` where
    ``owned`` marks a lock obtained here that ``_spawn()`` must release if
    creating the process fails.
    """
    if explicit_bptr is not None:
        return explicit_bptr, explicit_bptr != 0
    if not parent_bptr:
        return 0, False
    parent_lock = dos.lock_mgr.get_by_b_addr(parent_bptr)
    if parent_lock is None:
        return 0, False
    dup = dos.lock_mgr.dup_lock(parent_lock)
    if dup is None:
        log_dos.warning(
            "CreateNewProc: cannot duplicate parent %s lock %08x", label, parent_bptr
        )
        return 0, False
    return dup.b_addr, True


def _release_lock_bptr(dos, bptr):
    """release a DOS lock by BPTR, ignoring an already-freed lock"""
    if not bptr:
        return
    try:
        lock = dos.lock_mgr.get_by_b_addr(bptr)
    except (VamosInternalError, IndexError, AttributeError, TypeError):
        lock = None
    if lock is not None:
        dos.lock_mgr.release_lock(lock)


def _cli_of_proc(mem, proc_addr):
    """the CLIStruct of the process at ``proc_addr`` (or ``None``)"""
    if not proc_addr:
        return None
    cli_addr = ProcessStruct(mem, proc_addr).pr_CLI.aptr
    if not cli_addr:
        return None
    return CLIStruct(mem, cli_addr)


def _copy_path_list(dos, ctx, src_bptr):
    """duplicate a CLI command-path chain (AROS ``internal_CopyPath``)

    Returns ``(head_bptr, owned)`` where ``owned`` is a list of
    ``(node_addr, lock)`` pairs the caller has to release.
    """
    owned = []
    head = 0
    prev = None
    addr = src_bptr
    while addr:
        src = PathListStruct(ctx.mem, addr)
        lock = dos.lock_mgr.get_by_b_addr(src.pl_Lock.bptr)
        if lock is None:
            break
        dup = dos.lock_mgr.dup_lock(lock)
        if dup is None:
            break
        node = ctx.alloc.alloc_astruct(PathListStruct, label="child_cli_Path")
        node.pl_Lock.aptr = dup.mem.addr
        node.pl_Next.aptr = 0
        if prev is None:
            head = node.addr
        else:
            prev.pl_Next.aptr = node.addr
        prev = node
        owned.append((node.addr, dup))
        addr = src.pl_Next.aptr
    return head, owned


def _adopt_path_list(dos, ctx, bptr):
    """take ownership of a caller-supplied ``NP_Path`` chain

    The chain is not copied (RKRM): the child releases its locks on exit.
    """
    owned = []
    addr = bptr
    while addr:
        node = PathListStruct(ctx.mem, addr)
        lock = dos.lock_mgr.get_by_b_addr(node.pl_Lock.bptr)
        if lock is not None:
            owned.append((addr, lock))
        addr = node.pl_Next.aptr
    return owned


def _free_path_list(dos, ctx, owned):
    """release a child CLI's command-path chain (nodes and locks)"""
    for addr, lock in owned:
        mem_obj = ctx.alloc.get_memory(addr)
        if mem_obj is not None:
            ctx.alloc.free_memory(mem_obj)
        dos.lock_mgr.release_lock(lock)


def alloc_cli_struct(dos, ctx, label="CLI", stack_size=None):
    """allocate a valid ``CommandLineInterface`` with its string buffers.

    AmigaDOS requires ``AllocDosObject(DOS_CLI)`` to return a CLI whose
    ``cli_Prompt``/``cli_SetName``/``cli_CommandName``/``cli_CommandFile``
    point at real buffers: the DOS accessors (``SetPrompt``,
    ``SetCurrentDirName``, ``SetProgramName``) and programs such as ``RexxMast``
    write through these pointers, so a NULL field would corrupt low memory.

    Returns ``(cli, resources)`` where ``resources`` are the memory objects the
    caller must release with ``free_memory()``.
    """
    alloc = ctx.alloc
    mem = ctx.mem
    cli = alloc.alloc_astruct(CLIStruct, label=label)
    # AllocDosObject(DOS_CLI) always returns an extended CLI (RKRM
    # "Setting the Shell Interface Hook"); cle_This/cle_Version identify it.
    cli.cle_This.aptr = cli.addr
    cli.cle_Version.val = CLI_EXTENDED_VERSION
    prompt = alloc.alloc_memory(CLI_PROMPT_SIZE, label=label + "_Prompt")
    cmdname = alloc.alloc_memory(CLI_COMMANDNAME_SIZE, label=label + "_CommandName")
    cmdfile = alloc.alloc_memory(CLI_COMMANDFILE_SIZE, label=label + "_CommandFile")
    setname = alloc.alloc_memory(CLI_SETNAME_SIZE, label=label + "_SetName")

    if stack_size is None:
        stack_size = CLI_DEFAULT_STACK_SIZE
    cli.cli_DefaultStack.val = (
        stack_size + CLI_DEFAULTSTACK_UNIT - 1
    ) // CLI_DEFAULTSTACK_UNIT
    cli.cli_FailLevel.val = 10
    cli.cli_Prompt.aptr = prompt.addr
    cli.cli_CommandName.aptr = cmdname.addr
    cli.cli_CommandFile.aptr = cmdfile.addr
    cli.cli_SetName.aptr = setname.addr

    mem.w_bstr(prompt.addr, CLI_DEFAULT_PROMPT)
    mem.w_bstr(cmdname.addr, "")
    mem.w_bstr(cmdfile.addr, "")
    mem.w_bstr(setname.addr, "SYS:")
    return cli, [prompt, cmdname, cmdfile, setname]


def _alloc_child_cli(dos, ctx, child, p, input_bptr, output_bptr):
    """build the CLI structure of a ``CreateNewProc()`` child (``NP_Cli``)

    The new shell environment copies the caller's prompt and command name (or
    falls back to defaults), points its standard streams at the child's
    ``pr_CIS``/``pr_COS`` and takes the ``NP_Path`` chain (or a copy of the
    caller's path). ``PRF_FREECLI`` makes the child release all of it on exit
    (RKRM "Creating and Terminating Processes").
    """
    mem = ctx.mem
    parent_cli = _cli_of_proc(mem, p["parent_addr"])

    cli, resources = alloc_cli_struct(
        dos, ctx, label="child_CLI", stack_size=p["stack_size"]
    )
    prompt, cmdname, cmdfile, setname = resources

    cli.cli_StandardInput.aptr = input_bptr << 2
    cli.cli_CurrentInput.aptr = input_bptr << 2
    cli.cli_StandardOutput.aptr = output_bptr << 2
    cli.cli_CurrentOutput.aptr = output_bptr << 2

    # the prompt is copied from the caller's shell environment if it has one
    if parent_cli is not None:
        prompt_str = mem.r_bstr(parent_cli.cli_Prompt.aptr) or CLI_DEFAULT_PROMPT
    else:
        prompt_str = CLI_DEFAULT_PROMPT
    mem.w_bstr(prompt.addr, prompt_str[: CLI_PROMPT_SIZE - 1])

    # NP_CommandName, else the caller's command name, else empty (RKRM)
    if p["command_name"] is not None:
        name_str = p["command_name"]
    elif parent_cli is not None:
        name_str = mem.r_bstr(parent_cli.cli_CommandName.aptr)
    else:
        name_str = ""
    mem.w_bstr(cmdname.addr, name_str[: CLI_COMMANDNAME_SIZE - 1])
    mem.w_bstr(setname.addr, "SYS:")

    # NP_Path: an explicit chain is adopted, otherwise the caller's is copied
    if p["path"] is not None:
        cli.cli_CommandDir.aptr = p["path"]
        paths = _adopt_path_list(dos, ctx, p["path"])
    else:
        src = parent_cli.cli_CommandDir.aptr if parent_cli is not None else 0
        head, paths = _copy_path_list(dos, ctx, src)
        cli.cli_CommandDir.aptr = head

    child.proc.pr_CLI.aptr = cli.addr
    child.dos_cli = (cli, prompt, cmdname, cmdfile, setname)
    child.dos_cli_paths = paths
    log_dos.info(
        "CreateNewProc: child CLI %08x prompt='%s' cmd='%s'",
        cli.addr,
        prompt_str,
        name_str,
    )
    return cli


def _free_child_cli(dos, ctx, child, proc):
    """release the shell environment a child created for itself (``NP_Cli``)"""
    cli_res = getattr(child, "dos_cli", None)
    if cli_res is None:
        return
    cli, prompt, cmdname, cmdfile, setname = cli_res
    _free_path_list(dos, ctx, getattr(child, "dos_cli_paths", []))
    ctx.alloc.free_memory(prompt)
    ctx.alloc.free_memory(cmdname)
    ctx.alloc.free_memory(cmdfile)
    ctx.alloc.free_memory(setname)
    cli.free()
    proc.pr_CLI.aptr = 0
    child.dos_cli = None
    child.dos_cli_paths = []


def _spawn(dos, ctx, p):
    """create and schedule the child process described by ``p``"""
    # NP_Arguments is copied into DOS memory *before* the child starts so its
    # entry point receives the string in A0 and its length in D0, as documented
    # in RKRM ("the string and its lengths will be loaded into registers A0 and
    # D0 before execution of the process begins").
    arg_mem = None
    arg_addr = 0
    arg_len = 0
    if p["arguments"] is not None:
        arg_mem = ctx.alloc.alloc_cstr(p["arguments"], label="CreateNewProc_Args")
        arg_addr = arg_mem.addr
        arg_len = len(p["arguments"])

    start_regs = {
        REG_D0: arg_len,
        REG_A0: arg_addr,
        # D2 holds the stack size
        REG_D2: p["stack_size"],
    }
    # the child is a process of its own: the scheduler runs it beside
    # its parent, and it is freed once its task ends (child_proc_event)
    # RKRM NP_CurrentDir/NP_HomeDir: an explicit tag lock is absorbed by the
    # child; an absent tag duplicates the caller's lock. Both are released on
    # process exit (the current dir only when non-ZERO -> PRF_FREECURRDIR).
    parent_addr = p["parent_addr"]
    parent = ProcessStruct(ctx.mem, parent_addr) if parent_addr else None
    parent_current = parent.current_dir.bptr if parent else 0
    parent_home = parent.home_dir.bptr if parent else 0
    current_dir, current_owned = _resolve_child_dir(
        dos, p["current_dir"], parent_current, "current dir"
    )
    home_dir, home_owned = _resolve_child_dir(
        dos, p["home_dir"], parent_home, "home dir"
    )
    flags = int(p["flags"])
    if current_dir:
        flags |= ProcessFlags.PRF_FREECURRDIR
    try:
        child = dos.create_child_process(
            ctx,
            p["name"],
            stack_size=p["stack_size"],
            start_pc=p["entry_pc"],
            start_regs=start_regs,
        )
    except Exception:
        # creating the process failed: the copied arguments are not owned by
        # anybody yet and have to be released (RKRM "What's Released on Error?"),
        # and so are the locks obtained/absorbed for the new process
        if arg_mem is not None:
            ctx.alloc.free_cstr(arg_mem)
        if current_owned:
            _release_lock_bptr(dos, current_dir)
        if home_owned:
            _release_lock_bptr(dos, home_dir)
        raise
    proc = child.proc
    task = proc.task
    stack = child.get_stack()
    task.node.pri.val = p["priority"]
    task.sp_reg.aptr = stack.get_initial_sp()
    task.sp_lower.aptr = stack.get_lower()
    task.sp_upper.aptr = stack.get_upper()
    task.tc_UserData.aptr = p["user_data"]
    proc.stack_size.val = stack.get_size()
    proc.stack_base.bptr = stack.get_lower() >> 2
    proc.seg_list.bptr = p["seglist_bptr"]
    proc.glob_vec.aptr = 0xFFFFFFFF
    proc.current_dir.bptr = current_dir
    proc.home_dir.bptr = home_dir
    proc.window_ptr.aptr = p["window_ptr"]
    proc.console_task.aptr = p["console_task"]
    proc.flags.val = flags
    proc.exit_code.aptr = p["exit_code"]
    proc.exit_data.val = p["exit_data"]

    # NP_Input/NP_Output default to a fresh NIL: open; NP_Error defaults to
    # ZERO (RKRM). An explicit 0 (BNULL) is kept as 0 for all three.
    input_fh = _resolve_child_fh(dos, p["input_fh"], "r", "input")
    output_fh = _resolve_child_fh(dos, p["output_fh"], "w", "output")
    error_fh = p["error_fh"] if p["error_fh"] is not None else 0
    proc.cis.bptr = input_fh
    proc.cos.bptr = output_fh
    proc.ces.bptr = error_fh

    # NP_Cli: build the child's shell environment (RKRM). PRF_FREECLI makes the
    # child release it on exit (see _free_child_cli).
    if p["cli"]:
        _alloc_child_cli(dos, ctx, child, p, input_fh, output_fh)

    # NP_CopyVars: every child gets its own local-variable table so that it has
    # an independent set from the caller; the tag (default TRUE) then decides
    # whether the caller's shell variables and aliases are deep-copied into it
    # (RKRM). The table is released when the child terminates.
    child._local_vars = {}
    if p["copy_vars"]:
        copy_local_vars(dos, ctx, child)

    # remember what the exit cleanup in child_proc_event() needs
    child.dos_ctx = ctx
    child.dos_flags = flags
    child.dos_exit_code = p["exit_code"]
    child.dos_exit_data = p["exit_data"]
    child.dos_notify = p["notify_on_death"]
    child.dos_parent_addr = p["parent_addr"]
    # the caller's scheduler task, used to wake it for NP_Synchronous. This is
    # also available for a task caller, where there is no process address.
    child.dos_parent_task = (
        ctx.scheduler.get_running_task() if ctx.scheduler is not None else None
    )
    child.dos_arg_mem = arg_mem

    # NP_Arguments: record it and push it into the input buffer so that
    # ReadArgs() sees it in the child (RKRM)
    if arg_mem is not None:
        proc.arguments.aptr = arg_addr
        fh = dos.file_mgr.get_by_b_addr(input_fh)
        if fh is not None:
            fh.setbuf(p["arguments"])

    # the process port is signalled with SIGB_DOS. it is no public port:
    # FindPort() does not find it, a child that wants one adds its own
    port = proc.msg_port
    port.new(flags=MsgPortFlags.PA_SIGNAL, sig_bit=8, sig_task=task)
    port_addr = port.addr
    if not ctx.exec_lib.port_mgr.has_port(port_addr):
        ctx.exec_lib.port_mgr.register_port(port_addr)

    sched_task = child.get_sched_task()
    dos.child_procs[sched_task] = child
    ctx.scheduler.add_task(sched_task)
    # add_task() marks the task TS_ADDED. a new process is ready on the Amiga
    task.state.val = TaskState.TS_READY

    log_dos.info(
        "CreateNewProc: created process %08x entry=%08x port=%08x flags=%x",
        proc.addr,
        p["entry_pc"],
        port_addr,
        flags,
    )

    # NP_Synchronous: the caller blocks until the child has terminated. AROS
    # implements this by setting PRF_WAITINGFORCHILD on the parent and waiting
    # on SIGF_SINGLE, which the child's exit path signals. (The RKRM book notes
    # the tag is ignored by AmigaDOS 3; vamos follows AROS/later AmigaDOS and
    # implements it as a superset, like NP_NotifyOnDeath.)
    if p["synchronous"]:
        _wait_for_sync_child(ctx, sched_task, child.dos_parent_task, parent_addr)

    return proc.addr


def create_new_proc(dos, ctx, tags):
    """CreateNewProc(): spawn a process from an ``NP_*`` tag list"""
    if tags is None:
        log_dos.warning("CreateNewProc: NULL tags")
        return 0
    params = _new_proc_tags(ctx, tags)
    if params is None:
        return 0
    return _spawn(dos, ctx, params)


# ----- child process shutdown -----


def _close_child_fh(dos, bptr, label):
    """close one of the child's handles if it is safe to do so"""
    if not bptr:
        return
    try:
        fh = dos.file_mgr.get_by_b_addr(bptr)
    except (ValueError, VamosInternalError):
        fh = None
    if fh is None:
        return
    # never close the shared standard handles: they are not ours
    if fh in (dos.file_mgr.std_input, dos.file_mgr.std_output):
        log_dos.warning("CreateNewProc: not closing shared std %s handle", label)
        return
    log_dos.info("CreateNewProc: closing child %s handle", label)
    dos.file_mgr.close(fh)


def _free_child_seglist(dos, ctx, bptr):
    """unload the child's seglist if DOS manages it (NP_FreeSegList)"""
    if not bptr:
        return
    if bptr >= 0x80000000:
        bptr -= 0x100000000
    if bptr in dos.seg_lists:
        dos._unload_seg_list(ctx, bptr)
        return
    seg_loader = getattr(ctx, "seg_loader", None)
    if seg_loader is not None and bptr in getattr(seg_loader, "infos", {}):
        seg_loader.unload_seglist(abs(bptr))
        return
    log_dos.info(
        "CreateNewProc: NP_FreeSegList set but seglist %08x is not managed by DOS",
        bptr,
    )


def _call_exit_handler(dos, ctx, child, ret_code, exit_code, exit_data):
    """call the NP_ExitCode handler with the process return code"""
    runner = getattr(ctx, "runner", None)
    if runner is None:
        log_dos.warning("CreateNewProc: no runner to call NP_ExitCode %08x", exit_code)
        return
    code = Code(
        pc=exit_code,
        sp=child.get_stack().get_initial_sp(),
        set_regs={
            REG_D0: ret_code & 0xFFFFFFFF,
            REG_D1: exit_data & 0xFFFFFFFF,
        },
        get_regs=[],
    )
    log_dos.info(
        "CreateNewProc: calling NP_ExitCode %08x(rc=%d, data=%d)",
        exit_code,
        ret_code,
        exit_data,
    )
    try:
        run_state = runner(code)
    except Exception as e:  # the exit handler must not break the shutdown
        log_dos.warning("CreateNewProc: NP_ExitCode %08x failed: %s", exit_code, e)
        return
    if run_state is not None and run_state.mach_error is not None:
        log_dos.warning(
            "CreateNewProc: NP_ExitCode %08x machine error: %s",
            exit_code,
            run_state.mach_error,
        )


def _find_parent_task(ctx, parent_addr):
    """the scheduler task that owns the Amiga task/process at ``parent_addr``"""
    scheduler = getattr(ctx, "scheduler", None)
    if scheduler is None or parent_addr == 0:
        return None

    def pred(task):
        map_task = getattr(task, "map_task", None)
        if map_task is None:
            return False
        ami = map_task.get_ami_task()
        return ami is not None and ami.addr == parent_addr

    return scheduler.find_task_pred_func(pred)


def _notify_parent_sync(ctx, parent_task, parent_addr):
    """wake a parent blocked in a synchronous CreateNewProc (NP_Synchronous)"""
    if parent_task is None:
        parent_task = _find_parent_task(ctx, parent_addr)
    if parent_task is None:
        log_dos.warning(
            "CreateNewProc: NP_Synchronous parent %08x not found", parent_addr
        )
        return
    # clear the PRF_WAITINGFORCHILD the caller set while it waits (AROS)
    if parent_addr:
        proc = ProcessStruct(ctx.mem, parent_addr)
        proc.flags.val &= ~ProcessFlags.PRF_WAITINGFORCHILD
    log_dos.info("CreateNewProc: signalling parent %08x (SIGF_SINGLE)", parent_addr)
    parent_task.set_signal(SIGF_SINGLE, SIGF_SINGLE)


def _notify_parent_death(ctx, parent_task, parent_addr):
    """signal the parent task that a child died (NP_NotifyOnDeath)"""
    if parent_task is None:
        parent_task = _find_parent_task(ctx, parent_addr)
    if parent_task is None:
        log_dos.warning(
            "CreateNewProc: NP_NotifyOnDeath parent %08x not found", parent_addr
        )
        return
    log_dos.info("CreateNewProc: signalling parent %08x (SIGF_CHILD)", parent_addr)
    parent_task.set_signal(SIGF_CHILD, SIGF_CHILD)


def _notify_parent(ctx, parent_task, parent_addr, flags):
    """deliver a dying child's completion signals to its parent"""
    # the parent may itself have terminated (its process memory is freed then)
    if parent_task is not None and parent_task.get_state() == TaskState.TS_REMOVED:
        return
    # NP_Synchronous must be signalled first in case both tags are set (AROS)
    if flags & ProcessFlags.PRF_SYNCHRONOUS:
        _notify_parent_sync(ctx, parent_task, parent_addr)
    if flags & ProcessFlags.PRF_NOTIFYONDEATH:
        _notify_parent_death(ctx, parent_task, parent_addr)


def _schedule_child_notify(ctx, parent_task, parent_addr, flags):
    """deliver the completion signals once the dying child's greenlet has ended

    Signalling from inside the child's greenlet would switch back to the
    scheduler before child.free() and leave the greenlet suspended forever,
    leaking the process. The scheduler runs this callback on its own greenlet
    after the child has fully unwound, so the child is freed first.
    """
    scheduler = getattr(ctx, "scheduler", None)
    if scheduler is None or not scheduler.running:
        _notify_parent(ctx, parent_task, parent_addr, flags)
        return

    def deliver():
        scheduler.remove_after_schedule_callback(deliver)
        _notify_parent(ctx, parent_task, parent_addr, flags)

    scheduler.add_after_schedule_callback(deliver)


def _wait_for_sync_child(ctx, child_task, parent_task, parent_addr):
    """block the caller until a synchronous child task has terminated"""
    if parent_task is None:
        # no task is running (e.g. driven from Python): cannot block
        log_dos.warning("CreateNewProc: NP_Synchronous without a running task")
        return
    # mark the parent as waiting (AROS PRF_WAITINGFORCHILD) and clear a stale
    # completion signal before sleeping; the child cannot run until we yield
    if parent_addr:
        proc = ProcessStruct(ctx.mem, parent_addr)
        proc.flags.val |= ProcessFlags.PRF_WAITINGFORCHILD
    parent_task.set_signal(0, SIGF_SINGLE)
    log_dos.info("CreateNewProc: NP_Synchronous waiting for %s", child_task.name)
    parent_task.wait(SIGF_SINGLE)


def _child_exit_cleanup(dos, child, ret_code):
    """emulate the DOS part of a process shutdown before it is freed"""
    ctx = getattr(child, "dos_ctx", None)
    if ctx is None:
        return
    flags = getattr(child, "dos_flags", 0)
    proc = child.proc
    # NP_ExitCode(return code, exit data)
    exit_code = getattr(child, "dos_exit_code", 0)
    if exit_code:
        _call_exit_handler(
            dos, ctx, child, ret_code, exit_code, getattr(child, "dos_exit_data", 0)
        )
    # close the process's handles
    if flags & ProcessFlags.PRF_CLOSEINPUT:
        _close_child_fh(dos, proc.cis.bptr, "input")
    if flags & ProcessFlags.PRF_CLOSEOUTPUT:
        _close_child_fh(dos, proc.cos.bptr, "output")
    if flags & ProcessFlags.PRF_CLOSEERROR:
        _close_child_fh(dos, proc.ces.bptr, "error")
    # unload the seglist
    if flags & ProcessFlags.PRF_FREESEGLIST:
        _free_child_seglist(dos, ctx, proc.seg_list.bptr)
    # release the current directory (PRF_FREECURRDIR) and the home directory
    # (RKRM: pr_HomeDir is always released on process exit when non-ZERO)
    if flags & ProcessFlags.PRF_FREECURRDIR:
        _release_lock_bptr(dos, proc.current_dir.bptr)
    _release_lock_bptr(dos, proc.home_dir.bptr)
    # free the copied NP_Arguments
    arg_mem = getattr(child, "dos_arg_mem", None)
    if arg_mem is not None:
        ctx.alloc.free_cstr(arg_mem)
        child.dos_arg_mem = None
    # NP_Cli: release the child's shell environment (PRF_FREECLI)
    if flags & ProcessFlags.PRF_FREECLI:
        _free_child_cli(dos, ctx, child, proc)
    # NP_CopyVars: release the child's own local shell variables
    free_local_vars(dos, ctx, child)


def child_proc_event(dos, event):
    """free a process made by CreateNewProc() once its task has ended"""
    if event.type != SchedulerEvent.Type.REMOVE_TASK:
        return
    child = dos.child_procs.pop(event.task, None)
    if child is None:
        return
    ret_code = event.task.get_exit_code()
    if ret_code is None:
        # NativeTask only stores exit_code after it has reported REMOVE_TASK,
        # so read the return code the code left in D0 from the run state
        run_state = getattr(event.task, "run_state", None)
        regs = getattr(run_state, "regs", None) if run_state is not None else None
        if regs:
            ret_code = regs[REG_D0] & 0xFF
        else:
            ret_code = 0
    _child_exit_cleanup(dos, child, ret_code)
    port_addr = child.proc.msg_port.addr
    if dos.port_mgr.has_port(port_addr):
        dos.port_mgr.unregister_port(port_addr)
    # remember the completion notifications before the process is freed
    ctx = getattr(child, "dos_ctx", None)
    flags = getattr(child, "dos_flags", 0)
    parent_addr = getattr(child, "dos_parent_addr", 0)
    parent_task = getattr(child, "dos_parent_task", None)
    log_dos.info("CreateNewProc: process %08x ended", child.proc.addr)
    child.free()
    # the redirection handles a background Run opened for its command
    for fh in getattr(child, "dos_close_fhs", ()):
        dos.file_mgr.close(fh)
    # NP_Synchronous / NP_NotifyOnDeath: wake the parent once this child has
    # fully unwound and been freed
    if ctx is not None and (
        flags & (ProcessFlags.PRF_SYNCHRONOUS | ProcessFlags.PRF_NOTIFYONDEATH)
    ):
        _schedule_child_notify(ctx, parent_task, parent_addr, flags)


def exit_process(dos, ctx, return_code):
    """Exit(): terminate the caller by entering the machine's exit trap"""
    machine = getattr(ctx, "machine", None)
    get_exit = getattr(machine, "get_run_exit_addr", None)
    if get_exit is None:
        log_dos.warning("Exit: no machine exit trap available")
        dos.setioerr(ctx, ERROR_NOT_IMPLEMENTED)
        return return_code
    code = return_code & 0xFFFFFFFF
    ctx.cpu.w_reg(REG_D0, code)
    exit_addr = get_exit()
    ctx.cpu.w_pc(exit_addr)
    log_dos.info("Exit(%d): pc -> %08x", return_code, exit_addr)
    return return_code


# ----- process properties -----


def get_console_task(ctx):
    proc = _ami_proc(ctx)
    if proc is None:
        return 0
    return proc.pr_ConsoleTask.aptr


def set_console_task(ctx, port):
    proc = _ami_proc(ctx)
    if proc is None:
        return 0
    old = proc.pr_ConsoleTask.aptr
    proc.pr_ConsoleTask.aptr = port & 0xFFFFFFFF
    return old


def set_arg_str(ctx, ptr):
    proc = _ami_proc(ctx)
    if proc is None:
        return 0
    old = proc.pr_Arguments.aptr
    proc.pr_Arguments.aptr = ptr & 0xFFFFFFFF
    return old


def get_current_dir(ctx):
    proc = _ami_proc(ctx)
    if proc is None:
        return 0
    return proc.pr_CurrentDir.bptr


def get_program_name(dos, ctx, buf_ptr, max_len):
    prog_name = ctx.process.get_program_name()
    n = len(prog_name)
    # return error if name is too long, but copy buffer size
    if n > max_len - 1:
        dos.setioerr(ctx, ERROR_LINE_TOO_LONG)
        ret = DOSFALSE
        prog_name = prog_name[0:max_len]
    else:
        ret = DOSTRUE
    ctx.mem.w_cstr(buf_ptr, prog_name)
    log_dos.info("GetProgramName() -> '%s' (%d)", prog_name, max_len)
    return ret


def get_program_dir(dos, ctx):
    prog_dir_addr = ctx.process.get_home_dir()
    prog_dir_lock = dos.lock_mgr.get_by_b_addr(prog_dir_addr >> 2)
    log_dos.info("GetProgramDir() -> %s", prog_dir_lock)
    if prog_dir_lock:
        return prog_dir_lock.b_addr
    else:
        return 0


def get_arg_str(dos, ctx):
    arg_ptr = ctx.process.get_arg_str_ptr()
    log_dos.info("GetArgStr() -> %08x", arg_ptr)
    return arg_ptr


def get_current_dir_name(dos, ctx, buf, max_len):
    cli = _cli(ctx)
    if cli is None:
        dos.setioerr(ctx, ERROR_OBJECT_WRONG_TYPE)
        return DOSFALSE
    name = ctx.mem.r_bstr(cli.cli_SetName.aptr)
    # the shell path always reports success, even if it was truncated
    dos.setioerr(ctx, _copy_out(ctx, buf, max_len, name))
    return DOSTRUE


def set_current_dir_name(dos, ctx, str_addr):
    string = ctx.mem.r_cstr(str_addr)[:79]
    cli_addr = dos.Cli(ctx)
    cli = CLIStruct(ctx.mem, cli_addr)
    setaddr = cli.cli_SetName.aptr
    ctx.mem.w_bstr(setaddr, string)
    return DOSTRUE


def set_program_name(dos, ctx, name):
    cli = _cli(ctx)
    if cli is None:
        dos.setioerr(ctx, ERROR_OBJECT_WRONG_TYPE)
        return DOSFALSE
    # cli_CommandName has a fixed 104 byte buffer
    ctx.mem.w_bstr(cli.cli_CommandName.aptr, (name or "")[:103])
    dos.setioerr(ctx, 0)
    return DOSTRUE


def get_prompt(dos, ctx, buf, max_len):
    cli = _cli(ctx)
    if cli is None:
        dos.setioerr(ctx, ERROR_OBJECT_WRONG_TYPE)
        return DOSFALSE
    prompt = ctx.mem.r_bstr(cli.cli_Prompt.aptr)
    dos.setioerr(ctx, _copy_out(ctx, buf, max_len, prompt))
    return DOSTRUE


def set_prompt(dos, ctx, str_addr):
    string = ctx.mem.r_cstr(str_addr)[:59]
    cli_addr = dos.Cli(ctx)
    cli = CLIStruct(ctx.mem, cli_addr)
    setaddr = cli.cli_Prompt.aptr
    ctx.mem.w_bstr(setaddr, string)
    return DOSTRUE


def set_program_dir(ctx, lock_bptr):
    proc = _ami_proc(ctx)
    if proc is None:
        return 0
    old = proc.pr_HomeDir.bptr
    proc.pr_HomeDir.bptr = lock_bptr & 0xFFFFFFFF
    return old


def get_file_sys_task(dos, ctx):
    return ctx.process.proc.pr_FileSystemTask.aptr


def set_file_sys_task(dos, ctx, port):
    ctx.process.proc.pr_FileSystemTask.aptr = port


def find_cli_proc(ctx, num):
    # FindCliProc() (RKRM autodoc "FindCliProc"): the Process of the CLI with
    # this number, or NULL. The CLI process table is the DOS lib registry,
    # keyed by the number the process carries in pr_TaskNum. Like the AmigaDOS
    # call it leaves IoErr untouched.
    if ctx is None:
        return 0
    proc = ctx.find_cli_proc(num)
    if proc is None:
        log_dos.info("FindCliProc(%d): no CLI with this number", num)
        return 0
    return proc.proc.addr


def max_cli(ctx):
    return MAX_CLI


# ----- system/execute -----


def _resolve_redirection(dos, lock, cl, tag_list):
    """resolve the command's input/output handles for ``SystemTagList``

    A redirection on the command line (``<``, ``>``, ``>>``) takes precedence
    over the ``SYS_Input``/``SYS_Output`` handles that ``Execute()`` forwards.
    Returns ``(input_fh, output_fh, owned_fhs)`` or ``None`` when opening a
    redirection file failed; ``owned_fhs`` are the handles opened here that the
    caller has to close once the command has run.
    """
    input_fh = None
    output_fh = None
    owned = []

    redir_in = cl.get_redir_in()
    if redir_in is not None:
        fh = dos.file_mgr.open(lock, redir_in, "r")
        if fh is None:
            log_dos.warning(
                "SystemTagList: cannot open input redirection '%s'", redir_in
            )
            return None
        input_fh = fh
        owned.append(fh)

    redir_out = cl.get_redir_out()
    if redir_out is not None:
        append = cl.is_append_out()
        # '>>' opens read/write (creating the file) and appends at EOF;
        # '>' truncates the file.
        fh = dos.file_mgr.open(lock, redir_out, "rw" if append else "w")
        if fh is None:
            log_dos.warning(
                "SystemTagList: cannot open output redirection '%s'", redir_out
            )
            for o in owned:
                dos.file_mgr.close(o)
            return None
        if append:
            fh.seek(0, 2)
        output_fh = fh
        owned.append(fh)

    # no redirection: fall back to the Execute() SYS_Input/SYS_Output handles
    if input_fh is None and tag_list is not None:
        intag = tag_list.find_tag(DosTag.SYS_Input)
        if intag is not None:
            input_fh = _lookup_fh(dos, intag.get_data())
    if output_fh is None and tag_list is not None:
        outtag = tag_list.find_tag(DosTag.SYS_Output)
        if outtag is not None:
            output_fh = _lookup_fh(dos, outtag.get_data())

    return input_fh, output_fh, owned


def _lookup_fh(dos, b_addr, warn=True):
    """resolve a caller supplied DOS file handle BPTR

    Returns ``None`` for a null or unknown handle.  The AmigaOS shell's ``Run``
    built-in hands a hand-crafted ``FileHandle`` (built with ``AllocVec``) to
    ``System()`` as ``SYS_Input``; it was never opened through DOS and is thus
    not tracked by the file manager.  An unknown handle must not abort the call.
    """
    if not b_addr:
        return None
    try:
        return dos.file_mgr.get_by_b_addr(b_addr)
    except ValueError:
        if warn:
            log_dos.warning("ignoring unknown file handle b@%08x", b_addr)
        return None


def _read_handle_command(mem, b_addr):
    """read the command line from the shell's hand-crafted ``SYS_Input`` handle

    The AmigaOS shell's ``Run`` built-in builds a ``FileHandle`` with
    ``AllocVec`` whose ``fh_Buf`` points to the command text and ``fh_End`` is
    its length, then hands it to ``System()`` as ``SYS_Input``.  It is not a DOS
    handle, so read the buffer directly; this is what makes ``Run`` actually
    execute its command.  Returns ``None`` when the handle does not describe
    such a buffer.
    """
    if not b_addr:
        return None
    try:
        fh = FileHandleStruct(mem, (b_addr << 2) & 0xFFFFFFFF)
        length = fh.fh_End.val
        buf_baddr = fh.fh_Buf.val
    except Exception:
        return None
    if length <= 0 or length > 0x10000 or not buf_baddr:
        return None
    try:
        data = mem.r_block((buf_baddr << 2) & 0xFFFFFFFF, length)
    except Exception:
        return None
    return bytes(data).decode("latin-1")


def _open_in_name(dos, ctx, name_ptr):
    """open the console named by ``SYS_InName`` for a new shell (or ``None``)

    The AmigaDOS console is a device, so only an openable name (``CONSOLE:``,
    ``*``) yields a handle.  ``C:NewCLI`` passes a full window specification
    (``CON:0/50/...``) that vamos cannot map to a window yet (Slice 6); the new
    shell then falls back to the caller's console.
    """
    if not name_ptr:
        return None
    name = ctx.mem.r_cstr(name_ptr)
    if not name:
        return None
    fh = dos.file_mgr.open(None, name, "r")
    if fh is None:
        log_dos.info("SystemTagList: SYS_InName '%s' not openable, using console", name)
    return fh


# ----- run code/processes in the caller's task -----


class _SubProcessWatcher:
    """capture a synchronous command's exit code and wake the waiting caller.

    ``run_sub_process`` blocks the caller until the command's task has been
    removed. The task removal is reported from inside the command's greenlet,
    so the caller must not be woken there: switching to it would suspend the
    command before its process is freed. The wake up is deferred to an
    after-schedule callback that runs once the command has fully unwound.
    """

    def __init__(self, scheduler, task, parent_task):
        self.scheduler = scheduler
        self.task = task
        self.parent_task = parent_task
        self.exit_code = 0

    def on_event(self, event):
        if event.task is not self.task:
            return
        if event.type != SchedulerEvent.Type.REMOVE_TASK:
            return
        # NativeTask only stores exit_code after it reported REMOVE_TASK, so
        # read the code the command left in D0 from its run state here
        run_state = getattr(self.task, "run_state", None)
        regs = getattr(run_state, "regs", None) if run_state is not None else None
        self.exit_code = regs[REG_D0] if regs else 0
        self.scheduler.add_after_schedule_callback(self._wake_parent)

    def _wake_parent(self):
        self.scheduler.remove_after_schedule_callback(self._wake_parent)
        self.parent_task.set_signal(SIGF_SINGLE, SIGF_SINGLE)


def run_sub_process(scheduler, runner, proc, on_exit=None):
    """run a freshly loaded command process to completion.

    ``SystemTagList``/``Execute`` block until the command is done, but the
    command is its own AmigaDOS process: it gets its own scheduler task, so it
    can ``Wait()``/``Signal()`` and may start further processes (a daemon) that
    outlive it. The caller sleeps on ``SIGF_SINGLE`` until that task has ended
    and its process has been freed.

    Without a running caller task (a Python caller) the code is run inline in
    the current runtime, as before.

    ``on_exit(proc, ret_code)`` is called with the process and its exit code
    just before the process is freed, in both paths; its return value becomes
    the code ``run_sub_process`` reports. A shell uses it to read its ``RC``
    variable and release its private variable table before the process is torn
    down.
    """
    log_proc.info("start sub process: %s", proc)
    task = proc.get_sched_task()
    parent_task = scheduler.get_running_task() if scheduler is not None else None

    if parent_task is None:
        # no task to block on: run the command inline in the current runtime
        cur_task = scheduler.cur_task if scheduler is not None else None
        if scheduler is not None:
            scheduler._report_event(SchedulerEvent.Type.ADD_TASK, task)
            scheduler._report_event(SchedulerEvent.Type.READY_TASK, cur_task)
            scheduler._report_event(SchedulerEvent.Type.ACTIVE_TASK, task)
        run_state = runner(task.get_code())
        ret_code = run_state.regs[REG_D0]
        if on_exit is not None:
            ret_code = on_exit(proc, ret_code)
        proc.free()
        if scheduler is not None:
            scheduler._report_event(SchedulerEvent.Type.READY_TASK, task)
            scheduler._report_event(SchedulerEvent.Type.ACTIVE_TASK, cur_task)
            scheduler._report_event(SchedulerEvent.Type.REMOVE_TASK, task)
        log_proc.info("return from sub process: ret_code=%d", ret_code)
        return ret_code

    watcher = _SubProcessWatcher(scheduler, task, parent_task)
    scheduler.add_event_callback(watcher.on_event)
    try:
        scheduler.add_task(task)
        # the command runs once we yield; drop a stale completion signal first
        parent_task.set_signal(0, SIGF_SINGLE)
        parent_task.wait(SIGF_SINGLE)
    finally:
        scheduler.remove_event_callback(watcher.on_event)

    ret_code = watcher.exit_code
    if on_exit is not None:
        ret_code = on_exit(proc, ret_code)
    log_proc.info("return from sub process: ret_code=%d", ret_code)

    # cleanup proc
    proc.free()

    return ret_code


def run_sub_command(
    process, start_pc, args_ptr, args_len, stack_size, reg_d1=0, bcpl_entry=None
):
    """run a loaded command in the caller's task with a fresh stack

    This is the low-level runner shared by ``RunCommand()`` and the native
    shell branch of ``SystemTagList()``: the caller is overloaded with the
    command and gets its own stack, but no new task is created.

    ``bcpl_entry`` is the ``START`` routine (``GV[1]``) of a BCPL command.
    When given, the command is entered through the BCPL call-in with the BCPL
    calling registers instead of the C ``D0/A0`` argument convention.
    """
    ctx = process.ctx
    alloc = ctx.alloc
    if bcpl_entry is not None and stack_size < PROC_STACKSIZE:
        # AROS RunCommand: "if(stacksize < PROC_STACKSIZE) stacksize =
        # PROC_STACKSIZE".  The old BCPL CLI passes 0, but a BCPL command's
        # initial frame and its local workspace live at the bottom of the
        # stack, so it needs a real one.
        stack_size = PROC_STACKSIZE
    new_stack = Stack.alloc(alloc, stack_size)
    task = process.proc.pr_Task
    # save old stack
    oldstack_lower = task.tc_SPLower.aptr
    oldstack_upper = task.tc_SPUpper.aptr
    # activate new stack
    task.tc_SPLower.aptr = new_stack.get_lower()
    task.tc_SPUpper.aptr = new_stack.get_upper()
    # NOTE: the Manx fexec and BPCL mess is not (yet) setup here.

    try:
        if bcpl_entry is not None:
            # a BCPL command is entered through the call-in (AROS
            # ``BCPL_thunk``): A4 is the entry, A1 the initial frame near the
            # bottom of the new stack (the extra word leaves room for the
            # caller's A4 slot the outermost BCPL_rts reads back at [A1-4]),
            # A3 the exit stub and A5/A6 the trampolines.  A0 must be zero
            # (BCPL uses it as the base of absolute addressing).
            bcpl = ctx.dos_lib.bcpl
            start_pc = bcpl.call_in_addr
            set_regs = {
                REG_D0: BCPL_FRAME_SIZE,
                REG_D1: 0,
                REG_D2: 0,
                REG_D3: 0,
                REG_D4: 0,
                REG_A0: 0,
                REG_A1: new_stack.get_lower() + 4,
                REG_A2: bcpl.gv_base,
                REG_A3: bcpl.exit_stub_addr,
                REG_A4: bcpl_entry,
                REG_A5: bcpl.jsr_addr,
                REG_A6: bcpl.rts_addr,
            }
        else:
            # new proc registers: d0=arg_len a0=arg_cptr
            # d2=stack_size. This value is also in 4(sp), but various C
            # programs rely on it being present (1.3-3.1 at least have it).
            set_regs = {
                REG_D0: args_len,
                REG_D1: reg_d1,
                REG_A0: args_ptr,
                REG_D2: stack_size,
            }
        get_regs = [REG_D0]
        code = Code(start_pc, new_stack.get_initial_sp(), set_regs, get_regs)

        rs = ctx.runner(code)
        ret_code = rs.regs[REG_D0]
        log_proc.info("return from RunCommand: ret_code=%d", ret_code)
        return ret_code
    finally:
        task.tc_SPLower.aptr = oldstack_lower
        task.tc_SPUpper.aptr = oldstack_upper
        new_stack.free()


# ----- user shell (NewCLI/NewShell) -----


def _user_shell_requested(tag_list):
    """TRUE when the caller asked to run the command through a shell.

    ``SystemTagList(cmd, SYS_UserShell=TRUE)`` runs ``cmd`` through the user's
    shell (RKRM DOS "Processes"); ``C:NewCLI``/``C:NewShell`` pass a NULL
    command plus ``SYS_CmdStream`` instead.
    """
    if tag_list is None:
        return False
    tag = tag_list.find_tag(DosTag.SYS_UserShell)
    return tag is not None and tag.get_data() != 0


# the NewCLI/NewShell-only tags: their presence means the caller wants a *new*
# shell process, not a command run through the current shell
_NEW_SHELL_TAGS = (DosTag.SYS_Asynch, DosTag.SYS_CmdStream, DosTag.SYS_InName)


def _new_shell_launch(ctx, cmd, tag_list):
    """TRUE when a ``SYS_UserShell`` request must open a *new* shell process.

    A plain program has no shell to hand the command to, so it always gets a
    new shell.  A program the shell started with ``RunCommand()`` runs inline
    in the shell's task, so ``is_native_shell()`` is still true for it, but it
    passes a command string and likewise gets a new shell.  Only the shell's
    own ``Run``/``Execute`` built-ins pass a NULL command (the ``Run`` built-in
    hands the command over in a hand-crafted ``SYS_Input`` handle) and run
    through the current shell (the native-shell branch of ``system_tag_list``).
    ``C:NewCLI``/``C:NewShell`` pass ``SYS_Asynch`` and/or
    ``SYS_CmdStream``/``SYS_InName`` to open a new interactive shell.
    """
    if not ctx.process.is_native_shell():
        return True
    if cmd:
        return True
    if tag_list is None:
        return False
    return any(tag_list.find_tag(tag) is not None for tag in _NEW_SHELL_TAGS)


def _async_requested(tag_list):
    """TRUE when the caller asked for a fire-and-forget process (SYS_Asynch)"""
    if tag_list is None:
        return False
    tag = tag_list.find_tag(DosTag.SYS_Asynch)
    return tag is not None and tag.get_data() != 0


def _start_async_process(dos, ctx, proc):
    """schedule a freshly created process and return at once (SYS_Asynch)

    The process is freed by ``child_proc_event`` once its task has ended, the
    same bookkeeping ``CreateNewProc`` uses for its children.
    """
    scheduler = getattr(ctx, "scheduler", None)
    if scheduler is None:
        log_dos.warning("SystemTagList: SYS_Asynch without a scheduler")
        return 10  # RETURN_ERROR
    task = proc.get_sched_task()
    dos.child_procs[task] = proc
    scheduler.add_task(task)
    log_dos.info("SystemTagList: async process %s scheduled", proc)
    return 0


def _run_user_shell(dos, ctx, cmd, tag_list):
    """start the shell seglist as a new process (``SYS_UserShell``)

    The shell runs as its own AmigaDOS process, so with ``SYS_Asynch`` it can
    outlive the caller -- that is how ``C:NewCLI`` opens a shell in the
    background. Without ``SYS_Asynch`` the caller blocks until the shell has
    exited, mirroring ``SystemTagList`` (RKRM DOS "Processes").

    Returns ``None`` when the shell seglist could not be opened and a command
    was given: the caller then runs that command directly, so a program that
    only passes ``SYS_UserShell`` to get shell semantics still works when no
    user shell is configured (a plain ``proc`` mode without ``L:shell-seg``).
    """
    shell_bin = getattr(ctx, "shell_bin", None) or SHELL_SEG_DEFAULT
    shell_from = getattr(ctx, "shell_from", SHELL_FROM_DEFAULT)
    shell_exit = bool(getattr(ctx, "shell_exit", False))

    # a command string is run through the shell and the shell then exits; a
    # NULL command opens an interactive shell that reads the startup file
    if cmd:
        arg_str = cmd
        shell_from = None
        shell_exit = True
    else:
        arg_str = ""

    input_fh = output_fh = cmd_stream_fh = None
    if tag_list is not None:
        intag = tag_list.find_tag(DosTag.SYS_Input)
        if intag is not None:
            input_fh = _lookup_fh(dos, intag.get_data())
        outtag = tag_list.find_tag(DosTag.SYS_Output)
        if outtag is not None:
            output_fh = _lookup_fh(dos, outtag.get_data())
        # SYS_CmdStream is the command file the new shell reads from
        # (C:NewCLI FROM=); it becomes the shell's current input
        cstag = tag_list.find_tag(DosTag.SYS_CmdStream)
        if cstag is not None:
            cmd_stream_fh = _lookup_fh(dos, cstag.get_data())
        # SYS_InName names the console to open for the shell; vamos' console is
        # the host tty, so only an openable name (e.g. "CONSOLE:"/"*") is used
        # and an unsupported window spec falls back to the caller's input
        if input_fh is None:
            inname = tag_list.find_tag(DosTag.SYS_InName)
            if inname is not None:
                input_fh = _open_in_name(dos, ctx, inname.get_data())

    proc = ShellProcess(
        ctx,
        shell_bin,
        arg_str,
        input_fh=input_fh,
        output_fh=output_fh,
        # the new shell gets its own lock on the caller's current dir (the mode
        # creates it from the path, like CreateNewProc's absent NP_CurrentDir)
        cwd=getattr(ctx.process, "cwd", None),
        shell_from=shell_from,
        shell_exit=shell_exit,
        cmd_stream_fh=cmd_stream_fh,
        # a missing shell is handled here: fall back to a plain process for a
        # command, so the load miss is not an error
        load_error=False,
    )
    if not proc.ok:
        # a command can still run as an ordinary process; only an interactive
        # new shell (NewCLI/NewShell) has to fail without the shell seglist
        if cmd:
            log_dos.warning(
                "SystemTagList: no user shell '%s' for '%s'; running it as a "
                "plain process (start a shell with -x for shell semantics)",
                shell_bin,
                cmd,
            )
            return None
        log_dos.warning("SystemTagList: can't open user shell '%s'", shell_bin)
        return 10  # RETURN_ERROR

    if _async_requested(tag_list):
        return _start_async_process(dos, ctx, proc)
    # The shell runs as its own process with a private local-variable table,
    # seeded from the caller (NP_CopyVars semantics).  A shell exits with its
    # *own* status (the 3.9 shell leaves its endcli code, e.g. 132), not the
    # command's: the command's return code is what the shell stored in its RC
    # variable (RKRM AmigaDOS "Shell Variables").  Read RC from the table and
    # release the table just before the shell process is freed, so a caller
    # like smake sees the command's result.
    proc._local_vars = {}
    copy_local_vars(dos, ctx, proc)

    def shell_exit(proc, ret_code):
        rc = _shell_rc(ctx, proc, ret_code)
        free_local_vars(dos, ctx, proc)
        return rc

    return run_sub_process(ctx.scheduler, ctx.runner, proc, on_exit=shell_exit)


def _shell_rc(ctx, proc, default):
    """the return code a user shell recorded in its ``RC`` variable.

    A shell sets ``RC`` to the return code of the command it ran (RKRM AmigaDOS
    "Shell Variables"); the variable holds the code as a string, so parse it.
    The shell keeps its own local-variable table (``proc._local_vars``), which
    is read here before it is freed.  ``default`` -- the shell process's own
    exit code -- is used when the shell left no usable ``RC``.
    """
    table = getattr(proc, "_local_vars", None)
    if not table:
        return default
    for (name, _vtype), node in table.items():
        if name != "rc" or node.lv_Value.aptr == 0:
            continue
        try:
            return int(ctx.mem.r_cstr(node.lv_Value.aptr))
        except (ValueError, TypeError):
            break
    return default


def system_tag_list(dos, ctx, cmd, tag_list):
    log_dos.info("SystemTagList: cmd=%s tags=%s ctx=%s", cmd, tag_list, ctx)
    # SYS_UserShell: run the command (or open a new CLI) through the shell
    # seglist as its own process, even when the caller is a plain program.
    # The shell's own Run/Execute built-ins also pass SYS_UserShell, but with
    # a fake SYS_Input handle and no NewCLI tags: those run through the current
    # shell via the native-shell branch below.
    if _user_shell_requested(tag_list) and _new_shell_launch(ctx, cmd, tag_list):
        result = _run_user_shell(dos, ctx, cmd, tag_list)
        if result is not None:
            return result
        # the user shell seglist is not available: fall through and run the
        # command as an ordinary process (a plain program did this before the
        # shell handling was added, and many tools pass SYS_UserShell merely to
        # get shell semantics)
    # cmd is at this point a full string of commands to execute.
    # The shell's own Run/Execute built-ins (SYS_UserShell, no command string:
    # the Run built-in hands the command line over in a hand-crafted SYS_Input
    # handle) run through the current shell.  Any other request that merely
    # happens to come from the shell -- a command the shell started with
    # RunCommand() calling Execute()/SystemTagList() -- is an ordinary command
    # and must run as its own process (the branch below), not overload the
    # shell's task.  An ARexx client (RX) that starts RexxMast through
    # Execute() needs the new process scheduled while it waits, or the REXX
    # port is not up when it looks for it.
    if ctx.process.is_native_shell() and _user_shell_requested(tag_list) and not cmd:
        cli_addr = ctx.process.get_cli_struct()
        cli = CLIStruct(ctx.mem, cli_addr)
        # a caller supplied SYS_Input handle receives the command line, else
        # vamos opens a fresh NIL: stream to push the commands into
        new_input = None
        input_cmd = None
        if tag_list is not None:
            intag = tag_list.find_tag(DosTag.SYS_Input)
            if intag is not None:
                b_addr = intag.get_data()
                new_input = _lookup_fh(dos, b_addr, warn=False)
                if new_input is None and not cmd:
                    # the shell's Run built-in passes a hand-crafted FileHandle
                    # whose buffer holds the command to run
                    input_cmd = _read_handle_command(ctx.mem, b_addr)
                    if input_cmd is None:
                        log_dos.warning("ignoring unknown file handle b@%08x", b_addr)
        if new_input is None:
            new_input = dos.file_mgr.open(None, "NIL:", "r")
        if new_input is None:
            log_dos.warning(
                "SystemTagList: can't create new input file handle for "
                "SystemTagList('%s')",
                cmd,
            )
            return 0xFFFFFFFF
        # Push-back the built-in's command into the input buffer.  (A caller
        # with a command string is a program, not a built-in: it runs through
        # the ordinary process branch below and never reaches here.)
        if input_cmd:
            new_input.setbuf(input_cmd)
        new_stdin = dos.file_mgr.open(None, "*", "rw")
        outtag = tag_list.find_tag(DosTag.SYS_Output) if tag_list is not None else None
        # print "setting new input to %s" % new_input
        # and install this as current input. The shell will read from that
        # instead until it hits the EOF
        input_fhsi = cli.cli_StandardInput.aptr
        input_fhci = cli.cli_CurrentInput.aptr
        if outtag:
            data = outtag.get_data()
            if data != 0:
                output_fhci = cli.cli_StandardOutput.aptr
                cli.cli_StandardOutput.aptr = data << 2
        else:
            output_fhci = None
        cli.cli_CurrentInput.aptr = new_input.mem.addr
        cli.cli_StandardInput.aptr = new_stdin.mem.addr
        cli.cli_Background.val = DOSTRUE_S
        # Create the Packet for the background process.
        packet = ctx.process.run_system()
        stack_size = cli.cli_DefaultStack.val << 2
        current_dir = ctx.process.get_current_dir()
        dup_lock = dos.lock_mgr.dup_lock(dos.get_current_dir(ctx))
        cur_module = cli.cli_Module.aptr
        cur_out = ctx.process.proc.pr_COS.aptr
        cur_setname = ctx.mem.r_bstr(cli.cli_SetName.aptr)
        cli.cli_Module.aptr = 0
        ctx.process.set_current_dir(dup_lock.mem.addr)
        dos.cur_dir_lock = dup_lock

        # run command
        reg_d1 = packet >> 2
        code_start = ctx.process.shell_start
        log_dos.info("(Shell)SystemTagList: pc=%08x", code_start)
        ret_code = run_sub_command(ctx.process, code_start, 0, 0, stack_size, reg_d1)
        log_dos.info(
            "(Shell)SystemTagList returned: cmd='%s' tags=%s: ret_code=%d",
            cmd,
            tag_list,
            ret_code,
        )

        # shutdown
        cli.cli_CurrentInput.aptr = input_fhci
        cli.cli_StandardInput.aptr = input_fhsi
        cli.cli_Background.val = DOSFALSE
        cli.cli_Module.aptr = cur_module
        if output_fhci is not None:
            cli.cli_StandardOutput.aptr = output_fhci
        # Channels are closed by the dying shell
        ctx.mem.w_bstr(cli.cli_SetName.aptr, cur_setname)
        ctx.process.proc.pr_CIS.aptr = input_fhci
        ctx.process.proc.pr_COS.aptr = cur_out
        # infile = dos.file_mgr.get_by_b_addr(input_fhci >> 2,False)
        # infile.setbuf("")
        ctx.process.set_current_dir(current_dir)
        dos.cur_dir_lock = dos.lock_mgr.get_by_b_addr(current_dir >> 2)
        dos.setioerr(ctx, ret_code)
        return 0
    else:
        # parse "command line"
        cl = CommandLine()
        res = cl.parse_line(cmd)
        if res != cl.LINE_OK:
            log_dos.info("SystemTagList: error parsing command: '%s' -> %d", res)
            return 10  # RETURN_ERROR
        binary = cl.get_cmd()
        arg_str = cl.get_arg_str()
        log_dos.info("SystemTagList: bin='%s' arg_str='%s'", binary, arg_str[:-1])
        # fetch current dir for current process
        cur_proc = ctx.process
        cwd_lock = cur_proc.cwd_lock
        cwd = cur_proc.cwd
        # Run is a shell built-in, not a C: command: without a shell to hand
        # it to, start its command in the background here
        if _is_run_builtin(ctx, cwd_lock, binary):
            return _run_background(dos, ctx, cl, tag_list)
        # resolve the command's input/output: command line redirection wins
        # over the SYS_Input/SYS_Output handles Execute() forwarded
        redir = _resolve_redirection(dos, cwd_lock, cl, tag_list)
        if redir is None:
            return 10  # RETURN_ERROR
        input_fh, output_fh, redir_fhs = redir
        # create a process and run it...
        try:
            proc = BinProcess(
                ctx,
                binary,
                arg_str,
                input_fh=input_fh,
                output_fh=output_fh,
                cwd=cwd,
                cwd_lock=cwd_lock,
            )
            if not proc.ok:
                log_dos.warning(
                    "SystemTagList: can't create process for '%s' args=%s",
                    binary,
                    arg_str,
                )
                return DOSTRUE
            return run_sub_process(ctx.scheduler, ctx.runner, proc)
        finally:
            # close only the handles opened for the redirection here
            for fh in redir_fhs:
                dos.file_mgr.close(fh)


def _is_run_builtin(ctx, lock, binary):
    """TRUE when ``binary`` is the shell's ``Run`` built-in.

    ``Run`` is built into the AmigaOS 2.0+ shell and has no file in ``C:``.  A
    program that calls ``SystemTagList("Run >NIL: prog")``/``Execute()``
    outside a shell (BBS doors such as OpElim start their background server
    this way) gets the built-in.  A real ``Run`` command on the command path
    (the 1.3 ``C:Run``) is loaded and run like any other command.
    """
    if binary.lower() != "run":
        return False
    opener = getattr(ctx.seg_loader, "file_opener", None)
    if opener is None:
        return True
    for path in ctx.path_mgr.ami_command_paths(lock, binary):
        fobj = opener.open(path, lock)
        if fobj is not None:
            fobj.close()
            return False
    return True


def _run_background(dos, ctx, cl, tag_list):
    """the shell's ``Run`` built-in: start a command as a background process

    ``Run``'s own redirection (``Run >NIL: <NIL: prog``) or the ``Execute()``
    handles become the command's input and output.  The command runs as a
    CLI process of its own beside the caller, which gets ``0`` back at once;
    the process, its own lock on the current directory and the redirection
    handles are released when it ends.  Like the shell, ``Run`` announces the
    new process as ``[CLI n]`` on its output.
    """
    run_line = CommandLine()
    cmd_line = cl.get_arg_str().strip()
    if not cmd_line or run_line.parse_line(cmd_line) != run_line.LINE_OK:
        log_dos.warning("Run: no command to run: '%s'", cmd_line)
        return 10  # RETURN_ERROR
    binary = run_line.get_cmd()
    arg_str = run_line.get_arg_str()
    cur_proc = ctx.process
    redir = _resolve_redirection(dos, cur_proc.cwd_lock, cl, tag_list)
    if redir is None:
        return 10  # RETURN_ERROR
    input_fh, output_fh, redir_fhs = redir
    try:
        proc = BinProcess(
            ctx,
            binary,
            arg_str,
            input_fh=input_fh,
            output_fh=output_fh,
            # the command may outlive the caller: it gets its own lock on the
            # caller's current dir, released when it ends
            cwd=getattr(cur_proc, "cwd", None),
        )
    except Exception:
        for fh in redir_fhs:
            dos.file_mgr.close(fh)
        raise
    if not proc.ok:
        log_dos.warning("Run: can't run '%s' args=%s", binary, arg_str[:-1])
        for fh in redir_fhs:
            dos.file_mgr.close(fh)
        return 10  # RETURN_ERROR
    proc.dos_close_fhs = redir_fhs
    ret = _start_async_process(dos, ctx, proc)
    if ret != 0:
        dos.child_procs.pop(proc.get_sched_task(), None)
        proc.free()
        for fh in redir_fhs:
            dos.file_mgr.close(fh)
        return ret
    log_dos.info("Run: '%s' started as CLI %d", binary, proc.cli_num)
    out = output_fh if output_fh is not None else dos.file_mgr.get_output()
    if out is not None:
        out.write(b"[CLI %d]\n" % proc.cli_num)
        out.flush()
    return 0


def load_seg_list(dos, ctx, name, lock):
    """load a seglist by Amiga path and register it for UnLoadSeg"""
    b_addr = ctx.seg_loader.load_ami_seglist(name, lock)
    if b_addr == 0:
        log_dos.warning("LoadSeg: '%s' -> not found!", name)
        return 0
    # overlay seglists are returned as negative BPTR
    info = ctx.seg_loader.get_info(b_addr)
    if info.has_overlay():
        b_addr = -b_addr
    log_dos.info("LoadSeg: '%s' -> %08x", name, b_addr)
    dos.seg_lists[b_addr] = name
    return b_addr


def run_command(dos, ctx, b_addr, stack, args, length):
    if b_addr >= 0x80000000:
        b_addr -= 0x100000000
    if b_addr not in dos.seg_lists:
        raise VamosInternalError(
            "Trying to run unknown LoadSeg seg_list: b_addr=%08x" % b_addr
        )
    else:
        name = dos.seg_lists[b_addr]
    # cli_Module names the seglist of the command being run (RKRM AmigaDOS
    # "Command Line Interface"). A shell clears it on startup and fills it per
    # command (AROS Shell.c does the same), so RunCommand points the caller's
    # cli_Module at the command's seglist for the duration and restores the
    # previous value afterwards. A command that re-runs its own module through
    # CreateNewProc(NP_SegList=cli_Module) (C:LoadResource) then gets a real
    # seglist instead of 0.
    cli = _cli(ctx)
    old_module = cli.cli_Module.bptr if cli is not None else None
    if cli is not None:
        cli.cli_Module.bptr = b_addr
    cmdline = ctx.mem.r_cstr(args)
    # push command line into input buffer so ReadArgs()/ReadItem() see it
    input_fh = ctx.process.get_input()
    input_fh.setbuf(cmdline)
    # AmigaDOS RunCommand also exposes the command line through the process
    # input FileHandle buffer (fh_Buf/fh_Pos/fh_End).  The shell's Run built-in
    # copies the command from there before handing it to System(), so without
    # this the fake SYS_Input handle would carry garbage.
    fh_struct = getattr(input_fh, "struct", None)
    saved_fh = None
    if fh_struct is not None and length > 0:
        saved_fh = (fh_struct.fh_Buf.val, fh_struct.fh_Pos.val, fh_struct.fh_End.val)
        fh_struct.fh_Buf.val = (args & 0xFFFFFFFF) >> 2
        fh_struct.fh_Pos.val = 0
        fh_struct.fh_End.val = length
    log_dos.info(
        "RunCommand: seglist=%08x(%s) stack=%d args=%s",
        b_addr,
        name,
        stack,
        cmdline,
    )
    # round up the stack
    stack = (stack + 3) & -4
    prog_start = (abs(b_addr) << 2) + 4
    # a BCPL command is entered through the BCPL call-in, not at its first
    # byte: run the runtime binder over its segments and, when it bound the
    # START routine (GV[1]), pass that entry to the runner.
    bcpl_entry = None
    dos_lib = getattr(ctx, "dos_lib", None)
    bcpl = getattr(dos_lib, "bcpl", None)
    if bcpl is not None:
        info = ctx.seg_loader.get_info(abs(b_addr))
        if (
            info is not None
            and getattr(info, "command", None) is None
            and info.seglist is not None
            and bcpl.install_segments(info.seglist)
        ):
            bcpl_entry = bcpl.get_start()
            log_dos.info("RunCommand: BCPL command, START=%08x", bcpl_entry)
    # the running command sees its arguments in pr_Arguments and returns
    # through pr_ReturnAddr; both are restored afterwards (RKRM)
    proc = _ami_proc(ctx)
    old_args = old_return = None
    if proc is not None:
        old_args = proc.pr_Arguments.aptr
        old_return = proc.pr_ReturnAddr.aptr
        proc.pr_Arguments.aptr = args & 0xFFFFFFFF
        machine = getattr(ctx, "machine", None)
        if machine is not None:
            proc.pr_ReturnAddr.aptr = machine.get_run_exit_addr()
    # the old BCPL CLI addresses its CommandLineInterface through the Global
    # Vector: mirror the CLI fields into the GV while a BCPL command runs and
    # copy back the ones it changed afterwards, so e.g. C:EndCLI's
    # cli_Background/cli_CurrentInput writes reach the shell (see the helpers
    # above).
    gv_snapshot = _cli_to_gv(ctx, bcpl) if bcpl_entry is not None else None
    try:
        ret_code = run_sub_command(
            ctx.process, prog_start, args, length, stack, bcpl_entry=bcpl_entry
        )
    finally:
        if gv_snapshot is not None:
            _gv_to_cli(ctx, bcpl, gv_snapshot)
        if cli is not None:
            cli.cli_Module.bptr = old_module
        if proc is not None:
            proc.pr_Arguments.aptr = old_args
            proc.pr_ReturnAddr.aptr = old_return
        # flush leftover input, preserving IoErr (AROS does the same to fix
        # the AmigaOS C:Execute)
        io_err = getattr(dos, "io_err", 0)
        input_fh.setbuf("")
        if saved_fh is not None:
            # restore the console input buffer state, but do not undo a faked
            # EOF: the shell's built-in 'endcli' (EndShell) clears fh_End to 0
            # so the next read returns EOF and the shell leaves its prompt
            # loop.  Only restore fh_End if the command left it non-zero.
            fh_struct.fh_Buf.val, fh_struct.fh_Pos.val = saved_fh[:2]
            if fh_struct.fh_End.val != 0:
                fh_struct.fh_End.val = saved_fh[2]
        dos.io_err = io_err
    return ret_code


def execute(dos, ctx, cmd, file, file2):
    """Execute(): run a command, temporarily redirecting input/output

    ``file``/``file2`` are BPTRs to the input/output file handles to use while
    the command runs (zero keeps the current handle). The command is run
    through ``_system_tag_list`` (so a test can replace it on the DOS lib).
    Returns DOSTRUE if the command could be found and started, DOSFALSE
    otherwise (never the command's return code).
    """
    # an empty command line with no handles creates a new interactive shell
    # (RKRM/AROS map this to "Run NewShell")
    if not cmd and not file and not file2:
        cmd = "Run NewShell"
    log_dos.info("Execute(%s, in=%s, out=%s)", cmd, file, file2)

    # forward the handles as SYS_Input/SYS_Output tags (AROS does the same)
    tags = []
    if file:
        tags.append((DosTag.SYS_Input, file))
    if file2:
        tags.append((DosTag.SYS_Output, file2))
    tag_list = TagList.alloc(ctx.alloc, *tags) if tags else None

    # keep the caller's handles visible to the non-native command runner
    proc = _ami_proc(ctx)
    old_cis = old_cos = None
    if proc is not None:
        old_cis = proc.pr_CIS.bptr
        old_cos = proc.pr_COS.bptr
        if file:
            proc.pr_CIS.bptr = file
        if file2:
            proc.pr_COS.bptr = file2
    try:
        result = dos._system_tag_list(ctx, cmd, tag_list)
    finally:
        if proc is not None:
            proc.pr_CIS.bptr = old_cis
            proc.pr_COS.bptr = old_cos
        if tag_list is not None:
            tag_list.free()
    # SystemTagList() returns 0 for success, otherwise the command result
    return DOSTRUE if result == 0 else DOSFALSE


def do_shell_method_tag_list(dos, ctx, method, tags):
    """``DoShellMethodTagList()`` (dos.library V47): run a shell method.

    The shell installs ``cle_Hook`` in the calling process's extended CLI
    (``ExtendedCli()``); dos.library invokes it as the RKRM "Setting the Shell
    Interface Hook" describes::

        result = ShellHook(hook, &method, tags)
        D0              A0     A1       A2

    and returns the shell's ``D0``.  ``A1`` is a pointer to the method long
    word, not the value itself.  Without an extended shell, or before the
    shell has installed its hook, the call returns NULL and sets
    ``ERROR_OBJECT_WRONG_TYPE``.
    """
    from .ucli import extended_cli_addr

    cli_addr = extended_cli_addr(ctx)
    if cli_addr == 0:
        log_dos.info("DoShellMethodTagList: not an extended shell")
        dos.setioerr(ctx, ERROR_OBJECT_WRONG_TYPE)
        return 0
    hook = CLIStruct(ctx.mem, cli_addr).cle_Hook
    entry = hook.h_Entry.aptr
    if entry == 0:
        log_dos.info("DoShellMethodTagList: shell has no hook installed")
        dos.setioerr(ctx, ERROR_OBJECT_WRONG_TYPE)
        return 0
    tags_addr = tags.get_addr() if tags is not None else 0
    # the hook receives a pointer to the method, so keep it in guest memory
    method_mem = ctx.alloc.alloc_memory(4, label="ShellMethod")
    try:
        ctx.mem.w32(method_mem.addr, method & 0xFFFFFFFF)
        code = Code(
            entry,
            set_regs={REG_A0: hook.addr, REG_A1: method_mem.addr, REG_A2: tags_addr},
            get_regs=[REG_D0],
        )
        result = ctx.runner(code, name="DoShellMethodTagList")
        if result.mach_error:
            raise result.mach_error
        ret = result.regs[REG_D0]
    finally:
        ctx.alloc.free_memory(method_mem)
    log_dos.info(
        "DoShellMethodTagList(method=%08x): -> %08x",
        method & 0xFFFFFFFF,
        ret & 0xFFFFFFFF,
    )
    return ret


# ----- CliInit support -----


def cli_init(dos, ctx, dp):
    """``CliInit()``: initialize the *boot* CLI (AROS private).

    AmigaOS calls this with a NULL packet once, to start the initial boot
    shell.  vamos builds its initial shell in shell mode instead, so this
    entry point is never used; it stays a no-op for API completeness.
    """
    log_dos.info("CliInit: no boot CLI in vamos, ignored")
    return 0


def cli_init_newcli(dos, ctx, dp):
    """``CliInitNewcli()``: initialize a shell process's CLI (dos.library V47).

    A user shell calls this with its startup packet to fill in the CLI stream
    fields (AROS ``internal_CliInitAny``).  vamos has already done that in
    ``ShellProcess._setup_cli_input`` before the shell runs, and it presents a
    Run-style packet (``dp_Res1 == 0``), so the supported shells call
    ``CliInitRun`` instead; the BCPL shell reaches the same code through the
    GV ``CliInit`` slot (``bcpl_runtime._cliinit``).  Kept as a no-op so a
    shell that still calls it keeps the CLI vamos built.
    """
    log_dos.info("CliInitNewcli: CLI already built by ShellProcess, ignored")
    return 0


def cli_init_run(dos, ctx, dp):
    # check dos packet
    type = dp.type.val
    res1 = dp.res1.val
    res2 = dp.res2.val
    log_dos.info(
        "CliInitRun pkt@%08x type=%d res1=%d res2=%d", dp.addr, type, res1, res2
    )
    # run style
    if type != 0 and res1 == 0 and res2 == 0:
        # setup CLI with legacy CliInit
        return 0x80000008  # valid, and a async Run call.
    else:
        log_dos.warning(
            "CliInitRun: unsupported mode: type=%d res1=%d res2=%d",
            type,
            res1,
            res2,
        )
        return 0


__all__ = [
    "MAX_CLI",
    "child_proc_event",
    "cli_init",
    "cli_init_newcli",
    "cli_init_run",
    "create_new_proc",
    "create_proc",
    "do_shell_method_tag_list",
    "execute",
    "exit_process",
    "find_cli_proc",
    "get_arg_str",
    "get_console_task",
    "get_current_dir",
    "get_current_dir_name",
    "get_file_sys_task",
    "get_program_dir",
    "get_program_name",
    "get_prompt",
    "load_seg_list",
    "max_cli",
    "run_command",
    "run_sub_command",
    "run_sub_process",
    "set_arg_str",
    "set_console_task",
    "set_current_dir_name",
    "set_file_sys_task",
    "set_program_dir",
    "set_program_name",
    "set_prompt",
    "system_tag_list",
]


class CliMixin:
    """dos.library fd methods (HANDLER.md step 22m)."""

    def GetProgramName(self, ctx, buf_ptr, max_len):
        return get_program_name(self, ctx, buf_ptr, max_len)

    def GetProgramDir(self, ctx):
        return get_program_dir(self, ctx)

    def GetArgStr(self, ctx):
        return get_arg_str(self, ctx)

    def SystemTagList(self, ctx, cmd: CSTR, tag_list: TagList):
        return self._system_tag_list(ctx, cmd.get_str(), tag_list)

    def _system_tag_list(self, ctx, cmd, tag_list):
        return system_tag_list(self, ctx, cmd, tag_list)

    def _load_seg_list(self, ctx, name, lock):
        return load_seg_list(self, ctx, name, lock)

    def RunCommand(self, ctx, b_addr, stack, args, length):
        return run_command(self, ctx, b_addr, stack, args, length)

    def CliInit(self, ctx, dp: DosPacket):
        return cli_init(self, ctx, dp)

    def CliInitNewcli(self, ctx, dp: DosPacket):
        return cli_init_newcli(self, ctx, dp)

    def CliInitRun(self, ctx, dp: DosPacket):
        return cli_init_run(self, ctx, dp)

    def CreateNewProc(self, ctx, tags: TagList):
        return create_new_proc(self, ctx, tags)

    def SetCurrentDirName(self, ctx, str_addr):
        return set_current_dir_name(self, ctx, str_addr)

    def SetPrompt(self, ctx, str_addr):
        return set_prompt(self, ctx, str_addr)

    def GetFileSysTask(self, ctx):
        return get_file_sys_task(self, ctx)

    def SetFileSysTask(self, ctx, port):
        return set_file_sys_task(self, ctx, port)

    def CreateProc(self, ctx, name: CSTR, pri: LONG, segList: LONG, stackSize: LONG):
        return create_proc(
            self, ctx, name.get_str(), pri.val, segList.val, stackSize.val
        )

    def Exit(self, ctx, returnCode: LONG):
        return exit_process(self, ctx, returnCode.val)

    def Execute(self, ctx, string: CSTR, file: LONG, file2: LONG):
        return execute(self, ctx, string.get_str(), file.val, file2.val)

    def GetConsoleTask(self, ctx):
        return get_console_task(ctx)

    def SetConsoleTask(self, ctx, task: LONG):
        return set_console_task(ctx, task.val)

    def SetArgStr(self, ctx, string: CSTR):
        return set_arg_str(ctx, string.aptr)

    def FindCliProc(self, ctx, num: LONG):
        return find_cli_proc(ctx, num.val)

    def MaxCli(self, ctx):
        return max_cli(ctx)

    def GetCurrentDirName(self, ctx, buf: LONG, length: LONG):
        return get_current_dir_name(self, ctx, buf.val, length.val)

    def SetProgramName(self, ctx, name: CSTR):
        return set_program_name(self, ctx, name.get_str())

    def GetPrompt(self, ctx, buf: LONG, length: LONG):
        return get_prompt(self, ctx, buf.val, length.val)

    def SetProgramDir(self, ctx, lock: LONG):
        return set_program_dir(ctx, lock.val)

    def GetCurrentDir(self, ctx):
        return get_current_dir(ctx)

    def DoShellMethodTagList(self, ctx, method: LONG, tags: TagList):
        return do_shell_method_tag_list(self, ctx, method.val, tags)

    def _child_proc_event(self, event):
        """free a process made by CreateNewProc() once its task has ended"""
        return child_proc_event(self, event)
