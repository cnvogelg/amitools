from ..cfgcore import Argument, Parser, ValueList


class DiskParser(Parser):
    def __init__(self):
        def_cfg = {
            "disks": ValueList(str, allow_split=False),
            "floppies": ValueList(str, allow_split=False),
            "cdroms": ValueList(str, allow_split=False),
            "num_floppy_drives": 4,
            "scsi_device": True,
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
            "cdroms": Argument(
                "--cdrom",
                action="append",
                help="mount a CD-ROM image (ISO9660) as a read-only volume",
            ),
            "num_floppy_drives": Argument(
                "--num-floppy-drives",
                action="store",
                type=int,
                help="number of trackdisk floppy drives DF0..DF3 (0 disables"
                " trackdisk.device), default 4",
            ),
            "scsi_device": Argument(
                "--no-scsi-device",
                action="store_false",
                help="do not install scsi.device: --disk images and the runtime"
                " attach/detach commands are disabled",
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
