"""Run Python commands (``vamos.cmdcore``) end to end.

A command is a ``*.py`` file whose first line is a Python shebang. Vamos
presents it to the m68k side as a minimal stub, so it runs like any other
binary. These tests use host files under ``tmp_path`` (mapped through the
``root=/`` volume of ``test.vamosrc``) and need no cross compiler.
"""

import os

from amitools.vamos.cmdcore.version import get_amitools_version

SHEBANG = "#!/usr/bin/env python3\n"

# the sample command fixtures (test/command/), resolved from this file so the
# tests work regardless of the pytest working directory
COMMAND_DIR = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "command")
)


def _make_cmd(tmp_path, name, body):
    p = tmp_path / (name + ".py")
    p.write_text(SHEBANG + body)
    return str(p)


def _ami_cwd(tmp_path):
    """the ``root:`` Amiga path of a host tmp dir (test.vamosrc maps root=/)"""
    return "root:" + str(tmp_path).lstrip("/")


def command_run_binary_test(vrun, tmp_path):
    """run a .py directly as a binary and read its exit code"""
    cmd = _make_cmd(
        tmp_path,
        "hello",
        "def main(ctx, arg_line, prog_name):\n"
        "    ctx.stdout.writeln('hello %s' % prog_name)\n"
        "    return 7\n",
    )
    retcode, stdout, stderr = vrun.run_prog(cmd)
    assert retcode == 7
    assert stdout == ["hello hello"]
    assert stderr == []


def command_run_binary_args_test(vrun, tmp_path):
    """the command receives its argument line and prog name

    Like a real AmigaDOS program the argument line ends with a newline, so
    the command strips it for display.
    """
    cmd = _make_cmd(
        tmp_path,
        "args",
        "def main(ctx, arg_line, prog_name):\n"
        "    ctx.stdout.writeln('prog=%s' % prog_name)\n"
        "    ctx.stdout.writeln('args=%s' % arg_line.rstrip())\n"
        "    return 0\n",
    )
    retcode, stdout, stderr = vrun.run_prog(cmd, "foo", "bar")
    assert retcode == 0
    assert stdout == ["prog=args", "args=foo bar"]
    assert stderr == []


def command_run_binary_error_test(vrun, tmp_path):
    """an exception in main() yields a non-zero exit code"""
    cmd = _make_cmd(
        tmp_path,
        "boom",
        "def main(ctx, arg_line, prog_name):\n    raise ValueError('nope')\n",
    )
    retcode, stdout, stderr = vrun.run_prog(cmd)
    assert retcode != 0
    assert stdout == []


def command_binary_executable_gate_test(vrun, tmp_path):
    """a bare command name on the command path needs the host execute bit"""
    cmd = _make_cmd(
        tmp_path,
        "gate",
        "def main(ctx, arg_line, prog_name):\n"
        "    ctx.stdout.writeln('gate ran')\n"
        "    return 0\n",
    )
    cwd = _ami_cwd(tmp_path)
    # not executable: the command is not picked up
    os.chmod(cmd, 0o644)
    retcode, stdout, stderr = vrun.run_prog("gate.py", vargs=["--cwd", cwd])
    assert retcode != 0
    assert stdout == []
    # executable: the command runs
    os.chmod(cmd, 0o755)
    retcode, stdout, stderr = vrun.run_prog("gate.py", vargs=["--cwd", cwd])
    assert retcode == 0
    assert stdout == ["gate ran"]
    assert stderr == []


def command_binary_explicit_no_gate_test(vrun, tmp_path):
    """an explicit path is loaded without the execute gate"""
    cmd = _make_cmd(
        tmp_path,
        "plain",
        "def main(ctx, arg_line, prog_name):\n"
        "    ctx.stdout.writeln('plain ran')\n"
        "    return 0\n",
    )
    os.chmod(cmd, 0o644)
    retcode, stdout, stderr = vrun.run_prog(cmd)
    assert retcode == 0
    assert stdout == ["plain ran"]
    assert stderr == []


