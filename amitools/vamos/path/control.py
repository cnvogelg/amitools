"""Runtime volume and assign control.

:class:`VolumeController` mounts and unmounts Amiga volumes while vamos is
running; :class:`AssignController` adds and removes assigns. Both coordinate
the layers a runtime path change has to touch -- the path manager (volume/
assign manager), the handler manager (handler and packet-port dispatcher) and
the DOS list (entries and head update) -- and are driven by the built-in
``vamos`` command.

The live ``dos_impl`` (the dos.library implementation that owns the DOS list,
the file manager and the lock manager) only exists once the base libraries are
open, so the controllers resolve it lazily through the ``get_dos_impl``
callable passed by ``main``. The current process directory is read through
``get_dos_ctx``.

The controllers reference ``handler_mgr`` and the ``dos_impl`` attributes
without importing those modules (they are injected), like the native handler
manager does.
"""

from amitools.vamos.log import log_path

from .spec import Spec


class PathControlError(Exception):
    """a user-facing runtime path control error (mount/unmount/assign/unassign)"""


class _PathController:
    """shared plumbing for the runtime volume and assign controllers"""

    def __init__(self, path_mgr, handler_mgr, get_dos_impl=None, get_dos_ctx=None):
        self.path_mgr = path_mgr
        self.handler_mgr = handler_mgr
        self._get_dos_impl = get_dos_impl
        self._get_dos_ctx = get_dos_ctx

    # ----- shared helpers -----

    def _dos_impl(self):
        if self._get_dos_impl is None:
            return None
        return self._get_dos_impl()

    def _cwd_lock(self, dos_impl):
        """the current process's directory lock, or None"""
        dos_ctx = self._get_dos_ctx() if self._get_dos_ctx is not None else None
        if dos_impl is None or dos_ctx is None:
            return None
        process = getattr(dos_ctx, "process", None)
        if process is None:
            return None
        try:
            baddr = process.get_current_dir()
        except Exception:
            return None
        if not baddr:
            return None
        try:
            return dos_impl.lock_mgr.get_by_b_addr(baddr >> 2)
        except Exception:
            return None

    def _current_cwd(self):
        """the current process's directory as an Amiga path, or None"""
        lock = self._cwd_lock(self._dos_impl())
        return str(lock.ami_path) if lock is not None else None

    def _path_on_volume(self, ami_path, lo_name):
        """does an Amiga path resolve onto the given (lower-case) volume?"""
        if not ami_path:
            return False
        assign_mgr = self.path_mgr.get_assign_mgr()
        for path in assign_mgr.resolve_assigns(str(ami_path), as_list=True):
            split = assign_mgr._split_volume_remainder(str(path))
            if split is not None and split[0] == lo_name:
                return True
        return False

    def _dos_list_locks(self, dos_impl):
        """identity of the locks the DOS list itself holds (never "in use")"""
        ids = set()
        dos_list = getattr(dos_impl, "dos_list", None)
        if dos_list is None:
            return ids
        for entry in dos_list.entries:
            for lock in entry.locks:
                ids.add(id(lock))
        return ids

    @staticmethod
    def _is_valid_name(name):
        if not name:
            return False
        if any(c in name for c in ":/\\"):
            return False
        if any(c.isspace() for c in name):
            return False
        return True

    @staticmethod
    def _clean_name(name):
        """strip a single trailing colon from a volume/assign name"""
        if name.endswith(":"):
            name = name[:-1]
        return name


