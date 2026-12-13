"""Runtime floppy insert/eject control.

:class:`DiskController` drives the ``trackdisk.device`` units (``DF0``..``DF3``)
while vamos is running: ``insert`` swaps the image in a unit and ``eject``
removes it, each advancing the unit's disk-change counter. The unit's DOS
device node is published on the first insert, so a unit that had no ``--floppy``
entry at startup still gets its ``DF<unit>:`` node. It is driven by the
built-in ``vamos`` command and exposed on the command context as ``ctx.disk``.

The live ``dos_impl`` only exists once the base libraries are open, so the
controller resolves it lazily through the ``get_dos_impl`` callable passed by
``main``, like the runtime path controllers.
"""

from amitools.vamos.log import log_disk

from .backend import FLOPPY_DEVICE
from .session import MAX_FLOPPY_UNIT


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

        The unit name is ``dfN``/``N`` (``0``..``3``); the image is the host
        path, with the same ``?opts`` (``?rw``/``?ro``/``?name=``) a ``--floppy``
        value accepts. Returns the unit number. Raises :class:`DiskControlError`
        on failure, leaving the current disk in place.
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
        """a description of an open lock/file on the unit, or ``None``"""
        dos_impl = self._dos_impl()
        if dos_impl is None:
            return None
        lo_name = "df%d" % unit
        skip = self._dos_list_locks(dos_impl)
        lock_mgr = getattr(dos_impl, "lock_mgr", None)
        if lock_mgr is not None:
            for lock_key in lock_mgr.lock_key_map.values():
                for lock in lock_key.locks_by_baddr.values():
                    if id(lock) in skip:
                        continue
                    if _path_on_floppy(str(lock.ami_path), lo_name):
                        return "lock '%s'" % lock.ami_path
        file_mgr = getattr(dos_impl, "file_mgr", None)
        if file_mgr is not None:
            for fh in file_mgr.files_by_b_addr.values():
                if _path_on_floppy(str(fh.ami_path), lo_name):
                    return "file '%s'" % fh.ami_path
        return None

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

    # ----- spec parsing -----

    @staticmethod
    def _parse_unit_image(spec):
        """split ``dfN:image`` into ``(unit, image)``"""
        text = str(spec)
        pos = text.find(":")
        if pos <= 0:
            raise DiskControlError("expected <unit>:<image>, got '%s'" % text)
        unit = DiskController._parse_unit(text[:pos])
        image = text[pos + 1 :]
        if not image:
            raise DiskControlError("no image given for DF%d" % unit)
        return unit, image

    @staticmethod
    def _parse_unit(name):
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
        if unit < 0 or unit > MAX_FLOPPY_UNIT:
            raise DiskControlError(
                "floppy unit %d out of range (0..%d)" % (unit, MAX_FLOPPY_UNIT)
            )
        return unit


def _path_on_floppy(ami_path, lo_name):
    """does an Amiga path lie on the ``dfN:`` device?"""
    path = ami_path.lower()
    return (
        path == lo_name
        or path.startswith(lo_name + ":")
        or path.startswith(lo_name + "/")
    )
