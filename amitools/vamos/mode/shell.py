from .proc import ProcessModeBase
from amitools.vamos.lib.dos.Process import (
    SHELL_FROM_DEFAULT,
    SHELL_SEG_DEFAULT,
    ShellProcess,
)
from amitools.vamos.log import log_proc


class ShellMode(ProcessModeBase):
    """run a shell seg (the ``shell`` mode, also selected by ``-x``).

    The shell seg is named by ``command.shell_bin`` (default
    ``L:shell-seg``).  Before the interactive shell starts it reads commands
    from ``command.shell_from`` (default ``S:Vamos-Startup``); a host path is
    mapped to an Amiga path.  Positional arguments form the command line that
    is fed to the shell after the startup file.  With ``command.shell_exit``
    the shell exits once that input is exhausted instead of going interactive;
    ``-X``/``--shell-exit`` selects this mode by itself, because an exit flag
    only makes sense for a shell.
    """

    def __init__(self):
        super().__init__("shell")
        self.shell_from = SHELL_FROM_DEFAULT
        self.shell_exit = False
        self.cmd_line = ""

    def make_process_args(self, mode_ctx, cmd_cfg):
        shell_bin = cmd_cfg.shell_bin or SHELL_SEG_DEFAULT
        binary = mode_ctx.proc_args.make_bin_path(cmd_cfg, shell_bin)
        if binary is None:
            return None
        log_proc.info("shell seg: %r", binary)
        # resolve the startup file here, too: this is the only place where a
        # host path from the command line is translated to an Amiga path.  A
        # host path that cannot be mapped disables the startup file (the shell
        # then starts interactively).
        shell_from = cmd_cfg.shell_from or SHELL_FROM_DEFAULT
        self.shell_from = mode_ctx.proc_args.make_bin_path(cmd_cfg, shell_from)
        self.shell_exit = bool(cmd_cfg.shell_exit)
        # all positional args form the command line the shell runs first
        self.cmd_line = mode_ctx.proc_args.make_shell_cmd_line(cmd_cfg) or ""
        log_proc.info(
            "shell startup file: %r (exit=%s) cmd=%r",
            self.shell_from,
            self.shell_exit,
            self.cmd_line,
        )
        return binary, self.cmd_line

    def make_process(
        self, dos_ctx, binary, arg_str, stack_size, cwd, console_instance=None
    ):
        # publish the shell config so a command run from this shell can open a
        # new shell (C:NewCLI/C:NewShell) with the same seglist and startup
        # file (see lib/dos/Cli.py:run_user_shell)
        dos_ctx.set_shell_config(binary, self.shell_from, self.shell_exit)
        return ShellProcess(
            dos_ctx,
            binary,
            arg_str,
            stack_size=stack_size,
            cwd=cwd,
            shell_from=self.shell_from,
            shell_exit=self.shell_exit,
            console_instance=console_instance,
        )
