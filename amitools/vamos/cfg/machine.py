import argparse

from ..cfgcore import Argument, Parser, Value, ValueDict

# default base of the optional 32-bit high RAM block ("hi RAM"). Zorro III RAM
# on real machines sits above the 24-bit space, conventionally at 0x40000000.
DEFAULT_HIRAM_BASE = 0x40000000


def parse_ram_spec(value):
    """parse the ``-m`` size spec: ``KIB`` or ``KIB+HIKIB`` (low + hi RAM).

    Returns a ``(low_kib, hi_kib_or_None)`` tuple.
    """
    parts = value.split("+")
    if len(parts) == 1:
        try:
            return (int(parts[0]), None)
        except ValueError:
            raise argparse.ArgumentTypeError("invalid RAM size: %r" % value)
    if len(parts) == 2 and parts[0] and parts[1]:
        try:
            return (int(parts[0]), int(parts[1]))
        except ValueError:
            raise argparse.ArgumentTypeError("invalid RAM size spec: %r" % value)
    raise argparse.ArgumentTypeError("invalid RAM size spec: %r" % value)


class RamSizeAction(argparse.Action):
    """handle ``-m KIB`` and the combined ``-m KIB+HIKIB`` notation"""

    def __call__(self, parser, namespace, values, option_string=None):
        low, hi = values
        setattr(namespace, "ram_size", low)
        if hi is not None:
            if getattr(namespace, "hiram_size", None) is not None:
                parser.error("hi RAM size given twice (use either -m KIB+HIKIB or --hiram-size)")
            setattr(namespace, "hiram_size", hi)


class HiramSizeAction(argparse.Action):
    """handle ``--hiram-size`` and reject it together with ``-m KIB+HIKIB``"""

    def __call__(self, parser, namespace, value, option_string=None):
        if getattr(namespace, "hiram_size", None) is not None:
            parser.error("hi RAM size given twice (use either -m KIB+HIKIB or --hiram-size)")
        setattr(namespace, "hiram_size", value)


def parse_addr(value):
    """parse an address as decimal or ``0x``/``$`` hex (like config values)"""
    if isinstance(value, int):
        return value
    try:
        if value.startswith("0x"):
            return int(value[2:], 16)
        if value.startswith("$"):
            return int(value[1:], 16)
        return int(value)
    except (ValueError, AttributeError):
        raise argparse.ArgumentTypeError("invalid address: %r" % value)


class MachineParser(Parser):
    def __init__(self, ini_prefix=None):
        backend_keys = (
            "name",
            "host",
            "port",
        )
        cpus = (
            "68000",
            "68020",
            "68030",
            "68040",
            "000",
            "020",
            "030",
            "040",
            "00",
            "20",
            "30",
            "40",
        )
        hw_access = ("emu", "ignore", "abort", "disable")
        hw_exc_names = (
            "bus",
            "address",
            "illegal",
            "zero_div",
            "chk",
            "trapv",
            "priv",
            "trace",
            "line_a",
            "line_f",
            "irqs",
            "traps",
        )
        hw_exc_modes = ("ignore", "log", "abort")
        def_cfg = {
            "machine": {
                "backend": ValueDict(str, valid_keys=backend_keys),
                "cpu": Value(str, "68000", enum=cpus),
                "ram_size": 1024,
                "hiram_size": 0,
                "hiram_base": DEFAULT_HIRAM_BASE,
                "hw_exc": ValueDict(
                    str,
                    valid_keys=hw_exc_names,
                    enum=hw_exc_modes,
                ),
            },
            "memmap": {
                "hw_access": Value(str, "emu", enum=hw_access),
                "rom": Value(str, None),
                "rom_fake": False,
            },
        }
        arg_cfg = {
            "machine": {
                "backend": Argument(
                    "-b",
                    "--backend",
                    action="store",
                    help="Set machine emulation backend",
                ),
                "cpu": Argument(
                    "-C",
                    "--cpu",
                    action="store",
                    help="Set type of CPU to emulate (68000, 68020 or 68040)",
                ),
                "ram_size": Argument(
                    "-m",
                    "--ram-size",
                    action=RamSizeAction,
                    type=parse_ram_spec,
                    help="set RAM size in KiB, optionally 'KIB+HIKIB' for low+hi RAM",
                ),
                "hiram_size": Argument(
                    "--hiram-size",
                    action=HiramSizeAction,
                    type=int,
                    help="set high RAM (32-bit) size in KiB, 0 disables it",
                ),
                "hiram_base": Argument(
                    "--hiram-base",
                    action="store",
                    type=parse_addr,
                    help="set high RAM base address, 64 KiB aligned (default 0x40000000)",
                ),
                "hw_exc": Argument(
                    "-e",
                    "--hw-exception",
                    action="store",
                    help="Set CPU HW Exception handling",
                ),
            },
            "memmap": {
                "hw_access": Argument(
                    "-H",
                    "--hw-access",
                    action="store",
                    help="What to do on direct HW access? (emu,ignore,abort,disable)",
                ),
                "rom": Argument(
                    "--rom",
                    action="store",
                    help="Load a Kickstart ROM image into the ROM address space",
                ),
                "rom_fake": Argument(
                    "--rom-fake",
                    action="store_true",
                    help="Provide a fake Kickstart ROM with version info only",
                ),
            },
        }
        ini_trafo = {
            "machine": {
                "backend": "backend",
                "cpu": "cpu",
                "ram_size": "ram_size",
                "hiram_size": "hiram_size",
                "hiram_base": "hiram_base",
                "hw_exc": "hw_exc",
            },
            "memmap": {
                "hw_access": "hw_access",
                "rom": "rom",
                "rom_fake": "rom_fake",
            },
        }
        Parser.__init__(
            self,
            "machine",
            def_cfg,
            arg_cfg,
            "machine",
            "cpu and memory options",
            ini_trafo,
            ini_prefix,
        )
