"""the machine/runtime configuration shared by the ``vamos`` front-ends.

``VamosRuntimeParser`` collects every section that describes the emulated
machine and the libraries running on it: logging, path, disk, libs, dos,
trace, machine, process, profile, schedule, display, console and the python
commands.  Both ``vamos`` (which runs one session) and ``vamosd`` (which serves
many) build on it and only add their own tool section.

The ``process`` section is the one place where the runtime and the tool mix:
the machine always needs the process defaults (``shell_bin``, ``stack``,
``vars``, ...), but only ``vamos`` picks a *run mode* from the command line
(``-x``/``-X``/``-M``/``-R`` and the command itself).  ``mode_args`` keeps
those mode-selection arguments out of a server parser.
"""

from ..cfgcore import MainParser
from .command import CommandParser
from .console import ConsoleParser
from .disk import DiskParser
from .display import DisplayParser
from .dos import DosParser
from .libs import LibsParser
from .log import LogParser
from .machine import MachineParser
from .path import PathParser
from .proc import ProcessParser
from .profile import ProfileParser
from .schedule import ScheduleParser
from .serial import SerialParser
from .trace import TraceParser


class VamosRuntimeParser(MainParser):
    """the machine/runtime sections shared by the ``vamos`` front-ends.

    ``mode_args`` (default ``False``) decides whether the process section
    also exposes the ``vamos`` mode-selection arguments; ``VamosMainParser``
    turns them on, a server parser leaves them off.
    """

    def __init__(self, debug=None, *args, mode_args=False, **kwargs):
        MainParser.__init__(self, debug, *args, **kwargs)
        self.mode_args = mode_args
        self._setup_parsers()

    def _setup_parsers(self):
        # logging
        self.log = LogParser("vamos")
        self.add_parser(self.log)
        # path
        self.path = PathParser()
        self.add_parser(self.path)
        # disks
        self.disk = DiskParser()
        self.add_parser(self.disk)
        # libs
        self.libs = LibsParser()
        self.add_parser(self.libs)
        # dos.library
        self.dos = DosParser()
        self.add_parser(self.dos)
        # trace
        self.trace = TraceParser("vamos")
        self.add_parser(self.trace)
        # machine
        self.machine = MachineParser("vamos")
        self.add_parser(self.machine)
        # proc (the mode-selection args only when mode_args is set)
        self.proc = ProcessParser("vamos", mode_args=self.mode_args)
        self.add_parser(self.proc)
        # profile
        self.profile = ProfileParser()
        self.add_parser(self.profile)
        # schedule
        self.schedule = ScheduleParser()
        self.add_parser(self.schedule)
        # display
        self.display = DisplayParser()
        self.add_parser(self.display)
        # console
        self.console = ConsoleParser()
        self.add_parser(self.console)
        # serial.device
        self.serial = SerialParser()
        self.add_parser(self.serial)
        # python commands
        self.command = CommandParser()
        self.add_parser(self.command)

    def get_log_dict(self):
        return self.log.get_cfg_dict()

    def get_path_dict(self):
        return self.path.get_cfg_dict()

    def get_disk_dict(self):
        return self.disk.get_cfg_dict()

    def get_libs_dict(self):
        return self.libs.get_cfg_dict()

    def get_dos_dict(self):
        return self.dos.get_cfg_dict()

    def get_trace_dict(self):
        return self.trace.get_cfg_dict()

    def get_machine_dict(self):
        return self.machine.get_cfg_dict()

    def get_proc_dict(self):
        return self.proc.get_cfg_dict()

    def get_profile_dict(self):
        return self.profile.get_cfg_dict()

    def get_schedule_dict(self):
        return self.schedule.get_cfg_dict()

    def get_display_dict(self):
        return self.display.get_cfg_dict()

    def get_console_dict(self):
        return self.console.get_cfg_dict()

    def get_serial_dict(self):
        return self.serial.get_cfg_dict()

    def get_command_dict(self):
        return self.command.get_cfg_dict()
