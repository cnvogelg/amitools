"""Raw-key to ANSI conversion for the headless console.device.

``console.device/RawKeyConvert`` is just ``keymap.library/MapRawKey`` in AROS
(``rom/devs/console/rawkeyconvert.c``).  This module ports AROS
``rom/keymap/maprawkey.c`` together with the ``GetKeyInfo``/``GetDeadKeyIndex``
helpers from ``rom/keymap/support.c``, the ``keymaptype_table``/
``keymapstr_table`` translation tables and the built-in US keymap from
``rom/keymap/defaultkeymap.c``.

vamos adds one thing AROS does not do: it follows the ``ie_NextEvent`` chain of
an ``InputEvent`` and converts every ``IECLASS_RAWKEY`` event in it (AROS
converts only the first event).  ``raw_key_convert`` keeps that behaviour.
"""

import struct

# InputEvent classes and codes (devices/inputevent.h).
IECLASS_RAWKEY = 1
IECODE_UP_PREFIX = 0x80

# InputEvent qualifiers (devices/inputevent.h).
IEQUALIFIER_LSHIFT = 1 << 0
IEQUALIFIER_RSHIFT = 1 << 1
IEQUALIFIER_CAPSLOCK = 1 << 2
IEQUALIFIER_CONTROL = 1 << 3
IEQUALIFIER_LALT = 1 << 4
IEQUALIFIER_RALT = 1 << 5
IEQUALIFIER_REPEAT = 1 << 9

# KeyMap type bits and dead-key descriptor flags (devices/keymap.h).
KCF_SHIFT = 1 << 0
KCF_ALT = 1 << 1
KCF_CONTROL = 1 << 2
KCF_DEAD = 1 << 5
KCF_STRING = 1 << 6
KCF_NOP = 1 << 7
KC_NOQUAL = 0
KC_VANILLA = KCF_CONTROL | KCF_ALT | KCF_SHIFT

DPF_MOD = 1 << 0
DPF_DEAD = 1 << 3
DP_2DINDEXMASK = 0x0F
DP_2DFACSHIFT = 4

# sizeof(struct KeyMap): eight pointers (devices/keymap.h)
KEYMAP_SIZE = 8 * 4

# Translation tables (rom/keymap/defaultkeymap.c).  ``keymaptype_table`` maps a
# key's map type and KCF qualifier to the byte index in the 4-char mapping;
# ``-1`` means the key produces nothing, ``-2`` is the Ctrl-C style combo (clear
# bits 5 and 6).  ``keymapstr_table`` selects the string/dead descriptor.
KEYMAPTYPE_TABLE = (
    (3, 3, 3, 3, 3, 3, 3, 3),
    (3, 2, 3, 2, 3, 2, 3, 2),
    (3, 3, 2, 2, 3, 3, 2, 2),
    (3, 2, 1, 0, 3, 2, 1, 0),
    (3, 3, 3, 3, 2, 2, 2, 2),
    (3, 2, 3, 2, 1, 0, 1, 0),
    (3, 3, 2, 2, 1, 1, 0, 0),
    (3, 2, 1, 0, -2, -1, -1, -1),
)
KEYMAPSTR_TABLE = (
    (0, 0, 0, 0, 0, 0, 0, 0),
    (0, 1, 0, 1, 0, 1, 0, 1),
    (0, 0, 1, 1, 0, 0, 1, 1),
    (0, 1, 2, 3, 0, 1, 2, 3),
    (0, 0, 0, 0, 1, 1, 1, 1),
    (0, 1, 0, 1, 2, 3, 2, 3),
    (0, 0, 1, 1, 2, 2, 3, 3),
    (0, 1, 2, 3, 4, 5, 6, 7),
)


def _b4(b0, b1, b2, b3):
    """pack four characters the way the ``BYTES`` macro in defaultkeymap.c does"""
    return (b0 << 24) | (b1 << 16) | (b2 << 8) | b3


