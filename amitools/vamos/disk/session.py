"""Lifecycle and DOS registration for disk images exposed by vamos."""

from dataclasses import dataclass

from amitools.vamos.libstructs import DosEnvecStruct, FileSysStartupMsgStruct

from .backend import FLOPPY_DEVICE, SCSI_DEVICE, open_disk_backend
from .spec import DiskSpec

# the real Amiga has four floppy drives (DF0..DF3)
MAX_FLOPPY_UNIT = 3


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
    ):
        self.default_read_only = read_only
        self.debug = debug
        self.acknowledge_read_only_writes = acknowledge_read_only_writes
        self.acknowledge_unsupported_commands = acknowledge_unsupported_commands
        # keyed by (device, unit): each device has its own unit namespace
        self._units = {}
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
        elif isinstance(cfg, dict):
            disks = cfg.get("disks") or []
            floppies = cfg.get("floppies") or []
        else:
            disks = getattr(cfg, "disks", None) or []
            floppies = getattr(cfg, "floppies", None) or []
        session = cls(disks, read_only=True, debug=debug)
        for image in floppies:
            session.add_floppy(image)
        return session

    def _next_unit(self, device):
        unit = 0
        while (device, unit) in self._units:
            unit += 1
        return unit

    def _check_unit(self, device, unit):
        if unit < 0:
            raise ValueError("disk unit must not be negative")
        if device == FLOPPY_DEVICE and unit > MAX_FLOPPY_UNIT:
            raise ValueError(
                "floppy unit %d out of range (0..%d)" % (unit, MAX_FLOPPY_UNIT)
            )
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
        """Register this session's block devices with an initialized manager."""
        from amitools.vamos.lib.ScsiDevice import ScsiDevice
        from amitools.vamos.lib.TrackdiskDevice import TrackdiskDevice

        if self._installed:
            raise RuntimeError("disk devices are already installed")
        devices = self.get_devices()
        if SCSI_DEVICE in devices:
            setup_lib_manager.lib_mgr.add_impl_cls(
                SCSI_DEVICE,
                lambda: ScsiDevice(
                    self.provider(SCSI_DEVICE),
                    debug=self.debug,
                    acknowledge_read_only_writes=self.acknowledge_read_only_writes,
                    acknowledge_unsupported_commands=self.acknowledge_unsupported_commands,
                ),
            )
        if FLOPPY_DEVICE in devices:
            setup_lib_manager.lib_mgr.add_impl_cls(
                FLOPPY_DEVICE,
                lambda: TrackdiskDevice(
                    self.provider(FLOPPY_DEVICE),
                    debug=self.debug,
                ),
            )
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
        alloc = dos_impl.alloc
        dos_list = dos_impl.dos_list
        self._dos_impl = dos_impl
        try:
            for unit_device, unit, disk_unit in self.iter_units():
                backend = disk_unit.backend
                node_device = device if device is not None else unit_device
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
                        startup, device_name = self._alloc_startup(
                            alloc, unit, env, node_device
                        )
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
                        _DosDeviceResources(dos_list, entry, env, startup, device_name)
                    )
            dos_impl.update_dos_list_head()
        except Exception:
            self.release_dos(dos_impl)
            raise

    def release_dos(self, dos_impl=None):
        if dos_impl is None:
            dos_impl = self._dos_impl
        for resources in reversed(self._dos_resources):
            # The session owns these allocations even if another caller
            # has already detached the node from the maintained DOS list.
            resources.dos_list.remove_entry(resources.entry)
            resources.dos_list.free_entry(resources.entry)
            resources.startup.free()
            resources.env.free()
            alloc = getattr(dos_impl, "alloc", None)
            if alloc is None:
                alloc = resources.dos_list.alloc
            alloc.free_bstr(resources.device_name)
        self._dos_resources = []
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
