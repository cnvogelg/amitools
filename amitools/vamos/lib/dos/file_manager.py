import sys

from amitools.vamos.error import VamosInternalError
from amitools.vamos.handler import (
    MODE_NEWFILE,
    MODE_OLDFILE,
    MODE_READWRITE,
    HandlerError,
    PacketDecoder,
)
from amitools.vamos.handler.base import KeySpace
from amitools.vamos.log import log_file
from amitools.vamos.path.amipath import AmiPath

from .error import (
    ERROR_INVALID_LOCK,
    ERROR_OBJECT_NOT_FOUND,
    ERROR_WRITE_PROTECTED,
    NO_ERROR,
)
from .file_handle import FileHandle
from .path_part import expand_progdir_path

# map the Python-ish modes used by the DOS layer to AmigaDOS open modes
_DOS_MODES = {
    "w": MODE_NEWFILE,
    "wb": MODE_NEWFILE,
    "wb+": MODE_NEWFILE,
    "rw": MODE_READWRITE,
    "rwb+": MODE_READWRITE,
    "r": MODE_OLDFILE,
    "rb": MODE_OLDFILE,
    "rb+": MODE_OLDFILE,
}

# modes that only need read access
_READ_MODES = ("r", "rb")


class FileManager:
    def __init__(self, handler_mgr, port_mgr, alloc, mem):
        self.handler_mgr = handler_mgr
        self.port_mgr = port_mgr
        self.alloc = alloc
        self.mem = mem
        # the lock manager is created after the file manager, so dos.library
        # assigns it later; the packet resolvers read it lazily
        self.lock_mgr = None

        self.files_by_b_addr = {}
        # key space for handles without a handler instance (a bare manager)
        self._fallback_files = KeySpace()

        # every handler gets its own packet port (a dispatcher bundling the
        # port with the decoder that serves that handler)
        self._bind_dispatchers()

        # the console instance a process uses by default (the host console); a
        # server session passes its own instance instead
        self.console_instance = self._default_console_instance()
        # per-instance console handles for a non-default (per-session) console
        self._console_handles = {}

        # setup std input/output
        self.std_input = self._create_stdin_fh()
        self.std_output = self._create_stdout_fh()
        self._register_file(self.std_input)
        self._register_file(self.std_output)

    def finish(self):
        self._unregister_file(self.std_input)
        self._unregister_file(self.std_output)
        # close stdin/out (cleanup TTY if needed)
        self.std_input.close()
        self.std_output.close()
        # release any leftover per-session console handles
        for instance in list(self._console_handles):
            self.close_console_handles(instance)
        # free the handlers' packet ports
        self._detach_dispatchers()

    # ----- console instance and handles -----

    def _default_console_instance(self):
        """the manager's default console instance (or None for a bare manager)"""
        get_default = getattr(self.handler_mgr, "get_default_instance", None)
        if get_default is None:
            return None
        return get_default("console")

    def get_console_instance(self, instance=None):
        """the console instance to use for a process (the default when None)"""
        if instance is not None:
            return instance
        return self.console_instance

    def _make_file_handle(self, handler, handler_file, read):
        """wrap a console handler file as the ``<STDIN>``/``<STDOUT>`` handle"""
        name = "<STDIN>" if read else "<STDOUT>"
        return FileHandle(
            handler_file.fobj,
            name,
            name,
            handler=handler,
            handler_file=handler_file,
            need_close=handler_file.need_close,
            auto_flush=handler_file.auto_flush,
            is_nil=handler_file.is_nil,
        )

    def _create_console_fh(self, read):
        """wrap the console device's input/output as the default DOS handle

        The console handler owns the tty and encoding conversions, so the
        default stdin/stdout handles go through it too.
        """
        if self.handler_mgr is not None:
            try:
                if read:
                    handler, handler_file = self.handler_mgr.find_input("console:")
                else:
                    handler, handler_file = self.handler_mgr.find_output("console:")
            except (HandlerError, AttributeError):
                pass
            else:
                return self._make_file_handle(handler, handler_file, read)
        # fall back to the raw host streams (e.g. bare test managers)
        obj = sys.stdin.buffer if read else sys.stdout.buffer
        name = "<STDIN>" if read else "<STDOUT>"
        return FileHandle(obj, name, name, need_close=False, auto_flush=not read)

    def console_handles(self, instance=None):
        """the ``(input, output)`` DOS handles a process uses for a console

        The default instance reuses the shared ``std_input``/``std_output``; a
        non-default (per-session) instance gets its own registered pair, cached
        so every process using the instance shares it. Release the pair with
        :meth:`close_console_handles` when the instance goes away.
        """
        if instance is None:
            instance = self.console_instance
        if instance is None or instance is self.console_instance:
            return self.std_input, self.std_output
        handles = self._console_handles.get(instance)
        if handles is None:
            handler = instance.handler
            in_fh = self._make_file_handle(handler, handler.find_input(""), True)
            out_fh = self._make_file_handle(handler, handler.find_output(""), False)
            self._register_file(in_fh)
            self._register_file(out_fh)
            handles = (in_fh, out_fh)
            self._console_handles[instance] = handles
        return handles

    def close_console_handles(self, instance):
        """release a non-default instance's cached console handles

        The shared default pair (``std_input``/``std_output``) is never closed;
        it is released by :meth:`finish`.

        A guest may have closed its standard handles itself before the session
        ends (the shell closes its input/output when it exits): such a handle is
        already unregistered and freed, so only the ones still tracked by DOS
        are released here.
        """
        handles = self._console_handles.pop(instance, None)
        if handles is None:
            return
        for fh in handles:
            if self.files_by_b_addr.get(fh.b_addr) is not fh:
                continue
            self._unregister_file(fh)
            fh.close()

    def _create_stdin_fh(self):
        return self._create_console_fh(read=True)

    def _create_stdout_fh(self):
        return self._create_console_fh(read=False)

    def _register_file(self, fh):
        # the owning instance's key space keeps the handle's fh_Args identity
        # and enumerates the instance's open files; the key is assigned before
        # the struct is allocated so alloc_fh can store it in fh_Args
        keyspace = self._keyspace_for(fh.handler)
        fh.key = keyspace.add(fh, fh)
        if fh.key is None:
            log_file.error("no more file keys! max=%d", len(keyspace))
        baddr = fh.alloc_fh(self.alloc)
        self.files_by_b_addr[baddr] = fh
        log_file.info("registered: %s" % fh)

    def _unregister_file(self, fh):
        if fh.b_addr in self.files_by_b_addr:
            check = self.files_by_b_addr[fh.b_addr]
            if check != fh:
                raise ValueError("Invalid File to unregister: %s" % fh)
        else:
            raise ValueError("Invalid File to unregister: %s" % fh)
        keyspace = self._keyspace_for(fh.handler)
        keyspace.remove(fh, fh)
        del self.files_by_b_addr[fh.b_addr]
        log_file.info("unregistered: %s" % fh)
        fh.free_fh(self.alloc)

    def _keyspace_for(self, handler):
        """the key space that owns a handle's identity and fh_Args"""
        get = getattr(self.handler_mgr, "get_instance_by_handler", None)
        instance = get(handler) if get is not None else None
        if instance is not None:
            return instance.files
        fallback = getattr(self, "_fallback_files", None)
        if fallback is None:
            fallback = self._fallback_files = KeySpace()
        return fallback

    def all_files(self):
        """every live handle (the global index)"""
        return self.files_by_b_addr.values()

    def get_input(self):
        return self.std_input

    def get_output(self):
        return self.std_output

    def dup_input_handle(self, fh):
        """create a second handle that reads from the same source as ``fh``.

        The new handle has its own push-back buffer (``setbuf``) but keeps
        reading from ``fh``'s underlying stream once that buffer is exhausted.
        It is registered like any other DOS handle and does not own the
        stream, so closing it must not close ``fh``.
        """
        new = FileHandle(
            fh.obj,
            fh.ami_path,
            fh.name,
            handler=fh.handler,
            handler_file=fh.handler_file,
            need_close=False,
            auto_flush=fh.auto_flush,
            is_nil=fh.is_nil,
        )
        self._register_file(new)
        return new

    def _ami_name(self, ami_path):
        name = AmiPath(str(ami_path)).filename()
        return name if name else str(ami_path)

    def wrap_handler_file(self, handler, handler_file, ami_path, name=None):
        """wrap a handler file into a registered DOS :class:`FileHandle`

        Shared by the path-based open and ``OpenFromLock`` (which already has
        a handler file).
        """
        if name is None:
            name = self._ami_name(ami_path)
        fh = FileHandle(
            handler_file.fobj,
            ami_path,
            name,
            handler=handler,
            handler_file=handler_file,
            need_close=handler_file.need_close,
            auto_flush=handler_file.auto_flush,
            is_nil=handler_file.is_nil,
        )
        self._register_file(fh)
        return fh

    def open_from_lock(self, lock, mode=MODE_OLDFILE):
        """open a file from a lock (ACTION_FH_FROM_LOCK)

        The returned handle owns the file; the caller releases the DOS lock.
        Raises :class:`HandlerError` if the object can not be opened.
        """
        if lock.handler is None or lock.handler_lock is None:
            raise HandlerError(ERROR_OBJECT_NOT_FOUND)
        handler_file = lock.handler.fh_from_lock(lock.handler_lock, mode)
        return self.wrap_handler_file(
            lock.handler, handler_file, lock.ami_path, name=lock.name
        )

    def _console_handler(self, ami_path, console_instance):
        """the instance handler when ``ami_path`` names the instance's device

        ``Open("*")``/``Open("CONSOLE:")`` refers to the *caller's* console, so
        the open goes through that process's console instance rather than the
        default one. Returns None for any other path or when there is no
        instance (the default handler is used).
        """
        if console_instance is None:
            return None
        path_str = str(ami_path)
        pos = path_str.find(":")
        if pos <= 0:
            return None
        if path_str[:pos].lower() != console_instance.name.lower():
            return None
        return console_instance.handler

    def _open_on_handler(self, handler, ami_path, f_mode):
        """open a path directly on a handler (a console instance)"""
        rel_path = str(ami_path).split(":", 1)[1]
        if f_mode in _READ_MODES:
            return handler.find_input(rel_path)
        mode = _DOS_MODES.get(f_mode, MODE_OLDFILE)
        return handler.find_output(rel_path, mode)

    def _open_via_handler(self, ami_path, f_mode, cwd, console_instance=None):
        # a console open on the caller's instance bypasses the default handler
        console_handler = self._console_handler(ami_path, console_instance)
        try:
            if console_handler is not None:
                handler = console_handler
                handler_file = self._open_on_handler(handler, ami_path, f_mode)
            elif f_mode in _READ_MODES:
                handler, handler_file = self.handler_mgr.find_input(ami_path, cwd=cwd)
            else:
                mode = _DOS_MODES.get(f_mode, MODE_OLDFILE)
                try:
                    handler, handler_file = self.handler_mgr.find_output(
                        ami_path, mode, cwd=cwd
                    )
                except HandlerError as e:
                    # A write-protected volume can still serve an existing file
                    # opened with MODE_OLDFILE/MODE_READWRITE for reading (only
                    # MODE_NEWFILE really needs write access). Fall back to a
                    # read-only open, matching AmigaDOS behaviour.
                    if e.code == ERROR_WRITE_PROTECTED and mode != MODE_NEWFILE:
                        handler, handler_file = self.handler_mgr.find_input(
                            ami_path, cwd=cwd
                        )
                    else:
                        raise
        except HandlerError as e:
            log_file.info("error opening: '%s' f_mode=%s -> %s", ami_path, f_mode, e)
            return None
        return self.wrap_handler_file(handler, handler_file, ami_path)

    def open(self, lock, ami_path, f_mode, home_dir=None, console_instance=None):
        cwd = lock.ami_path if lock is not None else None
        # '*' is the AmigaDOS console device
        if str(ami_path) == "*":
            ami_path = "console:"
        else:
            # Handle '*' prefix (PROGDIR: - program's home directory)
            expanded = expand_progdir_path(ami_path, home_dir)
            if expanded != ami_path:
                log_file.debug("expanded '*' path to: %s", expanded)
                ami_path = expanded
        # _open_via_handler registers the wrapped handle (via
        # wrap_handler_file), so do not register it a second time here: a
        # second _register_file would allocate another FileHandleStruct and
        # leak the first one.
        return self._open_via_handler(ami_path, f_mode, cwd, console_instance)

    def close(self, fh):
        fh.close()
        # do not unregister stdin/stdout. it will be done in finish()
        if fh not in (self.std_input, self.std_output):
            self._unregister_file(fh)

    def get_by_b_addr(self, b_addr, for_writing=None):
        if b_addr == 0:
            return None
        if b_addr in self.files_by_b_addr:
            fh = self.files_by_b_addr[b_addr]
            # AmigaDOS has no problem reading from an output console handle
            # or writing to the input handle for the console. The console
            # handler file knows the open's direction, so redirect between the
            # two (the unit itself is bidirectional).
            handler_file = getattr(fh, "handler_file", None)
            direction = getattr(handler_file, "direction", None)
            if for_writing is True and direction == "in":
                return self.std_output
            elif for_writing is False and direction == "out":
                return self.std_input
            return fh
        else:
            addr = b_addr << 2
            raise ValueError("Invalid File Handle at b@%08x = %08x" % (b_addr, addr))

    def delete(self, lock, ami_path):
        cwd = lock.ami_path if lock is not None else None
        try:
            self.handler_mgr.delete_object(ami_path, cwd=cwd)
            return NO_ERROR
        except HandlerError as e:
            log_file.info("can't delete '%s': %s", ami_path, e)
            return e.code

    def rename(self, lock, old_ami_path, new_ami_path):
        cwd = lock.ami_path if lock is not None else None
        try:
            self.handler_mgr.rename_object(old_ami_path, new_ami_path, cwd=cwd)
            return NO_ERROR
        except HandlerError as e:
            log_file.info(
                "can't rename '%s' -> '%s': %s", old_ami_path, new_ami_path, e
            )
            return e.code

    def is_file_system(self, lock, name):
        # '*' is an alias for the console device
        if str(name) == "*":
            name = "console:"
        # look up a registered handler by device/volume name
        vol_name = name.split(":")[0] if ":" in name else name
        return self.handler_mgr.is_filesystem(vol_name)

    def set_protection(self, lock, ami_path, mask):
        cwd = lock.ami_path if lock is not None else None
        try:
            self.handler_mgr.set_protect(ami_path, mask, cwd=cwd)
            return NO_ERROR
        except HandlerError as e:
            log_file.info("can't set protection '%s': %s", ami_path, e)
            return e.code

    def set_comment(self, lock, ami_path, comment):
        cwd = lock.ami_path if lock is not None else None
        try:
            self.handler_mgr.set_comment(ami_path, comment, cwd=cwd)
            return NO_ERROR
        except HandlerError as e:
            log_file.info("can't set comment '%s': %s", ami_path, e)
            return e.code

    def create_dir(self, lock, ami_path):
        cwd = lock.ami_path if lock is not None else None
        try:
            self.handler_mgr.create_dir(ami_path, cwd=cwd)
            return NO_ERROR
        except HandlerError as e:
            log_file.info("can't create dir '%s': %s", ami_path, e)
            return e.code

    # ----- Packet decoding -----

    def _make_decoder(self, handler):
        """build the :class:`PacketDecoder` that serves ``handler``

        The decoder is scoped to the handler: ``volume_handler`` names it (for
        ZERO-lock path packets) and the decoder rejects fh/lock packets whose
        handle belongs to a different handler. A file handle's id is the
        handler's own key (``fh_Args``), so the fh resolvers look it up in
        *this* handler's instance key space, like a real handler would.
        """
        instance = self._instance_for(handler)
        return PacketDecoder(
            self.mem,
            resolve_fh=lambda fh_key: self._resolve_fh(instance, fh_key),
            resolve_lock=self._resolve_lock,
            volume_handler=lambda: handler,
            register_lock=self._register_handler_lock,
            register_file=self._register_handler_file,
            release_lock=self._release_lock,
            release_file=lambda fh_key: self._release_file(instance, fh_key),
        )

    def _instance_for(self, handler):
        """the live handler instance that owns ``handler`` (or None)"""
        get = getattr(self.handler_mgr, "get_instance_by_handler", None)
        if get is None:
            return None
        return get(handler)

    def _bind_dispatchers(self):
        """give every handler its own packet port (see HandlerManager)"""
        attach = getattr(self.handler_mgr, "attach_dispatchers", None)
        if attach is not None:
            attach(self.port_mgr, self.mem, self._make_decoder)

    def _detach_dispatchers(self):
        detach = getattr(self.handler_mgr, "detach_dispatchers", None)
        if detach is not None:
            detach()

    # ----- packet resolvers (injected into the decoder) -----

    def _file_for_key(self, instance, fh_key):
        """the handle the instance holds under ``fh_key`` (or None)"""
        if instance is None:
            return None
        handles = instance.files.by_key.get(fh_key)
        if not handles:
            return None
        return handles[0]

    def _resolve_fh(self, instance, fh_key):
        fh = self._file_for_key(instance, fh_key)
        if fh is None or fh.handler is None or fh.handler_file is None:
            raise HandlerError(ERROR_INVALID_LOCK)
        return fh.handler, fh.handler_file, fh.ami_path

    def _resolve_lock(self, lock_id):
        if self.lock_mgr is None:
            raise HandlerError(ERROR_INVALID_LOCK)
        try:
            lock = self.lock_mgr.get_by_b_addr(lock_id)
        except (ValueError, KeyError, IndexError, VamosInternalError):
            raise HandlerError(ERROR_INVALID_LOCK)
        if lock is None or lock.handler is None or lock.handler_lock is None:
            raise HandlerError(ERROR_INVALID_LOCK)
        return lock.handler, lock.handler_lock, lock.ami_path

    def _register_handler_lock(self, handler, handler_lock, ami_path):
        if self.lock_mgr is None:
            raise HandlerError(ERROR_INVALID_LOCK)
        lock = self.lock_mgr.register_handler_lock(handler, handler_lock, ami_path)
        if lock is None:
            raise HandlerError(ERROR_INVALID_LOCK)
        return lock.b_addr

    def _register_handler_file(self, handler, handler_file, ami_path):
        fh = self.wrap_handler_file(handler, handler_file, ami_path)
        return fh.key

    def _release_lock(self, lock_id):
        if self.lock_mgr is None:
            raise HandlerError(ERROR_INVALID_LOCK)
        try:
            lock = self.lock_mgr.get_by_b_addr(lock_id)
        except (ValueError, KeyError, IndexError, VamosInternalError):
            raise HandlerError(ERROR_INVALID_LOCK)
        if lock is None:
            raise HandlerError(ERROR_INVALID_LOCK)
        self.lock_mgr.release_lock(lock)

    def _release_file(self, instance, fh_key):
        fh = self._file_for_key(instance, fh_key)
        if fh is None:
            raise HandlerError(ERROR_INVALID_LOCK)
        self.close(fh)
