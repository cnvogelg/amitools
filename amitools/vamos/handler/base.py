"""Handler API: the boundary between dos.library and a file system.

A *handler* maps the AmigaDOS packets used to talk to a real file system
handler onto Python methods. The DOS layer only sees the opaque handle and
result types defined here; it never touches host paths.

Errors are raised as :class:`HandlerError` carrying a DOS-compatible error
code so the DOS layer can map them to ``IoErr``. A future ``PacketHandler``
can turn these back into real DOS packets.
"""

from amitools.util import SlotArray
from amitools.vamos.console.modes import (
    SCREEN_MODE_COOKED,  # noqa: F401  (re-exported for handler users)
    SCREEN_MODE_MEDIUM,  # noqa: F401
    SCREEN_MODE_RAW,  # noqa: F401
)
from amitools.vamos.lib.dos.action import DosAction

# --- DOS-compatible error codes -------------------------------------------
# The values match AmigaDOS so a future PacketHandler can map them directly
# to dp_Res2 without importing dos.library code.

ERROR_NO_FREE_STORE = 103
ERROR_BAD_NUMBER = 115
ERROR_LINE_TOO_LONG = 120
ERROR_OBJECT_IN_USE = 202
ERROR_OBJECT_EXISTS = 203
ERROR_OBJECT_NOT_FOUND = 205
ERROR_ACTION_NOT_KNOWN = 209
ERROR_INVALID_COMPONENT_NAME = 210
ERROR_INVALID_LOCK = 211
ERROR_OBJECT_WRONG_TYPE = 212
ERROR_RENAME_ACROSS_DEVICES = 215
ERROR_DIRECTORY_NOT_EMPTY = 216
ERROR_TOO_MANY_LEVELS = 217
ERROR_SEEK_ERROR = 219
ERROR_DISK_FULL = 221
ERROR_DELETE_PROTECTED = 222
ERROR_WRITE_PROTECTED = 223
ERROR_READ_PROTECTED = 224
ERROR_NO_MORE_ENTRIES = 232
ERROR_IS_SOFT_LINK = 233
ERROR_NOT_IMPLEMENTED = 236
ERROR_RECORD_NOT_LOCKED = 240
ERROR_LOCK_COLLISION = 241
ERROR_LOCK_TIMEOUT = 242

# --- AmigaDOS open modes ---------------------------------------------------

MODE_OLDFILE = 1005
MODE_NEWFILE = 1006
MODE_READWRITE = 1004

# --- AmigaDOS console modes (SetMode() / ACTION_SCREEN_MODE dp_Arg1) --------
# The constants live with the rest of the console machinery in
# :mod:`amitools.vamos.console.modes`; they are re-exported here so the handler
# API keeps a single import point (``handler -> console``).

# --- AmigaDOS record lock modes (dos/record.h) -----------------------------

REC_EXCLUSIVE = 0
REC_EXCLUSIVE_IMMED = 1
REC_SHARED = 2
REC_SHARED_IMMED = 3


class HandlerError(Exception):
    """Raised by a handler when an action fails.

    ``code`` is a DOS-compatible error code (see the constants above).
    """

    def __init__(self, code, msg=None):
        self.code = code
        self.msg = msg
        super().__init__(msg if msg is not None else "handler error %d" % code)

    def __str__(self):
        if self.msg:
            return "%s (%d)" % (self.msg, self.code)
        return "handler error %d" % self.code


class HandlerLock:
    """Opaque lock reference handed out by a handler.

    A handler subclasses this to store its own state. ``key`` is a hashable
    identity of the locked object within its handler; the DOS layer uses it
    to group locks on the same object (``fl_Key``). ``handler`` points back
    to the handler that created the lock.
    """

    def __init__(self, key=None):
        self.key = key
        self.handler = None


class DeviceLock(HandlerLock):
    """lock on the root of a device handler (``NIL:``, ``CONSOLE:``, ...)

    A device has no objects to lock, but AmigaDOS still hands out a lock on
    the device root (``GetDeviceProc``'s ``dvp_Lock``). This lock is just an
    identity: the handler is stored so the DOS layer can report the device's
    packet port.
    """

    def __init__(self, name):
        super().__init__(key=name.lower())


