"""``ShellMode``: the shell mode and the ``-x`` shortcut.

Step 6 of the shell refactor added the ``shell`` mode: ``-x``/``--shell`` and
``-M shell`` both select it, it runs the seg named by ``command.shell_bin``
(default ``L:shell-seg``), reads commands from ``command.shell_from`` (default
``S:Vamos-Startup``) and feeds positional arguments to the shell as a command
line.  ``-X``/``--shell-exit`` implies ``-x``, so it selects the mode as well.
"""

from types import SimpleNamespace

from amitools.vamos.lib.dos.Process import SHELL_FROM_DEFAULT
from amitools.vamos.mode.proc import ProcMode
from amitools.vamos.mode.setup import ModeSetup
from amitools.vamos.mode.shell import SHELL_SEG_DEFAULT, ShellMode


class _FakeProcArgs:
    """resolve paths from a mapping (identity for anything not in it)"""

    def __init__(self, resolved):
        self.resolved = resolved
        self.calls = []

    def make_bin_path(self, cmd_cfg, path):
        self.calls.append(path)
        if isinstance(self.resolved, dict):
            return self.resolved.get(path, path)
        return self.resolved

    def make_shell_cmd_line(self, cmd_cfg):
        args = getattr(cmd_cfg, "args", [])
        if not args:
            return None
        return " ".join(args) + "\n"


# ----- mode selection -----


def mode_shell_select_x_test():
    # -x/--shell is a boolean shortcut for the shell mode
    cmd_cfg = SimpleNamespace(shell=True, mode="proc")
    assert isinstance(ModeSetup.select(cmd_cfg), ShellMode)


def mode_shell_select_mode_test():
    # -M shell selects the same mode without -x
    cmd_cfg = SimpleNamespace(shell=False, mode="shell")
    assert isinstance(ModeSetup.select(cmd_cfg), ShellMode)


def mode_shell_select_proc_test():
    # no -x and no -M shell keeps the default proc mode
    cmd_cfg = SimpleNamespace(shell=False, mode="proc")
    assert isinstance(ModeSetup.select(cmd_cfg), ProcMode)


def mode_shell_select_shell_exit_test():
    # -X/--shell-exit only means something for a shell, so it selects it
    cmd_cfg = SimpleNamespace(shell=False, mode="proc", shell_exit=True)
    assert isinstance(ModeSetup.select(cmd_cfg), ShellMode)


# ----- shell seg and startup file resolution -----


def mode_shell_process_args_default_test():
    mode = ShellMode()
    proc_args = _FakeProcArgs({"L:shell-seg": "wb:l/Shell-Seg"})
    cmd_cfg = SimpleNamespace(
        shell_bin=None, shell_from=None, shell_exit=False, pure_ami_path=False
    )
    mode_ctx = SimpleNamespace(proc_args=proc_args)
    # the default seg and startup file are used, the arg string is empty
    assert mode.make_process_args(mode_ctx, cmd_cfg) == ("wb:l/Shell-Seg", "")
    assert proc_args.calls == [SHELL_SEG_DEFAULT, SHELL_FROM_DEFAULT]
    assert mode.shell_from == SHELL_FROM_DEFAULT
    assert mode.shell_exit is False
    assert mode.cmd_line == ""


def mode_shell_process_args_cmd_line_test():
    # all positional args form the command line fed to the shell
    mode = ShellMode()
    proc_args = _FakeProcArgs({"L:shell-seg": "wb:l/Shell-Seg"})
    cmd_cfg = SimpleNamespace(
        shell_bin=None,
        shell_from=None,
        shell_exit=False,
        pure_ami_path=False,
        args=["dir", "work:opt"],
    )
    mode_ctx = SimpleNamespace(proc_args=proc_args)
    assert mode.make_process_args(mode_ctx, cmd_cfg) == (
        "wb:l/Shell-Seg",
        "dir work:opt\n",
    )
    assert mode.cmd_line == "dir work:opt\n"


def mode_shell_process_args_shell_exit_test():
    # --shell-exit is carried through to the process
    mode = ShellMode()
    proc_args = _FakeProcArgs({"L:shell-seg": "wb:l/Shell-Seg"})
    cmd_cfg = SimpleNamespace(
        shell_bin=None, shell_from="work:startup", shell_exit=True, pure_ami_path=False
    )
    mode_ctx = SimpleNamespace(proc_args=proc_args)
    assert mode.make_process_args(mode_ctx, cmd_cfg) == ("wb:l/Shell-Seg", "")
    assert mode.shell_exit is True