# ----- the sample fixtures (test/command/) run directly as binaries -----


def command_samples_binary_test(vrun):
    """run the sample fixtures directly as binaries and read their exit codes"""
    retcode, stdout, stderr = vrun.run_prog(os.path.join(COMMAND_DIR, "hello.py"))
    assert retcode == 0
    assert stdout == ["hello from hello"]
    assert stderr == []

    retcode, stdout, stderr = vrun.run_prog(os.path.join(COMMAND_DIR, "exit7.py"))
    assert retcode == 7
    assert stdout == []

    retcode, stdout, stderr = vrun.run_prog(
        os.path.join(COMMAND_DIR, "args.py"), "one", "two"
    )
    assert retcode == 0
    assert stdout == ["prog=args", "args=one two"]
    assert stderr == []


def command_samples_proxy_test(vrun):
    """the sample fixtures reach the dos and exec library proxies"""
    retcode, stdout, stderr = vrun.run_prog(os.path.join(COMMAND_DIR, "dosproxy.py"))
    assert retcode == 0
    assert stdout == ["ioerr=123", "output=ok"]
    assert stderr == []

    retcode, stdout, stderr = vrun.run_prog(os.path.join(COMMAND_DIR, "execproxy.py"))
    assert retcode == 0
    assert stdout == ["alloc=ok"]
    assert stderr == []


def command_ram_gate_test(vrun):
    """a Python command on RAM: needs the Amiga ``s`` bit (non-hostfs gate)

    ``ramgate.py`` writes a command to RAM: and runs it with
    ``SystemTagList()``. Run as a binary (not from the shell, which would
    forward to itself) SystemTagList() resolves the bare name through the
    command path, so the gate is applied. With the ``s`` bit the command runs,
    without it the load is refused.
    """
    cmd = os.path.join(COMMAND_DIR, "ramgate.py")
    # the script bit marks the RAM: command executable
    retcode, stdout, stderr = vrun.run_prog(
        cmd, "gated.py", "script", vargs=["--cwd", "ram:"]
    )
    assert retcode == 0
    assert stdout == ["ram command ran", "rc=0"]
    assert stderr == []
    # without the script bit the command is blocked (SystemTagList -> -1)
    retcode, stdout, stderr = vrun.run_prog(
        cmd, "plain.py", "plain", vargs=["--cwd", "ram:"]
    )
    assert retcode == 0
    assert stdout == ["rc=4294967295"]
    # the gate refuses the load and logs why
    assert any("failed loading binary: plain.py" in line for line in stderr)


# ----- resident commands (driven through the real shell) -----

# a stock Shell-Seg fixture (see test/shell-seg/README.md); the tests skip when
# it was not extracted locally. 132 is its own endcli return code.
SHELL_SEG_DIR = "shell-seg"
SHELL_SEG_NAME = "Shell-Seg-47.48"
SHELL_SEG_RETCODE = 132
PROMPT = "\x0f1.SYS:> "


def _check_shell_seg(vrun):
    vrun.skip_if_prog_not_available(os.path.join(SHELL_SEG_DIR, SHELL_SEG_NAME))
    vol_arg = "-Vseg:" + SHELL_SEG_DIR
    if vol_arg not in vrun.vamos_args:
        vrun.add_volume_or_skip("seg", SHELL_SEG_DIR)


def _run_shell(vrun, stdin, resident_dir=None, extra_vargs=None):
    """run the stock shell and feed it ``stdin``; returns (rc, out, err)"""
    _check_shell_seg(vrun)
    seg = "seg:" + SHELL_SEG_NAME
    vargs = ["-x", "--shell-bin", seg]
    if resident_dir is not None:
        vargs += ["--resident-dir", resident_dir]
    if extra_vargs:
        vargs += list(extra_vargs)
    return vrun.run_prog(vargs=vargs, stdin=stdin)


