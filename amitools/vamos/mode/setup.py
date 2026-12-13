from amitools.vamos.log import log_mode
from .proc import ProcMode
from .shell import ShellMode
from .test import TestMode


class ModeSetup:
    mode_map = {
        "proc": ProcMode,
        "shell": ShellMode,
        "test": TestMode,
    }

    @classmethod
    def help(cls):
        print("available modes:")
        for name in sorted(cls.mode_map.keys()):
            print(name)

    @classmethod
    def select(cls, cmd_cfg):
        # -x/--shell is a shortcut that selects the shell mode; -X/--shell-exit
        # only means something for a shell, so it selects the shell mode as well
        if cmd_cfg.shell or getattr(cmd_cfg, "shell_exit", False):
            mode = "shell"
        else:
            mode = cmd_cfg.mode
        log_mode.info("select mode '%s'", mode)

        # is mode available
        if mode in cls.mode_map:
            return cls.mode_map[mode]()
        else:
            cls.help()