# Dead-key descriptor arrays (defaultkeymap.c).  Each entry is a byte array; the
# first two pairs are DPF_MOD transitions to the key's own characters, the rest
# are the composed characters for the grave, acute, circumflex, tilde, diaeresis
# and ring dead keys.
_A_DESCR = bytes(
    [DPF_MOD, 0x10, DPF_MOD, 0x17, 0, 0xE6, 0, 0xC6, 0, 0x01, 0, 0x01, 0, 0x81, 0, 0x81]
    + [ord("a"), 0xE1, 0xE0, 0xE2, 0xE3, 0xE4, 0xE5]
    + [ord("A"), 0xC1, 0xC0, 0xC2, 0xC3, 0xC4, 0xC5]
)
_E_DESCR = bytes(
    [DPF_MOD, 0x10, DPF_MOD, 0x17, 0, 0xA9, 0, 0xA9, 0, 0x05, 0, 0x05, 0, 0x85, 0, 0x85]
    + [ord("e"), 0xE9, 0xE8, 0xEA, ord("e"), 0xEB, ord("e")]
    + [ord("E"), 0xC9, 0xC8, 0xCA, ord("E"), 0xCB, ord("E")]
)
_U_DESCR = bytes(
    [DPF_MOD, 0x10, DPF_MOD, 0x17, 0, 0xB5, 0, 0xB5, 0, 0x15, 0, 0x15, 0, 0x95, 0, 0x95]
    + [ord("u"), 0xFA, 0xF9, 0xFB, ord("u"), 0xFC, ord("u")]
    + [ord("U"), 0xDA, 0xD9, 0xDB, ord("U"), 0xDC, ord("U")]
)
_I_DESCR = bytes(
    [DPF_MOD, 0x10, DPF_MOD, 0x17, 0, 0xA1, 0, 0xA6, 0, 0x09, 0, 0x09, 0, 0x89, 0, 0x89]
    + [ord("i"), 0xED, 0xEC, 0xEE, ord("i"), 0xEF, ord("i")]
    + [ord("I"), 0xCD, 0xCC, 0xCE, ord("I"), 0xCF, ord("I")]
)
_O_DESCR = bytes(
    [DPF_MOD, 0x10, DPF_MOD, 0x17, 0, 0xF8, 0, 0xD8, 0, 0x0F, 0, 0x0F, 0, 0x8F, 0, 0x8F]
    + [ord("o"), 0xF3, 0xF2, 0xF4, 0xF5, 0xF6, ord("o")]
    + [ord("O"), 0xD3, 0xD2, 0xD4, 0xD5, 0xD6, ord("O")]
)
# EUR is ISO 8859-15 0xA4, not the generic-currency 0xA4 of latin-1; the byte is
# what the original keymap holds.
_Y_DESCR = bytes(
    [DPF_MOD, 0x10, DPF_MOD, 0x17, 0, 0xA4, 0, 0xA5, 0, 0x19, 0, 0x19, 0, 0x99, 0, 0x99]
    + [ord("y"), 0xFD, ord("y"), ord("y"), ord("y"), 0xFF, ord("y")]
    + [ord("Y"), 0xDD, ord("Y"), ord("Y"), ord("Y"), ord("Y"), ord("Y")]
)
_N_DESCR = bytes(
    [DPF_MOD, 0x10, DPF_MOD, 0x17, 0, 0x00, 0, 0xAF, 0, 0x0E, 0, 0x0E, 0, 0x8E, 0, 0x8E]
    + [ord("n"), ord("n"), ord("n"), ord("n"), 0xF1, ord("n"), ord("n")]
    + [ord("N"), ord("N"), ord("N"), ord("N"), 0xD1, ord("N"), ord("N")]
)
_F_DESCR = bytes(
    [0, ord("f"), 0, ord("F"), DPF_DEAD, 1, DPF_DEAD, 1]
    + [0, 0x06, 0, 0x06, 0, 0x86, 0, 0x86]
)
_G_DESCR = bytes(
    [0, ord("g"), 0, ord("G"), DPF_DEAD, 2, DPF_DEAD, 2]
    + [0, 0x07, 0, 0x07, 0, 0x87, 0, 0x87]
)
_H_DESCR = bytes(
    [0, ord("h"), 0, ord("H"), DPF_DEAD, 3, DPF_DEAD, 3]
    + [0, 0x08, 0, 0x08, 0, 0x88, 0, 0x88]
)
_J_DESCR = bytes(
    [0, ord("j"), 0, ord("J"), DPF_DEAD, 4, DPF_DEAD, 4]
    + [0, 0x0A, 0, 0x0A, 0, 0x8A, 0, 0x8A]
)
_K_DESCR = bytes(
    [0, ord("k"), 0, ord("K"), DPF_DEAD, 5, DPF_DEAD, 5]
    + [0, 0x0B, 0, 0x0B, 0, 0x8B, 0, 0x8B]
)
_SPACE_DESCR = bytes(
    [DPF_MOD, 0x04, 0, 0xA0]
    + [ord(" "), 0xB4, ord("`"), ord("^"), ord("~"), 0xA8, 0xB0]
)

