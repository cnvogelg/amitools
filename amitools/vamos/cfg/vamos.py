from . import (
    ConsoleParser,
    DiskParser,
    DisplayParser,
    DosParser,
    LibsParser,
    LogParser,
    MachineParser,
    PathParser,
    ProcessParser,
    ProfileParser,
    ScheduleParser,
    TraceParser,
)
from .command import CommandParser
from ..cfgcore import MainParser


class VamosMainParser(MainParser):
    def __init__(self, debug=None, *args, **kwargs):
        MainParser.__init__(self, debug, *args, **kwargs)
        # log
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
        # proc
        self.proc = ProcessParser("vamos")
        self.add_parser(self.proc)
        # profile
        self.profile = ProfileParser()
        self.add_parser(self.profile)
        # schedule
        self.schedule = ScheduleParser()
        self.add_parser(self.schedule)
        self.display = DisplayParser()
        self.add_parser(self.display)
        # console
        self.console = ConsoleParser()
        self.add_parser(self.console)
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

    def get_command_dict(self):
        return self.command.get_cfg_dict()
