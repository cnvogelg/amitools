"""Registry of the device implementations vamos ships.

Mirrors :mod:`amitools.vamos.lib.LibList`: ``vamos_devs`` maps a device name to
its ``LibImpl`` subclass.  The library manager registers both maps, so the
device implementations (which live in this package) are registered alongside
the libraries (which live in ``lib``).
"""

from .ConsoleDevice import ConsoleDevice
from .InputDevice import InputDevice
from .TimerDevice import TimerDevice
from .TrackdiskDevice import TrackdiskDevice
from .VamosTestDevice import VamosTestDevice

vamos_devs = {
    "console.device": ConsoleDevice,
    "input.device": InputDevice,
    "timer.device": TimerDevice,
    "trackdisk.device": TrackdiskDevice,
    "vamostestdev.device": VamosTestDevice,
}
