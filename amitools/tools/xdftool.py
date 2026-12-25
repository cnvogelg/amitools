#!/usr/bin/env python3
# xdftool
# swiss army knife for adf and hdf amiga disk images


import sys
import argparse
import os.path

from amitools.fs.adfs_hard_link import ADFSHardLink
from amitools.fs.adfs_hard_link_dir import ADFSHardLinkDir
from amitools.fs.adfs_soft_link import ADFSSoftLink
from amitools.fs.blkdev.blkdev_factory import BlkDevFactory
from ..fs.fs_error import FSError, INVALID_USER_DIR_BLOCK, UNSUPPORTED_DIR_BLOCK
from ..util.hex_dump import print_hex
from amitools.fs.imager import Imager
from amitools.fs.repacker import Repacker
from amitools.fs.block.boot_block import BootBlock
from amitools.fs.block.block import Block
from amitools.fs.block.block_factory import BlockFactory
from amitools.util.command_queue import CommandQueue
import amitools.util.key_value as KeyValue
from amitools.fs.fs_string import FSString
import amitools.fs.dostype as DosType
from amitools.fs.volume_factory import open_volume, create_volume
from amitools.fs.pfs3 import is_pfs3_blkdev


# system encoding
def make_fsstr(s):
    if sys.version_info[0] == 3:
        if isinstance(s, str):
            return FSString(s)
    # fetch default encoding (if available)
    encoding = sys.stdin.encoding
    if encoding is None:
        encoding = "utf-8"
        try:
            if os.platform == "win32":
                # set win default encoding
                encoding = "cp1252"
        except AttributeError:
            pass
    u = s.decode(encoding)
    return FSString(u)


def _get_create_options(vol):
    """the options to format a volume like vol with"""
    get = getattr(vol, "get_create_options", None)
    return get() if get else {}


def _is_pfs3(vol):
    return getattr(vol, "is_pfs3", False)


# ----- commands -----
class Command:
    def __init__(self, args, opts, edit=False, force_init=False):
        self.args = args
        self.opts = opts
        self.edit = edit
        self.force_init = force_init
        self.exit_code = 0

    def run(self, blkdev, vol):
        # common handler
        if hasattr(self, "handle_blkdev"):
            return self.handle_blkdev(blkdev)
        elif hasattr(self, "handle_vol"):
            return self.handle_vol(vol)
        else:
            return 0

    def has_init_blkdev(self):
        return hasattr(self, "init_blkdev")

    def has_init_vol(self):
        return hasattr(self, "init_vol")

    def need_volume(self):
        return hasattr(self, "handle_vol")


# ----- command handler -----
class FSCommandQueue(CommandQueue):
    def __init__(self, args, cmd_list, sep, cmd_map):
        CommandQueue.__init__(self, cmd_list, sep, cmd_map)
        self.args = args
        self.cmd_line = None
        self.init_blkdev = None
        self.init_vol = None
        self.blkdev = None
        self.volume = None

    def run(self):
        self.img = self.args.image_file
        try:
            # main command loop
            exit_code = CommandQueue.run(self)
        except FSError as e:
            cmd = "'%s'" % " ".join(self.cmd_line)
            print(cmd, "FSError:", e)
            exit_code = 3
        except IOError as e:
            cmd = "'%s'" % " ".join(self.cmd_line)
            print(cmd, "IOError:", e)
            exit_code = 4
        finally:
            self._close_all()
        return exit_code

    def _close_all(self):
        # close volume
        if self.volume:
            self.volume.close()
            self.volume = None
            if self.args.verbose:
                print("closing volume:", self.img)
        # close blkdev
        if self.blkdev:
            self.blkdev.close()
            self.blkdev = None
            if self.args.verbose:
                print("closing image:", self.img)

    def create_cmd(self, cclass, name, opts):
        return cclass(self.args, opts)

    def run_first(self, cmd_line, cmd):
        # check if first command is an init command
        if not cmd.has_init_blkdev():
            # auto add 'open' command
            pre_cmd = OpenCmd(self.args, [])
            # store methods if its needed later on
            self.init_vol = pre_cmd.init_vol
            self.init_blkdev = pre_cmd.init_blkdev

        # pass on to regular command handling
        return self.run_next(cmd_line, cmd)

    def run_next(self, cmd_line, cmd):
        # keep current command line in case of error reporting
        self.cmd_line = cmd_line
        if self.args.verbose:
            print("command:", self.cmd_line)
        # verify command
        if cmd.edit and self.args.read_only:
            raise IOError("Edit commands not allowed in read-only mode")
        # check code of command after __init__ parsing
        if cmd.exit_code != 0:
            return cmd.exit_code

        # update init_vol/init_blkdev if available in current command
        if cmd.has_init_blkdev():
            self.init_blkdev = cmd.init_blkdev
        if cmd.has_init_vol():
            self.init_vol = cmd.init_vol

        # force re-init of blkdev (e.g. by opening another partition)
        if cmd.force_init:
            self._close_all()

        # setup blkdev if missing or new one needed
        if not self.blkdev:
            self.blkdev = self.init_blkdev(self.img)
            if self.args.verbose:
                print("setup blkdev: %s" % self.img)

        # make sure volume is set up if needed
        if not self.volume and cmd.need_volume():
            if self.init_vol:
                self.volume = self.init_vol(self.blkdev)
                if self.args.verbose:
                    print("setup volume: %s" % self.img)
            else:
                raise IOError("Need volume but none available")

        # run command
        exit_code = cmd.run(self.blkdev, self.volume)
        if self.args.verbose:
            print("exit_code:", exit_code)
        return exit_code


