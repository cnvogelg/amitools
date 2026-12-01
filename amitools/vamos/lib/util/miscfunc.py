from amitools.vamos.log import log_utility


class MiscMixin:
    """utility.library misc LVOs (fd banner: unique ID generator)."""

    def GetUniqueID(self, ctx):
        self.last_unique_id = (self.last_unique_id + 1) & 0xFFFFFFFF
        log_utility.info("GetUniqueID() => %u", self.last_unique_id)
        return self.last_unique_id
