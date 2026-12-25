"""An ISO9660 file: its data is read from its extent on demand."""


class ISO9660File:
    """a file node in an :class:`ISO9660Volume`"""

    def __init__(self, volume, record, parent):
        self.volume = volume
        self.record = record
        self.parent = parent

    def __repr__(self):
        return "<ISO9660File '%s' ext=%d size=%d>" % (
            self.get_name(),
            self.get_extent(),
            self.get_size(),
        )

    def is_dir(self):
        return False

    def is_file(self):
        return True

    def get_name(self):
        return self.record.get_name()

    def get_size(self):
        return self.record.get_size()

    def get_extent(self):
        return self.record.get_extent()

    def get_protect(self):
        return self.record.get_protect()

    def get_comment(self):
        return self.record.get_comment()

    def get_owner(self):
        return self.record.get_owner()

    def get_date(self):
        return self.record.get_date()

    def get_file_data(self):
        """the whole file as bytes"""
        return self.volume.read_file_data(self.record)

    def read(self, offset=0, size=None):
        """``size`` bytes at ``offset`` (the whole tail when ``size`` is None)"""
        return self.volume.read_file_data(self.record, offset, size)