class HandlerFile:
    """Opaque open-file reference handed out by a handler.

    Subclasses expose the underlying stream as ``fobj``. The flags tell the
    DOS layer how to wrap the handle: ``is_nil`` marks the ``NIL:`` sink,
    ``need_close`` says whether closing the handle closes the stream, and
    ``auto_flush`` flushes after every write (used for consoles).
    """

    is_nil = False
    need_close = True
    auto_flush = False

    def __init__(self, key=None):
        self.key = key
        self.handler = None
        # record locks held on this handle (offset, length, mode); the DOS
        # layer releases them when the handle is closed
        self.record_locks = []


class HandlerFileInfo:
    """Result of examining a file system object (``FileInfoBlock`` fields)."""

    DIR = 2
    FILE = -3

    def __init__(
        self,
        name,
        entry_type,
        protection=0,
        size=0,
        blocks=0,
        date=0,
        key=0,
        comment="",
        owner_uid=0,
        owner_gid=0,
    ):
        self.name = name
        self.entry_type = entry_type
        self.protection = protection
        self.size = size
        self.blocks = blocks
        # seconds since the Unix epoch; the DOS layer converts to an AmiTime
        self.date = date
        self.key = key
        self.comment = comment
        self.owner_uid = owner_uid
        self.owner_gid = owner_gid

    @property
    def is_dir(self):
        return self.entry_type == self.DIR


class HandlerInfoData:
    """Result of ACTION_INFO / ACTION_DISK_INFO."""

    DISK_STATE_WRITE_PROTECTED = 80
    DISK_STATE_VALIDATED = 82

    def __init__(
        self,
        num_blocks=0,
        num_blocks_used=0,
        bytes_per_block=512,
        disk_type=0,
        disk_state=None,
        num_soft_errors=0,
        unit_number=0,
    ):
        self.num_blocks = num_blocks
        self.num_blocks_used = num_blocks_used
        self.bytes_per_block = bytes_per_block
        self.disk_type = disk_type
        if disk_state is None:
            disk_state = self.DISK_STATE_VALIDATED
        self.disk_state = disk_state
        self.num_soft_errors = num_soft_errors
        self.unit_number = unit_number

        # --- method -> AmigaDOS packet map ----------------------------------------
        # Every public action method of :class:`Handler` models exactly one AmigaDOS
        # handler packet (``ACTION_*``). The map keeps the API a 1:1 model of the
        # packets so a future ``PacketHandler`` can translate a method call into the
        # matching ``DosPacket``. Methods without a packet (``tell``,
        # ``is_interactive``)
        # are deliberately not part of the handler API; lifecycle methods such as
        # ``shutdown`` are not actions and are exempt.


ACTION_METHODS = {
    # locks
    "locate_object": DosAction.ACTION_LOCATE_OBJECT,
    "free_lock": DosAction.ACTION_FREE_LOCK,
    "copy_dir": DosAction.ACTION_COPY_DIR,
    "parent": DosAction.ACTION_PARENT,
    "same_lock": DosAction.ACTION_SAME_LOCK,
    "examine_object": DosAction.ACTION_EXAMINE_OBJECT,
    "examine_next": DosAction.ACTION_EXAMINE_NEXT,
    "info": DosAction.ACTION_INFO,
    "disk_info": DosAction.ACTION_DISK_INFO,
    "undisk_info": DosAction.ACTION_UNDISK_INFO,
    "fh_from_lock": DosAction.ACTION_FH_FROM_LOCK,
    "parent_fh": DosAction.ACTION_PARENT_FH,
    "copy_dir_fh": DosAction.ACTION_COPY_DIR_FH,
    # files
    "find_input": DosAction.ACTION_FINDINPUT,
    "find_output": DosAction.ACTION_FINDOUTPUT,
    "find_update": DosAction.ACTION_FINDUPDATE,
    "read": DosAction.ACTION_READ,
    "write": DosAction.ACTION_WRITE,
    "seek": DosAction.ACTION_SEEK,
    "set_file_size": DosAction.ACTION_SET_FILE_SIZE,
    "flush": DosAction.ACTION_FLUSH,
    "end": DosAction.ACTION_END,
    "set_mode": DosAction.ACTION_SCREEN_MODE,
    "wait_for_char": DosAction.ACTION_WAIT_CHAR,
    "force_chars": DosAction.ACTION_FORCE,
    # names
    "delete_object": DosAction.ACTION_DELETE_OBJECT,
    "rename_object": DosAction.ACTION_RENAME_OBJECT,
    "set_protect": DosAction.ACTION_SET_PROTECT,
    "set_comment": DosAction.ACTION_SET_COMMENT,
    "set_date": DosAction.ACTION_SET_DATE,
    "create_dir": DosAction.ACTION_CREATE_DIR,
    # volume maintenance
    "rename_disk": DosAction.ACTION_RENAME_DISK,
    "more_cache": DosAction.ACTION_MORE_CACHE,
    "inhibit": DosAction.ACTION_INHIBIT,
    "format": DosAction.ACTION_FORMAT,
    "write_protect": DosAction.ACTION_WRITE_PROTECT,
    "is_filesystem": DosAction.ACTION_IS_FILESYSTEM,
    # links
    "make_link": DosAction.ACTION_MAKE_LINK,
    "read_link": DosAction.ACTION_READ_LINK,
    # objects / metadata
    "change_mode": DosAction.ACTION_CHANGE_MODE,
    "examine_fh": DosAction.ACTION_EXAMINE_FH,
    "set_owner": DosAction.ACTION_SET_OWNER,
    # record locks
    "lock_record": DosAction.ACTION_LOCK_RECORD,
    "free_record": DosAction.ACTION_FREE_RECORD,
    # notification
    "add_notify": DosAction.ACTION_ADD_NOTIFY,
    "remove_notify": DosAction.ACTION_REMOVE_NOTIFY,
}