def mode_shell_process_args_configured_test():
    mode = ShellMode()
    proc_args = _FakeProcArgs(
        {"wb:l/Shell-Seg": "wb:l/Shell-Seg", "wb:startup": "wb:startup"}
    )
    cmd_cfg = SimpleNamespace(
        shell_bin="wb:l/Shell-Seg",
        shell_from="wb:startup",
        shell_exit=False,
        pure_ami_path=False,
    )
    mode_ctx = SimpleNamespace(proc_args=proc_args)
    assert mode.make_process_args(mode_ctx, cmd_cfg) == ("wb:l/Shell-Seg", "")
    assert proc_args.calls == ["wb:l/Shell-Seg", "wb:startup"]
    assert mode.shell_from == "wb:startup"


def mode_shell_process_args_host_shell_from_test():
    # a host path for the startup file is mapped to an Amiga path
    mode = ShellMode()
    proc_args = _FakeProcArgs(
        {"L:shell-seg": "wb:l/Shell-Seg", "/host/startup": "work:startup"}
    )
    cmd_cfg = SimpleNamespace(
        shell_bin=None,
        shell_from="/host/startup",
        shell_exit=False,
        pure_ami_path=False,
    )
    mode_ctx = SimpleNamespace(proc_args=proc_args)
    assert mode.make_process_args(mode_ctx, cmd_cfg) == ("wb:l/Shell-Seg", "")
    assert mode.shell_from == "work:startup"


def mode_shell_process_args_unmappable_test():
    mode = ShellMode()
    proc_args = _FakeProcArgs(None)
    cmd_cfg = SimpleNamespace(
        shell_bin="/host/Shell-Seg",
        shell_from=None,
        shell_exit=False,
        pure_ami_path=False,
    )
    mode_ctx = SimpleNamespace(proc_args=proc_args)
    assert mode.make_process_args(mode_ctx, cmd_cfg) is None


def mode_shell_process_args_unmappable_shell_from_test():
    # a host startup file that cannot be mapped disables the startup file
    mode = ShellMode()
    proc_args = _FakeProcArgs({"L:shell-seg": "wb:l/Shell-Seg", "/host/startup": None})
    cmd_cfg = SimpleNamespace(
        shell_bin=None,
        shell_from="/host/startup",
        shell_exit=False,
        pure_ami_path=False,
    )
    mode_ctx = SimpleNamespace(proc_args=proc_args)
    assert mode.make_process_args(mode_ctx, cmd_cfg) == ("wb:l/Shell-Seg", "")
    assert mode.shell_from is None


# ----- process construction -----


class _FakeDosCtx:
    """records the shell config ShellMode publishes for new-CLI support"""

    def __init__(self):
        self.shell_config = None

    def set_shell_config(self, shell_bin=None, shell_from=None, shell_exit=False):
        self.shell_config = (shell_bin, shell_from, shell_exit)


def mode_shell_make_process_test(monkeypatch):
    built = []

    class _FakeShellProcess:
        def __init__(
            self,
            dos_ctx,
            binary,
            arg_str,
            stack_size=None,
            cwd=None,
            shell_from=None,
            shell_exit=False,
            console_instance=None,
        ):
            built.append(
                (dos_ctx, binary, arg_str, stack_size, cwd, shell_from, shell_exit)
            )

    monkeypatch.setattr("amitools.vamos.mode.shell.ShellProcess", _FakeShellProcess)
    mode = ShellMode()
    mode.shell_from = "wb:startup"
    mode.shell_exit = True
    dos_ctx = _FakeDosCtx()
    proc = mode.make_process(dos_ctx, "wb:l/Shell-Seg", "", 8192, "root:")
    assert isinstance(proc, _FakeShellProcess)
    assert built == [(dos_ctx, "wb:l/Shell-Seg", "", 8192, "root:", "wb:startup", True)]
    # the shell config is published so a command can open a new shell
    assert dos_ctx.shell_config == ("wb:l/Shell-Seg", "wb:startup", True)


def mode_shell_make_process_default_shell_from_test(monkeypatch):
    built = []

    class _FakeShellProcess:
        def __init__(self, dos_ctx, binary, arg_str, stack_size=None, cwd=None, **kw):
            built.append((kw.get("shell_from"), kw.get("shell_exit")))

    monkeypatch.setattr("amitools.vamos.mode.shell.ShellProcess", _FakeShellProcess)
    mode = ShellMode()
    mode.make_process(_FakeDosCtx(), "wb:l/Shell-Seg", "", 8192, "root:")
    assert built == [(SHELL_FROM_DEFAULT, False)]
