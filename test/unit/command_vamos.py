"""Unit tests for the built-in ``vamos`` command and version lookup."""

from amitools.vamos.cmdcore.version import get_amitools_version
from amitools.vamos.command import get_command_dir
from amitools.vamos.command.vamos import main, split_specs
from amitools.vamos.disk import DiskControlError
from amitools.vamos.path import PathControlError


class _Stream:
    def __init__(self):
        self.lines = []

    def writeln(self, text):
        self.lines.append(text)


class _Ctx:
    def __init__(self):
        self.stdout = _Stream()
        self.stderr = _Stream()


class _FakeVolumeCtrl:
    def __init__(self):
        self.mounted = []
        self.unmounted = []
        self.error = None
        self.warnings = []
        self.volumes = []

    def mount(self, spec):
        if self.error is not None:
            raise PathControlError(self.error)
        self.mounted.append(spec)
        return spec

    def unmount(self, name, force=False):
        if self.error is not None:
            raise PathControlError(self.error)
        self.unmounted.append((name, force))
        return self.warnings

    def list_volumes(self):
        return self.volumes


class _FakeAssignCtrl:
    def __init__(self):
        self.assigned = []
        self.unassigned = []
        self.error = None
        self.assigns = []

    def assign(self, spec):
        if self.error is not None:
            raise PathControlError(self.error)
        self.assigned.append(spec)
        return spec

    def unassign(self, name, allow_auto=False):
        if self.error is not None:
            raise PathControlError(self.error)
        self.unassigned.append((name, allow_auto))
        return True

    def list_assigns(self):
        return self.assigns


def command_vamos_version_test():
    ctx = _Ctx()
    ret = main(ctx, "version\n", "vamos")
    assert ret == 0
    assert ctx.stdout.lines == [get_amitools_version()]
    assert ctx.stderr.lines == []


def command_vamos_no_args_test():
    ctx = _Ctx()
    ret = main(ctx, "", "vamos")
    assert ret == 0
    assert ctx.stdout.lines[0].startswith("usage: vamos")
    assert ctx.stderr.lines == []


def command_vamos_unknown_test():
    ctx = _Ctx()
    ret = main(ctx, "bogus\n", "vamos")
    assert ret != 0
    assert ctx.stderr.lines[0] == "vamos: unknown subcommand 'bogus'"
    assert ctx.stdout.lines == []


def command_vamos_case_insensitive_test():
    ctx = _Ctx()
    assert main(ctx, "VERSION\n", "vamos") == 0


def command_vamos_version_lookup_test():
    version = get_amitools_version()
    assert isinstance(version, str)
    assert version


def command_vamos_command_dir_test():
    import os

    d = get_command_dir()
    assert os.path.isdir(d)
    assert os.path.isfile(os.path.join(d, "vamos.py"))
    # the package's own __init__.py is not published as a command
    assert os.path.isfile(os.path.join(d, "__init__.py"))


# ----- quote-aware splitting -----


def command_vamos_split_specs_test():
    assert split_specs("") == []
    assert split_specs("mount work:/a\n") == ["mount", "work:/a"]
    # a quoted path stays one argument, the quotes are stripped
    assert split_specs('mount "spaced:/host/path with space"') == [
        "mount",
        "spaced:/host/path with space",
    ]
    # a quote in the middle keeps the rest together too
    assert split_specs('mount spaced:"/host/path with space"') == [
        "mount",
        "spaced:/host/path with space",
    ]
    assert split_specs("unmount 'work:?force'") == ["unmount", "work:?force"]


# ----- mount -----


def command_vamos_mount_test():
    ctx = _Ctx()
    ctx.mount = _FakeVolumeCtrl()
    assert main(ctx, "mount work:/host/work\n", "vamos") == 0
    assert ctx.mount.mounted == ["work:/host/work"]
    assert ctx.stderr.lines == []


def command_vamos_mount_quoted_test():
    ctx = _Ctx()
    ctx.mount = _FakeVolumeCtrl()
    assert main(ctx, 'mount "work:/host/path with space"', "vamos") == 0
    assert ctx.mount.mounted == ["work:/host/path with space"]