# Actions that are deliberately *not* part of the handler API: they are
# handler-internal control messages, reply packets or never delivered to a
# handler's action port. They are listed here (with the reason) so the gap is
# explicit and the completeness test can assert nothing else is missing.
INTERNAL_ACTIONS = frozenset(
    {
        # handler start/stop and control messages, not file operations
        DosAction.ACTION_NIL,  # 0: no-op / handler startup message
        DosAction.ACTION_GET_BLOCK,  # 2: obsolete
        DosAction.ACTION_SET_MAP,  # 4: obsolete
        DosAction.ACTION_DIE,  # 5: handler-shutdown message
        DosAction.ACTION_EVENT,  # 6: obsolete
        DosAction.ACTION_CURRENT_VOLUME,  # 7: answered by the DOS list
        DosAction.ACTION_TIMER,  # 30: obsolete
        DosAction.ACTION_DISK_TYPE,  # 32: answered from the disk info
        DosAction.ACTION_DISK_CHANGE,  # 33: media-change control message
        DosAction.ACTION_CHANGE_SIGNAL,  # 995: handler control message
        DosAction.ACTION_READ_RETURN,  # 1001: reply packet
        DosAction.ACTION_WRITE_RETURN,  # 1002: reply packet
        # console keyboard-buffer variants: only ACTION_FORCE (which the V47
        # shell uses for history/TAB) is exposed as force_chars(); stacking,
        # queuing and dropping characters have no caller in vamos
        DosAction.ACTION_STACK,  # 2002
        DosAction.ACTION_QUEUE,  # 2003
        DosAction.ACTION_DROP,  # 2004
        DosAction.ACTION_SERIALIZE_DISK,  # 4200: not exposed, no caller
        # deferred: the DOS layer implements ExAll through locks (step 12),
        # so no caller needs the batched ExAllData chain yet
        DosAction.ACTION_EXAMINE_ALL,  # 1033
        DosAction.ACTION_EXAMINE_ALL_END,  # 1035
        # AmigaOS 4's 64-bit seek and size: a DosPacket64, which a client
        # sends with DosPktHandler.do_packet64(); dos.library sends none
        DosAction.ACTION_CHANGE_FILE_POSITION64,  # 8001
        DosAction.ACTION_GET_FILE_POSITION64,  # 8002
        DosAction.ACTION_CHANGE_FILE_SIZE64,  # 8003
        DosAction.ACTION_GET_FILE_SIZE64,  # 8004
    }
)


