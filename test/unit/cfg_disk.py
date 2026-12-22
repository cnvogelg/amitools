import argparse

from amitools.vamos.cfg import DiskParser, VamosMainParser


def cfg_disk_default_test():
    dp = DiskParser()
    assert dp.get_cfg_dict() == {
        "disks": None,
        "floppies": None,
        "cdroms": None,
        "num_floppy_drives": 4,
        "scsi_device": True,
    }


def cfg_disk_dict_test():
    dp = DiskParser()
    dp.parse_config({"disks": ["disk0.hdf", "disk1.hdf"]}, "dict")
    assert dp.get_cfg_dict() == {
        "disks": ["disk0.hdf", "disk1.hdf"],
        "floppies": None,
        "cdroms": None,
        "num_floppy_drives": 4,
        "scsi_device": True,
    }


def cfg_disk_args_test():
    dp = DiskParser()
    ap = argparse.ArgumentParser()
    dp.setup_args(ap)
    args = ap.parse_args(
        [
            "--disk",
            "disk0.hdf",
            "--disk",
            "/tmp/disk,with,commas.hdf",
        ]
    )
    dp.parse_args(args)
    assert dp.get_cfg_dict() == {
        "disks": ["disk0.hdf", "/tmp/disk,with,commas.hdf"],
        "floppies": None,
        "cdroms": None,
        "num_floppy_drives": 4,
        "scsi_device": True,
    }


def cfg_disk_keeps_options_comma_safe_test():
    # a comma inside the per-disk option list must not split into two disks
    dp = DiskParser()
    ap = argparse.ArgumentParser()
    dp.setup_args(ap)
    args = ap.parse_args(
        [
            "--disk",
            "floppy.adf?name=DF0",
            "--disk",
            "work.hdf?rw,bs=512",
        ]
    )
    dp.parse_args(args)
    assert dp.get_cfg_dict() == {
        "disks": ["floppy.adf?name=DF0", "work.hdf?rw,bs=512"],
        "floppies": None,
        "cdroms": None,
        "num_floppy_drives": 4,
        "scsi_device": True,
    }


def cfg_disk_dict_args_test():
    dp = DiskParser()
    dp.parse_config({"disks": ["disk0.hdf"]}, "dict")
    ap = argparse.ArgumentParser()
    dp.setup_args(ap)
    args = ap.parse_args(["--disk", "disk1.hdf"])
    dp.parse_args(args)
    assert dp.get_cfg_dict() == {
        "disks": ["disk0.hdf", "disk1.hdf"],
        "floppies": None,
        "cdroms": None,
        "num_floppy_drives": 4,
        "scsi_device": True,
    }


def cfg_vamos_disk_args_test():
    vmp = VamosMainParser()
    assert vmp.parse(args=["--disk", "disk0.hdf", "bin"])
    assert vmp.get_disk_dict() == {
        "disks": ["disk0.hdf"],
        "floppies": None,
        "cdroms": None,
        "num_floppy_drives": 4,
        "scsi_device": True,
    }


def cfg_disk_short_args_test():
    # -D is a shortcut for --disk and appends in order
    dp = DiskParser()
    ap = argparse.ArgumentParser()
    dp.setup_args(ap)
    args = ap.parse_args(["-D", "disk0.hdf", "--disk", "disk1.hdf"])
    dp.parse_args(args)
    assert dp.get_cfg_dict() == {
        "disks": ["disk0.hdf", "disk1.hdf"],
        "floppies": None,
        "cdroms": None,
        "num_floppy_drives": 4,
        "scsi_device": True,
    }


def cfg_vamos_disk_short_args_test():
    vmp = VamosMainParser()
    assert vmp.parse(args=["-D", "disk0.hdf", "bin"])
    assert vmp.get_disk_dict() == {
        "disks": ["disk0.hdf"],
        "floppies": None,
        "cdroms": None,
        "num_floppy_drives": 4,
        "scsi_device": True,
    }


def cfg_floppy_args_test():
    # -F/--floppy append floppy specs, comma-safe like --disk
    dp = DiskParser()
    ap = argparse.ArgumentParser()
    dp.setup_args(ap)
    args = ap.parse_args(
        [
            "-F",
            "workbench.adf?ro",
            "--floppy",
            "data.adf?unit=1",
        ]
    )
    dp.parse_args(args)
    assert dp.get_cfg_dict() == {
        "disks": None,
        "floppies": ["workbench.adf?ro", "data.adf?unit=1"],
        "cdroms": None,
        "num_floppy_drives": 4,
        "scsi_device": True,
    }


