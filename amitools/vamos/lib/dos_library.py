from amitools.vamos.libcore import LibImpl
from amitools.vamos.libstructs import (
    DosInfoStruct,
    DosLibraryStruct,
    RootNodeStruct,
)
from amitools.vamos.log import log_dos

from .dos import device_proc, helper, lock, record_lock, timer, var
from .dos.args import ArgsMixin
from .dos.assign import AssignMixin
from .dos.cli import CliMixin
from .dos.date import DateMixin
from .dos.device_proc import DeviceProcMixin
from .dos.dos_file_opener import DosFileOpener
from .dos.dos_list import DosList, DosListMixin
from .dos.dos_packet import DosPacketMixin
from .dos.file_io import FileIOMixin
from .dos.file_manager import FileManager
from .dos.helper import HelperMixin
from .dos.link import LinkMixin
from .dos.lock import LockMixin
from .dos.lock_manager import LockManager
from .dos.match_first_next import MatchFirstNextMixin
from .dos.notify import NotifyMixin
from .dos.path_part import PathPartMixin
from .dos.pattern_match import PatternMatchMixin
from .dos.record_lock import RecordLockMixin
from .dos.segments import SegmentsMixin
from .dos.stdio import StdioMixin
from .dos.timer import TimerMixin
from .dos.var import VarMixin
from .dos.volume import VolumeMixin
from .dos.bcpl import BcplGlobVec
from .dos.bcpl_runtime import BcplRuntime