class Handler:
    """Base class for file system handlers.

    Subclasses override the actions they support. Every unsupported action
    raises :class:`HandlerError` with ``ERROR_ACTION_NOT_KNOWN`` so the DOS
    layer can report it like AmigaDOS does.
    """

    def __init__(self, name, is_filesystem=True):
        self.name = name
        # ``is_fs`` is the boolean attribute; ``is_filesystem()`` is the
        # ACTION_IS_FILESYSTEM packet method
        self.is_fs = is_filesystem
        # the handler's own packet port, injected by
        # HandlerManager.attach_dispatchers() once the machine exists
        self.dispatcher = None

    def _unsupported(self, action):
        raise HandlerError(ERROR_ACTION_NOT_KNOWN, "unsupported: %s" % action)

    def _not_implemented(self, action):
        raise HandlerError(ERROR_NOT_IMPLEMENTED, "not implemented: %s" % action)

        # --- locks ---

    def locate_object(self, ami_path, exclusive=False):
        self._unsupported("locate_object")

    def free_lock(self, lock):
        self._unsupported("free_lock")

    def copy_dir(self, lock):
        self._unsupported("copy_dir")

    def parent(self, lock):
        self._unsupported("parent")

    def same_lock(self, a, b):
        self._unsupported("same_lock")

    def examine_object(self, lock):
        self._unsupported("examine_object")

    def examine_next(self, lock, key):
        self._unsupported("examine_next")

    def info(self, lock):
        self._unsupported("info")

    def disk_info(self, lock):
        self._unsupported("disk_info")

    def undisk_info(self, info):
        """release the info returned by ``disk_info`` (ACTION_UNDISK_INFO)

        The obsolete counterpart of ``disk_info``. ``info`` is the value the
        caller received from ACTION_DISK_INFO (or 0). The info is owned by the
        caller, so releasing it is a no-op for every handler.
        """
        pass

    def fh_from_lock(self, lock, mode=MODE_OLDFILE):
        self._unsupported("fh_from_lock")

    def parent_fh(self, fh):
        self._unsupported("parent_fh")

    def copy_dir_fh(self, fh):
        self._unsupported("copy_dir_fh")

        # --- files ---

    def find_input(self, ami_path):
        self._unsupported("find_input")

    def find_output(self, ami_path, mode=MODE_NEWFILE):
        self._unsupported("find_output")

    def find_update(self, ami_path):
        self._unsupported("find_update")

    def read(self, fh, size):
        self._unsupported("read")

    def write(self, fh, data):
        self._unsupported("write")

    def seek(self, fh, offset, whence):
        self._unsupported("seek")

    def set_file_size(self, fh, size, mode):
        self._unsupported("set_file_size")

    def flush(self, fh):
        self._unsupported("flush")

    def end(self, fh):
        """close an open file (ACTION_END)

        The underlying stream is only closed when the handle owns it; console
        handles share the host stream and must not close it.
        """
        if not fh.need_close:
            return
        try:
            fh.fobj.close()
        except OSError:
            pass

    def set_mode(self, fh, mode):
        """set the console buffer mode (ACTION_SCREEN_MODE)

        ``mode`` is one of ``SCREEN_MODE_COOKED``, ``SCREEN_MODE_RAW`` or
        ``SCREEN_MODE_MEDIUM`` (the raw ``dp_Arg1`` value of the packet). Only
        interactive handlers (consoles) implement this.
        """
        self._unsupported("set_mode")

    def wait_for_char(self, fh, timeout):
        """wait for input becoming available (ACTION_WAIT_CHAR)

        ``timeout`` is given in microseconds (the ACTION_WAIT_CHAR dp_Arg1
        unit). Returns True if a character is available, False on timeout and
        None if the handler does not support waiting. Only interactive handlers
        (consoles) implement this.
        """
        self._unsupported("wait_for_char")

    def force_chars(self, data):
        """inject characters into the console keyboard buffer (ACTION_FORCE)

        ``data`` is the raw byte string the caller wants to feed into the
        console as if the user had typed it. Returns the number of characters
        accepted. Only interactive handlers (consoles) implement this.
        """
        self._unsupported("force_chars")

        # --- names ---

    def delete_object(self, ami_path):
        self._unsupported("delete_object")

    def rename_object(self, old_path, new_path):
        self._unsupported("rename_object")

    def set_protect(self, ami_path, mask):
        self._unsupported("set_protect")

    def set_comment(self, ami_path, comment):
        self._unsupported("set_comment")

    def set_date(self, ami_path, date):
        self._unsupported("set_date")

    def create_dir(self, ami_path):
        self._unsupported("create_dir")

        # --- volume maintenance ---

    def rename_disk(self, new_name):
        """relabel the volume (ACTION_RENAME_DISK)"""
        self._not_implemented("rename_disk")

    def more_cache(self, count):
        """add ``count`` cache buffers; return the buffer count (ACTION_MORE_CACHE)

        A handler that does not cache reports the unchanged count. The default
        is a no-op success for every handler.
        """
        return 0

    def inhibit(self, onoff):
        """inhibit/uninhibit the file system (ACTION_INHIBIT)"""
        self._not_implemented("inhibit")

    def format(self, vol_name, dos_type):
        """format the volume (ACTION_FORMAT)"""
        self._not_implemented("format")

    def write_protect(self, enable):
        """toggle the software write protection (ACTION_WRITE_PROTECT)"""
        self._not_implemented("write_protect")

    def is_filesystem(self):
        """is this handler a file system? (ACTION_IS_FILESYSTEM)"""
        return self.is_fs

        # --- links ---

    def make_link(self, lock, name, dest, soft):
        """create a hard (``soft`` False) or soft link (ACTION_MAKE_LINK)

        ``lock`` is the directory to create the link in, ``name`` the path of
        the link relative to it and ``dest`` either a lock on the target
        (hard) or the target path string (soft).
        """
        self._not_implemented("make_link")

    def read_link(self, lock, path, size):
        """resolve one soft link in ``path`` (ACTION_READ_LINK)

        Returns the link target; ``size`` is the size of the caller's buffer.
        """
        self._not_implemented("read_link")

        # --- objects / metadata ---

    def change_mode(self, lock, mode):
        """switch the sharing mode of a lock or file handle (ACTION_CHANGE_MODE)"""
        self._not_implemented("change_mode")

    def examine_fh(self, fh):
        """examine the object an open file handle points at (ACTION_EXAMINE_FH)"""
        self._not_implemented("examine_fh")

    def set_owner(self, lock, path, owner):
        """set the owner of an object (ACTION_SET_OWNER)"""
        self._not_implemented("set_owner")

        # --- record locks ---

    def lock_record(self, fh, offset, length, mode, timeout):
        """lock a record of an open file (ACTION_LOCK_RECORD)"""
        self._not_implemented("lock_record")

    def free_record(self, fh, offset, length):
        """release a record lock (ACTION_FREE_RECORD)"""
        self._not_implemented("free_record")

        # --- notification ---

    def add_notify(self, notify):
        """start monitoring an object (ACTION_ADD_NOTIFY)"""
        self._not_implemented("add_notify")

    def remove_notify(self, notify):
        """stop monitoring an object (ACTION_REMOVE_NOTIFY)"""
        self._not_implemented("remove_notify")