def cfg_floppy_dict_test():
    dp = DiskParser()
    dp.parse_config({"floppies": ["workbench.adf"]}, "dict")
    assert dp.get_cfg_dict() == {
        "disks": None,
        "floppies": ["workbench.adf"],
        "cdroms": None,
        "num_floppy_drives": 4,
        "scsi_device": True,
    }


def cfg_vamos_floppy_args_test():
    vmp = VamosMainParser()
    assert vmp.parse(args=["-F", "workbench.adf", "bin"])
    assert vmp.get_disk_dict() == {
        "disks": None,
        "floppies": ["workbench.adf"],
        "cdroms": None,
        "num_floppy_drives": 4,
        "scsi_device": True,
    }


def cfg_num_floppy_drives_arg_test():
    dp = DiskParser()
    ap = argparse.ArgumentParser()
    dp.setup_args(ap)
    args = ap.parse_args(["--num-floppy-drives", "2"])
    dp.parse_args(args)
    assert dp.get_cfg_dict()["num_floppy_drives"] == 2


def cfg_num_floppy_drives_dict_test():
    dp = DiskParser()
    dp.parse_config({"num_floppy_drives": 0}, "dict")
    assert dp.get_cfg_dict()["num_floppy_drives"] == 0


def cfg_num_floppy_drives_default_test():
    # without the option the drive count keeps its default of four
    dp = DiskParser()
    ap = argparse.ArgumentParser()
    dp.setup_args(ap)
    args = ap.parse_args([])
    dp.parse_args(args)
    assert dp.get_cfg_dict()["num_floppy_drives"] == 4


def cfg_vamos_num_floppy_drives_args_test():
    vmp = VamosMainParser()
    assert vmp.parse(args=["--num-floppy-drives", "1", "bin"])
    assert vmp.get_disk_dict()["num_floppy_drives"] == 1


def cfg_scsi_device_default_test():
    # without the option scsi.device stays enabled
    dp = DiskParser()
    ap = argparse.ArgumentParser()
    dp.setup_args(ap)
    args = ap.parse_args([])
    dp.parse_args(args)
    assert dp.get_cfg_dict()["scsi_device"] is True


def cfg_no_scsi_device_arg_test():
    dp = DiskParser()
    ap = argparse.ArgumentParser()
    dp.setup_args(ap)
    args = ap.parse_args(["--no-scsi-device"])
    dp.parse_args(args)
    assert dp.get_cfg_dict()["scsi_device"] is False


def cfg_scsi_device_dict_test():
    dp = DiskParser()
    dp.parse_config({"scsi_device": False}, "dict")
    assert dp.get_cfg_dict()["scsi_device"] is False


def cfg_vamos_no_scsi_device_args_test():
    vmp = VamosMainParser()
    assert vmp.parse(args=["--no-scsi-device", "bin"])
    assert vmp.get_disk_dict()["scsi_device"] is False


def cfg_cdrom_args_test():
    # --cdrom appends CD-ROM image specs, comma-safe like --disk
    dp = DiskParser()
    ap = argparse.ArgumentParser()
    dp.setup_args(ap)
    args = ap.parse_args(
        [
            "--cdrom",
            "disc.iso",
            "--cdrom",
            "data.iso?name=CD5",
        ]
    )
    dp.parse_args(args)
    assert dp.get_cfg_dict() == {
        "disks": None,
        "floppies": None,
        "cdroms": ["disc.iso", "data.iso?name=CD5"],
        "num_floppy_drives": 4,
        "scsi_device": True,
    }


def cfg_cdrom_dict_test():
    dp = DiskParser()
    dp.parse_config({"cdroms": ["disc.iso"]}, "dict")
    assert dp.get_cfg_dict() == {
        "disks": None,
        "floppies": None,
        "cdroms": ["disc.iso"],
        "num_floppy_drives": 4,
        "scsi_device": True,
    }


def cfg_vamos_cdrom_args_test():
    vmp = VamosMainParser()
    assert vmp.parse(args=["--cdrom", "disc.iso", "bin"])
    assert vmp.get_disk_dict() == {
        "disks": None,
        "floppies": None,
        "cdroms": ["disc.iso"],
        "num_floppy_drives": 4,
        "scsi_device": True,
    }
