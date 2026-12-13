"""Publish the host allocator as Exec MemHeaders and guest free lists."""

from amitools.vamos.libstructs import MemHeaderStruct, NodeType
from amitools.vamos.libtypes import Node


class _RegionMemHeader:
    """one Exec MemHeader describing a single allocator region"""

    def __init__(self, alloc, mem_list, region_addr, region_size, name_str, pri):
        self.alloc = alloc
        self.region_addr = region_addr
        self.region_end = region_addr + region_size
        self.name = alloc.alloc_cstr(name_str, label="Exec memory name")
        try:
            self.header = alloc.alloc_astruct(MemHeaderStruct, label="Exec MemHeader")
        except Exception:
            alloc.free_cstr(self.name)
            raise
        try:
            header = self.header
            header.mh_Node.ln_Type.val = NodeType.NT_MEMORY
            header.mh_Node.ln_Pri.val = pri
            header.mh_Node.ln_Name.aptr = self.name.addr
            header.mh_Attributes.val = AllocatorMemHeader.ATTRIBUTES
            header.mh_Lower.aptr = region_addr
            header.mh_Upper.aptr = self.region_end
            mem_list.add_tail(Node(alloc.mem, header.addr))
        except Exception:
            self.header.free()
            alloc.free_cstr(self.name)
            raise

    def update(self, chunks):
        # chunks are the free chunks inside this region, in list order
        self.header.mh_Free.val = sum(chunk.size for chunk in chunks)
        self.header.mh_First.aptr = chunks[0].addr if chunks else 0
        for index, chunk in enumerate(chunks):
            next_addr = chunks[index + 1].addr if index + 1 < len(chunks) else 0
            self.alloc.mem.w32(chunk.addr, next_addr)
            self.alloc.mem.w32(chunk.addr + 4, chunk.size)

    def free(self):
        Node(self.alloc.mem, self.header.addr).remove()
        self.header.free()
        self.alloc.free_cstr(self.name)


class AllocatorMemHeader:
    """publish every allocator region as its own Exec MemHeader.

    A single MemHeader cannot describe two discontiguous regions, so the
    allocator's regions (low RAM plus optional hi RAM) each get one header
    and one guest free-list chain.
    """

    ATTRIBUTES = 1 | 4  # MEMF_PUBLIC | MEMF_FAST; no chipset DMA memory
    # hi RAM is a secondary block: a lower priority so the OS prefers low RAM
    HI_PRI = -10

    def __init__(self, alloc, mem_list):
        self.alloc = alloc
        self.mem_list = mem_list
        self.headers = []
        try:
            for index, (addr, size) in enumerate(alloc.regions):
                if index == 0:
                    name = "vamos RAM"
                    pri = 0
                else:
                    name = "vamos hi RAM"
                    pri = self.HI_PRI
                self.headers.append(
                    _RegionMemHeader(alloc, mem_list, addr, size, name, pri)
                )
        except Exception:
            for rh in self.headers:
                rh.free()
            self.headers = []
            raise
        alloc.change_callback = self.update
        self.update()

    @property
    def header(self):
        """the low-RAM header (the allocator's first region)"""
        return self.headers[0].header

    def update(self):
        # Production RAM allocations are eight-byte rounded, like Exec.
        # Legacy four-byte allocators can have fragments too small for an
        # eight-byte MemChunk; never overwrite an adjacent live allocation.
        # Collect the free list once, then split it per region: chunks must
        # never be linked across the gap between two regions.
        chunks = []
        chunk = self.alloc.free_first
        while chunk is not None:
            if chunk.size >= 8:
                chunks.append(chunk)
            chunk = chunk.next
        for rh in self.headers:
            region_chunks = [
                c for c in chunks if rh.region_addr <= c.addr < rh.region_end
            ]
            rh.update(region_chunks)

    def free(self):
        self.alloc.change_callback = None
        for rh in self.headers:
            rh.free()
        self.headers = []
