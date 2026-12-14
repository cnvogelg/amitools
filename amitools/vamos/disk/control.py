"""Runtime disk control: floppy insert/eject and hard-disk attach/detach.

:class:`DiskController` drives the block devices a :class:`DiskSession` owns
while vamos is running. On ``trackdisk.device`` it inserts and ejects floppies
(``DF0`` and up, one per configured drive): ``insert`` swaps the image in a unit
and ``eject`` removes it, each advancing the unit's disk-change counter. On
``scsi.device`` it attaches and detaches whole disk images at run time:
``attach`` opens a new unit (the same ``IMAGE?opts`` spec as ``--disk``) and
``detach`` removes one. A unit's DOS device node is published on the first
insert/attach, so a unit that had no ``--floppy``/``--disk`` entry at startup
still gets its node, and un-published again on ``detach``. It is driven by the
built-in ``vamos`` command and exposed on the command context as ``ctx.disk``.

The live ``dos_impl`` only exists once the base libraries are open, so the
controller resolves it lazily through the ``get_dos_impl`` callable passed by
``main``, like the runtime path controllers.
"""

from amitools.vamos.log import log_disk

from .backend import FLOPPY_DEVICE, SCSI_DEVICE


class DiskControlError(Exception):
    """a user-facing runtime floppy control error (insert/eject)"""


