from amitools.vamos.libcore import LibCtx
from amitools.vamos.lib.dos.Process import SHELL_FROM_DEFAULT, SHELL_SEG_DEFAULT
from amitools.vamos.task import DosProcess


class DosLibCtx(LibCtx):
    def __init__(
        self,
        machine,
        alloc,
        runner,
        seg_loader,
        path_mgr,
        scheduler,
        handler_mgr=None,
        globvec=True,
    ):
        LibCtx.__init__(self, machine, runner, alloc)
        self.path_mgr = path_mgr
        self.seg_loader = seg_loader
        self.scheduler = scheduler
        # build the BCPL Global Vector in dos.library (disable with --no-globvec)
        self.globvec = globvec
        # file system handler registry, built by the caller (main) and passed
        # in; dos.library only consumes it
        self.handler_mgr = handler_mgr
        # NewCLI/NewShell support: the shell seglist and startup config used
        # when a program opens a new shell with SystemTagList(SYS_UserShell).
        # The shell mode overrides these with the resolved command.shell_bin /
        # shell_from; the defaults let a plain `proc` mode open the standard
        # shell seg. See lib/dos/Cli.py:run_user_shell.
        self.shell_bin = SHELL_SEG_DEFAULT
        self.shell_from = SHELL_FROM_DEFAULT
        self.shell_exit = False
        # the AmigaDOS CLI process table behind FindCliProc()/MaxCli(): the
        # CLI processes (the main process and every shell opened with
        # NewCLI/NewShell) keyed by their CLI number. RKRM AmigaDOS
        # "Processes": each CLI process carries its number in pr_TaskNum.
        self.cli_procs = {}
        # compat for process
        self.process = None
        self.exec_lib = None
        self.dos_lib = None

    def set_shell_config(self, shell_bin=None, shell_from=None, shell_exit=False):
        """record the shell a new CLI/NewShell should run (shell mode)"""
        if shell_bin is not None:
            self.shell_bin = shell_bin
        if shell_from is not None:
            self.shell_from = shell_from
        self.shell_exit = bool(shell_exit)

    def __str__(self):
        return "[DosLibCtx:cpu=%s,mem=%s,process=%s]" % (
            self.cpu,
            self.mem,
            self.process,
        )

    def set_exec_lib(self, exec_lib):
        self.exec_lib = exec_lib

    def set_dos_lib(self, dos_lib):
        self.dos_lib = dos_lib

    def set_cur_process(self, process):
        if process:
            assert isinstance(process, DosProcess)
        self.process = process

    # ----- CLI process table (FindCliProc / MaxCli) -----

    def alloc_cli_num(self):
        """return the lowest free CLI number (1-based)"""
        num = 1
        while num in self.cli_procs:
            num += 1
        return num

    def register_cli_proc(self, proc):
        """add a CLI process to the table and return its CLI number"""
        num = self.alloc_cli_num()
        self.cli_procs[num] = proc
        return num

    def unregister_cli_proc(self, num):
        """remove a CLI process from the table (on process exit)"""
        self.cli_procs.pop(num, None)

    def find_cli_proc(self, num):
        """the CLI process with the given number, or None"""
        return self.cli_procs.get(num)
