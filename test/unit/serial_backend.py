"""Tests for the serial.device host backends and the transport spec factory."""

import importlib.util
import io
import os
import shutil
import socket
import tempfile
import time

import pytest

from amitools.vamos.dev.serial import (
    BackendError,
    LoopbackBackend,
    StdioBackend,
    TcpBackend,
    UdsBackend,
    build_backends,
    make_backend,
)

HAS_PYSERIAL = importlib.util.find_spec("serial") is not None


@pytest.fixture
def sock_dir():
    """a short directory for AF_UNIX sockets (macOS caps the path near 104 bytes)"""
    path = tempfile.mkdtemp(prefix="vamos-ser-")
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def _wait_readable(backend, timeout=2.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if backend.is_readable():
            return True
        time.sleep(0.005)
    return False


def _read_until(backend, n, timeout=2.0):
    data = b""
    deadline = time.time() + timeout
    while len(data) < n and time.time() < deadline:
        chunk = backend.read(n - len(data))
        if chunk:
            data += chunk
        else:
            time.sleep(0.005)
    return data


# --- spec parsing ---------------------------------------------------------


def serial_backend_make_loopback_test():
    backend = make_backend("loopback")
    assert isinstance(backend, LoopbackBackend)
    assert backend.unit is None
    assert backend.fileno() is None


def serial_backend_make_loopback_unit_test():
    backend = make_backend("loopback?unit=2")
    assert isinstance(backend, LoopbackBackend)
    assert backend.unit == 2


def serial_backend_make_stdio_test():
    assert isinstance(make_backend("stdio"), StdioBackend)
    assert isinstance(make_backend("stdio?raw=1"), StdioBackend)


def serial_backend_make_uds_test():
    backend = make_backend("uds:/tmp/ser.sock")
    assert isinstance(backend, UdsBackend)
    assert backend.path == "/tmp/ser.sock"


def serial_backend_make_tcp_defaults_test():
    backend = make_backend("tcp:1234")
    assert isinstance(backend, TcpBackend)
    assert backend.host == "127.0.0.1"
    assert backend.port == 1234


def serial_backend_make_tcp_host_test():
    backend = make_backend("tcp:localhost:1234")
    assert backend.host == "localhost"
    assert backend.port == 1234


def serial_backend_make_tcp_ipv6_test():
    backend = make_backend("tcp:[::1]:1234")
    assert backend.host == "::1"
    assert backend.port == 1234


def serial_backend_make_tcp_reconnect_test():
    backend = make_backend("tcp:1234?reconnect=0")
    assert backend.reconnect is False


@pytest.mark.parametrize(
    "spec",
    ["bogus", "uds:", "tcp:", "tcp:nope", "tcp:99999", "loopback?unit=x"],
)
def serial_backend_make_bad_spec_test(spec):
    with pytest.raises(BackendError):
        make_backend(spec)


@pytest.mark.skipif(HAS_PYSERIAL, reason="pyserial is installed")
def serial_backend_make_serial_without_pyserial_test():
    with pytest.raises(BackendError) as exc:
        make_backend("serial:/dev/null")
    assert "pyserial" in str(exc.value)


# --- build_backends -------------------------------------------------------


def serial_backend_build_empty_test():
    assert build_backends(None) == {}
    assert build_backends([]) == {}


def serial_backend_build_positions_test():
    backends = build_backends(["loopback", "stdio", "tcp:1234"])
    assert set(backends) == {0, 1, 2}
    assert isinstance(backends[0], LoopbackBackend)
    assert isinstance(backends[1], StdioBackend)
    assert isinstance(backends[2], TcpBackend)


def serial_backend_build_unit_override_test():
    backends = build_backends(["loopback?unit=3"])
    assert set(backends) == {3}
    assert isinstance(backends[3], LoopbackBackend)


def serial_backend_build_duplicate_unit_test():
    with pytest.raises(BackendError):
        build_backends(["loopback", "loopback?unit=0"])


# --- loopback -------------------------------------------------------------


def serial_backend_loopback_roundtrip_test():
    backend = LoopbackBackend()
    backend.open()
    assert backend.read(10) == b""
    assert not backend.is_readable()
    assert backend.write(b"hello") == 5
    assert backend.is_readable()
    assert backend.read(3) == b"hel"
    assert backend.read(10) == b"lo"
    assert backend.read(10) == b""
    backend.close()
    assert backend.read(10) == b""


# --- stdio ----------------------------------------------------------------


def serial_backend_stdio_stream_test():
    in_obj = io.BytesIO(b"data")
    out_obj = io.BytesIO()
    backend = StdioBackend(in_obj, out_obj)
    assert backend.fileno() is None
    assert backend.read(10) == b"data"
    assert backend.read(10) == b""
    assert backend.write(b"out") == 3
    assert out_obj.getvalue() == b"out"


# --- unix domain socket ---------------------------------------------------


def serial_backend_uds_roundtrip_test(sock_dir):
    path = os.path.join(sock_dir, "ser.sock")
    backend = UdsBackend(path)
    backend.open()
    assert os.path.exists(path)
    try:
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        client.connect(path)
        client.sendall(b"ping")
        assert _wait_readable(backend)
        assert _read_until(backend, 4) == b"ping"

        assert backend.write(b"pong") == 4
        client.settimeout(2)
        assert client.recv(10) == b"pong"
        client.close()
    finally:
        backend.close()
    assert not os.path.exists(path)


def serial_backend_uds_removes_stale_socket_test(sock_dir):
    path = os.path.join(sock_dir, "ser.sock")
    stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    stale.bind(path)
    stale.close()
    assert os.path.exists(path)

    backend = UdsBackend(path)
    backend.open()
    try:
        assert os.path.exists(path)
    finally:
        backend.close()


def serial_backend_uds_rejects_non_socket_path_test(sock_dir):
    path = os.path.join(sock_dir, "not_a_socket")
    with open(path, "w") as fobj:
        fobj.write("hi")
    backend = UdsBackend(path)
    with pytest.raises(BackendError):
        backend.open()


# --- tcp ------------------------------------------------------------------


def serial_backend_tcp_roundtrip_test():
    backend = TcpBackend("127.0.0.1", 0)
    backend.open()
    try:
        port = backend._listener.getsockname()[1]
        client = socket.create_connection(("127.0.0.1", port), timeout=2)
        client.sendall(b"abc")
        assert _wait_readable(backend)
        assert _read_until(backend, 3) == b"abc"

        assert backend.write(b"xyz") == 3
        client.settimeout(2)
        assert client.recv(10) == b"xyz"
        client.close()
    finally:
        backend.close()


def serial_backend_tcp_reconnect_disabled_test():
    backend = TcpBackend("127.0.0.1", 0, reconnect=False)
    backend.open()
    try:
        port = backend._listener.getsockname()[1]
        client = socket.create_connection(("127.0.0.1", port), timeout=2)
        client.sendall(b"a")
        assert _read_until(backend, 1) == b"a"
        client.close()
        # the disconnect must be observed, then the listener is gone
        deadline = time.time() + 2
        while backend.fileno() is not None and time.time() < deadline:
            backend.read(10)
            time.sleep(0.005)
        assert backend.fileno() is None
    finally:
        backend.close()