def command_samples_hello_shell_test(vrun):
    """the hello sample runs as a resident command in the stock shell"""
    retcode, stdout, stderr = _run_shell(vrun, "hello\nendcli\n", COMMAND_DIR)
    assert stdout == [PROMPT + "hello from hello", PROMPT + "PROCESS 1 ENDING"]
    assert stderr == []
    assert retcode == SHELL_SEG_RETCODE


def command_samples_args_shell_test(vrun):
    """the args sample sees the shell command line and the program name"""
    retcode, stdout, stderr = _run_shell(vrun, "args one two\nendcli\n", COMMAND_DIR)
    assert stdout == [
        PROMPT + "prog=args",
        "args=one two",
        PROMPT + "PROCESS 1 ENDING",
    ]
    assert stderr == []
    assert retcode == SHELL_SEG_RETCODE


def command_samples_proxy_shell_test(vrun):
    """the proxy samples reach dos and exec from the shell"""
    retcode, stdout, stderr = _run_shell(vrun, "dosproxy\nendcli\n", COMMAND_DIR)
    assert stdout == [PROMPT + "ioerr=123", "output=ok", PROMPT + "PROCESS 1 ENDING"]
    assert stderr == []
    assert retcode == SHELL_SEG_RETCODE

    retcode, stdout, stderr = _run_shell(vrun, "execproxy\nendcli\n", COMMAND_DIR)
    assert stdout == [PROMPT + "alloc=ok", PROMPT + "PROCESS 1 ENDING"]
    assert stderr == []
    assert retcode == SHELL_SEG_RETCODE


def command_samples_exit7_shell_test(vrun):
    """a command's non-zero exit code does not disturb the shell"""
    retcode, stdout, stderr = _run_shell(vrun, "exit7\nendcli\n", COMMAND_DIR)
    assert stdout[-1].endswith("PROCESS 1 ENDING")
    assert retcode == SHELL_SEG_RETCODE


def command_resident_shell_error_test(vrun, tmp_path):
    """a command that raises does not take the shell down with it"""
    (tmp_path / "boom.py").write_text(
        "def main(ctx, arg_line, prog_name):\n    raise ValueError('nope')\n"
    )
    retcode, stdout, stderr = _run_shell(vrun, "boom\nendcli\n", str(tmp_path))
    # the shell survives the failing command and reaches its own endcli
    assert stdout[-1].endswith("PROCESS 1 ENDING")
    assert retcode == SHELL_SEG_RETCODE


# ----- built-in internal commands -----


def command_internal_vamos_version_test(vrun):
    """the built-in vamos command is available without any --resident-dir"""
    retcode, stdout, stderr = _run_shell(vrun, "vamos version\nendcli\n")
    assert stdout == [PROMPT + get_amitools_version(), PROMPT + "PROCESS 1 ENDING"]
    assert stderr == []
    assert retcode == SHELL_SEG_RETCODE


def command_internal_vamos_unknown_test(vrun):
    """an unknown subcommand prints usage and does not end the shell"""
    retcode, stdout, stderr = _run_shell(vrun, "vamos bogus\nendcli\n")
    assert any("unknown subcommand 'bogus'" in line for line in stdout)
    assert stdout[-1].endswith("PROCESS 1 ENDING")
    assert retcode == SHELL_SEG_RETCODE


def command_internal_disabled_test(vrun):
    """--no-internal-commands drops the built-in vamos command"""
    _check_shell_seg(vrun)
    seg = "seg:" + SHELL_SEG_NAME
    retcode, stdout, stderr = vrun.run_prog(
        vargs=["-x", "--shell-bin", seg, "--no-internal-commands"],
        stdin="vamos version\nendcli\n",
    )
    assert any("Unknown command" in line for line in stdout)
    assert stdout[-1].endswith("PROCESS 1 ENDING")
    assert retcode == SHELL_SEG_RETCODE