class VolumeController(_PathController):
    """Mount and unmount volumes at run time."""

    # ----- listing -----

    def list_volumes(self):
        """Return ``(name, source)`` for every mounted volume.

        ``source`` is the host path of a host-backed volume, otherwise the
        handler type (``ram``, ``nil``, ...). Sorted by name for a stable
        listing.
        """
        result = []
        for volume in self.path_mgr.get_vol_mgr().get_all_volumes():
            source = volume.get_path()
            if source is None:
                source = volume.get_cfg().get("handler", "hostfs")
            result.append((volume.get_name(), source))
        result.sort(key=lambda item: item[0].lower())
        return result

    # ----- mount -----

    def mount(self, spec):
        """Mount a volume from a ``-V`` style spec.

        The spec is ``name:source?options``; the whole string is handed to the
        volume manager unchanged, so every ``-V`` feature works. Returns the
        new :class:`~amitools.vamos.path.volume.Volume`. Raises
        :class:`PathControlError` on any failure, leaving no half state.
        """
        parsed = self._parse_spec(spec)
        name = parsed.get_name()
        self._validate_new_name(name)
        dos_impl = self._dos_impl()
        if dos_impl is None:
            raise PathControlError("mount: DOS is not available yet")
        vol_mgr = self.path_mgr.get_vol_mgr()
        volume = vol_mgr.add_volume(parsed)
        if volume is None:
            raise PathControlError("can't mount '%s': invalid volume spec" % name)
        # from here on roll back the already-done steps on failure
        try:
            handler = self.handler_mgr.bind_volume(volume)
        except Exception as e:
            vol_mgr.del_volume(name)
            raise PathControlError("can't mount '%s': %s" % (name, e)) from e
        # a transport handler (packet/native) needs a live 68k transport; only
        # the in-process handlers can be created at run time
        if getattr(handler, "attach_transport", None) is not None:
            self._rollback(dos_impl, name, volume)
            raise PathControlError(
                "can't mount '%s': the '%s' handler is not supported at run time"
                % (name, volume.get_cfg().get("handler", "?"))
            )
        file_mgr = dos_impl.file_mgr
        dispatcher = self.handler_mgr.bind_dispatcher(
            name, file_mgr.port_mgr, file_mgr.mem, file_mgr._make_decoder
        )
        if dispatcher is None:
            self._rollback(dos_impl, name, volume)
            raise PathControlError(
                "can't mount '%s': handler has no packet port" % name
            )
        try:
            dos_impl.dos_list.publish_volume(name, dispatcher.port)
        except ValueError as e:
            self._rollback(dos_impl, name, volume)
            raise PathControlError("can't mount '%s': %s" % (name, e)) from e
        dos_impl.update_dos_list_head()
        # a non-host volume cannot create its ?create assign dirs during path
        # setup; create the ones that now resolve on the new volume
        self.handler_mgr.create_deferred_assign_dirs(volume_name=name)
        log_path.info("mounted volume: %s", volume)
        return volume

    def _rollback(self, dos_impl, name, volume):
        """undo the mount steps done so far (best effort)"""
        try:
            dos_impl.dos_list.unpublish_volume(name)
            dos_impl.update_dos_list_head()
        except Exception:
            log_path.warning("mount rollback: unpublish '%s' failed", name)
        self.handler_mgr.detach_dispatcher(name)
        self.handler_mgr.unregister(name)
        self.path_mgr.get_vol_mgr().del_volume(name)

    def _parse_spec(self, spec):
        if isinstance(spec, Spec):
            return spec
        try:
            return Spec.parse(spec)
        except ValueError as e:
            raise PathControlError("invalid volume spec '%s': %s" % (spec, e)) from e

    def _validate_new_name(self, name):
        if not self._is_valid_name(name):
            raise PathControlError("invalid volume name '%s'" % name)
        if self.path_mgr.get_vol_mgr().is_volume(name):
            raise PathControlError("volume '%s' already exists" % name)
        if self.path_mgr.get_assign_mgr().is_assign(name):
            raise PathControlError("'%s' is already an assign" % name)
        if self.handler_mgr.get_handler(name) is not None:
            raise PathControlError("'%s' is already a device" % name)

    # ----- unmount -----

    def unmount(self, name, force=False, cwd=None):
        """Unmount a volume mounted at run time.

        Refuses while the volume is in use. An open lock or file on the volume
        is always a refusal; the current directory or an assign pointing into
        the volume is refused unless ``force`` is set. A forced unmount leaves
        such assigns dangling and returns a warning for each. Raises
        :class:`PathControlError` on failure.
        """
        name = self._clean_name(name)
        vol_mgr = self.path_mgr.get_vol_mgr()
        if not vol_mgr.is_volume(name):
            raise PathControlError("unknown volume '%s'" % name)
        dos_impl = self._dos_impl()
        if dos_impl is None:
            raise PathControlError("unmount: DOS is not available yet")
        lo_name = name.lower()

        # the process cwd is held as a lock too, but it is a soft use: skip it
        # here so ?force can override it
        open_use = self._find_open_use(dos_impl, lo_name, self._cwd_lock(dos_impl))
        if open_use is not None:
            raise PathControlError(
                "can't unmount '%s': %s is still open" % (name, open_use)
            )
        cwd_use = self._cwd_on_volume(dos_impl, lo_name, cwd)
        assign_use = self._assigns_on_volume(lo_name)
        warnings = []
        if not force:
            if cwd_use is not None:
                raise PathControlError(
                    "can't unmount '%s': current dir '%s' is on the volume"
                    % (name, cwd_use)
                )
            if assign_use:
                raise PathControlError(
                    "can't unmount '%s': assign '%s' points into the volume"
                    % (name, assign_use[0])
                )
        elif assign_use:
            warnings.append(
                "unmount: assign '%s' now dangles" % "', '".join(assign_use)
            )

        # tear down: DOS list -> dispatcher -> handler -> volume
        dos_impl.dos_list.unpublish_volume(name)
        dos_impl.update_dos_list_head()
        self.handler_mgr.detach_dispatcher(name)
        handler = self.handler_mgr.get_handler(name)
        if handler is not None:
            shutdown = getattr(handler, "shutdown", None)
            if shutdown is not None:
                shutdown()
        self.handler_mgr.unregister(name)
        vol_mgr.del_volume(name)
        log_path.info("unmounted volume: %s", name)
        return warnings

    def _find_open_use(self, dos_impl, lo_name, skip_lock=None):
        """a description of an open lock/file on the volume, or None"""
        skip = self._dos_list_locks(dos_impl)
        if skip_lock is not None:
            skip.add(id(skip_lock))
        instance = self._instance_for_name(lo_name)
        if instance is not None:
            # the instance *is* the mount, so every lock/file it owns is on the
            # volume: no path matching is needed
            return self._instance_open_use(instance, skip)
        # a device-only node (a floppy unit with no mounted handler) has no
        # instance; fall back to matching every open lock/file by path
        return self._global_open_use(dos_impl, lo_name, skip)

    def _instance_for_name(self, name):
        """the default handler instance of a volume/device name (or None)"""
        get = getattr(self.handler_mgr, "get_default_instance", None)
        if get is None:
            return None
        return get(name)

    @staticmethod
    def _instance_open_use(instance, skip):
        """a description of an open lock/file the instance owns, or None"""
        for lock in instance.locks:
            if id(lock) in skip:
                continue
            return "lock '%s'" % lock.ami_path
        for fh in instance.files:
            return "file '%s'" % fh.ami_path
        return None

    def _global_open_use(self, dos_impl, lo_name, skip):
        """fallback: match every open lock/file against the volume by path"""
        for lock in dos_impl.lock_mgr.all_locks():
            if id(lock) in skip:
                continue
            if self._path_on_volume(lock.ami_path, lo_name):
                return "lock '%s'" % lock.ami_path
        for fh in dos_impl.file_mgr.all_files():
            if self._path_on_volume(fh.ami_path, lo_name):
                return "file '%s'" % fh.ami_path
        return None

    def _cwd_on_volume(self, dos_impl, lo_name, cwd):
        if cwd is None:
            cwd = self._current_cwd()
        if cwd is None:
            return None
        if self._path_on_volume(cwd, lo_name):
            return cwd
        return None

    def _assigns_on_volume(self, lo_name):
        """names of assigns whose paths resolve onto the volume"""
        result = []
        for assign in self.path_mgr.get_assign_mgr().assigns:
            for path in assign.get_assigns():
                if self._path_on_volume(path, lo_name):
                    result.append(assign.get_name())
                    break
        return result


