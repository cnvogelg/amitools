"""the shared runtime parser and the ``vamos`` vs ``vamosd`` split."""

from amitools.vamos.cfg import (
    VamosMainParser,
    VamosRuntimeParser,
    VamosServerParser,
)


def cfg_runtime_defaults_test():
    rp = VamosRuntimeParser()
    rp.parse(None, args=[])
    # every runtime section is present
    assert rp.get_machine_dict().machine.cpu == "68000"
    assert rp.get_path_dict() is not None
    assert rp.get_disk_dict() is not None
    assert rp.get_libs_dict() is not None
    assert rp.get_dos_dict() is not None
    assert rp.get_trace_dict() is not None
    assert rp.get_proc_dict().process.command.shell_bin == "L:shell-seg"
    assert rp.get_profile_dict() is not None
    assert rp.get_schedule_dict() is not None
    assert rp.get_display_dict() is not None
    assert rp.get_console_dict() is not None
    assert rp.get_serial_dict() == {"units": None}
    assert rp.get_command_dict() is not None
    assert "logging" in rp.get_log_dict()


def cfg_runtime_cli_test():
    rp = VamosRuntimeParser()
    ok = rp.parse(None, args=["-C", "68040", "-m", "4096", "-V", "work:/tmp/work"])
    assert ok is True
    assert rp.get_machine_dict().machine.cpu == "68040"
    assert rp.get_machine_dict().machine.ram_size == 4096
    assert rp.get_path_dict().volumes == ["work:/tmp/work"]


def cfg_runtime_no_mode_args_test():
    # the runtime parser keeps the process defaults but no mode-selection args
    rp = VamosRuntimeParser()
    rp.parse(None, args=[])
    opts = rp.get_args()
    assert not hasattr(opts, "shell")
    assert not hasattr(opts, "mode")
    assert not hasattr(opts, "args")
    # the defaults are still there for the runtime
    cmd = rp.get_proc_dict().process.command
    assert cmd.shell is False
    assert cmd.mode == "proc"
    assert cmd.raw_arg is False


def cfg_runtime_mode_args_test():
    rp = VamosRuntimeParser(mode_args=True)
    ok = rp.parse(None, args=["-x", "bin", "arg1"])
    assert ok is True
    cmd = rp.get_proc_dict().process.command
    assert cmd.shell is True
    assert cmd.args == ["bin", "arg1"]


def cfg_runtime_vamos_has_mode_args_test():
    mp = VamosMainParser()
    mp.parse(None, args=["-x"])
    assert mp.get_proc_dict().process.command.shell is True


def cfg_runtime_server_has_no_mode_args_test():
    sp = VamosServerParser()
    sp.parse(None, args=[])
    assert not hasattr(sp.get_args(), "shell")
