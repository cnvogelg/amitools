from ..cfgcore import Argument, Parser


class DosParser(Parser):
    def __init__(self, ini_prefix=None):
        def_cfg = {
            "dos": {
                "globvec": True,
            }
        }
        arg_cfg = {
            "dos": {
                "globvec": Argument(
                    "--no-globvec",
                    action="store_false",
                    help="do not build the BCPL Global Vector in dos.library",
                ),
            }
        }
        ini_trafo = {
            "dos": {
                "globvec": "globvec",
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