# ----- Init: Open/Create -----


class OpenCmd(Command):
    def __init__(self, args, opts):
        Command.__init__(self, args, opts, force_init=True)

    def init_blkdev(self, image_file):
        opts = KeyValue.parse_key_value_strings(self.opts)
        f = BlkDevFactory()
        return f.open(image_file, options=opts, read_only=self.args.read_only)

    def init_vol(self, blkdev):
        return open_volume(blkdev)


class CreateCmd(Command):
    def __init__(self, args, opts):
        Command.__init__(self, args, opts, edit=True)

    def init_blkdev(self, image_file):
        opts = KeyValue.parse_key_value_strings(self.opts)
        f = BlkDevFactory()
        return f.create(image_file, options=opts, force=self.args.force)


class FormatCmd(Command):
    def init_blkdev(self, image_file):
        opts = KeyValue.parse_key_value_strings(self.opts[1:])
        f = BlkDevFactory()
        blkdev = f.open(image_file, options=opts, read_only=False, none_if_missing=True)
        if not blkdev:
            return f.create(image_file, options=opts, force=self.args.force)
        else:
            return blkdev

    def init_vol(self, blkdev):
        n = len(self.opts)
        if n < 1 or n > 2:
            print("Usage: format <volume_name> [dos_type]")
            return None
        else:
            if n > 1:
                dos_str = self.opts[1]
                dos_type = DosType.parse_dos_type_str(dos_str)
                if dos_type is None:
                    print("ERROR invalid dos_tpye:", dos_str)
                    return None
            else:
                dos_type = None
            vol_name = make_fsstr(self.opts[0])
            return create_volume(blkdev, vol_name, dos_type=dos_type)

    def handle_vol(self, volume):
        # need fake handle_vol otherwise init_vol is not called
        return 0


# ----- Pack/Unpack -----


class PackCmd(Command):
    def __init__(self, args, opts):
        Command.__init__(self, args, opts, edit=True)
        self.imager = Imager()
        n = len(self.opts)
        if n == 0:
            print("Usage: pack <in_path> [dos_type] [out_size]")
            self.exit_code = 1
        else:
            self.in_path = self.opts[0]
            blkdev_opts = None
            dos_type = None
            if n > 1:
                # is a dostype given?
                dos_str = opts[1]
                dos_type = DosType.parse_dos_type_str(dos_str)
                if dos_type is not None:
                    begin = 2
                else:
                    begin = 1
                # take remainder as blkdev opts
                blkdev_opts = KeyValue.parse_key_value_strings(opts[begin:])
            self.blkdev_opts = blkdev_opts
            self.dos_type = dos_type
            self.imager.pack_begin(self.in_path)

    def init_blkdev(self, image_file):
        return self.imager.pack_create_blkdev(
            self.in_path, image_file, force=self.args.force, options=self.blkdev_opts
        )

    def init_vol(self, blkdev):
        return self.imager.pack_create_volume(
            self.in_path, blkdev, dos_type=self.dos_type
        )

    def handle_vol(self, volume):
        self.imager.pack_root(self.in_path, volume)
        self.imager.pack_end(self.in_path, volume)
        if self.args.verbose:
            print("Packed %d bytes" % (self.imager.get_total_bytes()))
        return 0


class UnpackCmd(Command):
    def handle_vol(self, vol):
        n = len(self.opts)
        if n == 0:
            print("Usage: unpack <out_path> [fsuae]")
            return 1
        else:
            meta_mode = Imager.META_MODE_DB
            if "fsuae" in self.opts:
                meta_mode = Imager.META_MODE_FSUAE
            out_path = self.opts[0]
            img = Imager(meta_mode=meta_mode)
            img.unpack(vol, out_path)
            if self.args.verbose:
                print("Unpacked %d bytes" % (img.get_total_bytes()))
            return 0


