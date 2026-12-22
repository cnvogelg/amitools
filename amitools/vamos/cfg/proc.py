from ..cfgcore import Argument, Parser, Value, ValueList


class ProcessParser(Parser):
    def __init__(self, ini_prefix=None, mode_args=True):
        def_cfg = {
            "process": {
                "command": {
                    "args": ValueList(str, allow_split=False),
                    "shell": False,
                    "shell_bin": Value(str, "L:shell-seg"),
                    "shell_from": Value(str, "S:Vamos-Startup"),
                    "shell_exit": False,
                    "pure_ami_path": False,
                    "raw_arg": False,
                    "mode": Value(str, "proc"),
                },
                "stack": 8,
                "vars": ValueList(str, allow_split=False),
            }
        }
        # The process *defaults* (shell_bin, stack, vars, ...) always belong to
        # the runtime.  The mode-selection arguments (the command itself plus
        # -x/-X/-M/-R) only make sense for the ``vamos`` tool, which picks a
        # run mode from the command line; a server gets its command from each
        # connection and passes mode_args=False.  The config keys stay
        # available either way (only the command line differs).
        cmd_args = {
            "shell_bin": Argument(
                "--shell-bin",
                action="store",
                help="Amiga path of the shell seg used by -x/--mode shell",
            ),
            "shell_from": Argument(
                "-f",
                "--shell-from",
                action="store",
                help="read shell commands from this file (Amiga or host "
                "path) before the interactive shell",
            ),
            "pure_ami_path": Argument(
                "-P",
                "--pure-ami-paths",
                action="store_true",
                help="do not allow sys paths for binary",
            ),
        }
        if mode_args:
            cmd_args.update(
                {
                    "args": Argument(
                        "args", nargs="*", help="AmigaOS binary arguments", order=2
                    ),
                    "shell": Argument(
                        "-x",
                        "--shell",
                        action="store_true",
                        help="run an AmigaOs shell instead of a binary",
                    ),
                    "shell_exit": Argument(
                        "-X",
                        "--shell-exit",
                        action="store_true",
                        help="exit the shell after reading the --shell-from file; "
                        "implies -x",
                    ),
                    "raw_arg": Argument(
                        "-R",
                        "--raw-arg",
                        action="store_true",
                        help="pass a single unmodified argument string",
                    ),
                    "mode": Argument(
                        "-M",
                        "--mode",
                        help="run mode. use 'list' for list of modes",
                    ),
                }
            )
        arg_cfg = {
            "process": {
                "command": cmd_args,
                "stack": Argument(
                    "-s",
                    "--stack-size",
                    action="store",
                    type=int,
                    help="set stack size in KiB",
                ),
                "vars": Argument(
                    "--set-var",
                    action="append",
                    help="set an AmigaDOS local variable: name=value",
                ),
            }
        }
        ini_trafo = {
            "process": {
                "command": {
                    "shell": "shell",
                    "shell_bin": "shell_bin",
                    "shell_from": "shell_from",
                    "shell_exit": "shell_exit",
                    "pure_ami_path": "pure_ami_paths",
                    "raw_arg": "raw_arg",
                },
                "stack": "stack_size",
                "vars": "vars",
            }
        }
        Parser.__init__(
            self,
            "proc",
            def_cfg,
            arg_cfg,
            "process",
            "command process options",
            ini_trafo,
            ini_prefix,
        )
