"""Tests for the optional pyserial serial.device backend.

The parameter mapping, the active-low status mapping and the availability probe
run always (importing the module does not import ``pyserial``); the round-trip
tests are skipped when ``pyserial`` is not installed.
"""

import pytest

from amitools.vamos.dev.serial.pyserial import (
    _bytesize,
    _parity,
    _stopbits,
    pyserial_available,
)
from amitools.vamos.libstructs import (
    IO_STATF_CD,
    IO_STATF_CTS,
    IO_STATF_DSR,
    IO_STATF_RI,
    SEXTF_MARK,
    SEXTF_MSPON,
    SERF_PARTY_ODD,
    SERF_PARTY_ON,
    SERF_XDISABLED,
)


class _FakeSerial:
    """the pyserial constants the mapping helpers read"""

    SEVENBITS = 7
    EIGHTBITS = 8
    STOPBITS_ONE = 1
    STOPBITS_TWO = 2
    PARITY_NONE = "N"
    PARITY_EVEN = "E"
    PARITY_ODD = "O"
    PARITY_MARK = "M"
    PARITY_SPACE = "S"


class _FakePort:
    """a stand-in for an open ``serial.Serial`` (modem lines only)"""

    def __init__(self, **lines):
        self.cts = lines.get("cts", False)
        self.dsr = lines.get("dsr", False)
        self.cd = lines.get("cd", False)
        self.ri = lines.get("ri", False)


@pytest.fixture
def serial_mod():
    return pytest.importorskip("serial")


# --- parameter mapping (no pyserial needed) -------------------------------


def serial_pyserial_bytesize_test():
    assert _bytesize(_FakeSerial, 7) == _FakeSerial.SEVENBITS
    assert _bytesize(_FakeSerial, 8) == _FakeSerial.EIGHTBITS
    assert _bytesize(_FakeSerial, 0) == _FakeSerial.EIGHTBITS


def serial_pyserial_stopbits_test():
    assert _stopbits(_FakeSerial, 0) == _FakeSerial.STOPBITS_ONE
    assert _stopbits(_FakeSerial, 1) == _FakeSerial.STOPBITS_ONE
    assert _stopbits(_FakeSerial, 2) == _FakeSerial.STOPBITS_TWO


def serial_pyserial_parity_test():
    assert _parity(_FakeSerial, 0, 0) == _FakeSerial.PARITY_NONE
    assert _parity(_FakeSerial, SERF_PARTY_ON, 0) == _FakeSerial.PARITY_EVEN
    assert (
        _parity(_FakeSerial, SERF_PARTY_ON | SERF_PARTY_ODD, 0)
        == _FakeSerial.PARITY_ODD
    )
    # mark/space parity overrides the normal parity selection
    assert _parity(_FakeSerial, 0, SEXTF_MSPON) == _FakeSerial.PARITY_SPACE
    assert (
        _parity(_FakeSerial, SERF_PARTY_ON, SEXTF_MSPON | SEXTF_MARK)
        == _FakeSerial.PARITY_MARK
    )


# --- availability and an unopened backend ---------------------------------


def serial_pyserial_available_test():
    # a bool either way: pyserial is optional
    assert isinstance(pyserial_available(), bool)


def serial_pyserial_unopened_test():
    from amitools.vamos.dev.serial import PyserialBackend

    backend = PyserialBackend("dummy")
    assert backend.read(4) == b""
    assert backend.write(b"x") == 0
    assert backend.fileno() is None
    assert backend.is_readable() is False
    assert backend.status() == 0
    backend.flush_input()
    backend.send_break(100)
    backend.close()


def serial_pyserial_set_params_before_open_test():
    from amitools.vamos.dev.serial import PyserialBackend

    backend = PyserialBackend("dummy")
    assert backend.set_params({"baud": 38400, "ser_flags": SERF_XDISABLED}) is True
    assert backend._params["baud"] == 38400


# --- status mapping (no pyserial needed) ----------------------------------


def serial_pyserial_status_active_low_test():
    from amitools.vamos.dev.serial import PyserialBackend

    backend = PyserialBackend("dummy")
    # asserted lines clear their (active-low) status bit
    backend._serial = _FakePort(cts=True, dsr=True, cd=True, ri=True)
    assert backend.status() == 0
    # de-asserted lines set it
    backend._serial = _FakePort(cts=False, dsr=False, cd=False, ri=False)
    assert backend.status() == (IO_STATF_CTS | IO_STATF_DSR | IO_STATF_CD | IO_STATF_RI)


def serial_pyserial_status_missing_line_test():
    from amitools.vamos.dev.serial import PyserialBackend

    backend = PyserialBackend("dummy")
    # a port without the modem-line attributes counts them as asserted
    backend._serial = object()
    assert backend.status() == 0


# --- round-trip (needs pyserial) ------------------------------------------


def serial_pyserial_loopback_roundtrip_test(serial_mod):
    from amitools.vamos.dev.serial import PyserialBackend

    backend = PyserialBackend("loop://")
    backend.open()
    try:
        assert backend.write(b"ping") == 4
        assert backend.is_readable()
        assert backend.read(4) == b"ping"
    finally:
        backend.close()


def serial_pyserial_make_backend_test(serial_mod):
    from amitools.vamos.dev.serial import PyserialBackend, make_backend

    backend = make_backend("serial:loop://")
    assert isinstance(backend, PyserialBackend)
    assert backend.port == "loop://"


def serial_pyserial_apply_params_test(serial_mod):
    from amitools.vamos.dev.serial import PyserialBackend

    backend = PyserialBackend("loop://")
    backend.open()
    try:
        assert backend.set_params(
            {
                "baud": 19200,
                "read_len": 7,
                "write_len": 7,
                "stop_bits": 2,
                "ser_flags": SERF_XDISABLED,
                "ext_flags": 0,
            }
        )
        assert backend._serial.baudrate == 19200
        assert backend._serial.bytesize == serial_mod.SEVENBITS
        assert backend._serial.stopbits == serial_mod.STOPBITS_TWO
        assert backend._serial.parity == serial_mod.PARITY_NONE
        assert backend._serial.xonxoff is False
    finally:
        backend.close()
