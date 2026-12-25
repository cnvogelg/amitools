from __future__ import absolute_import

import time

from .protect_flags import ProtectFlags
from .timestamp import TimeStamp
from .meta_info import MetaInfo
from .fs_string import FSString

TS_FORMAT = "%Y-%m-%d %H:%M:%S"


class MetaInfoFSUAE:
    @staticmethod
    def is_meta_file(path):
        return path.lower().endswith(".uaem")

    @staticmethod
    def get_suffix():
        return ".uaem"

    def load_meta(self, path):
        with open(path, "rb") as fh:
            data = fh.read().decode("utf-8")
            return self.parse_data(data)

    def parse_data(self, data):
        if data.startswith("\ufeff"):
            data = data[1:]
        # only the first line is the FS-UAE record; a ``#vamos`` second line
        # (see below) must not leak into the comment
        lines = data.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        first = lines[0]
        # first protect flags
        if len(first) > 8:
            protect = first[0:8]
            flags = ProtectFlags()
            flags.parse_full(protect)
            data = first[9:]
        else:
            raise ValueError("no protect flags in .uaem file!")
        # time stamp (unix) with ticks
        # 2019-02-22 22:36:14.24
        # 0123456789012345678901
        if len(data) >= 22:
            time_stamp = data[0:19]
            ticks = int(data[20:22])
            data = data[23:]
            ts = time.strptime(time_stamp, TS_FORMAT)
            secs = int(time.mktime(ts))
            mod_ts = TimeStamp()
            mod_ts.from_secs(secs, ticks)
        else:
            raise ValueError("no timestamp in .uaem file!")
        # comment
        if len(data) > 0:
            comment = FSString(data)
        else:
            comment = None
        # optional vamos extension line: the full protection mask and the owner
        # ids that the FS-UAE record cannot hold
        owner_uid = None
        owner_gid = None
        for line in lines[1:]:
            # a space must follow so a ``#vamos-label`` line is not mistaken
            # for the extension line
            if line.startswith("#vamos "):
                parts = line.split()
                if len(parts) == 4:
                    try:
                        ext_flags = ProtectFlags(int(parts[1], 16))
                        ext_uid = int(parts[2])
                        ext_gid = int(parts[3])
                    except ValueError:
                        pass
                    else:
                        flags = ext_flags
                        owner_uid = ext_uid
                        owner_gid = ext_gid
                break
        # create meta info
        return MetaInfo(
            protect_flags=flags,
            mod_ts=mod_ts,
            comment=comment,
            owner_uid=owner_uid,
            owner_gid=owner_gid,
        )

    def generate_data(self, meta_info):
        protect = meta_info.get_protect_str()
        time_stamp = meta_info.get_mod_ts()
        ts = time_stamp.format(TS_FORMAT)
        ts += ".%02d" % time_stamp.get_sub_secs()
        comment = meta_info.get_comment_unicode_str()
        line = "%s %s %s\n" % (protect, ts, comment)
        # the FS-UAE record only carries the owner protection byte; keep the
        # group/other/SUID bits and the owner ids in the vamos extension line
        if meta_info.get_protect_extra_str() or meta_info.get_owner_str():
            line += "#vamos 0x%08x %d %d\n" % (
                meta_info.get_protect() or 0,
                meta_info.get_owner_uid(),
                meta_info.get_owner_gid(),
            )
        return line

    def save_meta(self, path, meta_info):
        with open(path, "wb") as fh:
            txt = self.generate_data(meta_info)
            fh.write(txt.encode("utf-8"))
