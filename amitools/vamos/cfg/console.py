from ..cfgcore import Argument, Parser, Value


class ConsoleParser(Parser):
    def __init__(self, ini_prefix=None):
        def_cfg = {
            "console": {
                # Amiga colour register 0..7 -> host colour (0..255), comma
                # separated. An empty value selects the built-in Workbench
                # approximation.
                "palette": "",
                # which host backend the ESC-code translator uses: "auto"
                # picks the best available (terminfo/VT, then ANSI), the other
                # names force terminfo/VT, ANSI, the dumb fallback, the curses
                # full-screen console or the SDL-windowed full-screen console.
                "backend": Value(
                    str, "auto", enum=("auto", "term", "ansi", "dumb", "full", "sdl")
                ),
                # the medium-mode console: SetMode(2) is reported as unsupported
                # so the shell stays cooked when disabled.
                "medium_mode": True,
                # deliver the Ctrl+C/D/E/F console break signals to the process
                "ctrl_signals": True,
                # treat the console as a raw BBS door connection
                "raw_console": False,
                # the SDL console window: the integer pixel replication factor
                # and the pixel aspect. The window is columns * font_x * scale
                # * aspect_x by rows * font_y * scale * aspect_y; the defaults
                # give 80x50 cells at 16x12 pixels each (scale 2, 4:3).
                "scale": 2,
                "aspect": Value(str, "4:3", enum=("square", "4:3")),
            }
        }
        arg_cfg = {
            "console": {
                "palette": Argument(
                    "--console-palette",
                    action="store",
                    help="Amiga console colours: eight comma separated host "
                    "colour indices (0..255) for the Amiga colour registers "
                    "0..7",
                ),
                "backend": Argument(
                    "--console-backend",
                    "-G",
                    action="store",
                    help="console backend: 'auto' picks the best available "
                    "(terminfo/VT, then ANSI); 'term', 'ansi' and 'dumb' force "
                    "that backend and fail if it is not available; 'full' uses "
                    "the curses full-screen console; 'sdl' renders the "
                    "full-screen console in a resizable SDL window",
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
                "scale": Argument(
                    "--console-scale",
                    action="store",
                    help="SDL console window scale: a positive integer pixel "
                    "replication factor (default 2)",
                ),
                "aspect": Argument(
                    "--console-aspect",
                    action="store",
                    help="SDL console pixel aspect: 'square' or '4:3' (default)",
                ),
            }
        }
        ini_trafo = {
            "console": {
                "palette": "palette",
                "backend": "backend",
                "medium_mode": "medium_mode",
                "ctrl_signals": "ctrl_signals",
                "raw_console": "raw_console",
                "scale": "scale",
                "aspect": "aspect",
            }
        }
        Parser.__init__(
            self,
            "console",
            def_cfg,
            arg_cfg,
            "console",
            "console options",
            ini_trafo,
            "console",
        )