class RepackCmd(Command):
    def __init__(self, args, opts):
        Command.__init__(self, args, opts, edit=True)
        n = len(self.opts)
        if n == 0:
            print("Usage: repack <src_path> [in_size]")
            self.exit_code = 1
        in_img = self.opts[0]
        in_opts = KeyValue.parse_key_value_strings(self.opts[1:])
        self.repacker = Repacker(in_img, in_opts)
        if not self.repacker.create_in():
            self.exit_code = 2
        else:
            self.repacker.check_comments()

    def init_blkdev(self, image_file):
        return self.repacker.create_out_blkdev(image_file)

    def init_vol(self, blkdev):
        return self.repacker.create_out_volume(blkdev)

    def handle_vol(self, vol):
        self.repacker.repack()
        return 0


class DefragCmd(Command):
    def __init__(self, args, opts):
        Command.__init__(self, args, opts, edit=True)
        if len(self.opts) != 0:
            print("Usage: defrag")
            self.exit_code = 1

    def handle_vol(self, vol):
        if not vol.valid:
            print("defrag: invalid filesystem")
            return 3
        # 1. snapshot + validate: fully read every file, like
        # Repacker.repack_node does. any FSError means the fs is invalid
        try:
            entries = self._snapshot_dir(vol.get_root_dir())
        except FSError as e:
            print("defrag: invalid filesystem:", e)
            return 3
        num_files, num_dirs = self._count_entries(entries)
        name = vol.get_volume_name()
        dos_type = vol.get_dos_type()
        root_meta = vol.get_meta_info()
        boot_code = vol.get_boot_code()
        if boot_code is not None:
            boot_code = bytes(boot_code)
        # back up all raw blocks so a failed restore can be rolled back.
        # defrag rewrites the image in place: keep a backup copy yourself
        # if the contents are irreplaceable
        blkdev = vol.blkdev
        backup = bytearray()
        for i in range(blkdev.num_blocks):
            backup += blkdev.read_block(i)
        # 2. recreate the volume in place on the same block device.
        # this reuses the same vol object so the command queue stays valid
        vol.create(
            name,
            meta_info=root_meta,
            dos_type=dos_type,
            boot_code=boot_code,
            **_get_create_options(vol),
        )
        # 3. restore sorted by name for a deterministic, contiguous layout.
        # per-file FLB interleave is handled by ADFSFile.blocks_create_new.
        # note: directory hash-chain order after defrag follows the sorted
        # restore order and may differ from the original order
        try:
            self._restore_dir(vol.get_root_dir(), entries)
        except (FSError, IOError) as e:
            bs = blkdev.block_bytes
            off = 0
            for i in range(blkdev.num_blocks):
                blkdev.write_block(i, bytes(backup[off : off + bs]))
                off += bs
            vol.open()
            print("defrag: failed, image restored:", e)
            return 3
        file_word = "file" if num_files == 1 else "files"
        dir_word = "dir" if num_dirs == 1 else "dirs"
        print(
            "defrag '%s' [%s]: %d nodes defragmented "
            "(%d %s, %d %s), %d/%d blocks used"
            % (
                name.get_unicode(),
                DosType.get_dos_type_str(dos_type),
                num_files + num_dirs,
                num_files,
                file_word,
                num_dirs,
                dir_word,
                vol.get_used_blocks(),
                vol.get_total_blocks(),
            )
        )
        return 0

    def _count_entries(self, entries):
        files = 0
        dirs = 0
        for fname, meta, is_dir, payload in entries:
            if is_dir:
                dirs += 1
                sub_files, sub_dirs = self._count_entries(payload)
                files += sub_files
                dirs += sub_dirs
            else:
                files += 1
        return (files, dirs)

    def _snapshot_dir(self, dir_node):
        dir_node.ensure_entries()
        if not dir_node.valid:
            raise FSError(INVALID_USER_DIR_BLOCK, node=dir_node)
        result = []
        for e in dir_node.get_entries():
            fname = e.get_file_name().get_name()
            meta = e.get_meta_info()
            # PFS3: a restore would turn hard links into copies and rollover
            # files into plain files
            if (
                getattr(e, "is_link", lambda: False)()
                or getattr(e, "is_rollover", lambda: False)()
            ):
                raise FSError(
                    UNSUPPORTED_DIR_BLOCK,
                    node=e,
                    extra="links and rollover files cannot be defragmented",
                )
            if e.is_dir():
                result.append((fname, meta, True, self._snapshot_dir(e)))
            elif e.is_file():
                result.append((fname, meta, False, bytes(e.get_file_data())))
            else:
                raise FSError(UNSUPPORTED_DIR_BLOCK, node=e)
            e.flush()
        return result

    def _restore_dir(self, out_dir, entries):
        for fname, meta, is_dir, payload in sorted(
            entries, key=lambda t: t[0].get_unicode()
        ):
            if is_dir:
                sub = out_dir.create_dir(fname, meta, False)
                self._restore_dir(sub, payload)
                sub.flush()
            else:
                f = out_dir.create_file(fname, payload, meta, False)
                f.flush()