def command_vamos_mount_error_test():
    ctx = _Ctx()
    ctx.mount = _FakeVolumeCtrl()
    ctx.mount.error = "can't mount 'work'"
    ret = main(ctx, "mount work:/nope", "vamos")
    assert ret != 0
    assert ctx.stderr.lines == ["vamos: can't mount 'work'"]


def command_vamos_mount_list_test():
    ctx = _Ctx()
    ctx.mount = _FakeVolumeCtrl()
    ctx.mount.volumes = [("root", "/host/root"), ("ram", "ram")]
    assert main(ctx, "mount\n", "vamos") == 0
    assert ctx.stdout.lines == ["root:/host/root", "ram:ram"]


def command_vamos_mount_unavailable_test():
    ctx = _Ctx()
    ret = main(ctx, "mount work:/x", "vamos")
    assert ret != 0
    assert ctx.stderr.lines == ["vamos: mount is not available"]


# ----- unmount -----


def command_vamos_unmount_test():
    ctx = _Ctx()
    ctx.mount = _FakeVolumeCtrl()
    assert main(ctx, "unmount work\n", "vamos") == 0
    assert ctx.mount.unmounted == [("work", False)]


def command_vamos_unmount_force_test():
    ctx = _Ctx()
    ctx.mount = _FakeVolumeCtrl()
    assert main(ctx, "unmount work:?force", "vamos") == 0
    assert ctx.mount.unmounted == [("work", True)]


def command_vamos_unmount_aliases_test():
    for word in ("umount", "dismount"):
        ctx = _Ctx()
        ctx.mount = _FakeVolumeCtrl()
        assert main(ctx, "%s work:" % word, "vamos") == 0
        assert ctx.mount.unmounted == [("work", False)]


def command_vamos_unmount_warning_test():
    ctx = _Ctx()
    ctx.mount = _FakeVolumeCtrl()
    ctx.mount.warnings = ["unmount: assign 'inc' now dangles"]
    assert main(ctx, "unmount work:?force", "vamos") == 0
    assert ctx.stderr.lines == ["vamos: unmount: assign 'inc' now dangles"]


def command_vamos_unmount_error_test():
    ctx = _Ctx()
    ctx.mount = _FakeVolumeCtrl()
    ctx.mount.error = "can't unmount 'work': lock 'work:f' is still open"
    ret = main(ctx, "unmount work", "vamos")
    assert ret != 0
    assert ctx.stderr.lines[0].startswith("vamos: can't unmount 'work'")


def command_vamos_unmount_no_args_test():
    ctx = _Ctx()
    ctx.mount = _FakeVolumeCtrl()
    ret = main(ctx, "unmount\n", "vamos")
    assert ret != 0
    assert ctx.mount.unmounted == []


# ----- assign / unassign -----


def command_vamos_assign_test():
    ctx = _Ctx()
    ctx.assign = _FakeAssignCtrl()
    assert main(ctx, "assign inc:sys:include", "vamos") == 0
    assert ctx.assign.assigned == ["inc:sys:include"]


def command_vamos_assign_error_test():
    ctx = _Ctx()
    ctx.assign = _FakeAssignCtrl()
    ctx.assign.error = "assign path 'ghost:dir': unknown volume 'ghost'"
    ret = main(ctx, "assign inc:ghost:dir", "vamos")
    assert ret != 0
    assert ctx.stderr.lines == [
        "vamos: assign path 'ghost:dir': unknown volume 'ghost'"
    ]


def command_vamos_assign_list_test():
    ctx = _Ctx()
    ctx.assign = _FakeAssignCtrl()
    ctx.assign.assigns = [("inc", ["sys:include"]), ("both", ["a:", "b:"])]
    assert main(ctx, "assign\n", "vamos") == 0
    assert ctx.stdout.lines == ["inc:sys:include", "both:a:", "both:b:"]


def command_vamos_unassign_test():
    ctx = _Ctx()
    ctx.assign = _FakeAssignCtrl()
    assert main(ctx, "unassign inc", "vamos") == 0
    assert ctx.assign.unassigned == [("inc", False)]


