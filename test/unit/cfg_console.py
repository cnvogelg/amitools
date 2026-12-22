from amitools.vamos.cfg import VamosMainParser


def cfg_console_cli_and_ini_test():
    parser = VamosMainParser()
    assert parser.parse(args=["--console-palette", "1,2,3,4,5,6,7,8", "test"])
    assert parser.get_console_dict().console.palette == "1,2,3,4,5,6,7,8"
    parser.parse_dict_config({"console": {"palette": "8,7,6,5,4,3,2,1"}}, "ini")
    assert parser.get_console_dict().console.palette == "8,7,6,5,4,3,2,1"


def cfg_console_default_palette_test():
    parser = VamosMainParser()
    assert parser.parse(args=["test"])
    assert parser.get_console_dict().console.palette == ""


def cfg_console_backend_default_test():
    parser = VamosMainParser()
    assert parser.parse(args=["test"])
    assert parser.get_console_dict().console.backend == "auto"


def cfg_console_backend_cli_test():
    # both the long and the short switch select the backend
    parser = VamosMainParser()
    assert parser.parse(args=["--console-backend", "term", "test"])
    assert parser.get_console_dict().console.backend == "term"
    parser = VamosMainParser()
    assert parser.parse(args=["-G", "dumb", "test"])
    assert parser.get_console_dict().console.backend == "dumb"


def cfg_console_backend_ini_test():
    parser = VamosMainParser()
    assert parser.parse(args=["test"])
    parser.parse_dict_config({"console": {"backend": "ansi"}}, "ini")
    assert parser.get_console_dict().console.backend == "ansi"


def cfg_console_backend_full_test():
    # the full-screen console backend is accepted like the others
    parser = VamosMainParser()
    assert parser.parse(args=["--console-backend", "full", "test"])
    assert parser.get_console_dict().console.backend == "full"
    parser = VamosMainParser()
    assert parser.parse(args=["test"])
    parser.parse_dict_config({"console": {"backend": "full"}}, "ini")
    assert parser.get_console_dict().console.backend == "full"


def cfg_console_backend_sdl_test():
    # the SDL-windowed full-screen console backend is accepted too
    parser = VamosMainParser()
    assert parser.parse(args=["--console-backend", "sdl", "test"])
    assert parser.get_console_dict().console.backend == "sdl"
    parser = VamosMainParser()
    assert parser.parse(args=["test"])
    parser.parse_dict_config({"console": {"backend": "sdl"}}, "ini")
    assert parser.get_console_dict().console.backend == "sdl"


def cfg_console_backend_invalid_test():
    # an unknown backend is rejected while the args are parsed
    parser = VamosMainParser()
    assert parser.parse(args=["--console-backend", "bogus", "test"]) is False


def cfg_console_window_defaults_test():
    # the SDL console window defaults: scale 2, 4:3 aspect
    parser = VamosMainParser()
    assert parser.parse(args=["test"])
    console = parser.get_console_dict().console
    assert console.scale == 2
    assert console.aspect == "4:3"


def cfg_console_window_cli_test():
    parser = VamosMainParser()
    assert parser.parse(
        args=["--console-scale", "2", "--console-aspect", "square", "test"]
    )
    console = parser.get_console_dict().console
    assert console.scale == 2
    assert console.aspect == "square"


def cfg_console_window_ini_test():
    parser = VamosMainParser()
    assert parser.parse(args=["test"])
    parser.parse_dict_config({"console": {"scale": "3", "aspect": "square"}}, "ini")
    console = parser.get_console_dict().console
    assert console.scale == 3
    assert console.aspect == "square"


def cfg_console_window_aspect_invalid_test():
    # an unknown aspect is rejected while the args are parsed
    parser = VamosMainParser()
    assert parser.parse(args=["--console-aspect", "bogus", "test"]) is False


def cfg_console_moved_options_defaults_test():
    parser = VamosMainParser()
    assert parser.parse(args=["test"])
    console = parser.get_console_dict().console
    assert console.medium_mode is True
    assert console.ctrl_signals is True
    assert console.raw_console is False


def cfg_console_moved_options_cli_test():
    parser = VamosMainParser()
    assert parser.parse(
        args=["--no-medium-mode", "--no-ctrl-signals", "--raw-console", "test"]
    )
    console = parser.get_console_dict().console
    assert console.medium_mode is False
    assert console.ctrl_signals is False
    assert console.raw_console is True


def cfg_console_moved_options_ini_test():
    parser = VamosMainParser()
    assert parser.parse(args=["test"])
    parser.parse_dict_config(
        {"console": {"medium_mode": "off", "ctrl_signals": "off", "raw_console": "on"}},
        "ini",
    )
    console = parser.get_console_dict().console
    assert console.medium_mode is False
    assert console.ctrl_signals is False
    assert console.raw_console is True