# ----- Query Image -----


# list: list directory tree
class ListCmd(Command):
    def handle_vol(self, vol):
        n = len(self.opts)
        if n == 0:
            vol.root_dir.list(all=True)
            show_info = True
            show_all = True
            node = vol.get_root_dir()
        else:
            name = make_fsstr(self.opts[0])
            node = vol.get_path_name(name)
            if node is not None:
                show_all = "all" in self.opts
                show_detail = "detail" in self.opts
                show_info = "info" in self.opts
                node.list(all=show_all, detail=show_detail)
            else:
                print("ERROR path not found:", node)
                return 2
        if show_info:
            info = node.get_info(show_all)
            for line in info:
                print(line)
        return 0


class TypeCmd(Command):
    def handle_vol(self, vol):
        p = self.opts
        if len(p) == 0:
            print("Usage: type <ami_file>")
            return 1
        else:
            name = make_fsstr(p[0])
            data = vol.read_file(name)
            sys.stdout.buffer.write(data)
            return 0


class ReadCmd(Command):
    def handle_vol(self, vol):
        p = self.opts
        n = len(p)
        if n == 0 or n > 3:
            print("Usage: read <ami_file|dir> [<sys_file>] [add]")
            return 1

        # 'add' flag allows to overwrite dir
        add_flag = (n == 3) and (self.opts[2] == "add")

        # determine output name
        out_name = os.path.basename(p[0])
        if n == 2:
            # append input basename to a target dir if not adding
            if os.path.isdir(p[1]) and not add_flag:
                out_name = os.path.join(p[1], out_name)
            else:
                out_name = p[1]

        # single file operation
        name = make_fsstr(p[0])
        node = vol.get_path_name(name)
        if node is None:
            print("Node not found:", p[0])
            return 2
        # its a file
        if node.is_file():
            data = node.get_file_data()
            # write data to file
            fh = open(out_name, "wb")
            fh.write(data)
            fh.close()
        # its a dir
        elif node.is_dir():
            img = Imager(meta_mode=Imager.META_MODE_NONE)
            img.unpack_dir(node, out_name)
            img.check_unread()
        node.flush()
        return 0


class InfoCmd(Command):
    def handle_vol(self, vol):
        info = vol.get_info()
        for line in info:
            print(line)
        return 0


# ----- Edit Image -----


class MakeDirCmd(Command):
    def __init__(self, args, opts):
        Command.__init__(self, args, opts, edit=True)

    def handle_vol(self, vol):
        if len(self.opts) != 1:
            print("Usage: mkdir <dir_path>")
            return 1
        else:
            dir_path = make_fsstr(self.opts[0])
            vol.create_dir(dir_path)
            return 0


class RenameCmd(Command):
    def __init__(self, args, opts):
        Command.__init__(self, args, opts, edit=True)

    def handle_vol(self, vol):
        n = len(self.opts)
        if n != 2:
            print("Usage: rename <old_ami_path> <new_ami_path>")
            return 1
        old_path = make_fsstr(self.opts[0])
        new_path = make_fsstr(self.opts[1])
        vol.rename(old_path, new_path)
        return 0


class MakeLinkCmd(Command):
    def __init__(self, args, opts):
        Command.__init__(self, args, opts, edit=True)

    def handle_vol(self, vol):
        n = len(self.opts)
        if n < 2 or n > 3:
            print("Usage: makelink <ami_path> <target> [hard]")
            return 1
        link_path = make_fsstr(self.opts[0])
        target = make_fsstr(self.opts[1])
        hard = n == 3 and self.opts[2] == "hard"
        if hard:
            # a hard link's target is an existing file, resolved on the volume
            node = vol.get_path_name(target)
            if node is None:
                print("Target not found:", self.opts[1])
                return 2
            vol.create_hard_link(link_path, node)
        else:
            vol.create_soft_link(link_path, target)
        return 0


class ReadLinkCmd(Command):
    def handle_vol(self, vol):
        n = len(self.opts)
        if n != 1:
            print("Usage: readlink <ami_path>")
            return 1
        link_path = make_fsstr(self.opts[0])
        node = vol.get_link_path_name(link_path)
        if node is None:
            print("Link not found:", self.opts[0])
            return 2
        if _is_pfs3(vol):
            # a soft link's path, or the name of a hard link's object
            if not node.is_link():
                print("Not a link:", self.opts[0])
                return 2
            print(node.get_link_target().get_unicode())
            return 0
        if isinstance(node, ADFSSoftLink):
            print(node.get_target().get_unicode())
            return 0
        if isinstance(node, ADFSHardLink):
            # a hard link names a real file: print the file it points at
            print(node.get_real_node().block.name.get_unicode())
            return 0
        if isinstance(node, ADFSHardLinkDir):
            # a directory hard link names a real directory
            print(node.get_real_node().block.name.get_unicode())
            return 0
        print("Not a link:", self.opts[0])
        return 2


