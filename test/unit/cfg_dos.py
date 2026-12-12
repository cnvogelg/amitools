from amitools.vamos.cfg import DosParser
import argparse


def cfg_dos_dict_test():
    lp = DosParser()
    input_dict = {"dos": {"globvec": False}}
    lp.parse_config(input_dict, "dict")
    assert lp.get_cfg_dict() == {
        "dos": {"globvec": False, "medium_mode": True, "ctrl_signals": True}
    }


def cfg_dos_ini_test():
    lp = DosParser("vamos")
    ini_dict = {"vamos": {"globvec": False, "medium_mode": False}}
    lp.parse_config(ini_dict, "ini")
    assert lp.get_cfg_dict() == {
        "dos": {"globvec": False, "medium_mode": False, "ctrl_signals": True}
    }


def cfg_dos_ctrl_signals_ini_test():
    # ctrl_signals accepts the on/off strings and disables the break signals
    lp = DosParser("vamos")
    lp.parse_config({"vamos": {"ctrl_signals": "off"}}, "ini")
    assert lp.get_cfg_dict()["dos"]["ctrl_signals"] is False
    lp.parse_config({"vamos": {"ctrl_signals": "on"}}, "ini")
    assert lp.get_cfg_dict()["dos"]["ctrl_signals"] is True


def cfg_dos_args_test():
    lp = DosParser()
    ap = argparse.ArgumentParser()
    lp.setup_args(ap)
    # the BCPL Global Vector, the medium-mode console and the console break
    # signals are enabled by default
    assert lp.get_cfg_dict() == {
        "dos": {"globvec": True, "medium_mode": True, "ctrl_signals": True}
    }
    args = ap.parse_args(["--no-globvec", "--no-medium-mode", "--no-ctrl-signals"])
    lp.parse_args(args)
    assert lp.get_cfg_dict() == {
        "dos": {"globvec": False, "medium_mode": False, "ctrl_signals": False}
    }
