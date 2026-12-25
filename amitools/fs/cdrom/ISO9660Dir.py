"""An ISO9660 directory: its entries are read lazily from its extent."""


class ISO9660Dir:
    """a directory node in an :class:`ISO9660Volume`

    The entries are read on the first :meth:`get_entries` and cached. A Rock
    Ridge ``CL`` entry redirects the directory to another extent (the child
    link), which :meth:`get_extent` resolves.
    """

    def __init__(self, volume, record, parent):
        self.volume = volume
        self.record = record
        self.parent = parent
        self._entries = None

    def __repr__(self):
        return "<ISO9660Dir '%s' ext=%d>" % (self.get_name(), self.get_extent())

    def is_dir(self):
        return True

    def is_file(self):
        return False

    def get_name(self):
        if self.parent is None:
            return self.volume.get_volume_name()
        return self.record.get_name()

    def get_size(self):
        # a directory reports its data length, as cdfs does
        return self.record.get_size()

    def get_extent(self):
        """the extent the directory's data lives at (Rock Ridge ``CL`` aware)"""
        return self.record.get_extent()

    def get_protect(self):
        return self.record.get_protect()

    def get_comment(self):
        return self.record.get_comment()

    def get_owner(self):
        return self.record.get_owner()

    def get_date(self):
        return self.record.get_date()

    def get_entries(self):
        """the directory's entries (excluding ``.``/``..`` and hidden records)"""
        if self._entries is None:
            self._entries = self.volume.read_dir_entries(self)
        return self._entries

    def get_entry(self, name):
        """the entry with ``name`` (case-insensitive), or ``None``"""
        lo = name.lower()
        for entry in self.get_entries():
            if entry.get_name().lower() == lo:
                return entry
        return None

    def get_entries_sorted_by_name(self):
        return sorted(self.get_entries(), key=lambda e: e.get_name().lower())
