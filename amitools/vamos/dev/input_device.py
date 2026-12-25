"""Minimal ``input.device`` stub for filesystem handlers."""

from .base import DeviceImpl


class InputDevice(DeviceImpl):
    """A stub ``input.device`` that acknowledges every command.

    The historical stub answered every ``BeginIO`` with error 0 and did not
    inspect the command, so unknown commands are acknowledged rather than
    rejected with ``IOERR_NOCMD``.
    """

    device_name = "input.device"
    acknowledge_unsupported_commands = True
