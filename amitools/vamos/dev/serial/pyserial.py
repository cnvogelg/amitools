"""the optional ``pyserial`` host transport for ``serial.device``.

:class:`PyserialBackend` attaches a serial unit to a real host serial port
through the optional `pyserial <https://pypi.org/project/pyserial/>`_ package.
The package is imported lazily, so vamos runs without it; only the ``serial:``
transport reports the missing dependency (``pip install 'amitools[serial]'``).

The ``IOExtSer`` parameters map onto the pyserial settings: ``io_Baud`` to the
baud rate, ``io_ReadLen``/``io_WriteLen`` to the byte size, ``io_StopBits`` to
the stop bits, the ``SERF_PARTY_*``/``SEXTF_*`` flags to the parity and
``SERF_XDISABLED`` to software flow control.  ``SDCMD_QUERY`` reports the modem
lines (CTS/DSR/CD/RI); as on the Amiga they are active low, so an asserted line
clears its ``IO_STATF_*`` bit.
"""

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

from .backend import BackendError, SerialBackend

#: the default line speed (AmigaOS takes it from Preferences)
DEFAULT_BAUD = 9600

#: the message for a missing or unusable ``pyserial`` package
_MISSING_MSG = (
    "the serial: backend needs the optional pyserial package "
    "(install with: pip install 'amitools[serial]')"
)


def _import_serial():
    try:
        import serial
    except ImportError as exc:
        raise BackendError(_MISSING_MSG) from exc
    # a leftover namespace package (e.g. an empty ``serial`` directory)
    # imports but carries none of the pyserial API
    if not hasattr(serial, "serial_for_url"):
        raise BackendError(_MISSING_MSG)
    return serial


def pyserial_available():
    """whether the optional ``pyserial`` package can be imported"""
    try:
        _import_serial()
    except BackendError:
        return False
    return True


def _bytesize(serial, bits):
    return serial.SEVENBITS if bits == 7 else serial.EIGHTBITS


def _stopbits(serial, stop_bits):
    return serial.STOPBITS_TWO if stop_bits == 2 else serial.STOPBITS_ONE


def _parity(serial, ser_flags, ext_flags):
    if ext_flags & SEXTF_MSPON:
        return serial.PARITY_MARK if ext_flags & SEXTF_MARK else serial.PARITY_SPACE
    if ser_flags & SERF_PARTY_ON:
        return serial.PARITY_ODD if ser_flags & SERF_PARTY_ODD else serial.PARITY_EVEN
    return serial.PARITY_NONE


class PyserialBackend(SerialBackend):
    """a real host serial port through the optional ``pyserial`` package.

    ``port`` is passed to ``serial.serial_for_url``, so both a plain device
    name (``/dev/ttyUSB0``, ``COM3``) and a pyserial URL (``loop://``) work.
    The port is opened on :meth:`open` with 8N1 and no flow control; a later
    ``SDCMD_SETPARAMS`` applies the guest's parameters.
    """

    def __init__(self, port, *, timeout=0.0):
        self.port = port
        self.timeout = timeout
        self._serial = None
        self._params = None

    def open(self):
        if self._serial is not None:
            return
        serial = _import_serial()
        try:
            self._serial = serial.serial_for_url(
                self.port,
                baudrate=DEFAULT_BAUD,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=self.timeout,
            )
        except (serial.SerialException, ValueError, OSError) as exc:
            self._serial = None
            raise BackendError("cannot open serial port %r: %s" % (self.port, exc))
        if self._params is not None:
            self._apply_params(self._params)

    def close(self):
        if self._serial is not None:
            try:
                self._serial.close()
            except Exception:
                pass
            self._serial = None

    def read(self, max_bytes):
        if self._serial is None:
            return b""
        try:
            return self._serial.read(max_bytes)
        except Exception:
            # the device went away: report it as a closed transport
            return None

    def write(self, data):
        if self._serial is None:
            return 0
        try:
            written = self._serial.write(data)
        except Exception:
            return 0
        return written if written is not None else 0

    def fileno(self):
        if self._serial is None:
            return None
        try:
            return self._serial.fileno()
        except Exception:
            return None

    def is_readable(self):
        if self._serial is None:
            return False
        try:
            return self._serial.in_waiting > 0
        except Exception:
            return False

    def status(self):
        if self._serial is None:
            return 0
        status = 0
        if not self._line("cts"):
            status |= IO_STATF_CTS
        if not self._line("dsr"):
            status |= IO_STATF_DSR
        if not self._line("cd"):
            status |= IO_STATF_CD
        if not self._line("ri"):
            status |= IO_STATF_RI
        return status

    def _line(self, name):
        """read a modem line (True = asserted); unavailable means asserted"""
        try:
            return bool(getattr(self._serial, name))
        except Exception:
            return True

    def set_params(self, params):
        self._params = dict(params)
        if self._serial is not None:
            return self._apply_params(self._params)
        return True

    def _apply_params(self, params):
        serial = _import_serial()
        read_len = params.get("read_len") or 8
        write_len = params.get("write_len") or read_len
        ser_flags = params.get("ser_flags", 0)
        try:
            self._serial.baudrate = params.get("baud") or DEFAULT_BAUD
            self._serial.bytesize = _bytesize(serial, write_len)
            self._serial.stopbits = _stopbits(serial, params.get("stop_bits"))
            self._serial.parity = _parity(serial, ser_flags, params.get("ext_flags", 0))
            self._serial.xonxoff = not (ser_flags & SERF_XDISABLED)
        except Exception:
            return False
        return True

    def flush_input(self):
        if self._serial is not None:
            try:
                self._serial.reset_input_buffer()
            except Exception:
                pass

    def send_break(self, us):
        if self._serial is None:
            return
        try:
            self._serial.send_break(us / 1000000.0)
        except Exception:
            pass


__all__ = ["PyserialBackend", "pyserial_available", "DEFAULT_BAUD"]
