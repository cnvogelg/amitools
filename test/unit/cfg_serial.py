"""the ``serial`` config section: the repeatable ``--serial`` option."""

import argparse

from amitools.vamos.cfg import SerialParser, VamosMainParser


def cfg_serial_default_test():
    sp = SerialParser()
    assert sp.get_cfg_dict() == {"units": None}


def cfg_serial_args_test():
    sp = SerialParser()
    ap = argparse.ArgumentParser()
    sp.setup_args(ap)
    args = ap.parse_args(["--serial", "loopback", "--serial", "tcp:1234"])
    sp.parse_args(args)
    assert sp.get_cfg_dict() == {"units": ["loopback", "tcp:1234"]}


def cfg_serial_dict_test():
    sp = SerialParser()
    sp.parse_config({"units": ["stdio"]}, "dict")
    assert sp.get_cfg_dict() == {"units": ["stdio"]}


def cfg_serial_keeps_options_comma_safe_test():
    # a comma inside the per-unit option list must not split into two units
    sp = SerialParser()
    ap = argparse.ArgumentParser()
    sp.setup_args(ap)
    args = ap.parse_args(
        ["--serial", "uds:/tmp/ser.sock?unit=0", "--serial", "tcp:1234?reconnect=0"]
    )
    sp.parse_args(args)
    assert sp.get_cfg_dict() == {
        "units": ["uds:/tmp/ser.sock?unit=0", "tcp:1234?reconnect=0"]
    }


def cfg_vamos_serial_args_test():
    vmp = VamosMainParser()
    assert vmp.parse(args=["--serial", "loopback", "bin"])
    assert vmp.get_serial_dict() == {"units": ["loopback"]}