# String descriptors: a table of (length, offset) pairs followed by the strings.
_TAB_DESCR = bytes([1, 4, 2, 5, 0x09, 0x9B, ord("Z")])
_HELP_DESCR = bytes([3, 2, 0x9B, ord("?"), ord("~")])
_UP_DESCR = bytes([2, 4, 2, 6, 0x9B, ord("A"), 0x9B, ord("T")])
_DOWN_DESCR = bytes([2, 4, 2, 6, 0x9B, ord("B"), 0x9B, ord("S")])
_LEFT_DESCR = bytes([2, 4, 3, 6, 0x9B, ord("D"), 0x9B, ord(" "), ord("A")])
_RIGHT_DESCR = bytes([2, 4, 3, 6, 0x9B, ord("C"), 0x9B, ord(" "), ord("@")])


def _fn_descr(number):
    """an ``F<n>`` descriptor: 0x9B 'n' '~', or 0x9B '1' 'n' '~' with Shift"""
    return bytes([3, 4, 4, 7, 0x9B, ord(number), ord("~")]) + bytes(
        [0x9B, ord("1"), ord(number), ord("~")]
    )


def _fn_two(d1, d2):
    return bytes(
        [4, 4, 4, 8]
        + [0x9B, ord(d1[0]), ord(d1[1]), ord("~")]
        + [0x9B, ord(d2[0]), ord(d2[1]), ord("~")]
    )


_F1_DESCR = _fn_descr("0")
_F2_DESCR = _fn_descr("1")
_F3_DESCR = _fn_descr("2")
_F4_DESCR = _fn_descr("3")
_F5_DESCR = _fn_descr("4")
_F6_DESCR = _fn_descr("5")
_F7_DESCR = _fn_descr("6")
_F8_DESCR = _fn_descr("7")
_F9_DESCR = _fn_descr("8")
_F10_DESCR = _fn_descr("9")
_F11_DESCR = _fn_two("20", "30")
_F12_DESCR = _fn_two("21", "31")
_INSERT_DESCR = _fn_two("40", "50")
_PAGEUP_DESCR = _fn_two("41", "51")
_PAGEDOWN_DESCR = _fn_two("42", "52")
_PAUSEBREAK_DESCR = _fn_two("43", "53")
_HOME_DESCR = _fn_two("44", "54")
_END_DESCR = _fn_two("45", "55")

