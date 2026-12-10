from amitools.vamos.cfg import DosParser
import argparse


def cfg_dos_dict_test():
    lp = DosParser()
    input_dict = {"dos": {"globvec": False, "con_full": False}}
    lp.parse_config(input_dict, "dict")
    assert lp.get_cfg_dict() == input_dict


def cfg_dos_ini_test():
    lp = DosParser("vamos")
    ini_dict = {"vamos": {"globvec": False}}
    lp.parse_config(ini_dict, "ini")
    assert lp.get_cfg_dict() == {"dos": {"globvec": False, "con_full": False}}


def cfg_dos_args_test():
    lp = DosParser()
    ap = argparse.ArgumentParser()
    lp.setup_args(ap)
    # the BCPL Global Vector is built by default, the full console is off
    assert lp.get_cfg_dict() == {"dos": {"globvec": True, "con_full": False}}
    args = ap.parse_args(["--no-globvec", "--con-full"])
    lp.parse_args(args)
    assert lp.get_cfg_dict() == {"dos": {"globvec": False, "con_full": True}}
