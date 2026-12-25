from .block import Block
from .root_block import RootBlock
from .user_dir_block import UserDirBlock
from .file_header_block import FileHeaderBlock
from .file_list_block import FileListBlock
from .file_data_block import FileDataBlock
from .comment_block import CommentBlock
from .dir_cache_block import DirCacheBlock


class BlockFactory:
    @classmethod
    def create_block(cls, blkdev, blk_num, type, sub_type):
        if type == Block.T_SHORT:
            if sub_type == Block.ST_ROOT:
                return RootBlock(blkdev, blk_num)
            elif sub_type == Block.ST_USERDIR:
                return UserDirBlock(blkdev, blk_num)
            elif sub_type == Block.ST_FILE:
                return FileHeaderBlock(blkdev, blk_num)
        elif type == Block.T_LIST:
            if sub_type == Block.ST_FILE:
                return FileListBlock(blkdev, blk_num)
        elif type == Block.T_DATA:
            return FileDataBlock(blkdev, blk_num)
        elif type == Block.T_COMMENT:
            return CommentBlock(blkdev, blk_num)
        elif type == Block.T_DIR_CACHE:
            return DirCacheBlock(blkdev, blk_num)

    @classmethod
    def create_specific_block(cls, block):
        return cls.create_block(block.blkdev, block.blk_num, block.type, block.sub_type)