# Low keymap: key codes 0x00-0x3F.  A packed int is a KC_NOQUAL 4-char mapping;
# a ``bytes`` value is a dead-key descriptor.
_LO_TYPES = (
    [7, 3, 7, 3, 3, 3, 7, 3, 3, 3, 3, 7, 1, 7, 128, 0]
    + [7, 7, 39, 7, 7, 39, 39, 39, 39, 7]
    + [7, 7, 128, 0, 0, 0]
    + [39, 7, 7, 39, 39, 39, 39, 39, 7]
    + [1, 1, 128, 128, 0, 0, 0]
    + [3, 7, 7, 7, 7, 7, 39, 7]
    + [1, 1, 1, 128, 0, 0, 0, 0]
)
_LO_MAP = (
    [
        _b4(ord("~"), ord("`"), ord("~"), ord("`")),
        _b4(ord("!"), 0xB9, ord("!"), ord("1")),
        _b4(ord("@"), 0xB2, ord("@"), ord("2")),
        _b4(ord("#"), 0xB3, ord("#"), ord("3")),
        _b4(ord("$"), 0xA2, ord("$"), ord("4")),
        _b4(ord("%"), 0xBC, ord("%"), ord("5")),
        _b4(ord("^"), 0xBD, ord("^"), ord("6")),
        _b4(ord("&"), 0xBE, ord("&"), ord("7")),
        _b4(ord("*"), 0xB7, ord("*"), ord("8")),
        _b4(ord("("), 0xAB, ord("("), ord("9")),
        _b4(ord(")"), 0xBB, ord(")"), ord("0")),
        _b4(ord("_"), ord("-"), ord("_"), ord("-")),
        _b4(ord("+"), ord("="), ord("+"), ord("=")),
        _b4(ord("|"), ord("\\"), ord("|"), ord("\\")),
        _b4(0, 0, 0, 0),
        _b4(ord("0"), ord("0"), ord("0"), ord("0")),
    ]
    + [
        _b4(0xC5, 0xE5, ord("Q"), ord("q")),
        _b4(0xB0, 0xB0, ord("W"), ord("w")),
        _E_DESCR,
        _b4(0xAE, 0xAE, ord("R"), ord("r")),
        _b4(0xDE, 0xFE, ord("T"), ord("t")),
        _Y_DESCR,
        _U_DESCR,
        _I_DESCR,
        _O_DESCR,
        _b4(0xB6, 0xB6, ord("P"), ord("p")),
    ]
    + [
        _b4(ord("{"), ord("["), ord("{"), ord("[")),
        _b4(ord("}"), ord("]"), ord("}"), ord("]")),
        _b4(0, 0, 0, 0),
        _b4(ord("0"), ord("0"), ord("0"), ord("1")),
        _b4(ord("0"), ord("0"), ord("0"), ord("2")),
        _b4(ord("0"), ord("0"), ord("0"), ord("3")),
    ]
    + [
        _A_DESCR,
        _b4(0xA7, 0xDF, ord("S"), ord("s")),
        _b4(0xD0, 0xF0, ord("D"), ord("d")),
        _F_DESCR,
        _G_DESCR,
        _H_DESCR,
        _J_DESCR,
        _K_DESCR,
        _b4(0xA3, 0xA3, ord("L"), ord("l")),
    ]
    + [
        _b4(ord(":"), ord(";"), ord(":"), ord(";")),
        _b4(ord('"'), ord("'"), ord('"'), ord("'")),
        _b4(0, 0, 0, 0),
        _b4(0, 0, 0, 0),
        _b4(ord("0"), ord("0"), ord("0"), ord("4")),
        _b4(ord("0"), ord("0"), ord("0"), ord("5")),
        _b4(ord("0"), ord("0"), ord("0"), ord("6")),
    ]
    + [
        _b4(0xBB, 0xAB, ord(">"), ord("<")),
        _b4(0xAC, 0xB1, ord("Z"), ord("z")),
        _b4(0xF7, 0xD7, ord("X"), ord("x")),
        _b4(0xC7, 0xE7, ord("C"), ord("c")),
        _b4(0xAA, 0xAA, ord("V"), ord("v")),
        _b4(0xBA, 0xBA, ord("B"), ord("b")),
        _N_DESCR,
        _b4(0xBF, 0xB8, ord("M"), ord("m")),
    ]
    + [
        _b4(ord("<"), ord(","), ord("<"), ord(",")),
        _b4(ord(">"), ord("."), ord(">"), ord(".")),
        _b4(ord("?"), ord("/"), ord("?"), ord("/")),
        _b4(0, 0, 0, 0),
        _b4(ord("0"), ord("0"), ord("0"), ord(".")),
        _b4(ord("0"), ord("0"), ord("0"), ord("7")),
        _b4(ord("0"), ord("0"), ord("0"), ord("8")),
        _b4(ord("0"), ord("0"), ord("0"), ord("9")),
    ]
)