class WriteCmd(Command):
    def __init__(self, args, opts):
        Command.__init__(self, args, opts, edit=True)

    def handle_vol(self, vol):
        n = len(self.opts)
        if n == 0 or n > 3:
            print("Usage: write <sys_file|dir> [<ami_path>] [add]")
            return 1

        # 'add' flag allows to add to existing dirs
        add_flag = (n == 3) and (self.opts[2] == "add")

        # get file_name and ami_path
        sys_file = self.opts[0]
        file_name = os.path.basename(sys_file)
        if n > 1:
            ami_path = self.opts[1]
        else:
            ami_path = os.path.basename(sys_file)

        # check sys path
        if not os.path.exists(sys_file):
            print("File not found:", sys_file)
            return 2

        ami_path = make_fsstr(ami_path)
        file_name = make_fsstr(file_name)
        # handle file
        if os.path.isfile(sys_file):
            fh = open(sys_file, "rb")
            data = fh.read()
            fh.close()
            vol.write_file(data, ami_path, file_name)
        # handle dir
        elif os.path.isdir(sys_file):
            parent_node, dir_name = vol.get_create_path_name(ami_path, file_name)
            if parent_node is None:
                print("Invalid path", ami_path)
                return 2

            # 'add' flag?
            if add_flag:
                # add to existing dir
                node = parent_node
            else:
                # create new none
                node = parent_node.create_dir(dir_name)

            img = Imager(meta_mode=Imager.META_MODE_NONE)
            img.pack_dir(sys_file, node)

        return 0


class DeleteCmd(Command):
    def __init__(self, args, opts):
        Command.__init__(self, args, opts, edit=True)

    def handle_vol(self, vol):
        n = len(self.opts)
        if n == 0:
            print("Usage: delete <ami_path> [wipe] [all]")
            return 1
        do_wipe = "wipe" in self.opts
        do_all = "all" in self.opts
        path = make_fsstr(self.opts[0])
        vol.delete(path, wipe=do_wipe, all=do_all)
        return 0


class ProtectCmd(Command):
    def __init__(self, args, opts):
        Command.__init__(self, args, opts, edit=True)

    def handle_vol(self, vol):
        n = len(self.opts)
        if n != 2:
            print("Usage: protect <ami_file> <protect>")
            print("       protect is an 'hsparwed' string or a 0x... mask")
            return 1
        name = make_fsstr(self.opts[0])
        pr_str = self.opts[1]
        node = vol.get_path_name(name)
        if node is not None:
            if pr_str.lower().startswith("0x"):
                try:
                    mask = int(pr_str, 0)
                except ValueError:
                    print("Invalid protect mask:", pr_str)
                    return 1
                if not (0 <= mask <= 0xFFFFFFFF):
                    print("protect mask out of range (0..0xffffffff)")
                    return 1
                node.change_protect(mask)
            else:
                node.change_protect_by_string(pr_str)
            return 0
        else:
            print("Can't find node:", name)
            return 2


class ChownCmd(Command):
    def __init__(self, args, opts):
        Command.__init__(self, args, opts, edit=True)

    def handle_vol(self, vol):
        n = len(self.opts)
        if n != 3:
            print("Usage: chown <ami_file> <uid> <gid>")
            return 1
        name = make_fsstr(self.opts[0])
        try:
            uid = int(self.opts[1], 0)
            gid = int(self.opts[2], 0)
        except ValueError:
            print("Invalid uid/gid:", self.opts[1], self.opts[2])
            return 1
        if not (0 <= uid <= 0xFFFF and 0 <= gid <= 0xFFFF):
            print("uid/gid out of range (0..65535)")
            return 1
        node = vol.get_path_name(name)
        if node is None:
            print("Can't find node:", name)
            return 2
        node.change_owner(uid, gid)
        return 0


class CommentCmd(Command):
    def __init__(self, args, opts):
        Command.__init__(self, args, opts, edit=True)

    def handle_vol(self, vol):
        n = len(self.opts)
        if n != 2:
            print("Usage: comment <ami_file> <comment>")
            return 1
        name = make_fsstr(self.opts[0])
        comment = make_fsstr(self.opts[1])
        node = vol.get_path_name(name)
        if node is not None:
            node.change_comment(comment)
            return 0
        else:
            print("Can't find node:", name)
            return 2


