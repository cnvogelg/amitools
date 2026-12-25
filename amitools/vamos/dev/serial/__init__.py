"""The ``serial.device`` host backends and the per-unit protocol engine.

``backend.py`` is the host side that needs no extra dependency (loopback, stdio,
Unix domain socket, TCP listener) and the spec factory; ``pyserial.py`` is the
optional real-serial-port transport; ``unit.py`` is the renderer-agnostic
per-unit ``IOExtSer`` engine.  The thin ``serial.device`` adapter lives in
:mod:`amitools.vamos.dev.serial_device`.
"""

from .backend import (
    BackendError,
    LoopbackBackend,
    SerialBackend,
    StdioBackend,
    TcpBackend,
    UdsBackend,
    build_backends,
    make_backend,
)
from .pyserial import PyserialBackend, pyserial_available
from .unit import PENDING, SerialUnit

__all__ = [
    "BackendError",
    "SerialBackend",
    "LoopbackBackend",
    "StdioBackend",
    "UdsBackend",
    "TcpBackend",
    "PyserialBackend",
    "make_backend",
    "build_backends",
    "pyserial_available",
    "PENDING",
    "SerialUnit",
]
