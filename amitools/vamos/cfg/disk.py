from ..cfgcore import Argument, Parser, ValueList


class DiskParser(Parser):
    def __init__(self):
        def_cfg = {
            "disks": ValueList(str, allow_split=False),
            "floppies": ValueList(str, allow_split=False),
            "num_floppy_drives": 4,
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
            "num_floppy_drives": Argument(
                "--num-floppy-drives",
                action="store",
                type=int,
                help="number of trackdisk floppy drives DF0..DF3 (0 disables"
                " trackdisk.device), default 4",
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