class TimeCmd(Command):
    def __init__(self, args, opts):
        Command.__init__(self, args, opts, edit=True)

    def handle_vol(self, vol):
        n = len(self.opts)
        if n != 2:
            print("Usage: time <ami_file> <time>")
            return 1
        name = make_fsstr(self.opts[0])
        tstr = self.opts[1]
        node = vol.get_path_name(name)
        if node is not None:
            if node.change_mod_ts_by_string(tstr):
                return 0
            else:
                print("invalid time:", tstr)
                return 2
        else:
            print("Can't find node:", name)
            return 2


class RelabelCmd(Command):
    def __init__(self, args, opts):
        Command.__init__(self, args, opts, edit=True)

    def handle_vol(self, vol):
        n = len(self.opts)
        if n != 1:
            print("Usage: relabel <new_name>")
            return 1
        name = self.opts[0]
        vol.relabel(FSString(name))
        return 0


# ----- Block Tools -----


class BlockCmd(Command):
    def handle_vol(self, vol):
        n = len(self.opts)
        if n == 0:
            print(
                "Usage: block ( boot | root | node <ami_file> [data] | "
                "dump <block_no> | decode <block_no> )"
            )
            return 1
        cmd = self.opts[0]
        if cmd == "boot":
            vol.boot.dump()
            return 0
        elif cmd == "root":
            with_data = "data" in self.opts
            vol.root_dir.dump_blocks(with_data)
            return 0
        elif cmd == "node":
            if n == 1:
                print("No node given!")
                return 1
            else:
                name = make_fsstr(self.opts[1])
                node = vol.get_path_name(name)
                if node is not None:
                    with_data = "data" in self.opts
                    node.dump_blocks(with_data)
                    return 0
                else:
                    print("Can't find node:", name)
                    return 2
        elif cmd == "dump":
            if n == 1:
                print("No block number given!")
                return 1
            else:
                block_no = int(self.opts[1])
                data = vol.blkdev.read_block(block_no)
                print_hex(data)
        elif cmd == "decode":
            if n == 1:
                print("No block number given!")
                return 1
            else:
                block_no = int(self.opts[1])
                if _is_pfs3(vol):
                    vol.decode_block(block_no)
                    return 0
                # read block
                blk = Block(vol.blkdev, block_no)
                blk.read()
                if blk.valid:
                    dec_blk = BlockFactory.create_specific_block(blk)
                    if dec_blk:
                        dec_blk.read()
                        dec_blk.dump()
                    else:
                        blk.dump("Unknown")
                else:
                    print("Error reading block!")


# ----- Bitmap Tools -----


class BitmapCmd(Command):
    def handle_vol(self, vol):
        n = len(self.opts)
        if n == 0:
            print(
                "Usage: bitmap ( info | free | used | find [n] | all | "
                "maps | root [all] | node <path> [all] [entries]) [brief]"
            )
            return 1
        cmd = self.opts[0]

        # brief mode
        brief = False
        if self.opts[-1] == "brief":
            brief = True
            self.opts = self.opts[:-1]

        if _is_pfs3(vol):
            if cmd == "info":
                vol.print_bitmap_info()
                return 0
            print("bitmap: only 'info' is supported on PFS3 volumes")
            return 1

        if cmd == "info":
            vol.bitmap.print_info()
            return 0
        elif cmd == "free":
            vol.bitmap.print_free(brief)
            return 0
        elif cmd == "used":
            vol.bitmap.print_used(brief)
            return 0
        elif cmd == "find":
            if n == 2:
                num = int(self.opts[1])
                blk_nums = vol.bitmap.find_n_free(num)
                if blk_nums is None:
                    print("No %d free blocks found" % num)
                    return 100
                else:
                    print("Free %d blocks:" % num, blk_nums)
                    return 0
            else:
                blk_num = vol.bitmap.find_free()
                if blk_num is None:
                    print("No free block found")
                    return 100
                else:
                    print("Free block:", blk_num)
                    return 0
        elif cmd == "all":
            bm = vol.bitmap.create_draw_bitmap()
            vol.bitmap.draw_on_bitmap(bm)
            vol.root_dir.draw_on_bitmap(bm, True)
            vol.bitmap.print_draw_bitmap(bm, brief)
            return 0
        elif cmd == "maps":
            bm = vol.bitmap.create_draw_bitmap()
            vol.bitmap.draw_on_bitmap(bm)
            vol.bitmap.print_draw_bitmap(bm, brief)
            return 0
        elif cmd == "root":
            show_entries = "entries" in self.opts
            bm = vol.bitmap.create_draw_bitmap()
            vol.root_dir.draw_on_bitmap(bm, False, show_entries)
            vol.bitmap.print_draw_bitmap(bm, brief)
            return 0
        elif cmd == "node":
            if n > 1:
                name = make_fsstr(self.opts[1])
                node = vol.get_path_name(name)
                if node is not None:
                    show_all = "all" in self.opts
                    show_entries = "entries" in self.opts
                    bm = vol.bitmap.create_draw_bitmap()
                    node.draw_on_bitmap(bm, show_all, show_entries)
                    vol.bitmap.print_draw_bitmap(bm, brief)
                    return 0
                else:
                    print("Node '%s' not found!" % self.opts[1])
                    return 2
            else:
                print("Need node path!")
                return 1
        else:
            print("Unknown bitmap command!")
            return 1


