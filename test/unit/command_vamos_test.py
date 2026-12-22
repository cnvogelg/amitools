"""Unit tests for the built-in ``vamos-test`` command.

The command module has a hyphen in its file name (``vamos-test.py``), so it is
loaded by path rather than imported.
"""

import importlib.util
import os

from amitools.vamos.command import get_command_dir


def _load_module():
    path = os.path.join(get_command_dir(), "vamos-test.py")
    spec = importlib.util.spec_from_file_location("vamos_test_cmd", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Stream:
    def __init__(self):
        self.text = ""

    def write(self, text):
        self.text += text
        return len(text)

    def writeln(self, text=""):
        self.text += text + "\n"
        return len(text) + 1

    def flush(self):
        pass


class _Ctx:
    """a minimal context: no console.device, so the host fallback is used"""

    def __init__(self):
        self.stdout = _Stream()
        self.stderr = _Stream()
        self.dos = None
        self.alloc = None
        self.mem = None


# ----- module load -----


def command_vamos_test_module_load_test():
    mod = _load_module()
    assert callable(mod.main)
    assert callable(mod.console_test)


# ----- report decoding -----


def command_vamos_test_parse_report_test():
    mod = _load_module()
    # window bounds report: CSI 1;1;<bottom>;<right> SP r
    assert mod.parse_report(b"\x9b1;1;24;80 r") == ("bounds", 24, 80)
    assert mod.parse_report(b"\x1b[1;1;20;60 r") == ("bounds", 20, 60)
    # cursor position report: CSI <row>;<col> R
    assert mod.parse_report(b"\x9b12;40R") == ("cursor", 12, 40)
    assert mod.parse_report(b"\x1b[1;1R") == ("cursor", 1, 1)
    # anything else is unknown
    assert mod.parse_report(b"\x9b6n") == ("unknown", b"\x9b6n")
    assert mod.parse_report(b"") == ("unknown", b"")


def command_vamos_test_hex_dump_test():
    mod = _load_module()
    assert mod.hex_dump(b"\x9bA") == "9b 41"
    assert mod.printable(b"A\x00B") == "A.B"


# ----- options -----


def command_vamos_test_parse_options_test():
    mod = _load_module()
    opts = mod._parse_options([])
    assert not opts.auto and not opts.keys
    opts = mod._parse_options(["--auto"])
    assert opts.auto and not opts.keys
    opts = mod._parse_options(["-y", "--keys"])
    assert opts.auto and opts.keys
    assert mod._parse_options(["--bogus"]) is None


# ----- main dispatch -----


def command_vamos_test_usage_test():
    mod = _load_module()
    ctx = _Ctx()
    assert mod.main(ctx, "", "vamos-test") == 0
    assert ctx.stdout.text.startswith("usage: vamos-test")
    assert ctx.stderr.text == ""


def command_vamos_test_help_test():
    mod = _load_module()
    for word in ("help", "?"):
        ctx = _Ctx()
        assert mod.main(ctx, word, "vamos-test") == 0
        assert "usage: vamos-test" in ctx.stdout.text


def command_vamos_test_unknown_subcommand_test():
    mod = _load_module()
    ctx = _Ctx()
    ret = mod.main(ctx, "bogus", "vamos-test")
    assert ret != 0
    assert "unknown subcommand 'bogus'" in ctx.stderr.text


def command_vamos_test_console_unknown_option_test():
    mod = _load_module()
    ctx = _Ctx()
    ret = mod.main(ctx, "console --bogus", "vamos-test")
    assert ret != 0
    assert "unknown option" in ctx.stderr.text


def command_vamos_test_console_auto_test():
    """``console --auto`` runs every section without blocking and returns 0"""
    mod = _load_module()
    ctx = _Ctx()
    assert mod.main(ctx, "console --auto", "vamos-test") == 0
    out = ctx.stdout.text
    for needle in (
        "vamos console test",
        "1. Control characters",
        "2. Character set",
        "3. Select Graphic Rendition",
        "4. Cursor movement",
        "5. Screen editing",
        "6. Tabulation",
        "7. Window size and device status reports",
        "8. Private sequences",
        "9. Interaction",
        "11. Window resize",
        "console test complete",
    ):
        assert needle in out
    # no special-key section without --keys
    assert "10. Special-key input reports" not in out
    assert ctx.stderr.text == ""


def command_vamos_test_console_auto_keys_test():
    """``--keys`` adds the special-key section (still no blocking in --auto)"""
    mod = _load_module()
    ctx = _Ctx()
    assert mod.main(ctx, "console --auto --keys", "vamos-test") == 0
    assert "10. Special-key input reports" in ctx.stdout.text


def command_vamos_test_console_writes_esc_sequences_test():
    """the fallback path emits the host ``ESC [`` introducer, not 0x9b"""
    mod = _load_module()
    ctx = _Ctx()
    mod.main(ctx, "console --auto", "vamos-test")
    out = ctx.stdout.text
    # the headings are rendered in bold with the host introducer
    assert "\x1b[1m== 1. Control characters" in out
    # the Amiga single-byte introducer never leaks into the host fallback
    assert "\x9b" not in out