def command_internal_collision_test(vrun, tmp_path):
    """a --resident-dir command overrides a built-in of the same name"""
    (tmp_path / "vamos.py").write_text(
        "def main(ctx, arg_line, prog_name):\n"
        "    ctx.stdout.writeln('user vamos')\n"
        "    return 0\n"
    )
    retcode, stdout, stderr = _run_shell(vrun, "vamos version\nendcli\n", str(tmp_path))
    assert stdout == [PROMPT + "user vamos", PROMPT + "PROCESS 1 ENDING"]
    assert stderr == []
    assert retcode == SHELL_SEG_RETCODE


# ----- runtime mount/unmount/assign/unassign -----


def _make_work_prog(tmp_path):
    """a host dir with a runnable Python command, mounted as a volume"""
    work = tmp_path / "work"
    work.mkdir()
    prog = work / "prog.py"
    prog.write_text(
        "#!/usr/bin/env python3\n"
        "def main(ctx, arg_line, prog_name):\n"
        "    ctx.stdout.writeln('ran from work volume')\n"
        "    return 0\n"
    )
    # the AmigaDOS shell applies the execute gate, so mark it runnable
    os.chmod(str(prog), 0o755)
    return str(work)


def command_internal_mount_test(vrun, tmp_path):
    """mount a host volume at run time, use it, list it, then unmount it"""
    host = _make_work_prog(tmp_path)
    script = (
        "vamos mount work:%s\n"
        "work:prog.py\n"
        "vamos mount\n"
        "vamos unmount work\n"
        "vamos mount\n"
        "endcli\n"
    ) % host
    retcode, stdout, stderr = _run_shell(vrun, script)
    # the mounted volume is usable ...
    assert any("ran from work volume" in line for line in stdout)
    # ... and appears in the bare mount listing exactly once (before unmount)
    assert stdout.count("work:" + host) == 1
    assert stdout[-1].endswith("PROCESS 1 ENDING")
    assert retcode == SHELL_SEG_RETCODE


def command_internal_assign_test(vrun, tmp_path):
    """add an assign, run a command through it, then remove it"""
    host = _make_work_prog(tmp_path)
    script = (
        "vamos mount work:%s\n"
        "vamos assign inc:work:\n"
        "vamos assign\n"
        "inc:prog.py\n"
        "vamos unassign inc\n"
        "vamos assign\n"
        "endcli\n"
    ) % host
    retcode, stdout, stderr = _run_shell(vrun, script)
    # the assign resolves to the mounted volume
    assert any("ran from work volume" in line for line in stdout)
    # it is listed once (after add, before remove)
    assert stdout.count("inc:work:") == 1
    assert stdout[-1].endswith("PROCESS 1 ENDING")
    assert retcode == SHELL_SEG_RETCODE


def command_internal_mount_error_test(vrun, tmp_path):
    """a failed mount and an unknown unmount report and do not end the shell"""
    script = (
        "vamos mount ghost:%s/does-not-exist\nvamos unmount ghost\nendcli\n"
    ) % tmp_path
    retcode, stdout, stderr = _run_shell(vrun, script)
    assert any("vamos: can't mount 'ghost'" in line for line in stdout)
    assert any("vamos: unknown volume 'ghost'" in line for line in stdout)
    assert stdout[-1].endswith("PROCESS 1 ENDING")
    assert retcode == SHELL_SEG_RETCODE


def command_internal_unmount_in_use_test(vrun, tmp_path):
    """an assign into the volume blocks an unmount; ?force warns and proceeds"""
    host = _make_work_prog(tmp_path)
    script = (
        "vamos mount work:%s\n"
        "vamos assign inc:work:\n"
        "vamos unmount work\n"
        "vamos mount\n"
        "vamos unmount work:?force\n"
        "vamos mount\n"
        "endcli\n"
    ) % host
    retcode, stdout, stderr = _run_shell(vrun, script)
    # the plain unmount is refused while the assign points into the volume
    assert any("vamos: can't unmount 'work'" in line for line in stdout)
    # the forced unmount succeeds but warns about the dangling assign
    assert any("dangles" in line for line in stdout)
    # work is listed by the bare mount after the refused unmount (once)
    assert stdout.count("work:" + host) == 1
    assert stdout[-1].endswith("PROCESS 1 ENDING")
    assert retcode == SHELL_SEG_RETCODE


