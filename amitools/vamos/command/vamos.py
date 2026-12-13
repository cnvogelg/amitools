"""The internal ``vamos`` command.

Controls and inspects a running vamos from the Amiga shell: it mounts and
unmounts volumes, adds/removes assigns, inserts/ejects floppy images and
attaches/detaches disk images at run time, next to the original ``version``
subcommand. The heavy lifting lives in :mod:`amitools.vamos.path.control` and
:mod:`amitools.vamos.disk.control`; the controllers are exposed on the command
context as ``ctx.mount`` / ``ctx.assign`` / ``ctx.disk``.
"""

from amitools.vamos.cmdcore.version import get_amitools_version
from amitools.vamos.path import PathControlError
from amitools.vamos.path.spec import Spec
from amitools.vamos.disk import DiskControlError

USAGE = [
    "usage: vamos <subcommand>",
    "subcommands:",
    "  version                        print the amitools version",
    "  mount <name>:<source>?<opts>   mount a volume (list when no spec)",
    "  unmount <name>[:?force]        unmount a volume (umount/dismount)",
    "  assign <name>:<path>?<opts>    add/replace an assign (list when none)",
    "  unassign <name>[:?auto]        remove an assign",
    "  insert <unit>:<image>?<opts>   insert a floppy image (list when none)",
    "  eject <unit>[:?force]          eject a floppy (list when no unit)",
    "  attach <image>?<opts>          attach a disk image (list when no spec)",
    "  detach <unit|name>[:?force]    detach a disk image (list when no arg)",
]


def _version(ctx, args):
    ctx.stdout.writeln(get_amitools_version())
    return 0


# ----- quote-aware argument splitting -----


def split_specs(arg_line):
    """Split an argument line into specs, honoring surrounding quotes.

    The Amiga shell passes the raw command line, so a host path that contains
    spaces is written as one quoted argument. This strips a single layer of
    surrounding quotes and keeps a quoted region together.
    """
    specs = []
    cur = []
    quote = None
    for ch in arg_line:
        if quote is not None:
            if ch == quote:
                quote = None
            else:
                cur.append(ch)
        elif ch in ("'", '"'):
            quote = ch
        elif ch.isspace():
            if cur:
                specs.append("".join(cur))
                cur = []
        else:
            cur.append(ch)
    if cur:
        specs.append("".join(cur))
    return specs


def _parse_name_opt(arg, option):
    """Split ``name:?opt`` into ``(name, bool(opt))``."""
    try:
        spec = Spec.parse(arg)
    except ValueError:
        return arg.rstrip(":"), False
    return spec.get_name(), bool(spec.get_cfg().get(option, False))


# ----- subcommands -----


def _mount(ctx, args):
    ctrl = getattr(ctx, "mount", None)
    if ctrl is None:
        ctx.stderr.writeln("vamos: mount is not available")
        return 1
    if not args:
        return _list_volumes(ctx, ctrl)
    spec = " ".join(args)
    try:
        ctrl.mount(spec)
    except PathControlError as e:
        ctx.stderr.writeln("vamos: %s" % e)
        return 1
    return 0


def _list_volumes(ctx, ctrl):
    for name, source in ctrl.list_volumes():
        ctx.stdout.writeln("%s:%s" % (name, source))
    return 0


def _unmount(ctx, args):
    ctrl = getattr(ctx, "mount", None)
    if ctrl is None:
        ctx.stderr.writeln("vamos: unmount is not available")
        return 1
    if not args:
        ctx.stderr.writeln("vamos: unmount needs a volume name")
        return _usage(ctx, error=True)
    name, force = _parse_name_opt(args[0], "force")
    try:
        warnings = ctrl.unmount(name, force=force)
    except PathControlError as e:
        ctx.stderr.writeln("vamos: %s" % e)
        return 1
    for warning in warnings:
        ctx.stderr.writeln("vamos: %s" % warning)
    return 0


def _assign(ctx, args):
    ctrl = getattr(ctx, "assign", None)
    if ctrl is None:
        ctx.stderr.writeln("vamos: assign is not available")
        return 1
    if not args:
        return _list_assigns(ctx, ctrl)
    spec = " ".join(args)
    try:
        ctrl.assign(spec)
    except PathControlError as e:
        ctx.stderr.writeln("vamos: %s" % e)
        return 1
    return 0