def command_vamos_unassign_auto_test():
    ctx = _Ctx()
    ctx.assign = _FakeAssignCtrl()
    assert main(ctx, "unassign c:?auto", "vamos") == 0
    assert ctx.assign.unassigned == [("c", True)]


def command_vamos_unassign_error_test():
    ctx = _Ctx()
    ctx.assign = _FakeAssignCtrl()
    ctx.assign.error = "'c' is an auto-assign (use '?auto')"
    ret = main(ctx, "unassign c", "vamos")
    assert ret != 0
    assert ctx.stderr.lines == ["vamos: 'c' is an auto-assign (use '?auto')"]


# ----- insert / eject -----


class _FakeDiskCtrl:
    def __init__(self):
        self.inserted = []
        self.ejected = []
        self.attached = []
        self.detached = []
        self.error = None
        self.warnings = []
        self.units = []
        self.scsi_units = []

    def insert(self, spec):
        if self.error is not None:
            raise DiskControlError(self.error)
        self.inserted.append(spec)
        return 0

    def eject(self, name, force=False):
        if self.error is not None:
            raise DiskControlError(self.error)
        self.ejected.append((name, force))
        return self.warnings

    def list_units(self):
        return self.units

    def attach(self, spec):
        if self.error is not None:
            raise DiskControlError(self.error)
        self.attached.append(spec)
        return 0

    def detach(self, name, force=False):
        if self.error is not None:
            raise DiskControlError(self.error)
        self.detached.append((name, force))
        return self.warnings

    def list_scsi_units(self):
        return self.scsi_units


def command_vamos_insert_test():
    ctx = _Ctx()
    ctx.disk = _FakeDiskCtrl()
    assert main(ctx, "insert df0:/host/boot.adf", "vamos") == 0
    assert ctx.disk.inserted == ["df0:/host/boot.adf"]
    assert ctx.stderr.lines == []


def command_vamos_insert_quoted_test():
    ctx = _Ctx()
    ctx.disk = _FakeDiskCtrl()
    assert main(ctx, 'insert "df0:/host/path with space.adf"', "vamos") == 0
    assert ctx.disk.inserted == ["df0:/host/path with space.adf"]


def command_vamos_insert_error_test():
    ctx = _Ctx()
    ctx.disk = _FakeDiskCtrl()
    ctx.disk.error = "can't insert into DF0: no such image"
    ret = main(ctx, "insert df0:/nope.adf", "vamos")
    assert ret != 0
    assert ctx.stderr.lines == ["vamos: can't insert into DF0: no such image"]


def command_vamos_insert_list_test():
    ctx = _Ctx()
    ctx.disk = _FakeDiskCtrl()
    ctx.disk.units = [(0, "DF0", "/host/boot.adf"), (1, "DF1", None)]
    assert main(ctx, "insert\n", "vamos") == 0
    assert ctx.stdout.lines == ["DF0:/host/boot.adf", "DF1:<empty>"]


def command_vamos_insert_unavailable_test():
    ctx = _Ctx()
    ret = main(ctx, "insert df0:/x.adf", "vamos")
    assert ret != 0
    assert ctx.stderr.lines == ["vamos: insert is not available"]


def command_vamos_eject_test():
    ctx = _Ctx()
    ctx.disk = _FakeDiskCtrl()
    assert main(ctx, "eject df0:", "vamos") == 0
    assert ctx.disk.ejected == [("df0", False)]


def command_vamos_eject_force_test():
    ctx = _Ctx()
    ctx.disk = _FakeDiskCtrl()
    assert main(ctx, "eject df0:?force", "vamos") == 0
    assert ctx.disk.ejected == [("df0", True)]


def command_vamos_eject_warning_test():
    ctx = _Ctx()
    ctx.disk = _FakeDiskCtrl()
    ctx.disk.warnings = ["eject: DF0 is in use (lock 'DF0:sub')"]
    assert main(ctx, "eject df0:", "vamos") == 0
    assert ctx.stderr.lines == ["vamos: eject: DF0 is in use (lock 'DF0:sub')"]


def command_vamos_eject_error_test():
    ctx = _Ctx()
    ctx.disk = _FakeDiskCtrl()
    ctx.disk.error = "no disk in DF0"
    ret = main(ctx, "eject df0:", "vamos")
    assert ret != 0
    assert ctx.stderr.lines == ["vamos: no disk in DF0"]