# High keymap: key codes 0x40-0x77 (index 0-0x37).
_HI_TYPES = (
    [34, 0, 65, 0, 4, 2, 0, 65, 65, 65, 0, 65, 65, 65, 65, 65]
    + [65] * 10
    + [1, 1, 0, 0, 0, 64]
    + [128] * 14
    + [66, 65, 68, 68]
    + [128] * 6
)
_HI_MAP = (
    [
        _SPACE_DESCR,
        _b4(8, 8, 8, 8),
        _TAB_DESCR,
        _b4(13, 13, 13, 13),
        _b4(0, 0, 10, 13),
        _b4(0, 0, 0x9B, 27),
        _b4(127, 127, 127, 127),
        _INSERT_DESCR,
        _PAGEUP_DESCR,
        _PAGEDOWN_DESCR,
        _b4(ord("-"), ord("-"), ord("-"), ord("-")),
        _F11_DESCR,
        _UP_DESCR,
        _DOWN_DESCR,
        _RIGHT_DESCR,
        _LEFT_DESCR,
    ]
    + [
        _F1_DESCR,
        _F2_DESCR,
        _F3_DESCR,
        _F4_DESCR,
        _F5_DESCR,
        _F6_DESCR,
        _F7_DESCR,
        _F8_DESCR,
        _F9_DESCR,
        _F10_DESCR,
    ]
    + [
        _b4(ord("["), ord("("), ord("["), ord("(")),
        _b4(ord("]"), ord(")"), ord("]"), ord(")")),
        _b4(ord("/"), ord("/"), ord("/"), ord("/")),
        _b4(ord("*"), ord("*"), ord("*"), ord("*")),
        _b4(ord("+"), ord("+"), ord("+"), ord("+")),
        _HELP_DESCR,
    ]
    + [_b4(0, 0, 0, 0)] * 14
    + [_PAUSEBREAK_DESCR, _F12_DESCR, _HOME_DESCR, _END_DESCR]
    + [_b4(0, 0, 0, 0)] * 6
)

_LO_CAPSABLE = (0x00, 0x00, 0xFF, 0x03, 0xFF, 0x01, 0xFE, 0x00)
_LO_REPEATABLE = (0xFF, 0xBF, 0xFF, 0xEF, 0xFF, 0xEF, 0xFF, 0xF7)
_HI_CAPSABLE = (0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00)
_HI_REPEATABLE = (0x47, 0xF3, 0x00, 0x7C, 0x00, 0x00, 0x00)