class FileSystemHandler(Handler):
    """base class for handlers that implement a file system.

    It holds the dispositions that every file system shares for the
    maintenance, record-lock and notification packets (see ``HANDLER.md`` step
    19). Object-specific actions (``rename_disk``, ``examine_fh``, links, ...)
    stay on the concrete handler, so a device handler (``NIL:``, ``CONSOLE:``)
    that only inherits :class:`Handler` still reports
    ``ERROR_NOT_IMPLEMENTED`` for them.
    """

    def __init__(self, name, is_filesystem=True):
        super().__init__(name, is_filesystem=is_filesystem)
        self.write_protected = False

    def inhibit(self, onoff):
        # a soft no-op: the host/in-memory file system has no medium to block
        pass

    def write_protect(self, enable):
        self.write_protected = bool(enable)

    def change_mode(self, lock, mode):
        # locks/handles are always usable: sharing modes are a no-op here
        pass

    def lock_record(self, fh, offset, length, mode, timeout):
        end = offset + length
        exclusive = mode in (REC_EXCLUSIVE, REC_EXCLUSIVE_IMMED)
        for other_offset, other_length, other_mode in fh.record_locks:
            if offset < other_offset + other_length and other_offset < end:
                other_exclusive = other_mode in (REC_EXCLUSIVE, REC_EXCLUSIVE_IMMED)
                if exclusive or other_exclusive:
                    raise HandlerError(ERROR_LOCK_COLLISION)
        fh.record_locks.append((offset, length, mode))

    def free_record(self, fh, offset, length):
        for i, (o, rec_len, _m) in enumerate(fh.record_locks):
            if o == offset and rec_len == length:
                del fh.record_locks[i]
                return
        raise HandlerError(ERROR_RECORD_NOT_LOCKED)

    def add_notify(self, notify):
        # notifications are not delivered: accepted as a no-op
        pass

    def remove_notify(self, notify):
        pass


