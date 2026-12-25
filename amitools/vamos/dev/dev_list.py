"""Registry of the device implementations vamos ships.

Mirrors :mod:`amitools.vamos.lib.lib_list`: ``vamos_devs`` maps a device name to
its ``LibImpl`` subclass.  The library manager registers both maps, so the
device implementations (which live in this package) are registered alongside
the libraries (which live in ``lib``).
"""

from .console_device import ConsoleDevice
from .input_device import InputDevice
from .timer_device import TimerDevice
from .trackdisk_device import TrackdiskDevice
from .vamos_test_device import VamosTestDevice

vamos_devs = {
    "console.device": ConsoleDevice,
    "input.device": InputDevice,
    "timer.device": TimerDevice,
    "trackdisk.device": TrackdiskDevice,
    "vamostestdev.device": VamosTestDevice,
}
