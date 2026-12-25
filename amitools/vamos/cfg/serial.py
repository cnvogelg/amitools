"""The ``serial`` config section: the ``--serial`` option and the unit list.

Each ``--serial`` occurrence configures one ``serial.device`` unit; the unit
number is the occurrence's position (0-based) unless the spec overrides it with
``?unit=N``.  The same list can be given in a config file as ``[serial] units``.
"""

from ..cfgcore import Argument, Parser, ValueList


class SerialParser(Parser):
    def __init__(self):
        def_cfg = {
            "units": ValueList(str, allow_split=False),
        }
        arg_cfg = {
            "units": Argument(
                "--serial",
                action="append",
                help="add a serial.device unit: loopback | stdio | uds:PATH |"
                " tcp:[HOST:]PORT | serial:PORT (repeatable; the unit number"
                " is the position in the list)",
            ),
        }
        Parser.__init__(
            self,
            "serial",
            def_cfg,
            arg_cfg,
            "serial",
            "configure serial.device units",
        )
