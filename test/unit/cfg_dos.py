from amitools.vamos.cfg import DosParser
import argparse


def cfg_dos_dict_test():
    lp = DosParser()
    input_dict = {"dos": {"globvec": False}}
    lp.parse_config(input_dict, "dict")
    assert lp.get_cfg_dict() == {"dos": {"globvec": False}}


def cfg_dos_ini_test():
    lp = DosParser("vamos")
    ini_dict = {"vamos": {"globvec": False}}
    lp.parse_config(ini_dict, "ini")
    assert lp.get_cfg_dict() == {"dos": {"globvec": False}}


def cfg_dos_args_test():
    lp = DosParser()
    ap = argparse.ArgumentParser()
    lp.setup_args(ap)
    # the BCPL Global Vector is enabled by default
    assert lp.get_cfg_dict() == {"dos": {"globvec": True}}
    args = ap.parse_args(["--no-globvec"])
    lp.parse_args(args)
    assert lp.get_cfg_dict() == {"dos": {"globvec": False}}
