"""Tests for the console.device keymap (console/keymap.py)."""

from amitools.vamos.console import keymap
from amitools.vamos.machine.mock import MockMemory
from amitools.vamos.mem import MemoryAlloc


def _make_mem():
    mem = MockMemory()
    alloc = MemoryAlloc(mem, addr=0x1000, alignment=8)
    return mem, alloc


def _raw_key_event(mem, addr, code, qual=0):
    """lay one RAWKEY InputEvent at ``addr`` (no next pointer)"""
    mem.w8(addr + 4, keymap.IECLASS_RAWKEY)
    mem.w16(addr + 6, code)
    mem.w16(addr + 8, qual)


def console_keymap_build_layout_test():
    # the materialised struct KeyMap reads back exactly like the pure-Python
    # built-in: every type byte, four-character map and bitmap, for every key
    mem, alloc = _make_mem()
    addr, mem_obj = keymap.build_default_keymap(mem, alloc)
    guest = keymap._MemKeyMap(mem, addr)
    default = keymap._DEFAULT_KEYMAP
    for code in range(0x78):
        if code <= 0x3F:
            assert guest.lo_type(code) == default.lo_type(code)
            assert guest.lo_capsable(code) == default.lo_capsable(code)
            assert guest.lo_repeatable(code) == default.lo_repeatable(code)
            mapping, expected = guest.lo_map(code), default.lo_map(code)
        else:
            index = code - 0x40
            assert guest.hi_type(index) == default.hi_type(index)
            assert guest.hi_capsable(index) == default.hi_capsable(index)
            assert guest.hi_repeatable(index) == default.hi_repeatable(index)
            mapping, expected = guest.hi_map(index), default.hi_map(index)
        if isinstance(expected, int):
            # an ordinary key stores its four characters inline
            assert mapping == expected, hex(code)
        else:
            # a dead-key/string key stores a pointer to its descriptor
            assert mem.r_block(mapping, len(expected)) == expected, hex(code)
    alloc.free_memory(mem_obj)
    assert alloc.is_all_free()


def console_keymap_raw_key_convert_roundtrip_test():
    # the built-in default (keyMap 0) and the materialised struct KeyMap
    # produce the same bytes for every key and qualifier
    mem, alloc = _make_mem()
    addr, mem_obj = keymap.build_default_keymap(mem, alloc)
    quals = (
        0,
        keymap.IEQUALIFIER_LSHIFT,
        keymap.IEQUALIFIER_CAPSLOCK,
        keymap.IEQUALIFIER_LALT,
        keymap.IEQUALIFIER_CONTROL,
    )
    for code in range(0x78):
        for qual in quals:
            _raw_key_event(mem, 0x100, code, qual)
            builtin = keymap.raw_key_convert(mem, 0x100, 0x200, 16, 0)
            guest = keymap.raw_key_convert(mem, 0x100, 0x300, 16, addr)
            assert builtin == guest, (hex(code), qual)
            if builtin > 0:
                assert mem.r_block(0x200, builtin) == mem.r_block(0x300, builtin)
    alloc.free_memory(mem_obj)
    assert alloc.is_all_free()


def console_keymap_dead_key_composition_test():
    # through the *guest* keymap: Alt+F selects the grave dead key and the
    # following 'a' composes to a-acute, exactly like the built-in default
    mem, alloc = _make_mem()
    addr, mem_obj = keymap.build_default_keymap(mem, alloc)
    _raw_key_event(mem, 0x100, 0x23, keymap.IEQUALIFIER_LALT)  # f + LALT
    _raw_key_event(mem, 0x120, 0x20, 0)  # a
    mem.w8(0x12A, 0x23)  # ie_Prev1DownCode = f
    mem.w8(0x12B, keymap.IEQUALIFIER_LALT)  # ie_Prev1DownQual = LALT
    mem.w32(0x100, 0x120)
    mem.w_block(0x200, b"??")
    assert keymap.raw_key_convert(mem, 0x100, 0x200, 2, addr) == 1
    assert mem.r_block(0x200, 2) == b"\xe1?"
    alloc.free_memory(mem_obj)
    assert alloc.is_all_free()
