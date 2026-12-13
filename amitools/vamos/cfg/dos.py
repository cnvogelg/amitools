from ..cfgcore import Argument, Parser


class DosParser(Parser):
    def __init__(self, ini_prefix=None):
        def_cfg = {
            "dos": {
                "globvec": True,
                "medium_mode": True,
                "ctrl_signals": True,
                "raw_console": False,
            }
        }
        arg_cfg = {
            "dos": {
                "globvec": Argument(
                    "--no-globvec",
                    action="store_false",
                    help="do not build the BCPL Global Vector in dos.library",
                ),
                "medium_mode": Argument(
                    "--no-medium-mode",
                    action="store_false",
                    help="disable the medium-mode console: SetMode(2) is "
                    "reported as unsupported so the shell stays cooked",
                ),
                "ctrl_signals": Argument(
                    "--no-ctrl-signals",
                    action="store_false",
                    help="do not deliver the Ctrl+C/D/E/F console break "
                    "signals to the process: Ctrl+C keeps interrupting the "
                    "host process",
                ),
                "raw_console": Argument(
                    "--raw-console",
                    action="store_true",
                    help="treat the console as a raw BBS door connection: a "
                    "tty stays in raw mode (single keys, no echo) whatever "
                    "SetMode() asks for, and a pipe or socket on stdin/stdout "
                    "is an interactive stream that WaitForChar() can poll",
                ),
            }
        }
        ini_trafo = {
            "dos": {
                "globvec": "globvec",
                "medium_mode": "medium_mode",
                "ctrl_signals": "ctrl_signals",
                "raw_console": "raw_console",
            }
        }
        Parser.__init__(
            self,
            "dos",
            def_cfg,
            arg_cfg,
            "dos",
            "dos.library options",
            ini_trafo,
            ini_prefix,
        )