# ----- Root Tools -----


class RootCmd(Command):
    def handle_vol(self, volume):
        n = len(self.opts)
        if n == 0:
            print(
                "Usage: root ( show | create_time <time> | disk_time <time> "
                "| time <time> )"
            )
            return 1
        cmd = self.opts[0]
        # root show
        if cmd == "show":
            volume.root.dump()
            return 0
        # create_time <time>
        elif cmd == "create_time":
            if n != 2:
                print("create_time <time>")
                return 1
            else:
                if volume.change_create_ts_by_string(self.opts[1]):
                    return 0
                else:
                    print("invalid time:", self.opts[1])
                    return 2
        # disk_time <time>
        elif cmd == "disk_time":
            if n != 2:
                print("disk_time <time>")
                return 1
            else:
                if volume.change_disk_ts_by_string(self.opts[1]):
                    return 0
                else:
                    print("invalid time:", self.opts[1])
                    return 2
        # time <time>
        elif cmd == "time":
            if n != 2:
                print("time <time>")
                return 1
            else:
                if volume.change_mod_ts_by_string(self.opts[1]):
                    return 0
                else:
                    print("invalid time:", self.opts[1])
                    return 2
        # boot ?
        else:
            print("Unknown root command!")
            return 1


# ----- Boot Tools -----


class BootCmd(Command):
    def handle_blkdev(self, blkdev):
        n = len(self.opts)
        if n == 0:
            print(
                "Usage: boot ( show [hex] [asm] | read <file> | "
                "write <file> | install [boot1x] | clear )"
            )
            return 1
        cmd = self.opts[0]
        # PFS3 boot blocks hold the disk type the handler checks, no code
        if is_pfs3_blkdev(blkdev):
            if cmd == "show":
                print("PFS3 volume: its boot blocks hold no boot code")
                return 0
            print("boot: PFS3 volumes hold no boot code")
            return 1
        # fetch boot blcok
        bb = BootBlock(blkdev, 0)
        bb.read()
        # boot show [hex] [asm]
        if cmd == "show":
            bb.dump()
            if bb.valid and bb.boot_code is not None:
                if "hex" in self.opts:
                    print_hex(bb.boot_code)
                if "asm" in self.opts:
                    from amitools.vamos.machine import DisAsm

                    dis = DisAsm.create()
                    code = dis.disassemble_block(bb.boot_code)
                    dis.dump_block(code)
            return 0
        # boot read <file>
        elif cmd == "read":
            if n > 1:
                if bb.valid:
                    if bb.boot_code is not None:
                        f = open(self.opts[1], "wb")
                        f.write(bb.boot_code)
                        f.close()
                        return 0
                    else:
                        print("No Boot Code found!")
                        return 2
                else:
                    print("Invalid Boot Block!")
                    return 1
            else:
                print("No file name!")
                return 1
        # boot write <file>
        elif cmd == "write":
            if n > 1:
                f = open(self.opts[1], "rb")
                data = f.read()
                f.close()
                ok = bb.set_boot_code(data)
                if ok:
                    bb.write()
                    return 0
                else:
                    print("Boot Code invalid!")
                    return 2
            else:
                print("No file name!")
                return 1
        # boot install [<name>]
        elif cmd == "install":
            if n == 1:  # default boot code
                name = "boot2x3x"
            else:
                name = self.opts[1]
            # boot code directory
            bc_dir = bb.get_boot_code_dir()
            if bc_dir is None:
                print("No boot code directory found!")
                return 1
            path = os.path.join(bc_dir, name + ".bin")
            if not os.path.exists:
                print("Boot code '%s' not found!" % path)
                return 1
            # read data
            f = open(path, "rb")
            data = f.read()
            f.close()
            ok = bb.set_boot_code(data)
            if ok:
                bb.write()
                return 0
            else:
                print("Boot Code invalid!")
                return 2
        # boot clear
        elif cmd == "clear":
            bb.set_boot_code(None)
            bb.write()
            return 0
        # boot ?
        else:
            print("Unknown boot command!")
            return 1


# ----- BlkDev Command -----


