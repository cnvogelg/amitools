from amitools.vamos.cfg import MachineParser
import argparse


def cfg_machine_dict_test():
    lp = MachineParser()
    input_dict = {
        "machine": {
            "backend": {},
            "cpu": "68020",
            "ram_size": 512,
            "hiram_size": 0,
            "hiram_base": 0x40000000,
            "hw_exc": {},
        },
        "memmap": {
            "hw_access": "abort",
            "rom": None,
            "rom_fake": False,
        },
    }
    lp.parse_config(input_dict, "dict")
    assert lp.get_cfg_dict() == input_dict


def cfg_machine_ini_test():
    lp = MachineParser("vamos")
    ini_dict = {
        "vamos": {
            "backend": "name:rmachine68k,host:localhost,port:1112",
            "cpu": "68020",
            "ram_size": 512,
            "hw_access": "abort",
            "hw_exc": "zero_div:abort,bus:ignore",
            "rom_fake": True,
        }
    }
    lp.parse_config(ini_dict, "ini")
    assert lp.get_cfg_dict() == {
        "machine": {
            "backend": {
                "name": "rmachine68k",
                "host": "localhost",
                "port": "1112",
            },
            "cpu": "68020",
            "ram_size": 512,
            "hiram_size": 0,
            "hiram_base": 0x40000000,
            "hw_exc": {"zero_div": "abort", "bus": "ignore"},
        },
        "memmap": {
            "hw_access": "abort",
            "rom": None,
            "rom_fake": True,
        },
    }


def cfg_machine_ini_hiram_test():
    lp = MachineParser("vamos")
    ini_dict = {
        "vamos": {
            "cpu": "68020",
            "ram_size": "512",
            "hiram_size": "262144",
            "hiram_base": "0x50000000",
        }
    }
    lp.parse_config(ini_dict, "ini")
    cfg = lp.get_cfg_dict()
    assert cfg["machine"]["hiram_size"] == 262144
    assert cfg["machine"]["hiram_base"] == 0x50000000


def cfg_machine_args_test():
    lp = MachineParser()
    ap = argparse.ArgumentParser()
    lp.setup_args(ap)
    args = ap.parse_args(
        [
            "-C",
            "68020",
            "-m",
            "512",
            "-H",
            "abort",
            "-e",
            "bus:ignore",
            "-b",
            "name:rmachine68k,host:localhost,port:1112",
            "--rom",
            "kick.rom",
            "--rom-fake",
        ]
    )
    lp.parse_args(args)
    assert lp.get_cfg_dict() == {
        "machine": {
            "backend": {
                "name": "rmachine68k",
                "host": "localhost",
                "port": "1112",
            },
            "cpu": "68020",
            "ram_size": 512,
            "hiram_size": 0,
            "hiram_base": 0x40000000,
            "hw_exc": {"bus": "ignore"},
        },
        "memmap": {
            "hw_access": "abort",
            "rom": "kick.rom",
            "rom_fake": True,
        },
    }


def _parse_machine_args(argv):
    lp = MachineParser()
    ap = argparse.ArgumentParser()
    lp.setup_args(ap)
    args = ap.parse_args(argv)
    lp.parse_args(args)
    return lp.get_cfg_dict()


def cfg_machine_args_hiram_combined_test():
    cfg = _parse_machine_args(["-C", "68020", "-m", "512+64"])
    assert cfg["machine"]["ram_size"] == 512
    assert cfg["machine"]["hiram_size"] == 64
    assert cfg["machine"]["hiram_base"] == 0x40000000


def cfg_machine_args_hiram_long_test():
    cfg = _parse_machine_args(
        ["-C", "68020", "-m", "512", "--hiram-size", "64", "--hiram-base", "0x50000000"]
    )
    assert cfg["machine"]["ram_size"] == 512
    assert cfg["machine"]["hiram_size"] == 64
    assert cfg["machine"]["hiram_base"] == 0x50000000


def cfg_machine_args_hiram_off_test():
    cfg = _parse_machine_args(["-C", "68020", "-m", "512"])
    assert cfg["machine"]["ram_size"] == 512
    assert cfg["machine"]["hiram_size"] == 0
    assert cfg["machine"]["hiram_base"] == 0x40000000


def cfg_machine_args_hiram_twice_test():
    import pytest

    with pytest.raises(SystemExit):
        _parse_machine_args(["-m", "512+64", "--hiram-size", "64"])
    with pytest.raises(SystemExit):
        _parse_machine_args(["--hiram-size", "64", "-m", "512+64"])


def cfg_machine_args_ram_spec_invalid_test():
    import pytest

    for spec in ("512+", "+64", "512+64+32", "abc"):
        with pytest.raises(SystemExit):
            _parse_machine_args(["-m", spec])
