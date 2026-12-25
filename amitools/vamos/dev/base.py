"""Generic device command dispatcher for vamos device implementations.

A :class:`DeviceImpl` is a :class:`~amitools.vamos.libcore.LibImpl` for an
AmigaOS device.  It supplies the ``BeginIO``/``AbortIO`` entry points, the
``io_Command`` -> handler dispatch, the per-open unit registry and the async
reply path, so a concrete device only declares its command table and implements
lowercase handler methods.

The module also holds the exec/io.h and exec/errors.h constants, the single
source of truth other devices import instead of redefining them.
"""

from amitools.vamos.astructs import AmigaStruct
from amitools.vamos.error import VamosInternalError
from amitools.vamos.libcore import LibImpl
from amitools.vamos.libstructs import (
    IORequestStruct,
    MsgPortStruct,
    NodeType,
    UnitStruct,
)
from amitools.vamos.libtypes import Message, MsgPort
from amitools.vamos.log import log_device


# --- exec/io.h -----------------------------------------------------------

CMD_INVALIDATE = 0
CMD_RESET = 1
CMD_READ = 2
CMD_WRITE = 3
CMD_UPDATE = 4
CMD_CLEAR = 5
CMD_STOP = 6
CMD_START = 7
CMD_FLUSH = 8
CMD_NONSTD = 9

# --- exec/io.h flags -----------------------------------------------------

IOF_QUICK = 0x01

# --- exec/errors.h -------------------------------------------------------

IOERR_OPENFAIL = -1
IOERR_ABORTED = -2
IOERR_NOCMD = -3
IOERR_BADLENGTH = -4
IOERR_BADADDRESS = -5
IOERR_UNITBUSY = -6
IOERR_SELFTEST = -7


# MsgPort field offsets used by the async reply path
_MSGPORT_SIGBIT_OFF = MsgPortStruct.sdef.find_field_def_by_name("mp_SigBit").offset
_MSGPORT_SIGTASK_OFF = MsgPortStruct.sdef.find_field_def_by_name("mp_SigTask").offset


def device_command(cmd):
    """decorator: bind an extra command number to a handler method

    The class-level ``commands`` table is the primary spelling; this decorator
    keeps a device-private command next to its method.
    """

    def decorator(func):
        func._device_command = cmd
        return func

    return decorator


class UnitState(object):
    """per-open unit state bound to a guest ``struct Unit``.

    A device may attach arbitrary attributes (its backend, a per-unit engine
    object, ...).  ``mem`` is the allocated ``UnitStruct`` and is freed by the
    default :meth:`DeviceImpl.close_unit`.
    """

    def __init__(self, unit, mem, flags=0):
        self.unit = unit
        self.mem = mem
        self.addr = mem.addr
        self.flags = flags

    def __repr__(self):
        return "<UnitState:unit=%d,addr=%08x>" % (self.unit, self.addr)


