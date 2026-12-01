from amitools.vamos.cfgcore import ConfigDict
from amitools.vamos.mode.procargs import ProcArgs
from amitools.vamos.path import AmiPath


class HostFS:
    def __init__(self, files=None):
        self.files = set(files) if files else set()

    def is_file(self, path):
        return path in self.files


def make_cfg(args, pure_ami_path=False, raw_arg=False):
    return ConfigDict(
        {
            "args": args,
            "pure_ami_path": pure_ami_path,
            "raw_arg": raw_arg,
        }
    )


def proc_args_raw_test():
    adapter = ProcArgs(HostFS(), lambda path: None)
    result = adapter.make_cmd_args(make_cfg(['program "two words"'], raw_arg=True))
    assert result == ("program", '"two words"\n')


def proc_args_raw_two_args_test():
    adapter = ProcArgs(HostFS(), lambda path: None)
    assert adapter.make_cmd_args(make_cfg(["a", "b"], raw_arg=True)) is None


def proc_args_ami_binary_test():
    mapped = []

    def sys_to_ami(path):
        mapped.append(path)
        return AmiPath("root:bin/hello")

    adapter = ProcArgs(HostFS(), sys_to_ami)
    result = adapter.make_cmd_args(make_cfg(["C:hello", "world"]))
    assert result == ("C:hello", "world\n")
    assert mapped == []


def proc_args_host_binary_test():
    mapped = []

    def sys_to_ami(path):
        mapped.append(path)
        return AmiPath("root:bin/hello")

    adapter = ProcArgs(HostFS(["/host/bin/hello"]), sys_to_ami)
    result = adapter.make_cmd_args(make_cfg(["/host/bin/hello", "a b"]))
    assert result == ("root:bin/hello", '"a b"\n')
    assert mapped == ["/host/bin/hello"]


def proc_args_host_binary_unmappable_test():
    adapter = ProcArgs(HostFS(["/host/bin/hello"]), lambda path: None)
    assert adapter.make_cmd_args(make_cfg(["/host/bin/hello"])) is None


def proc_args_pure_ami_path_test():
    mapped = []

    def sys_to_ami(path):
        mapped.append(path)
        return AmiPath("root:bin/hello")

    adapter = ProcArgs(HostFS(["/host/bin/hello"]), sys_to_ami)
    result = adapter.make_cmd_args(make_cfg(["/host/bin/hello"], pure_ami_path=True))
    assert result == ("/host/bin/hello", "\n")
    assert mapped == []


def proc_args_make_bin_path_ami_test():
    # an Amiga path is passed through unchanged
    mapped = []

    def sys_to_ami(path):
        mapped.append(path)
        return AmiPath("root:bin/shell")

    adapter = ProcArgs(HostFS(), sys_to_ami)
    cfg = make_cfg([], pure_ami_path=False)
    assert adapter.make_bin_path(cfg, "wb:l/Shell-Seg") == "wb:l/Shell-Seg"
    assert mapped == []


def proc_args_make_bin_path_host_test():
    # an existing host file is mapped to an Amiga path
    mapped = []

    def sys_to_ami(path):
        mapped.append(path)
        return AmiPath("root:bin/shell")

    adapter = ProcArgs(HostFS(["/host/shell"]), sys_to_ami)
    cfg = make_cfg([], pure_ami_path=False)
    assert adapter.make_bin_path(cfg, "/host/shell") == "root:bin/shell"
    assert mapped == ["/host/shell"]


def proc_args_make_bin_path_pure_test():
    # a pure Amiga path bypasses host mapping even if the file exists
    adapter = ProcArgs(HostFS(["/host/shell"]), lambda p: AmiPath("root:bin/shell"))
    cfg = make_cfg([], pure_ami_path=True)
    assert adapter.make_bin_path(cfg, "/host/shell") == "/host/shell"


def proc_args_make_bin_path_unmappable_test():
    adapter = ProcArgs(HostFS(["/host/shell"]), lambda p: None)
    cfg = make_cfg([], pure_ami_path=False)
    assert adapter.make_bin_path(cfg, "/host/shell") is None


def proc_args_shell_cmd_line_empty_test():
    # no positional args: no command line
    adapter = ProcArgs(HostFS(), lambda path: None)
    assert adapter.make_shell_cmd_line(make_cfg([])) is None


def proc_args_shell_cmd_line_test():
    # the positional args are joined and terminated with a newline
    adapter = ProcArgs(HostFS(), lambda path: None)
    assert (
        adapter.make_shell_cmd_line(make_cfg(["dir", "work:opt"])) == "dir work:opt\n"
    )


def proc_args_shell_cmd_line_quoting_test():
    # args needing quoting are quoted like a regular Amiga argument
    adapter = ProcArgs(HostFS(), lambda path: None)
    assert adapter.make_shell_cmd_line(make_cfg(["type", "a b"])) == 'type "a b"\n'


def proc_args_shell_cmd_line_raw_test():
    # a single raw command line is passed through unchanged
    adapter = ProcArgs(HostFS(), lambda path: None)
    assert (
        adapter.make_shell_cmd_line(make_cfg(["dir work:opt"], raw_arg=True))
        == "dir work:opt\n"
    )


def proc_args_shell_cmd_line_raw_keeps_newline_test():
    adapter = ProcArgs(HostFS(), lambda path: None)
    assert adapter.make_shell_cmd_line(make_cfg(["dir\n"], raw_arg=True)) == "dir\n"


def proc_args_shell_cmd_line_raw_two_args_test():
    adapter = ProcArgs(HostFS(), lambda path: None)
    assert adapter.make_shell_cmd_line(make_cfg(["a", "b"], raw_arg=True)) is None


def proc_args_shell_cmd_line_raw_invalid_test():
    # an empty raw arg is not a valid command line
    adapter = ProcArgs(HostFS(), lambda path: None)
    assert adapter.make_shell_cmd_line(make_cfg([""], raw_arg=True)) is None
