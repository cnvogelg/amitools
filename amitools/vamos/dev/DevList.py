"""Registry of the device implementations vamos ships.

Mirrors :mod:`amitools.vamos.lib.LibList`: ``vamos_devs`` maps a device name to
its ``LibImpl`` subclass.  The library manager registers both maps, so devices
can move into the ``dev`` package step by step; the ones not moved yet are
imported from ``lib`` here.
"""

from amitools.vamos.lib.ConsoleDevice import ConsoleDevice
from amitools.vamos.lib.TrackdiskDevice import TrackdiskDevice

from .InputDevice import InputDevice
from .TimerDevice import TimerDevice
from .VamosTestDevice import VamosTestDevice

vamos_devs = {
    "console.device": ConsoleDevice,
    "input.device": InputDevice,
    "timer.device": TimerDevice,
    "trackdisk.device": TrackdiskDevice,
    "vamostestdev.device": VamosTestDevice,
}