def command_internal_unassign_auto_test(vrun, tmp_path):
    """an auto-assign is only removed with ?auto"""
    script = "vamos unassign sys\nvamos assign\nendcli\n"
    retcode, stdout, stderr = _run_shell(vrun, script)
    assert any("auto-assign" in line for line in stdout)
    # sys: is still there
    assert "sys:ram:" in stdout
    assert stdout[-1].endswith("PROCESS 1 ENDING")
    assert retcode == SHELL_SEG_RETCODE


# ----- runtime floppy insert/eject -----

# a resident command that opens trackdisk.device unit 0, reads the boot block
# and reports the first four bytes plus the unit's disk-change counter. It runs
# once per shell invocation, so the shell can interleave eject/insert.
FLOPPY_PROBE = """\
from amitools.vamos.dev.scsi_device import CMD_READ, TD_CHANGENUM
from amitools.vamos.libstructs import IORequestStruct


def main(ctx, arg_line, prog_name):
    exec_proxy = ctx.exec
    port = exec_proxy.CreateMsgPort()
    req_addr = exec_proxy.CreateIORequest(port, IORequestStruct.get_byte_size())
    req = IORequestStruct(ctx.mem, req_addr)
    data = ctx.alloc.alloc_memory(512, label="probe read")
    try:
        if exec_proxy.OpenDevice("trackdisk.device", 0, req_addr, 0) != 0:
            ctx.stdout.writeln("open=fail")
            return 1
        req.command.val = CMD_READ
        req.offset.val = 0
        req.length.val = 512
        req.data.val = data.addr
        exec_proxy.DoIO(req_addr)
        if req.error.val == 0:
            ctx.stdout.writeln("read=" + ctx.mem.r_block(data.addr, 4).hex())
        else:
            ctx.stdout.writeln("read=err%d" % req.error.val)
        req.command.val = TD_CHANGENUM
        req.offset.val = 0
        req.length.val = 0
        req.data.val = 0
        exec_proxy.DoIO(req_addr)
        ctx.stdout.writeln("change=%d" % req.actual.val)
        exec_proxy.CloseDevice(req_addr)
    finally:
        exec_proxy.DeleteIORequest(req_addr)
        exec_proxy.DeleteMsgPort(port)
        ctx.alloc.free_memory(data)
    return 0
"""


def _make_floppy(path, dos_type):
    from amitools.fs.blkdev.adf_block_device import ADFBlockDevice
    from amitools.fs.block.boot_block import BootBlock

    adf = ADFBlockDevice(str(path))
    adf.create()
    boot = BootBlock(adf, 0)
    boot.create(dos_type=dos_type)
    boot.write()
    adf.close()


