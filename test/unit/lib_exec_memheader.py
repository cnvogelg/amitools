from amitools.vamos.lib.lexec.memheader import AllocatorMemHeader
from amitools.vamos.libstructs import ListStruct
from amitools.vamos.libtypes import List
from amitools.vamos.machine.mock import MockMemory, MultiMockMemory
from amitools.vamos.mem import MemoryAlloc


def _walk_chain(mem, header):
    chunks = []
    address = header.mh_First.aptr
    while address:
        chunks.append((address, mem.r32(address + 4)))
        address = mem.r32(address)
    return chunks


def exec_memheader_tracks_fragmentation_test():
    mem = MockMemory()
    alloc = MemoryAlloc(mem, addr=0x1000, alignment=8)
    storage = ListStruct.alloc(alloc)
    listing = List(mem, storage.addr)
    listing.new(10)
    view = AllocatorMemHeader(alloc, listing)

    def check():
        header = view.header
        assert listing.get_head().addr == header.addr
        assert header.mh_Attributes.val == 5
        assert header.mh_Lower.aptr == alloc.addr
        assert header.mh_Upper.aptr == alloc.addr + alloc.size
        expected = []
        chunk = alloc.free_first
        while chunk:
            expected.append((chunk.addr, chunk.size))
            chunk = chunk.next
        actual = []
        address = header.mh_First.aptr
        while address:
            actual.append((address, mem.r32(address + 4)))
            address = mem.r32(address)
        assert actual == expected
        assert (
            header.mh_Free.val == alloc.available() == sum(size for _, size in actual)
        )

    check()
    a = alloc.alloc_mem(1)
    b = alloc.alloc_mem(19)
    c = alloc.alloc_mem(7)
    check()
    alloc.free_mem(b, 19)
    check()
    assert mem.r_block(a, 8) == mem.r_block(c, 8) == bytes(8)
    alloc.free_mem(a, 1)
    alloc.free_mem(c, 7)
    check()
    view.free()
    assert listing.is_empty()
    storage.free()
    assert alloc.change_callback is None and alloc.is_all_free()


def _two_region_setup():
    mem = MultiMockMemory()
    mem.add(MockMemory(size_kib=16, base_addr=0x1000))  # 0x1000..0x5000
    mem.add(MockMemory(size_kib=16, base_addr=0x40000000))  # 0x40000000..
    alloc = MemoryAlloc(
        mem, regions=[(0x1000, 0x4000), (0x40000000, 0x4000)], alignment=8
    )
    storage = ListStruct.alloc(alloc)
    listing = List(mem, storage.addr)
    listing.new(10)
    view = AllocatorMemHeader(alloc, listing)
    return mem, alloc, storage, listing, view


def exec_memheader_multi_region_test():
    mem, alloc, storage, listing, view = _two_region_setup()

    assert len(view.headers) == 2
    low, hi = view.headers
    assert listing.get_head().addr == low.header.addr
    assert low.header.mh_Node.ln_Pri.val == 0
    assert hi.header.mh_Node.ln_Pri.val == -10
    assert low.header.mh_Lower.aptr == 0x1000
    assert low.header.mh_Upper.aptr == 0x5000
    assert hi.header.mh_Lower.aptr == 0x40000000
    assert hi.header.mh_Upper.aptr == 0x40004000
    assert mem.r_cstr(low.header.mh_Node.ln_Name.aptr) == "vamos RAM"
    assert mem.r_cstr(hi.header.mh_Node.ln_Name.aptr) == "vamos hi RAM"

    def check():
        low_chain = _walk_chain(mem, low.header)
        hi_chain = _walk_chain(mem, hi.header)
        # a chain never crosses the gap between the two regions
        assert all(0x1000 <= addr < 0x5000 for addr, _ in low_chain)
        assert all(0x40000000 <= addr < 0x40004000 for addr, _ in hi_chain)
        assert low.header.mh_Free.val == sum(size for _, size in low_chain)
        assert hi.header.mh_Free.val == sum(size for _, size in hi_chain)

    check()

    # exhaust low RAM: later allocations must come from hi RAM
    last = None
    used = []
    while True:
        addr = alloc.alloc_mem(0x100, except_on_fail=False)
        if addr is None:
            break
        used.append(addr)
        last = addr
        if addr >= 0x40000000:
            break
    assert last is not None and last >= 0x40000000
    check()
    assert low.header.mh_Free.val < hi.header.mh_Free.val

    for addr in used:
        alloc.free_mem(addr, 0x100)
    view.free()
    assert listing.is_empty()
    assert alloc.change_callback is None
    storage.free()
    assert alloc.is_all_free()
