"""the reusable core of ``main()``.

``VamosRuntime`` owns one machine, its handlers and its libraries.  ``main()``
builds it, runs one session and tears it down; a front-end that serves several
sessions on one machine (the server) builds it once and drives each session
through ``run_session()``.
"""

import sys
import select

from .cmdcore import CommandManager
from .cmdcore.resident import ResidentCommands, register_commands
from .machine import Machine, MemoryMap, Runtime
from .log import log_main
from .path import VamosPathManager, SysPathResolver, VolumeController, AssignController
from .handler import build_handler_manager
from .console import BackendError, ConsoleUnitConfig, make_console_break_handler
from .console.geometry import ConsoleGeometry, ReplyQueue
from .trace import TraceManager
from .libmgr import SetupLibManager
from .schedule import Scheduler
from .profiler import MainProfiler
from .mode import ModeContext, ProcArgs
from .mode.base import run_task_list
from .disk import DiskSession, DiskController
from .path.spec import Spec
from .dev.serial_device import SerialDevice
from .dev.serial import BackendError as SerialBackendError
from .dev.serial import build_backends

RET_CODE_CONFIG_ERROR = 1000


def _lookup_exec_impl(ctx):
    """the exec.library impl for a context, or None if exec is not open yet.

    Used to publish ``ctx.exec_lib``/``ctx.port_mgr`` on device contexts; the
    library manager reaches exec through the proxy manager already attached to
    every context.
    """
    proxies = getattr(ctx, "proxies", None)
    lib_mgr = getattr(proxies, "lib_mgr", None) if proxies is not None else None
    if lib_mgr is None:
        return None
    vlib = lib_mgr.get_vlib_by_name("exec.library")
    return vlib.get_impl() if vlib is not None else None


def _parse_cdrom_spec(value, index):
    """split a ``--cdrom IMAGE[?opts]`` value into ``(name, path, cfg)``

    The option list reuses the volume-spec syntax. ``?name=CDx`` overrides the
    auto name (``CD0``, ``CD1``, ...); every other key is passed to the cdrom
    handler (``backend=``, ``img=``).
    """
    text = str(value)
    pos = text.find("?")
    if pos < 0:
        path, cfg = text, {}
    else:
        path, cfg = text[:pos], Spec._parse_cfg(text[pos + 1 :])
    if not path:
        raise ValueError("no image path in --cdrom spec")
    name = cfg.pop("name", None)
    if not name:
        name = "CD%d" % index
    return name, path, cfg


def _console_fileno():
    """the host fd the console reads from, or None when there is none.

    The console backend owns ``sys.stdin.buffer`` (see ``handler/console.py``),
    so this is the same fd the unit would query for the window size.
    """
    try:
        return sys.stdin.buffer.fileno()
    except (AttributeError, OSError, ValueError):
        return None


class _DiskDosSetupError(RuntimeError):
    """the ``--disk`` partitions could not be published in the DOS list"""


def wire_handler_transports(slm, handler_mgr, machine, scheduler, disk_session=None):
    """connect the handler transports to the lib manager lifecycle

    The handler transports need the live machine (exec/dos), so they cannot be
    attached when the handlers are bound. This registers the attach and detach
    steps as ``post_setup``/``pre_shutdown`` callbacks on ``slm``, which keeps
    the lib manager itself unaware of handlers.
    """
    if handler_mgr is None:
        return

    def attach(lib_mgr):
        exec_impl = lib_mgr.exec_impl
        port_list = exec_impl.exec_lib.port_list
        handler_mgr.attach_packet_transport(
            lib_mgr.alloc,
            exec_impl.port_mgr,
            exec_impl.mem,
            find_port=lambda name: port_list.find_name(name, promote=True),
        )
        handler_mgr.attach_native_transport(
            machine,
            lib_mgr.alloc,
            scheduler,
            lib_mgr.seg_loader,
            exec_impl,
            lib_mgr.dos_impl,
            disk_session=disk_session,
        )

    def detach(lib_mgr):
        handler_mgr.stop_native_transport()

    slm.add_post_setup_callback(attach)
    slm.add_pre_shutdown_callback(detach)