def _bit(bitmap, index):
    return bool(bitmap[index // 8] & (1 << (index & 7)))


def _get_map_char(mapping, idx):
    return (mapping >> ((3 - idx) * 8)) & 0xFF


class _DefaultKeyMap:
    """the built-in US keymap (defaultkeymap.c) as plain Python data"""

    def lo_type(self, code):
        return _LO_TYPES[code]

    def lo_map(self, code):
        return _LO_MAP[code]

    def lo_capsable(self, code):
        return _bit(_LO_CAPSABLE, code)

    def lo_repeatable(self, code):
        return _bit(_LO_REPEATABLE, code)

    def hi_type(self, code):
        return _HI_TYPES[code]

    def hi_map(self, code):
        return _HI_MAP[code]

    def hi_capsable(self, code):
        return _bit(_HI_CAPSABLE, code)

    def hi_repeatable(self, code):
        return _bit(_HI_REPEATABLE, code)

    def string(self, mapping, idx):
        idx *= 2
        return mapping[mapping[idx + 1] : mapping[idx + 1] + mapping[idx]]

    def dead(self, mapping, idx):
        idx *= 2
        return mapping[idx], mapping[idx + 1]

    def byte_at(self, mapping, offset):
        return mapping[offset]


class _MemKeyMap:
    """a ``struct KeyMap`` and its arrays in guest memory"""

    def __init__(self, mem, addr):
        self.mem = mem
        self.addr = addr

    def _ptr(self, index):
        return self.mem.r32(self.addr + index * 4)

    def lo_type(self, code):
        return self.mem.r8(self._ptr(0) + code)

    def lo_map(self, code):
        return self.mem.r32(self._ptr(1) + code * 4)

    def lo_capsable(self, code):
        return bool(self.mem.r8(self._ptr(2) + code // 8) & (1 << (code & 7)))

    def lo_repeatable(self, code):
        return bool(self.mem.r8(self._ptr(3) + code // 8) & (1 << (code & 7)))

    def hi_type(self, code):
        return self.mem.r8(self._ptr(4) + code)

    def hi_map(self, code):
        return self.mem.r32(self._ptr(5) + code * 4)

    def hi_capsable(self, code):
        return bool(self.mem.r8(self._ptr(6) + code // 8) & (1 << (code & 7)))

    def hi_repeatable(self, code):
        return bool(self.mem.r8(self._ptr(7) + code // 8) & (1 << (code & 7)))

    def string(self, mapping, idx):
        idx *= 2
        length = self.mem.r8(mapping + idx)
        offset = self.mem.r8(mapping + idx + 1)
        return self.mem.r_block(mapping + offset, length)

    def dead(self, mapping, idx):
        idx *= 2
        return self.mem.r8(mapping + idx), self.mem.r8(mapping + idx + 1)

    def byte_at(self, mapping, offset):
        return self.mem.r8(mapping + offset)


_DEFAULT_KEYMAP = _DefaultKeyMap()


def build_default_keymap(mem, alloc, label="console keymap"):
    """lay the built-in US keymap out in guest memory.

    Builds the eight arrays a ``struct KeyMap`` points at -- the map-type bytes,
    the four-character maps and the capsable/repeatable bitmaps, for the low and
    the high halves -- and returns ``(addr, mem_obj)`` where ``addr`` is the
    ``struct KeyMap`` and ``mem_obj`` owns the whole block
    (``alloc.free_memory(mem_obj)`` releases it).

    This is what ``console.device/CD_ASKDEFAULTKEYMAP`` hands back and what a
    unit's private ``cu_KeyMapStruct`` is copied from.  A ``km_*KeyMap`` entry
    holds a plain four-character int for an ordinary key and a pointer to the
    dead-key or string descriptor otherwise (the type byte says which), exactly
    as the C tables lay it out, so ``_MemKeyMap`` reads it like
    ``_DefaultKeyMap``.
    """
    items = []
    index = {}

    def item(data):
        key = bytes(data)
        i = index.get(key)
        if i is None:
            i = len(items)
            index[key] = i
            items.append(key)
        return i

    lo_types = item(bytes(_LO_TYPES))
    lo_caps = item(bytes(_LO_CAPSABLE))
    lo_rep = item(bytes(_LO_REPEATABLE))
    hi_types = item(bytes(_HI_TYPES))
    hi_caps = item(bytes(_HI_CAPSABLE))
    hi_rep = item(bytes(_HI_REPEATABLE))

    def descriptor(mapping):
        return None if isinstance(mapping, int) else item(mapping)

    lo_desc = [descriptor(m) for m in _LO_MAP]
    hi_desc = [descriptor(m) for m in _HI_MAP]

    # the two map arrays and the struct KeyMap itself hold addresses that are
    # only known after the base is allocated; reserve their slots now
    lo_array = len(items)
    items.append(b"\x00" * (len(_LO_MAP) * 4))
    hi_array = len(items)
    items.append(b"\x00" * (len(_HI_MAP) * 4))
    struct_index = len(items)
    items.append(b"\x00" * KEYMAP_SIZE)

    offsets = []
    off = 0
    for data in items:
        off = (off + 3) & ~3  # keep every pointer 4-byte aligned
        offsets.append(off)
        off += len(data)
    size = (off + 3) & ~3

    mem_obj = alloc.alloc_memory(size, label=label)
    base = mem_obj.addr

    def addr_of(i):
        return base + offsets[i]

    for i, data in enumerate(items):
        if i in (lo_array, hi_array, struct_index):
            continue
        mem.w_block(base + offsets[i], data)

    def map_array(mappings, descriptors):
        # an ordinary key stores its four characters inline; a descriptor key
        # stores the address of its descriptor
        return b"".join(
            struct.pack(">I", mapping if desc is None else addr_of(desc))
            for mapping, desc in zip(mappings, descriptors)
        )

    mem.w_block(addr_of(lo_array), map_array(_LO_MAP, lo_desc))
    mem.w_block(addr_of(hi_array), map_array(_HI_MAP, hi_desc))
    keymap = b"".join(
        struct.pack(">I", addr_of(i))
        for i in (
            lo_types,
            lo_array,
            lo_caps,
            lo_rep,
            hi_types,
            hi_array,
            hi_caps,
            hi_rep,
        )
    )
    mem.w_block(addr_of(struct_index), keymap)
    return addr_of(struct_index), mem_obj


def _get_key_info(km, code, qual):
    """port of ``GetKeyInfo`` (support.c)

    Returns ``(map_type, mapping, kcf_qual)`` or ``None`` when the key is not
    valid for this qualifier combination.
    """
    if code & IECODE_UP_PREFIX:  # key released
        return None
    if code >= 128:  # keymaps only cover 128 keys
        return None

    kcf_qual = KC_NOQUAL
    code &= ~IECODE_UP_PREFIX

    if qual & (IEQUALIFIER_LSHIFT | IEQUALIFIER_RSHIFT):
        kcf_qual |= KCF_SHIFT
    if qual & (IEQUALIFIER_LALT | IEQUALIFIER_RALT):
        kcf_qual |= KCF_ALT
    if qual & IEQUALIFIER_CONTROL:
        kcf_qual |= KCF_CONTROL

    if code <= 0x3F:
        map_type = km.lo_type(code)
        mapping = km.lo_map(code)
        capsable = km.lo_capsable(code)
        repeatable = km.lo_repeatable(code)
    else:
        code -= 0x40
        if code >= 0x38:
            return None
        map_type = km.hi_type(code)
        mapping = km.hi_map(code)
        capsable = km.hi_capsable(code)
        repeatable = km.hi_repeatable(code)

    if (qual & IEQUALIFIER_REPEAT) and not repeatable:
        return None
    if (qual & IEQUALIFIER_CAPSLOCK) and capsable:
        kcf_qual |= KCF_SHIFT
    return map_type, mapping, kcf_qual


def _get_dead_key_index(km, code, qual):
    """port of ``GetDeadKeyIndex`` (support.c): the dead key's index or -1"""
    if code >= 0x78:
        return -1
    info = _get_key_info(km, code, qual)
    if info is None:
        return -1
    map_type, mapping, kcf_qual = info
    if not map_type & KCF_DEAD:
        return -1
    idx = KEYMAPSTR_TABLE[map_type & KC_VANILLA][kcf_qual]
    if idx == -1:
        return -1
    if km.byte_at(mapping, idx * 2) == DPF_DEAD:
        return km.byte_at(mapping, idx * 2 + 1) & 0xFF
    return -1


def _convert_event(mem, km, event_addr, buf):
    """convert one RAWKEY event, appending to ``buf``

    Returns ``False`` on buffer overflow (the earlier bytes are already in
    ``buf``), ``True`` otherwise.
    """
    code = mem.r16(event_addr + 6)
    qual = mem.r16(event_addr + 8)
    info = _get_key_info(km, code, qual)
    if info is None:
        return True
    map_type, mapping, kcf_qual = info

    action = map_type & (KCF_STRING | KCF_DEAD | KCF_NOP)
    if action == KC_NOQUAL:
        idx = KEYMAPTYPE_TABLE[map_type & KC_VANILLA][kcf_qual]
        if idx == -1:
            return True
        if idx == -2:
            # Ctrl-C style combo: bit 5 and 6 are cleared
            char = _get_map_char(mapping, 3) & ~((1 << 5) | (1 << 6))
        else:
            char = _get_map_char(mapping, idx)
        if char:
            return buf.write(bytes([char & 0xFF]))
        return True

    if action == KCF_STRING:
        idx = KEYMAPSTR_TABLE[map_type & KC_VANILLA][kcf_qual]
        if idx == -1:
            return True
        return buf.write(km.string(mapping, idx))

    if action == KCF_DEAD:
        idx = KEYMAPSTR_TABLE[map_type & KC_VANILLA][kcf_qual]
        if idx == -1:
            return True
        dead_type, dead_val = km.dead(mapping, idx)
        if dead_type == 0:
            return buf.write(bytes([dead_val]))
        if dead_type == DPF_DEAD:
            return True
        if dead_type == DPF_MOD:
            # look at the previous one or two key presses
            dk_idx = 0
            dki_1 = _get_dead_key_index(
                km, mem.r8(event_addr + 10), mem.r8(event_addr + 11)
            )
            if dki_1 != -1:
                dk_idx = dki_1
                if dki_1 >> DP_2DFACSHIFT:
                    dk_idx = (dki_1 & DP_2DINDEXMASK) * (dki_1 >> DP_2DFACSHIFT)
                    dki_2 = _get_dead_key_index(
                        km, mem.r8(event_addr + 12), mem.r8(event_addr + 13)
                    )
                    if dki_2 != -1:
                        dk_idx += dki_2 & DP_2DINDEXMASK
            return buf.write(bytes([km.byte_at(mapping, dead_val + dk_idx) & 0xFF]))
        return True

    # KCF_NOP, or a key type with more than one decode action: nothing
    return True


class _Buffer:
    def __init__(self, length):
        self.length = length
        self.data = bytearray()

    def write(self, chunk):
        if len(self.data) + len(chunk) > self.length:
            return False
        self.data += chunk
        return True


def raw_key_convert(mem, events, buffer, length, keymap):
    """port of ``MapRawKey`` (maprawkey.c) that follows the event chain

    ``events`` is the address of an ``InputEvent`` chain, ``buffer``/``length``
    the destination, ``keymap`` an explicit ``struct KeyMap`` or 0 for the
    built-in default.  Returns the number of bytes converted, or -1 on buffer
    overflow.  Nothing is written to ``buffer`` when -1 is returned.
    """
    km = _MemKeyMap(mem, keymap) if keymap else _DEFAULT_KEYMAP
    buf = _Buffer(length)
    seen = set()
    while events:
        if events in seen:  # a cyclic chain: refuse rather than loop forever
            return -1
        seen.add(events)
        if mem.r8(events + 4) == IECLASS_RAWKEY:
            if not _convert_event(mem, km, events, buf):
                return -1
        events = mem.r32(events)
    if buf.data:
        if not buffer:
            return -1
        mem.w_block(buffer, bytes(buf.data))
    return len(buf.data)
