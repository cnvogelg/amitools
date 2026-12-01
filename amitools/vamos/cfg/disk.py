from ..cfgcore import Argument, Parser, ValueList


class DiskParser(Parser):
    def __init__(self):
        def_cfg = {
            "disks": ValueList(str, allow_split=False),
            "floppies": ValueList(str, allow_split=False),
        }
        arg_cfg = {
            "disks": Argument(
                "-D",
                "--disk",
                action="append",
                help="expose a disk image through an Amiga device",
            ),
            "floppies": Argument(
                "-F",
                "--floppy",
                action="append",
                help="expose a floppy image through trackdisk.device (DFx)",
            ),
        }
        Parser.__init__(
            self,
            "disk",
            def_cfg,
            arg_cfg,
            "disks",
            "configure Amiga disk and floppy images",
        )