class KeySpace:
    """the small integer key space of one live handler instance

    An AmigaDOS handler owns the objects it hands out and identifies them by a
    handler-chosen key (``fl_Key`` for locks, ``fh_Args`` for files). vamos
    gives each object *identity* a unique integer key within its instance;
    objects that name the same identity (e.g. two locks on the same directory)
    share one key. :attr:`by_key` lists the objects per key, so the key space is
    also the instance's enumeration of its live objects.
    """

    def __init__(self, max_keys=1024):
        self.keys = SlotArray(max_keys)
        # object identity -> key
        self.by_identity = {}
        # key -> list of objects that share it
        self.by_key = {}

    def __len__(self):
        return len(self.keys)

    def num_free(self):
        return self.keys.num_free()

    def alloc_key(self, identity):
        """allocate a key for a new object identity (None if no key is free)

        Keys are 1-based so that 0 can mean "no key" in the guest struct
        (``fl_Key``/``fh_Args``).
        """
        slot = self.keys.alloc(identity)
        if slot is None:
            return None
        key = slot + 1
        self.by_identity[identity] = key
        self.by_key[key] = []
        return key

    def free_key(self, identity):
        """drop the key of an identity once its last object is gone"""
        key = self.by_identity.pop(identity, None)
        if key is None:
            return None
        self.by_key.pop(key, None)
        self.keys.free(key - 1)
        return key

    def key_of(self, identity):
        return self.by_identity.get(identity)

    def add(self, identity, obj):
        """add ``obj`` under ``identity``; return its key or None if full"""
        key = self.key_of(identity)
        if key is None:
            key = self.alloc_key(identity)
            if key is None:
                return None
        self.by_key[key].append(obj)
        return key

    def remove(self, identity, obj):
        """remove ``obj``; free the key when no object uses it anymore"""
        key = self.key_of(identity)
        if key is None:
            return None
        objs = self.by_key.get(key)
        if objs is not None and obj in objs:
            objs.remove(obj)
            if not objs:
                self.free_key(identity)
        return key

    def __iter__(self):
        for objs in self.by_key.values():
            yield from objs


class HandlerInstance:
    """a live handler: one :class:`Handler` with its own packet port.

    A *factory* (the type registry) can create several instances of one handler
    type: a volume gets one instance per mount and a per-open device (the
    console) gets one instance per ``Open``. The instance ties a name to a live
    handler and, once attached, to its packet port. The *default* instance of a
    name is also the one the manager's name map resolves to, so name-based
    dispatch keeps working unchanged.

    The instance also owns the objects the handler handed out: :attr:`locks`
    and :attr:`files` are its :class:`KeySpace`s (the ``fl_Key``/``fh_Args``
    identity of every live lock/file), and :attr:`volume_node` is the DOS-list
    volume the instance is mounted as (a volume instance only).
    """

    def __init__(self, name, handler, kind="default", owner=None, instance_id=None):
        self.name = name
        self.handler = handler
        # "default": the instance a name resolves to; "volume": one per mount;
        # "device-open": one per Open; "device-shared": one for all opens
        self.kind = kind
        # the process that owns a per-open instance (or None for shared ones)
        self.owner = owner
        # monotonic id assigned by the owning HandlerManager
        self.instance_id = instance_id
        # the instance's own key spaces: it owns the locks/files it handed out
        self.locks = KeySpace()
        self.files = KeySpace()
        # the DOS-list volume node this instance is mounted as (or None)
        self.volume_node = None

    @property
    def dispatcher(self):
        """the instance's packet-port dispatcher (or None until attached)"""
        return self.handler.dispatcher

    @property
    def port(self):
        """the instance's packet port (0 until a dispatcher is attached)"""
        dispatcher = self.handler.dispatcher
        return dispatcher.port if dispatcher is not None else 0

    def __repr__(self):
        return "<HandlerInstance %s kind=%s handler=%s>" % (
            self.name,
            self.kind,
            self.handler,
        )