class AssignController(_PathController):
    """Add and remove assigns at run time."""

    # ----- listing -----

    def list_assigns(self):
        """Return ``(name, [paths])`` for every assign, sorted by name."""
        result = []
        for assign in self.path_mgr.get_assign_mgr().assigns:
            result.append((assign.get_name(), list(assign.get_assigns())))
        result.sort(key=lambda item: item[0].lower())
        return result

    # ----- assign -----

    def assign(self, spec):
        """Add or replace an assign from a ``-a`` style spec.

        The spec is ``name:path[+path]?options``. A ``+``-joined multi-assign
        may be created from scratch (not only appended to an existing one).
        An existing assign of the same name is replaced. Returns the new DOS
        list entry. Raises :class:`PathControlError` on failure.
        """
        parsed = self._parse_spec(spec)
        name = parsed.get_name()
        self._validate_new_name(name)
        paths = list(parsed.get_src_list())
        cfg = parsed.get_cfg()
        assign_mgr = self.path_mgr.get_assign_mgr()
        if parsed.get_append() and assign_mgr.is_assign(name):
            existing = assign_mgr.get_assign(name)
            paths = list(existing.get_assigns()) + paths
            if not cfg:
                cfg = existing.get_cfg()
        self._validate_paths(paths)
        dos_impl = self._dos_impl()
        if dos_impl is None:
            raise PathControlError("assign: DOS is not available yet")
        entry = dos_impl.dos_list.set_assign_paths(name, paths, cfg)
        if entry is None:
            raise PathControlError("can't assign '%s': name is in use" % name)
        dos_impl.update_dos_list_head()
        # a non-host volume cannot create its ?create assign dirs during path
        # setup; create the ones that now resolve
        self.handler_mgr.create_deferred_assign_dirs()
        log_path.info("assign '%s': %r", name, paths)
        return entry

    def _parse_spec(self, spec):
        if isinstance(spec, Spec):
            return spec
        try:
            return Spec.parse(spec)
        except ValueError as e:
            raise PathControlError("invalid assign spec '%s': %s" % (spec, e)) from e

    def _validate_new_name(self, name):
        if not self._is_valid_name(name):
            raise PathControlError("invalid assign name '%s'" % name)
        if self.path_mgr.get_vol_mgr().is_volume(name):
            raise PathControlError("'%s' is already a volume" % name)
        if self.handler_mgr.get_handler(name) is not None:
            raise PathControlError("'%s' is already a device" % name)

    def _validate_paths(self, paths):
        if not paths:
            raise PathControlError("assign has no path")
        assign_mgr = self.path_mgr.get_assign_mgr()
        vol_mgr = self.path_mgr.get_vol_mgr()
        for path in paths:
            for volpath in assign_mgr.resolve_assigns(str(path), as_list=True):
                split = assign_mgr._split_volume_remainder(str(volpath))
                if split is None:
                    raise PathControlError("assign path '%s' is not absolute" % path)
                vol_name = split[0]
                if (
                    vol_mgr.get_volume(vol_name) is None
                    and self.handler_mgr.get_handler(vol_name) is None
                ):
                    raise PathControlError(
                        "assign path '%s': unknown volume '%s'" % (path, vol_name)
                    )

    # ----- unassign -----

    def unassign(self, name, allow_auto=False):
        """Remove an assign.

        Refuses while the current directory or an open lock/file lies inside
        the assigned path(s). An auto-assign (a startup ``c:``/``s:``/...)
        is only removed with ``allow_auto`` (``?auto``). Raises
        :class:`PathControlError` on failure.
        """
        name = self._clean_name(name)
        assign_mgr = self.path_mgr.get_assign_mgr()
        if not assign_mgr.is_assign(name):
            raise PathControlError("unknown assign '%s'" % name)
        if not allow_auto and self._is_auto_assign(name):
            raise PathControlError("'%s' is an auto-assign (use '?auto')" % name)
        dos_impl = self._dos_impl()
        if dos_impl is None:
            raise PathControlError("unassign: DOS is not available yet")
        targets = self._target_volpaths(assign_mgr.get_assign(name).get_assigns())

        cwd = self._current_cwd()
        if cwd is not None and self._is_under(self._volpaths(cwd), targets):
            raise PathControlError(
                "can't unassign '%s': current dir '%s' is inside it" % (name, cwd)
            )
        use = self._find_open_under(dos_impl, targets)
        if use is not None:
            raise PathControlError("can't unassign '%s': %s is inside it" % (name, use))

        dos_impl.dos_list.remove_assign(name)
        dos_impl.update_dos_list_head()
        log_path.info("unassigned '%s'", name)
        return True

    def _is_auto_assign(self, name):
        auto = {a.lower() for a in (getattr(self.path_mgr, "auto_assigns", None) or [])}
        auto.add("sys")
        return name.lower() in auto

    def _volpaths(self, ami_path):
        assign_mgr = self.path_mgr.get_assign_mgr()
        return [str(p) for p in assign_mgr.resolve_assigns(str(ami_path), as_list=True)]

    def _target_volpaths(self, assign_paths):
        result = []
        for path in assign_paths:
            result += self._volpaths(path)
        return result

    @staticmethod
    def _is_under(cand_paths, target_paths):
        for cand in cand_paths:
            for target in target_paths:
                if AssignController._path_prefix(target, cand):
                    return True
        return False

    @staticmethod
    def _path_prefix(base, path):
        b = base.lower()
        p = path.lower()
        if b == p:
            return True
        if b.endswith(":") or b.endswith("/"):
            return p.startswith(b)
        return p.startswith(b + "/")

    def _find_open_under(self, dos_impl, targets):
        """a description of an open lock/file inside the targets, or None"""
        skip = self._dos_list_locks(dos_impl)
        lock_mgr = dos_impl.lock_mgr
        for lock in lock_mgr.all_locks():
            if id(lock) in skip:
                continue
            if self._is_under(self._volpaths(lock.ami_path), targets):
                return "lock '%s'" % lock.ami_path
        for fh in dos_impl.file_mgr.all_files():
            if self._is_under(self._volpaths(fh.ami_path), targets):
                return "file '%s'" % fh.ami_path
        return None
