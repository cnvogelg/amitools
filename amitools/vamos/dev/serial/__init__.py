"""The ``serial.device`` host backends and the per-unit protocol engine.

``backend.py`` is the whole host side (loopback, stdio, Unix domain socket, TCP
listener, pyserial) and the spec factory; ``unit.py`` is the renderer-agnostic
per-unit ``IOExtSer`` engine.  The thin ``serial.device`` adapter lives in
:mod:`amitools.vamos.dev.SerialDevice`.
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
from .unit import PENDING, SerialUnit

__all__ = [
    "BackendError",
    "SerialBackend",
    "LoopbackBackend",
    "StdioBackend",
    "UdsBackend",
    "TcpBackend",
    "make_backend",
    "build_backends",
    "PENDING",
    "SerialUnit",
]
