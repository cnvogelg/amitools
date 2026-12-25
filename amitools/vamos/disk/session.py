"""Lifecycle and DOS registration for disk images exposed by vamos."""

from dataclasses import dataclass

from amitools.vamos.libstructs import DosEnvecStruct, FileSysStartupMsgStruct

from .backend import EmptyFloppy, FLOPPY_DEVICE, SCSI_DEVICE, open_disk_backend
from .spec import DiskSpec

# the real Amiga has four floppy drives (DF0..DF3)
MAX_FLOPPY_UNIT = 3
# the largest number of trackdisk drives that can be configured (DF0..DF3)
MAX_FLOPPY_DRIVES = MAX_FLOPPY_UNIT + 1


@dataclass
class _DiskUnit:
    unit: int
    backend: object
    owned: bool
    device: str = SCSI_DEVICE
    is_open: bool = False


@dataclass
class _DosDeviceResources:
    dos_list: object
    entry: object
    env: object
    startup: object
    device_name: object
    # the (device, unit) key the node was published for, so a single unit's
    # nodes can be un-published at run time (``detach``)
    key: object = None


class _DeviceBackendProvider:
    """expose one device's unit namespace to a vamos block device.

    ``ScsiDevice``/``TrackdiskDevice`` expect a provider with
    ``get_backend(unit)``. A session holds several devices (``scsi.device``,
    ``trackdisk.device``) whose unit numbers are independent, so each device
    gets its own thin provider view of the session.
    """

    def __init__(self, session, device):
        self._session = session
        self._device = device

    def get_backend(self, unit):
        return self._session.get_backend(unit, device=self._device)


class _TrackdiskBackendProvider:
    """expose the ``trackdisk.device`` unit namespace to the floppy device.

    Unlike a hard disk, a floppy drive exists whether or not it holds a disk,
    so ``get_backend(unit)`` returns an :class:`EmptyFloppy` for a valid but
    empty unit and ``None`` only for a unit outside the configured drives. The
    disk-change counter is kept in the session so it survives a backend swap.
    """

    def __init__(self, session):
        self._session = session

    def get_backend(self, unit):
        return self._session.get_trackdisk_backend(unit)

    def get_change_num(self, unit):
        return self._session.get_change_num(unit, FLOPPY_DEVICE)


def _set_field(struct, name, value):
    field = getattr(struct, name)
    if hasattr(field, "val"):
        field.val = value
    elif hasattr(field, "aptr"):
        field.aptr = value
    elif hasattr(field, "bptr"):
        field.bptr = value
    else:
        field.set(value)


def _close_backend(backend):
    """release a backend whose open failed, ignoring a secondary error"""
    try:
        backend.close()
    except Exception:
        pass


