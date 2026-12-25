from amitools.vamos.handler import HandlerError
from amitools.vamos.handler.base import (
    ERROR_LOCK_COLLISION,
    ERROR_RECORD_NOT_LOCKED,
    REC_EXCLUSIVE,
    REC_EXCLUSIVE_IMMED,
)
from amitools.vamos.libstructs import FileHandleStruct
from .error import DOSTRUE


class FileHandle:
    """represent an AmigaOS file handle (FH) in vamos

    The handle is a thin DOS-level adapter. Every operation that maps to an
    AmigaDOS handler packet is delegated to the handler the handle was opened
    with; the raw stream (``obj``) is only used as a fallback for handler-less
    handles (bare test managers, the console fallback) and for the few
    operations that have no packet (``tell``, ``is_interactive``).
    """

    def __init__(
        self,
        obj,
        ami_path,
        name,
        handler=None,
        handler_file=None,
        need_close=True,
        is_nil=False,
        auto_flush=False,
    ):
        self.obj = obj
        self.name = name
        self.ami_path = ami_path
        self.handler = handler
        self.handler_file = handler_file
        self.b_addr = 0
        # the handle's key in its owning instance's file key space (fh_Args)
        self.key = None
        self.need_close = need_close
        self.auto_flush = auto_flush
        # buffering
        self.unch = bytearray()
        self.prebuf = bytearray()
        self.tail = bytearray()
        self.ch = -1
        self.is_nil = is_nil
        # handler-less record locks (offset, length, mode); a handler-backed
        # handle keeps its locks on the handler file instead
        self.record_locks = []
        # console conversions (tty, latin1->utf8) live in the handler's
        # stream; the DOS layer only sees a plain byte stream
        self.interactive = self.obj.isatty() if self.obj is not None else False

    def _mem_addr(self):
        # a freed (or never allocated) handle has no mem anymore, but logging
        # may still format it, so tolerate a missing mem/struct
        mem = getattr(self, "mem", None)
        return mem.addr if mem is not None else 0

    def __repr__(self):
        return "[FH:'%s'(ami='%s',nc=%s,af=%s,int=%s)@%08x=B@%08x]" % (
            self.name,
            self.ami_path,
            self.need_close,
            self.auto_flush,
            self.interactive,
            self._mem_addr(),
            self.b_addr,
        )

    def __str__(self):
        return "[FH:'%s'@%08x=B@%08x]" % (self.name, self._mem_addr(), self.b_addr)

    def close(self):
        """ACTION_END: close the file via the handler"""
        if self.handler is not None and self.handler_file is not None:
            try:
                self.handler.end(self.handler_file)
            except HandlerError:
                pass
            return
        if self.need_close:
            self.obj.close()

    def _handler_port(self):
        """the packet port of the handler that owns this file (0 if none)"""
        dispatcher = getattr(self.handler, "dispatcher", None)
        return dispatcher.port if dispatcher is not None else 0

    def alloc_fh(self, alloc):
        name = "File:" + self.name
        self.mem = self.struct = alloc.alloc_astruct(FileHandleStruct, label=name)
        fh = self.struct
        self.b_addr = self.mem.addr >> 2
        # -- fill filehandle
        # fh_Args is the handler's key for the file: the key its owning handler
        # instance assigned it (an unregistered handle falls back to its own
        # b_addr, as it has no key space)
        fh.fh_Args.val = self.key if self.key is not None else self.b_addr
        # fh_Type is the packet port of the handler owning this file
        fh.fh_Type.aptr = self._handler_port()
        # fh_Port is "misnamed by tradition" (dos/dosextens.h): it is the
        # Boolean fh_Interactive, DOSTRUE for an interactive handle.  Code
        # that talks to the handler directly reads it: SAS/C's getch() only
        # sends its ACTION_SCREEN_MODE packet when it is set, but waits for
        # the reply either way, so a missing flag hangs the program.
        fh.fh_Port.aptr = DOSTRUE if self.interactive else 0
        # buffer handling: set fh_End != 0 so the 'endcli' faked-EOF check in
        # getc() only triggers when the shell explicitly clears it
        fh.fh_End.val = 1
        return self.b_addr

    def free_fh(self, alloc):
        self.struct.free()
        self.mem = None
        self.struct = None

        # --- file ops ---

    def set_mode(self, mode):
        """ACTION_SCREEN_MODE: set the console buffer mode

        ``mode`` is one of ``SCREEN_MODE_COOKED``/``RAW``/``MEDIUM``. Returns
        True on success, False if the handler/stream does not support mode
        switching.
        """
        if self.handler is not None and self.handler_file is not None:
            try:
                return self.handler.set_mode(self.handler_file, mode)
            except HandlerError:
                return False
                # handler-less fallback: the stream may provide tty mode handling
        fn = getattr(self.obj, "set_mode", None)
        if fn is None:
            return False
        return fn(mode)

    def wait_for_char(self, timeout):
        """ACTION_WAIT_CHAR: wait for input becoming available

        Returns True if a char is available, False on timeout, None if the
        handler/stream does not support waiting.
        """
        if self.handler is not None and self.handler_file is not None:
            try:
                return self.handler.wait_for_char(self.handler_file, timeout)
            except HandlerError:
                return None
        fn = getattr(self.obj, "wait_for_char", None)
        if fn is None:
            return False
        return fn(timeout)

    def write(self, data):
        """ACTION_WRITE: write data

        return -1 on error, 0=EOF, >0 written bytes"""
        assert isinstance(data, (bytes, bytearray))
        orig_len = len(data)

        if self.handler is not None and self.handler_file is not None:
            try:
                got = self.handler.write(self.handler_file, data)
            except HandlerError:
                return -1
        else:
            try:
                self.obj.write(data)
                got = orig_len
            except IOError:
                got = -1

                # do auto flush?
        if got > 0 and self.auto_flush:
            self.flush()

            # return got bytes
        return got

    def read(self, len):
        """ACTION_READ: return bytes, an empty byte string at EOF, or -1."""
        if self.handler is not None and self.handler_file is not None:
            try:
                return self.handler.read(self.handler_file, len)
            except HandlerError:
                return -1
        try:
            read = getattr(self.obj, "read1", None)
            if read is None:
                read = self.obj.read
            return read(len)
        except IOError:
            return -1

    def getc(self):
        """read character

        return char 0-255 or -1 on Error and -2 on EOF
        """
        if len(self.unch) > 0:
            # first unget char
            self.ch = self.unch.pop(0)
        elif len(self.prebuf) > 0:
            # a fixed prefix that ``setbuf`` must not discard (the shell
            # command line, which ``RunCommand`` would otherwise overwrite
            # with the command's arguments)
            self.ch = self.prebuf.pop(0)
        else:
            # handle NIL:
            if self.is_nil:
                if len(self.tail) > 0:
                    self.ch = self.tail.pop(0)
                    return self.ch
                return -1

            # faked EOF: the shell's 'endcli' clears fh_End of the console
            # input handle to force an end-of-file on the next read (the
            # original AmigaOS shell does the same).  Honor it here so every
            # character reader (FGetC/FGetS/ReadItem) sees the EOF, not just
            # FGetS.
            struct = getattr(self, "struct", None)
            if struct is not None and struct.fh_End.val == 0:
                return -2

            d = self.read(1)

            # -1 on Error
            if d == -1:
                return -1
                # -2 on EOF, unless a fixed suffix follows the stream (the
                # shell command line read after the startup file)
            elif d == b"":
                if len(self.tail) > 0:
                    self.ch = self.tail.pop(0)
                    return self.ch
                return -2
            self.ch = d[0]
        return self.ch

    def gets(self, len):
        """read up to len bytes or line ending with newline

        return <string>, error=True/False
        """
        res = bytearray()
        error = False
        for a in range(len):
            ch = self.getc()
            if ch == -1:
                error = True
                break
            elif ch == -2:
                break
            res.append(ch)
            if ch == 10:
                break
        return res.decode("latin-1"), error

    def ungetc(self, var):
        if var == 0xFFFFFFFF:
            var = -1
        if var < 0:
            # AmigaDOS UnGetC(fh, EOF) pushes the last character read back.
            if self.ch < 0:
                return -1
            var = self.ch
            self.ch = -1
        self.unch.insert(0, var)
        return var

    def setbuf(self, s):
        if isinstance(s, str):
            s = s.encode("latin-1")
        self.unch = bytearray(s)

    def setprebuf(self, s):
        """set a fixed prefix read before the underlying stream.

        Unlike :meth:`setbuf` this is not cleared by ``RunCommand``, which
        overwrites the push-back buffer with the command's arguments.
        """
        if isinstance(s, str):
            s = s.encode("latin-1")
        self.prebuf = bytearray(s)

    def settail(self, s):
        """set a fixed suffix read once the underlying stream hits EOF.

        Used to append the shell command line after a startup file handle so
        both share one DOS file handle (and thus one standard input).
        """
        if isinstance(s, str):
            s = s.encode("latin-1")
        self.tail = bytearray(s)

    def setvbuf(self, buf, buf_type, size):
        self.buf = buf
        self.buf_type = buf_type
        self.buf_size = size
        if hasattr(self, "struct") and self.struct is not None:
            self.struct.fh_Buf.val = buf
        self.auto_flush = buf_type == 1

    def tell(self):
        if self.obj is None:
            return -1
        try:
            return self.obj.tell()
        except IOError:
            return -1

    def seek(self, pos, whence):
        """ACTION_SEEK: set to position from whence

        return -1 on error, -2 on too far or new_pos
        """
        if self.handler is not None and self.handler_file is not None:
            try:
                return self.handler.seek(self.handler_file, pos, whence)
            except HandlerError:
                return -1
        try:
            return self.obj.seek(pos, whence)
        except IOError:
            return -1

    def set_file_size(self, size, mode):
        """ACTION_SET_FILE_SIZE: return the new size or -1 on error

        ``mode`` is the raw AmigaDOS mode: ``-1`` (OFFSET_BEGINNING),
        ``0`` (OFFSET_CURRENT) or ``1`` (OFFSET_END).
        """
        if self.handler is not None and self.handler_file is not None:
            try:
                return self.handler.set_file_size(self.handler_file, size, mode)
            except HandlerError:
                return -1
                # handler-less fallback: truncate the raw stream
        obj = self.obj
        if obj is None:
            return -1
        try:
            if mode == -1:
                new_size = size
            elif mode == 0:
                new_size = obj.tell() + size
            elif mode == 1:
                new_size = obj.seek(0, 2) + size
            else:
                return -1
            if new_size < 0:
                return -1
            obj.truncate(new_size)
            return new_size
        except (OSError, ValueError, AttributeError):
            return -1

    def flush(self):
        """ACTION_FLUSH: flush the handler's buffers"""
        if self.handler is not None and self.handler_file is not None:
            try:
                self.handler.flush(self.handler_file)
            except HandlerError:
                pass
            return
        self.obj.flush()

        # --- record locks (ACTION_LOCK_RECORD / ACTION_FREE_RECORD) ---

    def lock_record(self, offset, length, mode, timeout):
        """lock a byte range of the file: return (success, error_code)

        A handler-backed handle delegates to the handler (which owns the file's
        record locks); a handler-less handle keeps a per-handle list.
        """
        if self.handler is not None and self.handler_file is not None:
            try:
                self.handler.lock_record(
                    self.handler_file, offset, length, mode, timeout
                )
                return True, 0
            except HandlerError as e:
                return False, e.code
                # handler-less fallback: a per-handle list
        end = offset + length
        exclusive = mode in (REC_EXCLUSIVE, REC_EXCLUSIVE_IMMED)
        for other_offset, other_length, other_mode in self.record_locks:
            if offset < other_offset + other_length and other_offset < end:
                other_exclusive = other_mode in (REC_EXCLUSIVE, REC_EXCLUSIVE_IMMED)
                if exclusive or other_exclusive:
                    # match the handler contract: an overlapping lock collides
                    return False, ERROR_LOCK_COLLISION
        self.record_locks.append((offset, length, mode))
        return True, 0

    def free_record(self, offset, length):
        """release a record lock: return (success, error_code)"""
        if self.handler is not None and self.handler_file is not None:
            try:
                self.handler.free_record(self.handler_file, offset, length)
                return True, 0
            except HandlerError as e:
                return False, e.code
        for i, (o, rec_len, _m) in enumerate(self.record_locks):
            if o == offset and rec_len == length:
                del self.record_locks[i]
                return True, 0
        return False, ERROR_RECORD_NOT_LOCKED

    def is_interactive(self):
        return self.interactive