class BlkDevCmd(Command):
    def handle_blkdev(self, blkdev):
        blkdev.dump()
        return 0


# ----- Fsck Command -----


class FsckCmd(Command):
    """Filesystem check and repair command."""

    def __init__(self, args, opts):
        # Import here to avoid circular imports
        from amitools.fs.fsck.fsck_config import FsckConfig

        # Parse options to determine if we're editing
        self.config = FsckConfig.from_opts(opts)
        edit_mode = self.config.repair or self.config.salvage
        Command.__init__(self, args, opts, edit=edit_mode)

    def handle_blkdev(self, blkdev):
        from amitools.fs.fsck.fsck import Fsck

        # Handle --output mode: copy image first
        if self.config.output_path:
            import shutil

            shutil.copy2(self.args.image_file, self.config.output_path)
            # Reopen the copy for modifications
            from amitools.fs.blkdev.blkdev_factory import BlkDevFactory

            factory = BlkDevFactory()
            blkdev = factory.open(self.config.output_path, read_only=False)

        # PFS3: check only
        if is_pfs3_blkdev(blkdev):
            return self._check_pfs3(blkdev)

        # Run fsck
        fsck = Fsck(blkdev, self.config)
        result = fsck.run()

        # Print results
        self._print_results(result)

        # Return appropriate exit code
        if result.is_clean:
            return 0
        elif self.config.repair and result.fixed_count > 0:
            return 0 if result.error_count == result.fixed_count else 1
        else:
            return 1

    def _check_pfs3(self, blkdev):
        from amitools.fs.pfs3.pfs3_volume import PFS3Volume

        if self.config.repair or self.config.salvage:
            print("fsck: PFS3 volumes can only be checked, not repaired")
        vol = PFS3Volume(blkdev)
        vol.open()
        result = vol.check()
        self._print_results(result)
        return 0 if result.is_clean else 1

    def _print_results(self, result):
        from amitools.fs.fsck.fsck_result import Severity

        # Determine minimum severity to show
        if self.config.quiet:
            min_sev = Severity.ERROR
        elif self.config.verbose >= 1:
            min_sev = Severity.INFO
        elif self.config.verbose >= 2:
            min_sev = Severity.DEBUG
        else:
            min_sev = Severity.WARN

        # Print issues
        for issue in result.issues:
            if issue.severity.value >= min_sev.value:
                print(issue)

        # Print summary
        print()
        print(result.summary())

        # Print repair summary if applicable
        if self.config.repair:
            if result.fixed_count > 0:
                print(f"Repaired {result.fixed_count} issue(s)")
            unfixed = result.unfixed_count
            if unfixed > 0:
                print(f"Could not repair {unfixed} issue(s)")


# ----- main -----
def main(args=None, defaults=None):
    # call scanner and process all files with selected command
    cmd_map = {
        "open": OpenCmd,
        "create": CreateCmd,
        "list": ListCmd,
        "type": TypeCmd,
        "read": ReadCmd,
        "makedir": MakeDirCmd,
        "write": WriteCmd,
        "delete": DeleteCmd,
        "rename": RenameCmd,
        "makelink": MakeLinkCmd,
        "readlink": ReadLinkCmd,
        "format": FormatCmd,
        "bitmap": BitmapCmd,
        "blkdev": BlkDevCmd,
        "protect": ProtectCmd,
        "chown": ChownCmd,
        "comment": CommentCmd,
        "time": TimeCmd,
        "block": BlockCmd,
        "pack": PackCmd,
        "unpack": UnpackCmd,
        "repack": RepackCmd,
        "defrag": DefragCmd,
        "boot": BootCmd,
        "root": RootCmd,
        "info": InfoCmd,
        "relabel": RelabelCmd,
        "fsck": FsckCmd,
    }

    parser = argparse.ArgumentParser()
    parser.add_argument("image_file")
    parser.add_argument(
        "command_list", nargs="+", help="command: " + ",".join(list(cmd_map.keys()))
    )
    parser.add_argument(
        "-v", "--verbose", action="store_true", default=False, help="be more verbose"
    )
    parser.add_argument(
        "-s", "--separator", default="+", help="set the command separator char sequence"
    )
    parser.add_argument(
        "-r",
        "--read-only",
        action="store_true",
        default=False,
        help="read-only operation",
    )
    parser.add_argument(
        "-f",
        "--force",
        action="store_true",
        default=False,
        help="force overwrite existing image",
    )
    if defaults:
        parser.set_defaults(defaults)
    args = parser.parse_args(args)

    cmd_list = args.command_list
    sep = args.separator
    queue = FSCommandQueue(args, cmd_list, sep, cmd_map)
    code = queue.run()
    return code


if __name__ == "__main__":
    sys.exit(main())
