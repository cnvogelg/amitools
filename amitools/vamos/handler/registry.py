"""Handler type registry: map a handler type name to a factory.

A volume's ``?handler=<type>`` config option selects a factory by name. The
factory is called with the volume name, its host path (may be empty for
non-host handlers), the parsed volume config, and the shared host file
system, and returns a ready :class:`~amitools.vamos.handler.base.Handler`.

The default registry knows the ``hostfs``, ``nil``, ``console``, ``ram``,
``adfs``, ``cdrom``, ``packet`` and ``native`` types. Later ``packet``/``native``
types register here as well, so the DOS layer can stay unaware of how a volume
is implemented.
"""

from .adfs import AdfsHandler, open_adfs_blkdev
from .cdrom import CdromHandler, open_cdrom_blkdev
from .console import ConsoleHandler
from .dospkt import packet_factory
from .filesys import HostFileSysHandler
from .native import native_factory
from .nil import NilHandler
from .ram import RamHandler

from amitools.fs.cdrom import BACKEND_BUILTIN
from amitools.vamos.console.backend import get_host_backend
from amitools.vamos.console.device import ConsoleUnitConfig


class HandlerRegistry:
    """Registry of handler factories keyed by a lower-cased type name."""

    def __init__(self):
        self._factories = {}

    def add_type(self, type_name, factory):
        """register a factory under ``type_name`` (case-insensitive)"""
        self._factories[str(type_name).lower()] = factory
        return factory

    def get(self, type_name):
        return self._factories.get(str(type_name).lower())

    def get_all_types(self):
        return sorted(self._factories)

    def create(self, type_name, name, path, cfg, file_system):
        """create a handler of ``type_name`` or return None if unknown"""
        factory = self.get(type_name)
        if factory is None:
            return None
        return factory(name, path, cfg, file_system)


def hostfs_factory(name, path, cfg, file_system):
    """factory for a handler backed by a host directory tree

    ``?ro`` marks the volume read-only: mutating actions are refused with
    ``ERROR_WRITE_PROTECTED``. ``?uaem`` stores an object's comment, protection
    mask and owner/group in a ``<name>.uaem`` sidecar next to the host object
    instead of rejecting what the host file system cannot hold.
    """
    read_only = bool(cfg.get("ro", False)) if cfg else False
    uaem = bool(cfg.get("uaem", False)) if cfg else False
    return HostFileSysHandler(
        name, path, file_system=file_system, read_only=read_only, uaem=uaem
    )


def nil_factory(name, path, cfg, file_system):
    """factory for the ``NIL:`` device"""
    return NilHandler(name)


def console_factory(name, path, cfg, file_system):
    """factory for the ``CONSOLE:`` device

    The full medium-mode console (raw tty + line editor) is engaged on demand,
    the first time the reading shell asks for medium mode (``SetMode(2)``).
    ``?medium_mode=0`` (or the ``--no-medium-mode`` option, passed in via the
    device config) disables it: ``SetMode(2)`` then reports unsupported and the
    shell stays in cooked mode.

    With ``ctrl_signals`` (the default, ``--no-ctrl-signals`` turns it off) the
    console also takes over the interactive input from the start, so Ctrl+C/D/E/F
    raise the Amiga break signals instead of the host tty turning Ctrl+C into
    SIGINT. ``break_handler`` (a callable taking the signal mask) delivers the
    break to the reading process.

    ``raw_console`` (``--raw-console``) treats the console as a raw BBS door
    connection, see :class:`ConsoleStream`.

    The parsed options are carried in one shared
    :class:`~amitools.vamos.console.device.ConsoleUnitConfig`: the built-in
    console device receives it as ``cfg["console_config"]`` (so the handler and
    ``console.device`` share one configuration), while a volume that declares
    the individual ``?backend``/``?medium_mode``/... keys still builds its own.

    ``backend`` (``--console-backend``) selects the host backend the
    translator uses; it is resolved here, so a forced backend that is not
    available (e.g. ``term`` without a terminfo entry) raises
    :class:`~amitools.vamos.console.backend.BackendError` while the handlers are built.
    """
    if cfg and cfg.get("console_config") is not None:
        console_config = cfg["console_config"]
    else:
        console_config = ConsoleUnitConfig(
            backend=cfg.get("backend") if cfg else None,
            medium_mode=cfg.get("medium_mode", True) if cfg else True,
            ctrl_signals=cfg.get("ctrl_signals", True) if cfg else True,
            raw_console=cfg.get("raw_console", False) if cfg else False,
            palette=cfg.get("palette") if cfg else None,
            scale=cfg.get("scale", 2) if cfg else 2,
            aspect=cfg.get("aspect", "4:3") if cfg else "4:3",
        )
    break_handler = cfg.get("break_handler") if cfg else None
    # the shared window geometry and report queue (when main built them); a
    # standalone handler builds its own geometry on the first open
    geometry = cfg.get("console_geometry") if cfg else None
    reply = cfg.get("console_reply") if cfg else None
    # how the handler builds its unit's host backend: None uses the host's
    # stdin/stdout; a remote or null backend is injected as a factory
    backend_factory = cfg.get("backend_factory") if cfg else None
    # validate the selector here, so a forced backend that is not available
    # (e.g. ``term`` without a terminfo entry) raises while the handlers are
    # built; the handler resolves the real backend with its streams later
    get_host_backend(backend=console_config.backend)
    return ConsoleHandler(
        name,
        console_config,
        break_handler=break_handler,
        geometry=geometry,
        reply=reply,
        backend_factory=backend_factory,
    )


def ram_factory(name, path, cfg, file_system):
    """factory for an in-memory ``RAM:`` file system"""
    return RamHandler(name, cfg)


def adfs_factory(name, path, cfg, file_system):
    """factory for a handler backed by an ADFS image file

    The volume path is the image file (ADF/HDF/RDB), holding an OFS/FFS or
    a PFS3 volume. ``?img=`` forces the
    image type and ``?part=`` selects an RDB partition; without ``img`` the
    type is auto-detected from the contents and the file extension.
    """
    blkdev = open_adfs_blkdev(path, img=cfg.get("img"), part=cfg.get("part"))
    return AdfsHandler(name, blkdev)


def cdrom_factory(name, path, cfg, file_system):
    """factory for a read-only CD-ROM (ISO9660) handler

    The volume path is the image file (``.iso``). ``?img=`` forces the block
    layout (``iso`` by default). ``?backend=`` selects the reader: the
    built-in pure-Python reader (default) or the optional ``pycdlib``.
    """
    backend = cfg.get("backend", BACKEND_BUILTIN) if cfg else BACKEND_BUILTIN
    blkdev = open_cdrom_blkdev(path, img=cfg.get("img") if cfg else None)
    return CdromHandler(name, blkdev, backend=backend)


def default_registry():
    """build the registry with the built-in handler types"""
    registry = HandlerRegistry()
    registry.add_type("hostfs", hostfs_factory)
    registry.add_type("nil", nil_factory)
    registry.add_type("console", console_factory)
    registry.add_type("ram", ram_factory)
    registry.add_type("adfs", adfs_factory)
    registry.add_type("cdrom", cdrom_factory)
    registry.add_type("packet", packet_factory)
    registry.add_type("native", native_factory)
    return registry