def _list_assigns(ctx, ctrl):
    for name, paths in ctrl.list_assigns():
        for path in paths:
            ctx.stdout.writeln("%s:%s" % (name, path))
    return 0


def _unassign(ctx, args):
    ctrl = getattr(ctx, "assign", None)
    if ctrl is None:
        ctx.stderr.writeln("vamos: unassign is not available")
        return 1
    if not args:
        ctx.stderr.writeln("vamos: unassign needs an assign name")
        return _usage(ctx, error=True)
    name, allow_auto = _parse_name_opt(args[0], "auto")
    try:
        ctrl.unassign(name, allow_auto=allow_auto)
    except PathControlError as e:
        ctx.stderr.writeln("vamos: %s" % e)
        return 1
    return 0


def _insert(ctx, args):
    ctrl = getattr(ctx, "disk", None)
    if ctrl is None:
        ctx.stderr.writeln("vamos: insert is not available")
        return 1
    if not args:
        return _list_units(ctx, ctrl)
    spec = " ".join(args)
    try:
        ctrl.insert(spec)
    except DiskControlError as e:
        ctx.stderr.writeln("vamos: %s" % e)
        return 1
    return 0


def _eject(ctx, args):
    ctrl = getattr(ctx, "disk", None)
    if ctrl is None:
        ctx.stderr.writeln("vamos: eject is not available")
        return 1
    if not args:
        return _list_units(ctx, ctrl)
    name, force = _parse_name_opt(args[0], "force")
    try:
        warnings = ctrl.eject(name, force=force)
    except DiskControlError as e:
        ctx.stderr.writeln("vamos: %s" % e)
        return 1
    for warning in warnings:
        ctx.stderr.writeln("vamos: %s" % warning)
    return 0


def _list_units(ctx, ctrl):
    for _unit, name, image in ctrl.list_units():
        ctx.stdout.writeln("%s:%s" % (name, image if image else "<empty>"))
    return 0


def _attach(ctx, args):
    ctrl = getattr(ctx, "disk", None)
    if ctrl is None:
        ctx.stderr.writeln("vamos: attach is not available")
        return 1
    if not args:
        return _list_scsi_units(ctx, ctrl)
    spec = " ".join(args)
    try:
        ctrl.attach(spec)
    except DiskControlError as e:
        ctx.stderr.writeln("vamos: %s" % e)
        return 1
    return 0


def _detach(ctx, args):
    ctrl = getattr(ctx, "disk", None)
    if ctrl is None:
        ctx.stderr.writeln("vamos: detach is not available")
        return 1
    if not args:
        return _list_scsi_units(ctx, ctrl)
    name, force = _parse_name_opt(args[0], "force")
    try:
        warnings = ctrl.detach(name, force=force)
    except DiskControlError as e:
        ctx.stderr.writeln("vamos: %s" % e)
        return 1
    for warning in warnings:
        ctx.stderr.writeln("vamos: %s" % warning)
    return 0


def _list_scsi_units(ctx, ctrl):
    for unit, names, image in ctrl.list_scsi_units():
        line = "scsi%d:%s" % (unit, image if image else "<empty>")
        if names:
            line += " (%s)" % ",".join(names)
        ctx.stdout.writeln(line)
    return 0


#: subcommand name -> handler(ctx, args) -> exit code
SUBCOMMANDS = {
    "version": _version,
    "mount": _mount,
    "unmount": _unmount,
    "umount": _unmount,
    "dismount": _unmount,
    "assign": _assign,
    "unassign": _unassign,
    "insert": _insert,
    "eject": _eject,
    "attach": _attach,
    "detach": _detach,
}


def _usage(ctx, error=False):
    out = ctx.stderr if error else ctx.stdout
    for line in USAGE:
        out.writeln(line)
    return 5 if error else 0


def main(ctx, arg_line, prog_name):
    args = split_specs(arg_line)
    if not args:
        return _usage(ctx)
    handler = SUBCOMMANDS.get(args[0].lower())
    if handler is None:
        ctx.stderr.writeln("vamos: unknown subcommand '%s'" % args[0])
        return _usage(ctx, error=True)
    return handler(ctx, args[1:])