class DiskController:
    """Insert and eject floppy images on the trackdisk units at run time."""

    def __init__(self, session, get_dos_impl=None):
        self.session = session
        self._get_dos_impl = get_dos_impl

    def _dos_impl(self):
        if self._get_dos_impl is None:
            return None
        return self._get_dos_impl()

    # ----- listing -----

    def list_units(self):
        """``(unit, name, image)`` for every trackdisk unit.

        ``image`` is the host path of the inserted image, or ``None`` for an
        empty drive. The listing is in unit order (``DF0``..``DF3``).
        """
        result = []
        for unit in self.session.floppy_units():
            backend = self.session.get_backend(unit, FLOPPY_DEVICE)
            image = getattr(backend, "image", None)
            result.append((unit, "DF%d" % unit, str(image) if image else None))
        return result

    # ----- insert -----

    def insert(self, spec):
        """Insert an image into a trackdisk unit from a ``dfN:image`` spec.

        The unit name is ``dfN``/``N`` (``0``..``num_floppy_drives-1``); the image
        is the host path, with the same ``?opts`` (``?rw``/``?ro``/``?name=``) a
        ``--floppy`` value accepts. Returns the unit number. Raises
        :class:`DiskControlError` on failure, leaving the current disk in place.
        """
        unit, image = self._parse_unit_image(spec)
        try:
            self.session.insert_floppy(unit, image)
        except (ValueError, IOError, OSError) as e:
            raise DiskControlError("can't insert into DF%d: %s" % (unit, e)) from e
        self._publish_node(unit)
        log_disk.info("inserted '%s' into DF%d", image, unit)
        return unit

    def _publish_node(self, unit):
        """publish the unit's DOS node (no-op before the base libs are open)"""
        dos_impl = self._dos_impl()
        if dos_impl is None:
            return
        try:
            self.session.add_dos_unit(dos_impl, unit)
        except (RuntimeError, ValueError) as e:
            raise DiskControlError("can't publish DF%d: %s" % (unit, e)) from e

    # ----- eject -----

    def eject(self, name, force=False):
        """Eject the disk from a trackdisk unit named ``dfN``/``N``.

        Ejecting always succeeds, like pressing the button on a real drive; a
        guest that still holds the disk then sees "no disk" on its next access.
        When the unit is in use (an open lock or file) a warning is returned
        unless ``force`` is set. Raises :class:`DiskControlError` for an invalid
        unit or an empty drive.
        """
        unit = self._parse_unit(name)
        if not self.session.has_floppy(unit):
            raise DiskControlError("no disk in DF%d" % unit)
        warnings = []
        use = self._in_use(unit)
        if use is not None and not force:
            warnings.append(
                "eject: DF%d is in use (%s); the guest will see 'no disk'" % (unit, use)
            )
        self.session.eject_floppy(unit)
        log_disk.info("ejected DF%d", unit)
        return warnings

    def _in_use(self, unit):
        """a description of an open lock/file on the floppy unit, or ``None``"""
        return self._in_use_on_names(["df%d" % unit])

    def _in_use_on_names(self, names):
        """a description of an open lock/file on one of ``names``, or ``None``"""
        dos_impl = self._dos_impl()
        if dos_impl is None:
            return None
        names = [str(name).rstrip(":").lower() for name in names if name]
        if not names:
            return None
        skip = self._dos_list_locks(dos_impl)
        handler_mgr = getattr(dos_impl, "handler_mgr", None)
        unknown = []
        for name in names:
            instance = (
                handler_mgr.get_default_instance(name)
                if handler_mgr is not None
                else None
            )
            if instance is None:
                unknown.append(name)
                continue
            # the instance *is* the mount, so every lock/file it owns is on the
            # unit: no path matching is needed
            use = _instance_in_use(instance, skip)
            if use is not None:
                return use
        if not unknown:
            return None
        # a unit with no mounted handler instance (a floppy): fall back to
        # matching every open lock/file by path
        return _global_in_use(dos_impl, unknown, skip)

    @staticmethod
    def _dos_list_locks(dos_impl):
        """identity of the locks the DOS list itself holds (never "in use")"""
        ids = set()
        dos_list = getattr(dos_impl, "dos_list", None)
        if dos_list is None:
            return ids
        for entry in dos_list.entries:
            for lock in entry.locks:
                ids.add(id(lock))
        return ids

    # ----- scsi attach/detach -----

    def list_scsi_units(self):
        """``(unit, names, image)`` for every ``scsi.device`` unit.

        ``names`` is the tuple of DOS device names the unit published (empty
        before the base libraries are open) and ``image`` is the host path of
        the attached image, or ``None`` for a unit without a backend.
        """
        result = []
        for unit in self.session.scsi_units():
            backend = self.session.get_backend(unit, SCSI_DEVICE)
            image = getattr(backend, "image", None)
            names = self.session.dos_unit_names(unit, SCSI_DEVICE)
            result.append((unit, names, str(image) if image else None))
        return result

    def attach(self, spec):
        """Attach a disk image to a ``scsi.device`` unit from a disk spec.

        The spec is the same ``IMAGE?opts`` a ``--disk`` value accepts; the unit
        is auto-assigned from the lowest free number unless ``?unit=N`` pins it.
        The unit's DOS nodes are published once the base libraries are open.
        Returns the unit number. Raises :class:`DiskControlError` on failure,
        leaving the session unchanged.
        """
        if not self.session.scsi_device:
            raise DiskControlError("scsi.device is disabled; attach is not available")
        try:
            unit = self.session.attach_disk(spec)
        except (ValueError, IOError, OSError) as e:
            raise DiskControlError("can't attach '%s': %s" % (spec, e)) from e
        try:
            self._publish_scsi_node(unit)
        except DiskControlError:
            self.session.detach_disk(unit)
            raise
        log_disk.info("attached '%s' as scsi.device unit %d", spec, unit)
        return unit

    def _publish_scsi_node(self, unit):
        """publish the unit's DOS nodes (no-op before the base libs are open)"""
        dos_impl = self._dos_impl()
        if dos_impl is None:
            return
        try:
            self.session.add_dos_unit(dos_impl, unit, SCSI_DEVICE)
        except (RuntimeError, ValueError) as e:
            raise DiskControlError(
                "can't publish scsi.device unit %d: %s" % (unit, e)
            ) from e

    def detach(self, name, force=False):
        """Detach the image from a ``scsi.device`` unit.

        ``name`` is a scsi unit (``N`` or ``scsiN``) or a DOS device name the
        unit published (``DH0``). The unit's DOS nodes are un-published and its
        backend closed. When the unit is in use (an open lock or file on one of
        its volumes) a warning is returned unless ``force`` is set. Raises
        :class:`DiskControlError` for an unknown unit or device.
        """
        if not self.session.scsi_device:
            raise DiskControlError("scsi.device is disabled; detach is not available")
        unit = self._resolve_scsi_unit(name)
        if not self.session.has_scsi_unit(unit):
            raise DiskControlError("no disk in scsi.device unit %d" % unit)
        warnings = []
        use = self._in_use_on_names(self.session.dos_unit_names(unit, SCSI_DEVICE))
        if use is not None and not force:
            warnings.append(
                "detach: scsi.device unit %d is in use (%s); the guest will "
                "lose the device" % (unit, use)
            )
        dos_impl = self._dos_impl()
        if dos_impl is not None:
            self.session.remove_dos_unit(dos_impl, unit, SCSI_DEVICE)
        self.session.detach_disk(unit)
        log_disk.info("detached scsi.device unit %d", unit)
        return warnings

    def _resolve_scsi_unit(self, name):
        """resolve a ``N``/``scsiN`` unit or a published DOS device name"""
        text = str(name).strip()
        if text.endswith(":"):
            text = text[:-1]
        # a published DOS device name wins over a bare number
        unit = self.session.find_scsi_unit_by_dos_name(text)
        if unit is not None:
            return unit
        number = text[4:] if text.lower().startswith("scsi") else text
        try:
            unit = int(number)
        except ValueError:
            raise DiskControlError("unknown scsi unit or device '%s'" % name) from None
        if unit < 0:
            raise DiskControlError("scsi unit must not be negative")
        return unit

    # ----- spec parsing -----

    def _parse_unit_image(self, spec):
        """split ``dfN:image`` into ``(unit, image)``"""
        text = str(spec)
        pos = text.find(":")
        if pos <= 0:
            raise DiskControlError("expected <unit>:<image>, got '%s'" % text)
        unit = self._parse_unit(text[:pos])
        image = text[pos + 1 :]
        if not image:
            raise DiskControlError("no image given for DF%d" % unit)
        return unit, image

    def _parse_unit(self, name):
        """parse a unit name (``dfN``/``N``, optional trailing colon)"""
        text = str(name).strip()
        if text.endswith(":"):
            text = text[:-1]
        if text.lower().startswith("df"):
            text = text[2:]
        try:
            unit = int(text)
        except ValueError:
            raise DiskControlError("invalid floppy unit '%s'" % name) from None
        if unit < 0 or unit > self.session.max_floppy_unit():
            raise DiskControlError(self.session.floppy_unit_error(unit))
        return unit


def _instance_in_use(instance, skip):
    """a description of an open lock/file the instance owns, or ``None``"""
    for lock in instance.locks:
        if id(lock) in skip:
            continue
        return "lock '%s'" % lock.ami_path
    for fh in instance.files:
        return "file '%s'" % fh.ami_path
    return None


def _global_in_use(dos_impl, names, skip):
    """fallback: match every open lock/file against the names by path"""
    lock_mgr = getattr(dos_impl, "lock_mgr", None)
    if lock_mgr is not None:
        for lock in lock_mgr.all_locks():
            if id(lock) in skip:
                continue
            if _path_on_names(str(lock.ami_path), names):
                return "lock '%s'" % lock.ami_path
    file_mgr = getattr(dos_impl, "file_mgr", None)
    if file_mgr is not None:
        for fh in file_mgr.all_files():
            if _path_on_names(str(fh.ami_path), names):
                return "file '%s'" % fh.ami_path
    return None


def _path_on_names(ami_path, lo_names):
    """does an Amiga path lie on one of the given device names?"""
    path = ami_path.lower()
    for lo_name in lo_names:
        if (
            path == lo_name
            or path.startswith(lo_name + ":")
            or path.startswith(lo_name + "/")
        ):
            return True
    return False