class DosLibrary(
    ArgsMixin,
    AssignMixin,
    CliMixin,
    DateMixin,
    DeviceProcMixin,
    DosListMixin,
    DosPacketMixin,
    FileIOMixin,
    HelperMixin,
    LinkMixin,
    LockMixin,
    MatchFirstNextMixin,
    NotifyMixin,
    PathPartMixin,
    PatternMatchMixin,
    RecordLockMixin,
    SegmentsMixin,
    StdioMixin,
    TimerMixin,
    VarMixin,
    VolumeMixin,
    LibImpl,
):
    """dos.library: fd binding via the per-package ``*Mixin`` classes.

    Every fd method lives in the ``dos/`` sub-package that owns the logic
    (HANDLER.md step 22m); this class only wires them together and keeps the
    library lifecycle.
    """

    # variable types/flags live in dos/Var; the fd names are re-exported here
    LV_VAR = var.LV_VAR  # an variable
    LV_ALIAS = var.LV_ALIAS  # an alias
    LVF_IGNORE = var.LVF_IGNORE

    MAX_SHOW_DATA = helper.MAX_SHOW_DATA

    # dvp_Flags (see dos/dosextens.h) live in dos/DeviceProc
    DVPF_UNLOCK = device_proc.DVPF_UNLOCK
    DVPF_ASSIGN = device_proc.DVPF_ASSIGN

    def __init__(self):
        super().__init__()
        # these helpers keep state only in the Python process and may be
        # used before setup_lib() (e.g. by tests or a bare LibProxy)
        self.record_locks = record_lock.RecordLockManager(self)
        self.handler_mgr = None
        # BCPL Global Vector and trampolines; built in setup_lib()
        self.bcpl = None
        self.bcpl_runtime = None

    def get_struct_def(self):
        return DosLibraryStruct

    def setup_lib(self, ctx, base_addr):
        log_dos.info("setup dos.library")
        # init own state
        self.alloc = ctx.alloc
        self.path_mgr = ctx.path_mgr
        self.io_err = 0
        self.mem_allocs = {}
        self.seg_lists = {}
        self.matches = {}
        self.rdargs = {}
        self.dos_objs = {}
        self.exall_scans = {}
        self.dos_entries = {}
        self.errstrings = {}
        self.resident = []
        self.local_vars = {}
        self.global_vars = {}
        self.record_locks = record_lock.RecordLockManager(self)
        self.lib_struct = DosLibraryStruct(ctx.mem, base_addr)
        # build the BCPL system Global Vector and trampolines (AROS PatchDOS
        # does the same at dos.library init); publish them via the DOS base.
        # --no-globvec skips this for programs that never use BCPL.
        if getattr(ctx, "globvec", True):
            self.bcpl = BcplGlobVec(ctx.alloc, ctx.machine.get_traps(), ctx.cpu)
            gv_base = self.bcpl.setup(base_addr, ctx.machine.get_run_exit_addr())
            self.lib_struct.dl_GV.aptr = gv_base
            self.lib_struct.dl_A2.val = 0
            self.lib_struct.dl_A5.val = self.bcpl.jsr_addr
            self.lib_struct.dl_A6.val = self.bcpl.rts_addr
            # fill the GV with the BCPL runtime library and the BCPL entry
            # points of the DOS functions (AROS PatchDOS does the same)
            self.bcpl_runtime = BcplRuntime(ctx, self, self.bcpl)
            self.bcpl_runtime.setup()
        # setup RootNode
        self.root_struct = ctx.alloc.alloc_astruct(RootNodeStruct, label="RootNode")
        self.root_node = self.root_struct
        self.lib_struct.dl_Root.aptr = self.root_struct.addr
        # setup DosInfo
        self.dos_info = ctx.alloc.alloc_astruct(DosInfoStruct, label="DosInfo")
        self.dos_info_struct = self.dos_info
        self.root_node.rn_Info.aptr = self.dos_info.addr
        # file system handlers are built by the caller (main) and passed in
        # via the context; dos.library only consumes them
        self.handler_mgr = ctx.handler_mgr
        # setup dos list
        self.dos_list = DosList(
            self.path_mgr,
            self.path_mgr.assign_mgr,
            ctx.mem,
            ctx.alloc,
            handler_mgr=self.handler_mgr,
        )
        self.dos_list.build_list(ctx.path_mgr)
        self.update_dos_list_head()
        # create file manager
        self.file_mgr = FileManager(
            self.handler_mgr, ctx.exec_lib.port_mgr, ctx.alloc, ctx.mem
        )
        self.dos_list.add_host_devices()
        self.update_dos_list_head()
        # let the segment loader open files through DOS
        if ctx.seg_loader is not None:
            ctx.seg_loader.set_file_opener(DosFileOpener(self.file_mgr))
        # create lock manager
        self.lock_mgr = LockManager(
            ctx.path_mgr,
            self.dos_list,
            ctx.alloc,
            ctx.mem,
            handler_mgr=self.handler_mgr,
        )
        # the packet decoder resolves locks through the lock manager
        self.file_mgr.lock_mgr = self.lock_mgr
        # equip the DosList with all the locks
        self.dos_list.add_locks(self.lock_mgr)
        timer.setup_timer_request(self, ctx)
        # processes made by CreateNewProc(), by their scheduler task
        self.child_procs = {}
        self.port_mgr = ctx.exec_lib.port_mgr
        if ctx.scheduler is not None:
            ctx.scheduler.set_event_callback(self._child_proc_event)

    def finish_lib(self, ctx):
        lock.drop_all_exall_scans(self)
        timer.finish_timer_request(self, ctx)
        # free the child processes that still run
        for child in self.child_procs.values():
            child.free()
        self.child_procs = {}
        # finish file manager
        self.file_mgr.finish()
        # free dos list
        self.dos_list.free_list()
        # free resident nodes
        for res in self.resident:
            self._free_mem(res)
        # free shell variables
        while len(self.local_vars) > 0:
            var_node = list(self.local_vars.values())[0]
            var.delete_var_node(self, ctx, var_node)
        # free RootNode
        self.root_struct.free()
        # free DosInfo
        self.dos_info.free()
        # free the BCPL Global Vector and trampolines
        if self.bcpl is not None:
            self.bcpl.free()
            self.bcpl = None