class VamosRuntime:
    """one machine + handlers + libs; the reusable core of ``main()``.

    ``setup()`` builds everything up to (and including) the open base
    libraries; ``run_session()`` schedules a DOS process task list on the
    shared scheduler; ``teardown()`` unwinds it all.  A front-end that runs
    several sessions on one machine (the server) drives these directly instead
    of going through ``main()``'s single run.
    """

    def __init__(self, mp, *, console_backend_factory=None):
        self.mp = mp
        # how the built-in default CONSOLE: builds its host backend: None uses
        # the host's stdin/stdout; a server injects a factory returning a null
        # backend, so the default console never touches the host tty and each
        # session's own console is created separately (see
        # ``create_console_instance``)
        self.console_backend_factory = console_backend_factory
        # the shared console configuration (built in setup()); reused by the
        # per-session console instances
        self.console_config = None
        # filled by setup()
        self.disk_session = None
        self.serial_device = None
        self.main_profiler = None
        self.machine = None
        self.mem_map = None
        self.path_mgr = None
        self.handler_mgr = None
        self.slm = None
        self.scheduler = None
        self.default_runtime = None
        self.proc_args = None
        self.proc_cfg = None
        self.mode_ctx = None
        # partial-setup tracking for teardown()
        self._cleanup_active = False
        self._slm_is_setup = False
        self._base_libs_are_open = False
        self._profiler_is_setup = False
        self._cleanup_errors = []
        self._execution_error = None

    def setup(self):
        """build machine, paths, handlers and libraries.

        Returns ``True`` on success.  On failure the partial setup is unwound
        by ``teardown()`` (which ``main()`` calls from its ``finally``).
        """
        mp = self.mp

        # A disk session is a separate resource from host-directory volumes.
        # It stays empty unless at least one --disk option was supplied.
        try:
            self.disk_session = DiskSession.from_config(mp.get_disk_dict())
        except ValueError as exc:
            log_main.error("disk setup failed: %s", exc)
            return False

        # setup main profiler
        self.main_profiler = MainProfiler()
        prof_cfg = mp.get_profile_dict().profile
        self.main_profiler.parse_config(prof_cfg)

        # setup machine
        machine_cfg = mp.get_machine_dict().machine
        use_labels = mp.get_trace_dict().trace.labels
        self.machine = Machine.from_cfg(machine_cfg, use_labels)
        if not self.machine:
            return False

        self.mem_map = MemoryMap(self.machine)

        # from here on teardown() unwinds whatever was built
        self._cleanup_active = True
        try:
            # setup memory map
            mem_map_cfg = mp.get_machine_dict().memmap
            if not self.mem_map.parse_config(mem_map_cfg):
                log_main.error("memory map setup failed!")
                return False

            # setup trace manager
            trace_mgr_cfg = mp.get_trace_dict().trace
            trace_mgr = TraceManager(self.machine)
            if not trace_mgr.parse_config(trace_mgr_cfg):
                log_main.error("tracing setup failed!")
                return False

            # setup path manager
            self.path_mgr = VamosPathManager()
            if not self.path_mgr.parse_config(mp.get_path_dict()):
                log_main.error("path config failed!")
                return False
            # mount the configured CD-ROM images as read-only volumes (a
            # CD-ROM has no 68k handler binary; the built-in reader serves it)
            if not self._add_cdrom_volumes(mp.get_disk_dict()):
                return False
            if not self.path_mgr.setup():
                log_main.error("path setup failed!")
                return False

            # setup scheduler (before the handlers: the console delivers a
            # break key to the process that is reading the console)
            schedule_cfg = mp.get_schedule_dict().schedule
            self.scheduler = Scheduler.from_cfg(self.machine, schedule_cfg)

            # one shared console configuration drives both the CONSOLE: handler
            # and console.device, so they resolve the same backend and honour
            # the same buffer-mode, break-signal, raw-door and palette settings
            console_cfg = mp.get_console_dict().console
            console_config = ConsoleUnitConfig.from_console_cfg(console_cfg)
            self.console_config = console_config
            console_break = make_console_break_handler(self.scheduler)
            # one window geometry and one report queue shared by the CONSOLE:
            # handler and console.device, so a window-status request made
            # through either face is answered on the same read stream and both
            # follow a host resize (the SIGWINCH install is reference-counted
            # on the geometry, so the handler is only removed when both
            # released it)
            console_geometry = ConsoleGeometry(_console_fileno())
            console_reply = ReplyQueue()

            # build file system handlers for the configured volumes
            try:
                self.handler_mgr = build_handler_manager(
                    self.path_mgr,
                    console_config=console_config,
                    break_handler=console_break,
                    console_geometry=console_geometry,
                    console_reply=console_reply,
                    console_backend_factory=self.console_backend_factory,
                )
            except BackendError as exc:
                log_main.error("console setup failed: %s", exc)
                return False

            # a default runtime for m68k code execution after scheduling
            self.default_runtime = Runtime(self.machine, self.machine.scratch_end)

            # setup default runner
            def runner(code, name=None):
                task = self.scheduler.get_cur_task()
                if task:
                    return task.sub_run(code, name=name)
                else:
                    return self.default_runtime.run(code, name=name)

            # setup lib mgr
            lib_cfg = mp.get_libs_dict()
            try:
                self.disk_session.open()
            except (IOError, OSError, ValueError) as exc:
                log_main.error("disk setup failed: %s", exc)
                return False
            from .cfg.display import parse_display_scale
            from .display import DisplayConfig, create_display

            try:
                display_scale = parse_display_scale(mp.get_display_dict().display.scale)
            except ValueError as exc:
                log_main.error("display setup failed: %s", exc)
                return False
            # the host display and the shared console configuration are handed
            # to the lib contexts through the context-setup hook, so the lib
            # manager stays unaware of which extras a context receives
            display = create_display(
                mp.get_display_dict().display.backend,
                mp.get_display_dict().display.output,
            )
            display_config = DisplayConfig(
                display,
                display_scale,
                mp.get_display_dict().display.aspect,
            )
            # only the libraries that actually present to the host display
            # receive the display configuration; others fall back to the
            # default display
            display_libs = ("graphics.library", "intuition.library", "asl.library")
            # the shared console objects are only read by console.device; the
            # CONSOLE: handler gets them directly from build_handler_manager, so
            # they are published on that one context instead of every context
            console_libs = ("console.device",)

            def ctx_setup(name, ctx):
                ctx.scheduler = self.scheduler
                if name in console_libs:
                    ctx.console = console_config
                    ctx.console_geometry = console_geometry
                    ctx.console_reply = console_reply
                if name in display_libs:
                    ctx.display = display_config
                if name.endswith(".device"):
                    # exec is open by the time a device context is built; give
                    # the device its port manager so DeviceImpl can reply to
                    # asynchronous IORequests
                    exec_impl = _lookup_exec_impl(ctx)
                    if exec_impl is not None:
                        ctx.exec_lib = exec_impl
                        ctx.port_mgr = exec_impl.port_mgr

            slm = SetupLibManager(
                self.machine,
                self.mem_map,
                runner,
                self.scheduler,
                self.path_mgr,
                main_profiler=self.main_profiler,
                handler_mgr=self.handler_mgr,
                globvec=mp.get_dos_dict().dos.globvec,
                ctx_setup=ctx_setup,
            )
            if not slm.parse_config(lib_cfg):
                log_main.error("lib manager setup failed!")
                return False
            # native handlers resolve their block device through the disk
            # session
            slm.disk_session = self.disk_session
            slm.setup()
            self.slm = slm
            self._slm_is_setup = True

            # serial.device units (--serial): build and open the host backends
            # here, so a malformed spec or an unbindable transport fails setup
            # before any user code runs.  The device is registered only when at
            # least one unit is configured; without --serial it is absent.
            serial_units = mp.get_serial_dict().get("units")
            if serial_units:
                try:
                    backends = build_backends(serial_units)
                    self.serial_device = SerialDevice(backends)
                except (SerialBackendError, OSError) as exc:
                    log_main.error("serial setup failed: %s", exc)
                    return False
                slm.lib_mgr.add_impl_cls("serial.device", lambda: self.serial_device)
                # drive the async read path from a scheduler idle callback:
                # while a task waits for serial input the callback waits
                # (bounded) on the host descriptors, drains the backends and
                # completes any held read
                self._serial_idle_cb = self._poll_serial
                self.scheduler.add_idle_callback(self._serial_idle_cb)

            # one command manager per run: the segment loader uses it to build a
            # stub for a Python command, so both proc mode (a directly loaded
            # ``*.py``) and shell mode (RunCommand/LoadSeg) resolve commands
            # through the same registry, traps and module cache
            # the runtime mount/assign controllers drive the live path, handler
            # and DOS layers; dos_impl only exists once the base libs are open,
            # so it is resolved lazily
            mount_ctrl = VolumeController(
                self.path_mgr,
                self.handler_mgr,
                get_dos_impl=lambda: getattr(self.slm, "dos_impl", None),
                get_dos_ctx=lambda: self.slm.dos_ctx,
            )
            assign_ctrl = AssignController(
                self.path_mgr,
                self.handler_mgr,
                get_dos_impl=lambda: getattr(self.slm, "dos_impl", None),
                get_dos_ctx=lambda: self.slm.dos_ctx,
            )
            # the runtime floppy controller drives the trackdisk.device units
            disk_ctrl = DiskController(
                self.disk_session,
                get_dos_impl=lambda: getattr(self.slm, "dos_impl", None),
            )
            cmd_mgr = CommandManager(
                self.machine,
                self.slm.alloc,
                runner,
                proxies=self.slm.get_lib_proxy_mgr(),
                mount=mount_ctrl,
                assign=assign_ctrl,
                disk=disk_ctrl,
            )
            self.slm.seg_loader.set_command_manager(cmd_mgr)

            # publish --resident-dir commands in the DOS resident list once the
            # base libraries are open; the shell resolves them via FindSegment
            cmd_cfg = mp.get_command_dict().command
            resident = ResidentCommands(cmd_mgr)

            def register_resident_commands(lib_mgr):
                resident.setup(lib_mgr.dos_impl, lib_mgr.dos_ctx)
                register_commands(resident, cmd_cfg)

            self.slm.add_post_setup_callback(register_resident_commands)
            # unlink the resident nodes before cmd_mgr frees the stub seglists
            # and before DosLibrary.finish_lib walks the resident list
            self.slm.add_pre_shutdown_callback(lambda lib_mgr: resident.shutdown())
            # free the command stubs and traps while exec/dos are still alive
            self.slm.add_pre_shutdown_callback(lambda lib_mgr: cmd_mgr.shutdown())

            # scsi.device is always installed (unless disabled with
            # --no-scsi-device) so a runtime `vamos attach` reaches it from a
            # cold start; trackdisk.device is always the real device (its units
            # exist, empty), required for a runtime `vamos insert` to reach a
            # unit that had no --floppy at startup.
            self.disk_session.install_devices(self.slm)
            if self.disk_session.has_units():
                # publish the RDB partitions before the native handler
                # transports start, so a native volume whose mount name matches
                # its partition adopts that node instead of creating a
                # duplicate (HANDLER.md 24c)
                def install_disk_dos(lib_mgr):
                    try:
                        self.disk_session.install_dos(lib_mgr.dos_impl)
                    except (RuntimeError, ValueError) as exc:
                        raise _DiskDosSetupError(str(exc)) from exc

                self.slm.add_post_setup_callback(install_disk_dos)
            # connect the handler transports to the lib manager lifecycle
            wire_handler_transports(
                self.slm,
                self.handler_mgr,
                self.machine,
                self.scheduler,
                self.disk_session,
            )

            # setup profiler
            self.main_profiler.setup()
            self._profiler_is_setup = True

            # open base libs (this runs the disk DOS install, then the handlers)
            try:
                self.slm.open_base_libs()
            except _DiskDosSetupError as exc:
                log_main.error("DOS disk setup failed: %s", exc)
                return False
            self._base_libs_are_open = True

            # prepare mode context
            self.proc_cfg = mp.get_proc_dict().process
            exec_ctx = self.slm.exec_ctx
            dos_ctx = self.slm.dos_ctx
            sys_path = SysPathResolver(self.path_mgr)
            self.proc_args = ProcArgs(sys_path.file_system, sys_path.from_sys_path)
            self.mode_ctx = ModeContext(
                self.proc_cfg,
                exec_ctx,
                dos_ctx,
                self.scheduler,
                self.default_runtime,
                self.proc_args,
            )
            return True
        except BaseException as exc:
            self._execution_error = exc
            raise

    def run_session(self, task_list):
        """run the given DOS process task(s) on the shared scheduler.

        Blocks until every task has terminated and returns their exit codes
        (one per task).
        """
        return run_task_list(self.scheduler, task_list)

    # ----- CD-ROM volumes -----

    def _add_cdrom_volumes(self, disk_cfg):
        """mount every ``--cdrom`` image as a read-only volume

        A CD-ROM is exposed through the ``cdrom`` handler (the built-in
        ISO9660 reader), so no 68k handler binary is needed. Called before
        ``path_mgr.setup()`` so the volumes are part of the normal setup.
        """
        cdroms = (disk_cfg or {}).get("cdroms") or []
        if not cdroms:
            return True
        vol_mgr = self.path_mgr.get_vol_mgr()
        for index, value in enumerate(cdroms):
            try:
                name, path, opts = _parse_cdrom_spec(value, index)
            except ValueError as exc:
                log_main.error("invalid --cdrom spec %r: %s", value, exc)
                return False
            cfg = {"handler": "cdrom"}
            cfg.update(opts)
            spec = Spec(name, [path], cfg)
            if not vol_mgr.add_volume(spec):
                log_main.error("can't add cdrom volume: %r", value)
                return False
        return True

    # ----- per-session consoles -----

    def _file_mgr(self):
        """the live FileManager (or None before the base libs are open)"""
        dos_impl = getattr(self.slm, "dos_impl", None)
        return getattr(dos_impl, "file_mgr", None)

    def create_console_instance(self, backend, owner=None):
        """create a per-session console instance over an injected backend.

        ``backend`` is the session's :class:`~amitools.vamos.console.backend.
        HostBackend` (e.g. a :class:`~amitools.vamos.remote.server.console.
        RemoteBackend` over the session's socket). The instance gets its own
        packet port and is *not* made the ``CONSOLE:`` default, so name-based
        dispatch is unchanged. Give it to the session's process as its
        ``console_instance`` and release it with :meth:`free_console_instance`
        when the session ends.
        """
        cfg = {
            "console_config": self.console_config,
            "break_handler": self.deliver_break,
            "backend_factory": lambda _cfg, backend=backend: backend,
        }
        instance = self.handler_mgr.create_device_instance(
            "console", cfg, kind="device-open", owner=owner
        )
        file_mgr = self._file_mgr()
        if file_mgr is not None:
            self.handler_mgr.bind_instance_dispatcher(
                instance, file_mgr.port_mgr, file_mgr.mem, file_mgr._make_decoder
            )
        return instance

    def free_console_instance(self, instance):
        """release a per-session console instance and its open handles"""
        file_mgr = self._file_mgr()
        if file_mgr is not None:
            file_mgr.close_console_handles(instance)
        self.handler_mgr.free_instance(instance)

    def deliver_break(self, signals):
        """deliver a console break signal to the process reading the console.

        The console handler and a remote console stream both route the
        Ctrl+C/D/E/F break keys here.
        """
        task = self.scheduler.get_running_task()
        if task is not None:
            task.set_signal(signals, signals)

    def note_execution_error(self, exc):
        """remember an exception so teardown() does not mask it with a
        cleanup failure."""
        self._execution_error = exc

    def _poll_serial(self):
        """scheduler idle callback: service the serial.device backends.

        While a task waits for serial input, wait (bounded) on the host
        descriptors, drain the backends and complete any held read.  Returns
        whether a unit is still open, i.e. whether the device is a live event
        source for the scheduler.
        """
        device = self.serial_device
        if device is None or not device.has_open_units():
            return False
        fds = device.backend_fds()
        if fds:
            try:
                select.select(fds, [], [], 0.05)
            except (OSError, ValueError):
                pass
        device.poll()
        return device.has_open_units()

    def _cleanup_step(self, name, func):
        try:
            func()
        except Exception as exc:
            self._cleanup_errors.append(exc)
            log_main.error("%s shutdown failed: %s", name, exc)

    def teardown(self):
        """unwind everything setup() built.

        Keep an execution exception as the primary failure, while still
        attempting every shutdown step and reporting cleanup failures.
        """
        if not self._cleanup_active:
            return
        # Remove disk nodes before dos.library frees its maintained list.
        if self._base_libs_are_open:
            # stop the native handlers first: an adopted --disk node is owned
            # by the DiskSession and must not be freed under a running handler
            if self.handler_mgr is not None:
                self._cleanup_step(
                    "native handlers", self.handler_mgr.stop_native_transport
                )
            self._cleanup_step(
                "DOS disk",
                lambda: self.disk_session.release_dos(self.slm.dos_impl),
            )
            self._cleanup_step("base library", self.slm.close_base_libs)
        if self._profiler_is_setup:
            self._cleanup_step("profiler", self.main_profiler.shutdown)
        if self._slm_is_setup:
            self._cleanup_step("library manager", self.slm.cleanup)
        if self.serial_device is not None:
            if self.scheduler is not None:
                self._cleanup_step(
                    "serial idle",
                    lambda: self.scheduler.remove_idle_callback(self._serial_idle_cb),
                )
            self._cleanup_step("serial", self.serial_device.close_backends)
        self._cleanup_step("disk", self.disk_session.close)
        if self.handler_mgr is not None:
            self._cleanup_step("handler manager", self.handler_mgr.shutdown)
        if self.path_mgr is not None:
            self._cleanup_step("path manager", self.path_mgr.shutdown)
        self._cleanup_step("memory map", self.mem_map.cleanup)
        self._cleanup_step("machine", self.machine.cleanup)
        if self._cleanup_errors and self._execution_error is None:
            raise self._cleanup_errors[0]