class DiskSession:
    """Own the disk resources associated with one vamos invocation."""

    def __init__(
        self,
        images=None,
        *,
        read_only=True,
        debug=False,
        acknowledge_read_only_writes=False,
        acknowledge_unsupported_commands=False,
        num_floppy_drives=MAX_FLOPPY_DRIVES,
        scsi_device=True,
    ):
        self.default_read_only = read_only
        self.debug = debug
        self.acknowledge_read_only_writes = acknowledge_read_only_writes
        self.acknowledge_unsupported_commands = acknowledge_unsupported_commands
        self.num_floppy_drives = self._check_num_floppy_drives(num_floppy_drives)
        self.scsi_device = self._check_scsi_device(scsi_device)
        # keyed by (device, unit): each device has its own unit namespace
        self._units = {}
        # per-unit disk-change counter and the shared empty-drive backends
        self._change_nums = {}
        self._empty_floppies = {}
        # (device, unit) keys whose DOS node is published
        self._published_dos_units = set()
        # (device, unit) -> the DOS device names published for the unit
        self._dos_unit_names = {}
        self._dos_resources = []
        self._dos_impl = None
        self._installed = False
        if images:
            for image in images:
                self.add_image(image)

    @classmethod
    def from_config(cls, cfg, *, debug=False):
        if cfg is None:
            disks, floppies = [], []
            num_floppy_drives = MAX_FLOPPY_DRIVES
            scsi_device = True
        elif isinstance(cfg, dict):
            disks = cfg.get("disks") or []
            floppies = cfg.get("floppies") or []
            num_floppy_drives = cfg.get("num_floppy_drives")
            if num_floppy_drives is None:
                num_floppy_drives = MAX_FLOPPY_DRIVES
            scsi_device = cfg.get("scsi_device")
            if scsi_device is None:
                scsi_device = True
        else:
            disks = getattr(cfg, "disks", None) or []
            floppies = getattr(cfg, "floppies", None) or []
            num_floppy_drives = getattr(cfg, "num_floppy_drives", None)
            if num_floppy_drives is None:
                num_floppy_drives = MAX_FLOPPY_DRIVES
            scsi_device = getattr(cfg, "scsi_device", None)
            if scsi_device is None:
                scsi_device = True
        if not scsi_device and disks:
            raise ValueError(
                "disk images need scsi.device; --no-scsi-device "
                "(scsi_device=false) is incompatible with --disk"
            )
        session = cls(
            disks,
            read_only=True,
            debug=debug,
            num_floppy_drives=num_floppy_drives,
            scsi_device=scsi_device,
        )
        for image in floppies:
            session.add_floppy(image)
        return session

    @staticmethod
    def _check_num_floppy_drives(num):
        """validate the configured trackdisk drive count (``0..4``)"""
        if isinstance(num, bool) or not isinstance(num, int):
            raise ValueError(
                "num_floppy_drives must be a number (0..%d)" % MAX_FLOPPY_DRIVES
            )
        if num < 0 or num > MAX_FLOPPY_DRIVES:
            raise ValueError(
                "num_floppy_drives %d out of range (0..%d)" % (num, MAX_FLOPPY_DRIVES)
            )
        return num

    @staticmethod
    def _check_scsi_device(value):
        """validate the ``scsi_device`` flag (a bool)"""
        if not isinstance(value, bool):
            raise ValueError("scsi_device must be a boolean")
        return value

    def max_floppy_unit(self):
        """the highest usable trackdisk unit (``-1`` when no drives exist)"""
        return self.num_floppy_drives - 1

    def floppy_unit_error(self, unit):
        """a user-facing message for a unit outside the configured drives"""
        max_unit = self.max_floppy_unit()
        if max_unit < 0:
            return "no floppy drives configured"
        return "floppy unit %d out of range (0..%d)" % (unit, max_unit)

    def _next_unit(self, device):
        unit = 0
        while (device, unit) in self._units:
            unit += 1
        return unit

    def _check_unit(self, device, unit):
        if unit < 0:
            raise ValueError("disk unit must not be negative")
        if device == FLOPPY_DEVICE and unit > self.max_floppy_unit():
            raise ValueError(self.floppy_unit_error(unit))
        if (device, unit) in self._units:
            raise ValueError("%s unit %d is already configured" % (device, unit))

    def add_image(
        self,
        image,
        *,
        read_only=None,
        block_size=None,
        unit=None,
        device=SCSI_DEVICE,
        name=None,
    ):
        spec = DiskSpec.parse(image)
        if read_only is None:
            read_only = spec.read_only
        if read_only is None:
            read_only = self.default_read_only
        if unit is None:
            unit = spec.unit
        if unit is None:
            unit = self._next_unit(device)
        self._check_unit(device, unit)
        if name is None:
            name = spec.options.get("name")
        if name is None and device == FLOPPY_DEVICE:
            name = "DF%d" % unit
        options = spec.factory_options()
        if block_size is not None:
            options.setdefault("bs", block_size)
        backend = open_disk_backend(
            spec.path,
            read_only=read_only,
            options=options,
            unit=unit,
            device=device,
            name=name,
        )
        return self.add_backend(backend, unit=unit, device=device, owned=True)

    def add_floppy(self, image, *, read_only=None, unit=None, name=None):
        """mount a floppy image on ``trackdisk.device`` as ``DF<unit>``"""
        return self.add_image(
            image,
            read_only=read_only,
            unit=unit,
            device=FLOPPY_DEVICE,
            name=name,
        )

    def add_backend(self, backend, *, unit=None, device=SCSI_DEVICE, owned=False):
        if unit is None:
            unit = self._next_unit(device)
        self._check_unit(device, unit)
        self._units[(device, unit)] = _DiskUnit(unit, backend, owned, device)
        return unit

    def set_backend(self, unit, backend, *, device=SCSI_DEVICE, owned=False):
        key = (device, unit)
        old = self._units.get(key)
        if old is not None and old.owned and old.is_open and old.backend is not backend:
            old.backend.close()
        self._units[key] = _DiskUnit(unit, backend, owned, device)

    # ----- runtime floppy insert/eject -----

    def floppy_units(self):
        """every usable trackdisk unit (``DF0``..``DF<n-1>``), present or not"""
        return tuple(range(self.num_floppy_drives))

    def has_floppy(self, unit):
        """is a disk inserted in the trackdisk unit?"""
        return (FLOPPY_DEVICE, unit) in self._units

    def get_change_num(self, unit, device=FLOPPY_DEVICE):
        """the disk-change counter of a unit (0 until its first change)"""
        return self._change_nums.get((device, unit), 0)

    def bump_change_num(self, unit, device=FLOPPY_DEVICE):
        """advance the disk-change counter of a unit and return the new value"""
        key = (device, unit)
        value = self._change_nums.get(key, 0) + 1
        self._change_nums[key] = value
        return value

    def get_trackdisk_backend(self, unit):
        """the backend of a floppy unit: the inserted disk or an empty drive

        Returns ``None`` only for a unit outside the configured drives
        (``0..num_floppy_drives-1``); a valid but empty unit yields a shared
        :class:`~amitools.vamos.disk.backend.EmptyFloppy` so opening the unit
        succeeds and I/O reports "no disk".
        """
        if unit < 0 or unit > self.max_floppy_unit():
            return None
        disk_unit = self._units.get((FLOPPY_DEVICE, unit))
        if disk_unit is not None:
            return disk_unit.backend
        empty = self._empty_floppies.get(unit)
        if empty is None:
            empty = EmptyFloppy("DF%d" % unit)
            self._empty_floppies[unit] = empty
        return empty

    def insert_floppy(self, unit, image, *, read_only=None, name=None):
        """insert an image into a ``trackdisk.device`` unit at run time.

        Any disk already in the unit is ejected first and the unit's
        disk-change counter is advanced. The new backend is opened before the
        old disk is dropped, so a failed insert leaves the current disk in
        place. Returns the unit number.
        """
        self._check_floppy_unit(unit)
        spec = DiskSpec.parse(image)
        if read_only is None:
            read_only = spec.read_only
        if read_only is None:
            read_only = self.default_read_only
        if name is None:
            name = spec.options.get("name")
        if name is None:
            name = "DF%d" % unit
        options = spec.factory_options()
        backend = open_disk_backend(
            spec.path,
            read_only=read_only,
            options=options,
            unit=unit,
            device=FLOPPY_DEVICE,
            name=name,
        )
        try:
            backend.open()
        except Exception:
            _close_backend(backend)
            raise
        self._remove_floppy(unit)
        self._units[(FLOPPY_DEVICE, unit)] = _DiskUnit(
            unit, backend, True, FLOPPY_DEVICE, is_open=True
        )
        self.bump_change_num(unit)
        return unit

    def eject_floppy(self, unit):
        """eject the disk from a ``trackdisk.device`` unit at run time.

        Advances the disk-change counter. Raises ``ValueError`` for an invalid
        unit or a unit that already holds no disk.
        """
        self._check_floppy_unit(unit)
        if (FLOPPY_DEVICE, unit) not in self._units:
            raise ValueError("no disk in floppy unit %d" % unit)
        self._remove_floppy(unit)
        self.bump_change_num(unit)

    def _check_floppy_unit(self, unit):
        if not isinstance(unit, int) or isinstance(unit, bool):
            raise ValueError("floppy unit must be a number")
        if unit < 0 or unit > self.max_floppy_unit():
            raise ValueError(self.floppy_unit_error(unit))

    def _remove_floppy(self, unit):
        disk_unit = self._units.pop((FLOPPY_DEVICE, unit), None)
        if disk_unit is not None and disk_unit.owned and disk_unit.is_open:
            disk_unit.backend.close()
            disk_unit.is_open = False

    # ----- runtime scsi attach/detach -----

    def scsi_units(self):
        """every configured ``scsi.device`` unit"""
        return self.get_units(SCSI_DEVICE)

    def has_scsi_unit(self, unit):
        """is a disk attached to the ``scsi.device`` unit?"""
        return (SCSI_DEVICE, unit) in self._units

    def attach_disk(self, image, *, read_only=None, unit=None, name=None):
        """attach an image to a ``scsi.device`` unit at run time.

        The image is the same ``IMAGE?opts`` spec a ``--disk`` value accepts;
        the unit is pinned by ``?unit=N`` or auto-assigned from the lowest free
        number. The backend is opened before it is registered, so a failed
        attach leaves the session unchanged. Returns the unit number.
        """
        if not self.scsi_device:
            raise ValueError("scsi.device is disabled")
        spec = DiskSpec.parse(image)
        if read_only is None:
            read_only = spec.read_only
        if read_only is None:
            read_only = self.default_read_only
        if unit is None:
            unit = spec.unit
        if unit is None:
            unit = self._next_unit(SCSI_DEVICE)
        self._check_unit(SCSI_DEVICE, unit)
        if name is None:
            name = spec.options.get("name")
        options = spec.factory_options()
        backend = open_disk_backend(
            spec.path,
            read_only=read_only,
            options=options,
            unit=unit,
            device=SCSI_DEVICE,
            name=name,
        )
        try:
            backend.open()
        except Exception:
            _close_backend(backend)
            raise
        self._units[(SCSI_DEVICE, unit)] = _DiskUnit(
            unit, backend, True, SCSI_DEVICE, is_open=True
        )
        return unit

    def detach_disk(self, unit):
        """remove the image from a ``scsi.device`` unit at run time.

        Raises ``ValueError`` for an unknown unit. The DOS nodes are left
        untouched; the caller un-publishes them through :meth:`remove_dos_unit`.
        """
        self._check_scsi_unit(unit)
        key = (SCSI_DEVICE, unit)
        disk_unit = self._units.pop(key, None)
        if disk_unit is None:
            raise ValueError("no disk in scsi.device unit %d" % unit)
        if disk_unit.owned and disk_unit.is_open:
            disk_unit.backend.close()
            disk_unit.is_open = False

    def _check_scsi_unit(self, unit):
        if not isinstance(unit, int) or isinstance(unit, bool):
            raise ValueError("scsi unit must be a number")
        if unit < 0:
            raise ValueError("scsi unit must not be negative")

    def get_backend(self, unit, device=SCSI_DEVICE):
        disk_unit = self._units.get((device, unit))
        return disk_unit.backend if disk_unit is not None else None

    def get_units(self, device=SCSI_DEVICE):
        return tuple(sorted(u for (dev, u) in self._units if dev == device))

    def get_devices(self):
        """the block devices that have at least one configured unit"""
        return tuple(sorted({device for (device, _) in self._units}))

    def iter_units(self):
        """yield ``(device, unit, _DiskUnit)`` in a deterministic order"""
        for key in sorted(self._units):
            yield key[0], key[1], self._units[key]

    def has_units(self):
        return bool(self._units)

    def provider(self, device):
        """a backend provider for one block device's unit namespace"""
        if device == FLOPPY_DEVICE:
            return _TrackdiskBackendProvider(self)
        return _DeviceBackendProvider(self, device)

    def open(self):
        opened = []
        try:
            for _, _, disk_unit in self.iter_units():
                if disk_unit.owned and not disk_unit.is_open:
                    disk_unit.backend.open()
                    disk_unit.is_open = True
                    opened.append(disk_unit)
        except Exception:
            for disk_unit in reversed(opened):
                disk_unit.backend.close()
                disk_unit.is_open = False
            raise
        return self

    def install_devices(self, setup_lib_manager):
        """Register this session's block devices with an initialized manager.

        ``scsi.device`` is installed as the real device whenever it is enabled
        (``scsi_device``, default on), even with no units, so a runtime
        ``attach`` can reach it from a cold start; with ``scsi_device`` off the
        device is removed entirely, so ``OpenDevice("scsi.device")`` fails and
        no ``--disk`` unit can be used. ``trackdisk.device`` is installed as the
        real floppy device whenever at least one drive is configured, because
        its units exist (empty) whether or not a disk is inserted and a runtime
        ``insert`` has to reach it. With ``num_floppy_drives == 0`` no trackdisk
        device is installed at all: the default stub is removed so
        ``OpenDevice("trackdisk.device")`` fails and no ``DFx:`` unit exists.
        """
        from amitools.vamos.dev.scsi_device import ScsiDevice
        from amitools.vamos.dev.trackdisk_device import TrackdiskDevice

        if self._installed:
            raise RuntimeError("disk devices are already installed")
        if self.scsi_device:
            setup_lib_manager.lib_mgr.add_impl_cls(
                SCSI_DEVICE,
                lambda: ScsiDevice(
                    self.provider(SCSI_DEVICE),
                    debug=self.debug,
                    acknowledge_read_only_writes=self.acknowledge_read_only_writes,
                    acknowledge_unsupported_commands=self.acknowledge_unsupported_commands,
                ),
            )
        else:
            # drop any default stub so the device is entirely absent
            setup_lib_manager.lib_mgr.remove_impl_cls(SCSI_DEVICE)
        if self.num_floppy_drives > 0:
            setup_lib_manager.lib_mgr.add_impl_cls(
                FLOPPY_DEVICE,
                lambda: TrackdiskDevice(
                    self.provider(FLOPPY_DEVICE),
                    debug=self.debug,
                ),
            )
        else:
            # drop the default stub so the device is entirely absent
            setup_lib_manager.lib_mgr.remove_impl_cls(FLOPPY_DEVICE)
        self._installed = True

    def _alloc_dos_env(self, alloc, source):
        env = alloc.alloc_astruct(DosEnvecStruct, label="DosEnvec")
        values = {
            "de_TableSize": getattr(source, "size", 0) or 16,
            "de_SizeBlock": source.block_size,
            "de_SecOrg": source.sec_org,
            "de_Surfaces": source.surfaces,
            "de_SectorPerBlock": source.sec_per_blk,
            "de_BlocksPerTrack": source.blk_per_trk,
            "de_Reserved": source.reserved,
            "de_PreAlloc": source.pre_alloc,
            "de_Interleave": source.interleave,
            "de_LowCyl": source.low_cyl,
            "de_HighCyl": source.high_cyl,
            "de_NumBuffers": source.num_buffer,
            "de_BufMemType": source.buf_mem_type,
            "de_MaxTransfer": source.max_transfer,
            "de_Mask": source.mask,
            "de_BootPri": source.boot_pri,
            "de_DosType": source.dos_type,
            "de_Baud": source.baud,
            "de_Control": source.control,
            "de_BootBlocks": source.boot_blocks,
        }
        for name, value in values.items():
            _set_field(env, name, value)
        return env

    def _alloc_startup(self, alloc, unit, env, device):
        device_name = alloc.alloc_bstr(device, label="DiskDeviceName")
        startup = None
        try:
            startup = alloc.alloc_astruct(
                FileSysStartupMsgStruct, label="FileSysStartupMsg"
            )
            _set_field(startup, "fssm_Unit", unit)
            _set_field(startup, "fssm_Device", device_name.addr)
            _set_field(startup, "fssm_Environ", env.addr)
            _set_field(startup, "fssm_Flags", 0)
            return startup, device_name
        except Exception:
            if startup is not None:
                startup.free()
            alloc.free_bstr(device_name)
            raise

    def install_dos(self, dos_impl, device=None):
        """Register every device's partitions as ``DLT_DEVICE`` entries.

        ``device`` overrides the block device named in each node; by default
        the owning device of each unit (``scsi.device``/``trackdisk.device``)
        is used.
        """
        if self._dos_resources:
            raise RuntimeError("DOS disk devices are already installed")
        self._dos_impl = dos_impl
        try:
            for unit_device, unit, disk_unit in self.iter_units():
                node_device = device if device is not None else unit_device
                self._publish_unit(dos_impl, unit, disk_unit.backend, node_device)
            dos_impl.update_dos_list_head()
        except Exception:
            self.release_dos(dos_impl)
            raise

    def add_dos_unit(self, dos_impl, unit, device=FLOPPY_DEVICE):
        """Publish the DOS node of one already-open unit at run time.

        Used by the runtime ``insert`` and ``attach``: a unit that had no
        ``--floppy``/``--disk`` entry at startup still gets its device node.
        Idempotent - a unit whose node is already published is left alone.
        Returns the new node name, or ``None`` when the unit has no disk or its
        node already exists.
        """
        key = (device, unit)
        if key in self._published_dos_units:
            return None
        disk_unit = self._units.get(key)
        if disk_unit is None:
            return None
        self._dos_impl = dos_impl
        names = self._publish_unit(dos_impl, unit, disk_unit.backend, device)
        dos_impl.update_dos_list_head()
        return names[0] if names else None

    def _publish_unit(self, dos_impl, unit, backend, device):
        """add the ``DLT_DEVICE`` entries of one unit; return their names"""
        alloc = dos_impl.alloc
        dos_list = dos_impl.dos_list
        names = []
        for dos_device in backend.dos_devices():
            name = dos_device.name.rstrip(":")
            if dos_list.get_device_by_name(name) is not None:
                # an explicit name must be unique; a defaulted raw
                # name may fall back to "<name><unit>"
                if dos_device.explicit_name:
                    raise ValueError("duplicate DOS device name: %s" % name)
                name = "%s%d" % (name, unit)
                if dos_list.get_device_by_name(name) is not None:
                    raise ValueError("duplicate DOS device name: %s" % name)
            env = self._alloc_dos_env(alloc, dos_device.dos_env)
            startup = None
            device_name = None
            try:
                startup, device_name = self._alloc_startup(alloc, unit, env, device)
                entry = dos_list.add_device(
                    name,
                    startup.addr >> 2,
                    task=0,
                    exclusive=bool(getattr(backend, "exclusive", False)),
                    unit=unit,
                )
            except Exception:
                if startup is not None:
                    startup.free()
                env.free()
                if device_name is not None:
                    alloc.free_bstr(device_name)
                raise
            self._dos_resources.append(
                _DosDeviceResources(
                    dos_list, entry, env, startup, device_name, (device, unit)
                )
            )
            names.append(name)
        self._published_dos_units.add((device, unit))
        self._dos_unit_names[(device, unit)] = names
        return names

    def dos_unit_names(self, unit, device=SCSI_DEVICE):
        """the DOS device names a published unit owns (empty when none)"""
        return tuple(self._dos_unit_names.get((device, unit), ()))

    def find_scsi_unit_by_dos_name(self, name):
        """the scsi unit that published the DOS device ``name``, or ``None``"""
        wanted = str(name).rstrip(":").lower()
        if not wanted:
            return None
        for (device, unit), names in self._dos_unit_names.items():
            if device != SCSI_DEVICE:
                continue
            for published in names:
                if published.rstrip(":").lower() == wanted:
                    return unit
        return None

    def remove_dos_unit(self, dos_impl, unit, device=SCSI_DEVICE):
        """Un-publish the DOS nodes of one unit (used by runtime ``detach``).

        A no-op for a unit whose nodes are not published. The other units' nodes
        and the maintained DOS list stay intact.
        """
        key = (device, unit)
        if key not in self._published_dos_units:
            return
        removed = []
        remaining = []
        for resources in self._dos_resources:
            if resources.key == key:
                removed.append(resources)
            else:
                remaining.append(resources)
        for resources in reversed(removed):
            self._free_dos_resource(dos_impl, resources)
        self._dos_resources = remaining
        self._published_dos_units.discard(key)
        self._dos_unit_names.pop(key, None)
        dos_impl.update_dos_list_head()

    def _free_dos_resource(self, dos_impl, resources):
        # The session owns these allocations even if another caller has already
        # detached the node from the maintained DOS list.
        resources.dos_list.remove_entry(resources.entry)
        resources.dos_list.free_entry(resources.entry)
        resources.startup.free()
        resources.env.free()
        alloc = getattr(dos_impl, "alloc", None)
        if alloc is None:
            alloc = resources.dos_list.alloc
        alloc.free_bstr(resources.device_name)

    def release_dos(self, dos_impl=None):
        if dos_impl is None:
            dos_impl = self._dos_impl
        for resources in reversed(self._dos_resources):
            self._free_dos_resource(dos_impl, resources)
        self._dos_resources = []
        self._published_dos_units = set()
        self._dos_unit_names = {}
        if dos_impl is not None:
            dos_impl.update_dos_list_head()
        self._dos_impl = None

    def close(self):
        first_error = None
        try:
            self.release_dos()
        except Exception as exc:
            first_error = exc
        for _, _, disk_unit in reversed(list(self.iter_units())):
            if not disk_unit.owned or not disk_unit.is_open:
                continue
            try:
                disk_unit.backend.close()
            except Exception as exc:
                if first_error is None:
                    first_error = exc
            finally:
                disk_unit.is_open = False
        if first_error is not None:
            raise first_error
