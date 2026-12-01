from amitools.vamos.cfg import ProcessParser
import argparse


def cfg_proc_dict_test():
    lp = ProcessParser()
    input_dict = {
        "process": {
            "command": {
                "args": ["a", "b", "c,d", "(e)", "*f"],
                "shell": True,
                "shell_bin": "wb:l/Shell-Seg",
                "shell_from": "S:Vamos-Startup",
                "shell_exit": False,
                "pure_ami_path": True,
                "raw_arg": True,
                "mode": "proc",
            },
            "stack": 4,
            "vars": [],
        }
    }
    lp.parse_config(input_dict, "dict")
    assert lp.get_cfg_dict() == input_dict


def cfg_proc_ini_test():
    lp = ProcessParser("vamos")
    ini_dict = {
        "vamos": {
            "shell": True,
            "shell_bin": "wb:l/Shell-Seg",
            "pure_ami_paths": True,
            "raw_arg": True,
            "stack_size": 4,
        }
    }
    lp.parse_config(ini_dict, "ini")
    assert lp.get_cfg_dict() == {
        "process": {
            "command": {
                "args": None,
                "shell": True,
                "shell_bin": "wb:l/Shell-Seg",
                "shell_from": "S:Vamos-Startup",
                "shell_exit": False,
                "pure_ami_path": True,
                "raw_arg": True,
                "mode": "proc",
            },
            "stack": 4,
            "vars": None,
        }
    }


def cfg_proc_shell_short_args_test():
    # -f and -X are the short forms of --shell-from and --shell-exit
    lp = ProcessParser()
    ap = argparse.ArgumentParser()
    lp.setup_args(ap)
    args = ap.parse_args(["-f", "wb:s/startup", "-X"])
    lp.parse_args(args)
    cfg = lp.get_cfg_dict()["process"]["command"]
    assert cfg["shell_from"] == "wb:s/startup"
    assert cfg["shell_exit"] is True


def cfg_proc_args_test():
    lp = ProcessParser()
    ap = argparse.ArgumentParser()
    lp.setup_args(ap)
    args = ap.parse_args(
        [
            "-x",
            "--shell-bin",
            "wb:l/Shell-Seg",
            "--shell-exit",
            "-P",
            "-R",
            "-s",
            "4",
            "foo",
            "a",
            "b",
            "c,d",
            "(e)",
            "*f",
            "--set-var",
            "FOO=BAR",
            "--set-var",
            "BAZ=QUX",
        ]
    )
    lp.parse_args(args)
    assert lp.get_cfg_dict() == {
        "process": {
            "command": {
                "args": ["foo", "a", "b", "c,d", "(e)", "*f"],
                "shell": True,
                "shell_bin": "wb:l/Shell-Seg",
                "shell_from": "S:Vamos-Startup",
                "shell_exit": True,
                "pure_ami_path": True,
                "raw_arg": True,
                "mode": "proc",
            },
            "stack": 4,
            "vars": ["FOO=BAR", "BAZ=QUX"],
        }
    }