def command_internal_floppy_insert_eject_test(vrun, tmp_path):
    """eject and insert swap the disk in a trackdisk unit at run time

    The shell starts with ``a.adf`` (DOS1, boot magic ``444f5301``) on DF0. A
    probe reads the boot block and the disk-change counter; after ``vamos
    eject`` the read fails with the "no disk" error and the counter advanced;
    after ``vamos insert`` of ``b.adf`` (DOS3) the probe sees the new disk.
    """
    from amitools.fs.dostype import DOS1, DOS3

    a = tmp_path / "a.adf"
    b = tmp_path / "b.adf"
    _make_floppy(a, DOS1)
    _make_floppy(b, DOS3)
    (tmp_path / "probe.py").write_text(FLOPPY_PROBE)

    script = (
        "probe\n"
        "vamos eject df0:\n"
        "probe\n"
        "vamos insert df0:%s\n"
        "probe\n"
        "vamos eject df0:\n"
        "vamos eject df0:\n"
        "endcli\n"
    ) % b
    retcode, stdout, stderr = _run_shell(
        vrun,
        script,
        resident_dir=str(tmp_path),
        extra_vargs=["--floppy", str(a)],
    )
    # a.adf is served with change counter 0
    assert any("read=444f5301" in line for line in stdout)
    assert any("change=0" in line for line in stdout)
    # after the eject the read reports "no disk" and the counter advanced
    assert any("read=err20" in line for line in stdout)
    assert any("change=1" in line for line in stdout)
    # after the insert the probe sees b.adf and the counter advanced again
    assert any("read=444f5303" in line for line in stdout)
    assert any("change=2" in line for line in stdout)
    # a second eject on the now-empty drive is reported
    assert any("no disk in DF0" in line for line in stdout)
    assert stdout[-1].endswith("PROCESS 1 ENDING")
    assert retcode == SHELL_SEG_RETCODE


def command_internal_floppy_insert_cold_start_test(vrun, tmp_path):
    """insert works without any --floppy: the unit starts empty"""
    from amitools.fs.dostype import DOS3

    b = tmp_path / "b.adf"
    _make_floppy(b, DOS3)
    (tmp_path / "probe.py").write_text(FLOPPY_PROBE)

    script = "probe\nvamos insert df0:%s\nprobe\nendcli\n" % b
    retcode, stdout, stderr = _run_shell(vrun, script, resident_dir=str(tmp_path))
    # the empty drive reports "no disk" ...
    assert any("read=err20" in line for line in stdout)
    # ... and the inserted disk is served afterwards
    assert any("read=444f5303" in line for line in stdout)
    assert any("change=1" in line for line in stdout)
    assert stdout[-1].endswith("PROCESS 1 ENDING")
    assert retcode == SHELL_SEG_RETCODE


def command_internal_floppy_num_drives_zero_test(vrun, tmp_path):
    """--num-floppy-drives 0 removes trackdisk.device entirely"""
    from amitools.fs.dostype import DOS3

    b = tmp_path / "b.adf"
    _make_floppy(b, DOS3)
    (tmp_path / "probe.py").write_text(FLOPPY_PROBE)

    script = "probe\nvamos insert df0:%s\nendcli\n" % b
    retcode, stdout, stderr = _run_shell(
        vrun,
        script,
        resident_dir=str(tmp_path),
        extra_vargs=["--num-floppy-drives", "0"],
    )
    # OpenDevice("trackdisk.device") fails: there is no device at all
    assert any("open=fail" in line for line in stdout)
    # and there is no DF0: unit to insert into
    assert any("no floppy drives configured" in line for line in stdout)
    assert stdout[-1].endswith("PROCESS 1 ENDING")
    assert retcode == SHELL_SEG_RETCODE


def command_internal_floppy_num_drives_reduced_test(vrun, tmp_path):
    """--num-floppy-drives 1 leaves only DF0:"""
    from amitools.fs.dostype import DOS3

    b = tmp_path / "b.adf"
    _make_floppy(b, DOS3)
    (tmp_path / "probe.py").write_text(FLOPPY_PROBE)

    script = "vamos insert df1:%s\nvamos insert df0:%s\nprobe\nendcli\n" % (b, b)
    retcode, stdout, stderr = _run_shell(
        vrun,
        script,
        resident_dir=str(tmp_path),
        extra_vargs=["--num-floppy-drives", "1"],
    )
    # DF1 does not exist when only one drive is configured ...
    assert any("out of range (0..0)" in line for line in stdout)
    # ... but DF0 does and the inserted disk is served
    assert any("read=444f5303" in line for line in stdout)
    assert stdout[-1].endswith("PROCESS 1 ENDING")
    assert retcode == SHELL_SEG_RETCODE