def command_vamos_eject_list_test():
    ctx = _Ctx()
    ctx.disk = _FakeDiskCtrl()
    ctx.disk.units = [(0, "DF0", None)]
    assert main(ctx, "eject\n", "vamos") == 0
    assert ctx.stdout.lines == ["DF0:<empty>"]


def command_vamos_eject_unavailable_test():
    ctx = _Ctx()
    ret = main(ctx, "eject df0:", "vamos")
    assert ret != 0
    assert ctx.stderr.lines == ["vamos: eject is not available"]


# ----- attach / detach -----


def command_vamos_attach_test():
    ctx = _Ctx()
    ctx.disk = _FakeDiskCtrl()
    assert main(ctx, "attach /host/work.hdf?rw", "vamos") == 0
    assert ctx.disk.attached == ["/host/work.hdf?rw"]
    assert ctx.stderr.lines == []


def command_vamos_attach_quoted_test():
    ctx = _Ctx()
    ctx.disk = _FakeDiskCtrl()
    assert main(ctx, 'attach "/host/path with space/work.hdf"', "vamos") == 0
    assert ctx.disk.attached == ["/host/path with space/work.hdf"]


def command_vamos_attach_error_test():
    ctx = _Ctx()
    ctx.disk = _FakeDiskCtrl()
    ctx.disk.error = "can't attach '/nope.hdf': no such image"
    ret = main(ctx, "attach /nope.hdf", "vamos")
    assert ret != 0
    assert ctx.stderr.lines == ["vamos: can't attach '/nope.hdf': no such image"]


def command_vamos_attach_list_test():
    ctx = _Ctx()
    ctx.disk = _FakeDiskCtrl()
    ctx.disk.scsi_units = [(0, ("DH0",), "/host/work.hdf"), (1, (), None)]
    assert main(ctx, "attach\n", "vamos") == 0
    assert ctx.stdout.lines == ["scsi0:/host/work.hdf (DH0)", "scsi1:<empty>"]


def command_vamos_attach_unavailable_test():
    ctx = _Ctx()
    ret = main(ctx, "attach /host/work.hdf", "vamos")
    assert ret != 0
    assert ctx.stderr.lines == ["vamos: attach is not available"]


def command_vamos_detach_test():
    ctx = _Ctx()
    ctx.disk = _FakeDiskCtrl()
    assert main(ctx, "detach 0", "vamos") == 0
    assert ctx.disk.detached == [("0", False)]


def command_vamos_detach_force_test():
    ctx = _Ctx()
    ctx.disk = _FakeDiskCtrl()
    assert main(ctx, "detach DH0:?force", "vamos") == 0
    assert ctx.disk.detached == [("DH0", True)]


def command_vamos_detach_warning_test():
    ctx = _Ctx()
    ctx.disk = _FakeDiskCtrl()
    ctx.disk.warnings = ["detach: scsi.device unit 0 is in use (lock 'DH0:sub')"]
    assert main(ctx, "detach 0", "vamos") == 0
    assert ctx.stderr.lines == [
        "vamos: detach: scsi.device unit 0 is in use (lock 'DH0:sub')"
    ]


def command_vamos_detach_error_test():
    ctx = _Ctx()
    ctx.disk = _FakeDiskCtrl()
    ctx.disk.error = "no disk in scsi.device unit 0"
    ret = main(ctx, "detach 0", "vamos")
    assert ret != 0
    assert ctx.stderr.lines == ["vamos: no disk in scsi.device unit 0"]


def command_vamos_detach_list_test():
    ctx = _Ctx()
    ctx.disk = _FakeDiskCtrl()
    ctx.disk.scsi_units = [(0, ("DH0",), "/host/work.hdf")]
    assert main(ctx, "detach\n", "vamos") == 0
    assert ctx.stdout.lines == ["scsi0:/host/work.hdf (DH0)"]


def command_vamos_detach_unavailable_test():
    ctx = _Ctx()
    ret = main(ctx, "detach 0", "vamos")
    assert ret != 0
    assert ctx.stderr.lines == ["vamos: detach is not available"]
