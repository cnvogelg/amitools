from ..cfgcore import Argument, Parser


class DosParser(Parser):
    def __init__(self, ini_prefix=None):
        def_cfg = {
            "dos": {
                "globvec": True,
                "con_full": False,
            }
        }
        arg_cfg = {
            "dos": {
                "globvec": Argument(
                    "--no-globvec",
                    action="store_false",
                    help="do not build the BCPL Global Vector in dos.library",
                ),
                "con_full": Argument(
                    "--con-full",
                    action="store_true",
                    help="enable the full medium-mode console "
                    "(raw tty, line editor, history/TAB reports)",
                ),
            }
        }
        ini_trafo = {
            "dos": {
                "globvec": "globvec",
                "con_full": "con_full",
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