# ----- runtime scsi attach/detach -----

# a resident command that opens scsi.device unit 0 and reports the first four
# bytes of its boot block; it runs once per shell invocation, so the shell can
# interleave attach/detach.
SCSI_PROBE = """\
from amitools.vamos.dev.scsi_device import CMD_READ
from amitools.vamos.libstructs import IORequestStruct


def main(ctx, arg_line, prog_name):
    exec_proxy = ctx.exec
    port = exec_proxy.CreateMsgPort()
    req_addr = exec_proxy.CreateIORequest(port, IORequestStruct.get_byte_size())
    req = IORequestStruct(ctx.mem, req_addr)
    data = ctx.alloc.alloc_memory(512, label="probe read")
    try:
        if exec_proxy.OpenDevice("scsi.device", 0, req_addr, 0) != 0:
            ctx.stdout.writeln("open=fail")
            return 1
        req.command.val = CMD_READ
        req.offset.val = 0
        req.length.val = 512
        req.data.val = data.addr
        exec_proxy.DoIO(req_addr)
        if req.error.val == 0:
            ctx.stdout.writeln("read=" + ctx.mem.r_block(data.addr, 4).hex())
        else:
            ctx.stdout.writeln("read=err%d" % req.error.val)
        exec_proxy.CloseDevice(req_addr)
    finally:
        exec_proxy.DeleteIORequest(req_addr)
        exec_proxy.DeleteMsgPort(port)
        ctx.alloc.free_memory(data)
    return 0
"""


def command_internal_scsi_attach_detach_test(vrun, tmp_path):
    """attach and detach add/remove a scsi.device unit at run time

    The shell starts with no ``--disk``: scsi.device exists but has no unit, so
    the probe's ``OpenDevice`` fails. After ``vamos attach`` of a raw ADF the
    probe reads the boot block; after ``vamos detach`` (by DOS device name) the
    unit is gone again and the probe fails.
    """
    from amitools.fs.dostype import DOS3

    image = tmp_path / "disk.adf"
    _make_floppy(image, DOS3)
    (tmp_path / "probe.py").write_text(SCSI_PROBE)

    script = (
        "probe\n"
        "vamos attach %s\n"
        "probe\n"
        "vamos attach\n"
        "vamos detach disk\n"
        "probe\n"
        "endcli\n"
    ) % image
    retcode, stdout, stderr = _run_shell(vrun, script, resident_dir=str(tmp_path))
    # a cold start has scsi.device but no unit 0, and so does the detached run
    assert sum(1 for line in stdout if "open=fail" in line) == 2
    # the bare `vamos attach` lists the attached unit with its DOS name
    assert any(line.endswith("scsi0:%s (disk)" % image) for line in stdout)
    # the attached disk is served ...
    assert any("read=444f5303" in line for line in stdout)
    assert stdout[-1].endswith("PROCESS 1 ENDING")
    assert retcode == SHELL_SEG_RETCODE


def command_internal_scsi_device_disabled_test(vrun, tmp_path):
    """--no-scsi-device removes scsi.device, so attach is impossible"""
    from amitools.fs.dostype import DOS3

    image = tmp_path / "disk.adf"
    _make_floppy(image, DOS3)
    (tmp_path / "probe.py").write_text(SCSI_PROBE)

    script = "probe\nvamos attach %s\nendcli\n" % image
    retcode, stdout, stderr = _run_shell(
        vrun,
        script,
        resident_dir=str(tmp_path),
        extra_vargs=["--no-scsi-device"],
    )
    # the device is absent, so OpenDevice fails ...
    assert any("open=fail" in line for line in stdout)
    # ... and attach reports the device is disabled
    assert any("scsi.device is disabled" in line for line in stdout)
    assert stdout[-1].endswith("PROCESS 1 ENDING")
    assert retcode == SHELL_SEG_RETCODE