class DeviceImpl(LibImpl):
    """base class for vamos device implementations"""

    # typed IO struct BeginIO instantiates and hands to handlers
    io_struct = IORequestStruct
    # command -> handler method name; merged across the MRO (subclass wins)
    commands = {}
    # unknown command: IOERR_NOCMD (False) or silently succeed (True)
    acknowledge_unsupported_commands = False
    # synchronous devices leave IOF_QUICK set (default); async devices clear it
    quick_io = True
    # used for labels/logging; defaults to the class name
    device_name = None

    # commands every device answers unless it overrides the handler
    _default_commands = {
        CMD_INVALIDATE: "invalidate",
        CMD_RESET: "reset",
        CMD_UPDATE: "update",
        CMD_CLEAR: "clear",
        CMD_STOP: "stop",
        CMD_START: "start",
        CMD_FLUSH: "flush",
    }

    def __init__(self):
        super().__init__()
        self._cmd_map = self._build_cmd_map()
        self._units = {}  # guest Unit addr -> UnitState
        self._pending = []  # async IORequest addresses not yet replied

    def get_name(self):
        return self.device_name or type(self).__name__

    # --- command table ---

    def _build_cmd_map(self):
        """merge the default, per-class and decorated command mappings"""
        cmd_map = dict(self._default_commands)
        for cls in reversed(type(self).__mro__):
            table = cls.__dict__.get("commands")
            if table:
                cmd_map.update(table)
            for name, value in cls.__dict__.items():
                cmd = getattr(value, "_device_command", None)
                if cmd is not None:
                    cmd_map[cmd] = name
        return cmd_map

    def _cmd_name(self, cmd):
        """human readable name of a command for logging"""
        name = self._cmd_map.get(cmd)
        if name is not None:
            return name
        return "CMD_%d" % cmd

    # --- exec entry points ---

    def BeginIO(self, ctx, io_request):
        io = self.io_struct(ctx.mem, io_request)
        req = self.get_io_request(io)
        req.error.val = 0
        if self.quick_io:
            req.flags.val |= IOF_QUICK
        cmd = req.command.val
        method = self._cmd_map.get(cmd)
        if method is None:
            log_device.info("%s: unsupported command %d", self.get_name(), cmd)
            if not self.acknowledge_unsupported_commands:
                req.error.val = IOERR_NOCMD
            self._set_actual(req, 0)
            return 0
        log_device.debug("%s: %s", self.get_name(), method)
        self._apply_result(req, getattr(self, method)(ctx, io))
        return 0

    def AbortIO(self, ctx, io_request):
        # a NULL request is accepted (nothing to abort)
        if not io_request:
            return 0
        io = self.io_struct(ctx.mem, io_request)
        # a request the device queued (async) is aborted and replied
        if io_request in self._pending:
            self.complete_io(ctx, io, IOERR_ABORTED, 0)
            return 0
        req = self.get_io_request(io)
        req.error.val = IOERR_ABORTED
        self._set_actual(req, 0)
        req.flags.val |= IOF_QUICK
        return 0

    # --- IO struct helpers ---

    def get_io_request(self, io):
        """return the embedded IO request of the typed IO struct

        Devices whose ``io_struct`` is itself an IO request return it directly;
        for a struct whose request is nested (e.g. ``TimeRequestStruct.tr_node``)
        the first IO-request-like field is used, or the device overrides this.
        """
        if self._is_io_request(io):
            return io
        for field in io.sfields.get_fields():
            if self._is_io_request(field):
                return field
        raise VamosInternalError(
            "%s: no IO request in %s" % (self.get_name(), type(io).__name__)
        )

    @staticmethod
    def _is_io_request(obj):
        return isinstance(obj, AmigaStruct) and obj.get("command") is not None

    def _apply_result(self, req, result):
        """write a handler's ``(error, actual)`` result back into the request"""
        if result is None:
            return
        if isinstance(result, tuple):
            error, actual = result
        else:
            error, actual = result, None
        req.error.val = 0 if error is None else error
        if actual is not None:
            self._set_actual(req, actual)

    @staticmethod
    def _set_actual(req, value):
        """set io_Actual when the request carries that field"""
        actual = req.get("actual")
        if actual is not None:
            actual.val = value

    # --- open/close + unit registry ---

    def open_dev(self, ctx, io_request, unit, flags):
        state = self.open_unit(ctx, unit, flags)
        if state is None:
            return IOERR_OPENFAIL
        IORequestStruct(ctx.mem, io_request).unit.aptr = state.addr
        return 0

    def open_unit(self, ctx, unit, flags):
        """default: one ``UnitStruct`` per open, keyed by its guest address"""
        mem = ctx.alloc.alloc_astruct(UnitStruct, label=self.get_name() + " unit")
        state = UnitState(unit, mem, flags)
        self._units[state.addr] = state
        return state

    def close_dev(self, ctx, io_request):
        io = IORequestStruct(ctx.mem, io_request)
        state = self._units.pop(io.unit.aptr, None)
        if state is not None:
            self.close_unit(ctx, state)
            io.unit.aptr = 0

    def close_unit(self, ctx, state):
        if state.mem is not None:
            state.mem.free()

    def unit_of(self, io):
        """the unit state bound to this IORequest (None if unbound)"""
        req = self.get_io_request(io)
        return self._units.get(req.unit.aptr)

    def finish_lib(self, ctx):
        for state in list(self._units.values()):
            self.close_unit(ctx, state)
        self._units.clear()
        self._pending.clear()

    # --- default common commands ---

    def invalidate(self, ctx, io):
        return 0, 0

    def reset(self, ctx, io):
        return 0, 0

    def update(self, ctx, io):
        return 0, 0

    def clear(self, ctx, io):
        return 0, 0

    def stop(self, ctx, io):
        return 0, 0

    def start(self, ctx, io):
        return 0, 0

    def flush(self, ctx, io):
        return 0, 0

    # --- async helpers ---

    def queue_io(self, io):
        """hold an async request back: clear IOF_QUICK and remember it"""
        req = self.get_io_request(io)
        req.flags.val &= ~IOF_QUICK
        if req.addr not in self._pending:
            self._pending.append(req.addr)

    def complete_io(self, ctx, io, error=0, actual=0):
        """finish a queued request: fill it in and reply to its port"""
        req = self.get_io_request(io)
        req.error.val = error
        self._set_actual(req, actual)
        req.flags.val |= IOF_QUICK
        if req.addr in self._pending:
            self._pending.remove(req.addr)
        self.reply_io(ctx, req)

    def reply_io(self, ctx, io):
        """PutMsg to io_Message.mn_ReplyPort and signal it (exec semantics)"""
        req = self.get_io_request(io)
        reply_port = req.message.reply_port.aptr
        if not reply_port:
            return
        exec_impl = self._get_exec_impl(ctx)
        if exec_impl is None:
            log_device.warning(
                "%s: no exec to reply to port %08x", self.get_name(), reply_port
            )
            return
        if not exec_impl.port_mgr.has_port(reply_port):
            exec_impl.port_mgr.register_port(reply_port)
        exec_impl.put_msg(
            MsgPort(ctx.mem, reply_port),
            Message(ctx.mem, req.addr),
            msg_type=NodeType.NT_REPLYMSG,
        )

    def _get_exec_impl(self, ctx):
        """the exec.library impl, from the context or looked up lazily"""
        exec_impl = getattr(ctx, "exec_lib", None)
        if exec_impl is not None:
            return exec_impl
        proxies = getattr(ctx, "proxies", None)
        lib_mgr = getattr(proxies, "lib_mgr", None) if proxies is not None else None
        if lib_mgr is None:
            return None
        vlib = lib_mgr.get_vlib_by_name("exec.library")
        return vlib.get_impl() if vlib is not None else None
