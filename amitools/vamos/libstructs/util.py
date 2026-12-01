from amitools.vamos.astructs import (
    AmigaStructDef,
    AmigaStruct,
    APTR_VOID,
    UWORD,
    ULONG,
)


# TagItem
@AmigaStructDef
class TagItemStruct(AmigaStruct):
    _format = [(ULONG, "ti_Tag"), (ULONG, "ti_Data")]


# NamedObject (the public part; the rest is private to utility.library)
@AmigaStructDef
class NamedObjectStruct(AmigaStruct):
    _format = [(APTR_VOID, "no_Object")]


# ClockData
@AmigaStructDef
class ClockDataStruct(AmigaStruct):
    _format = [
        (UWORD, "sec"),
        (UWORD, "min"),
        (UWORD, "hour"),
        (UWORD, "mday"),
        (UWORD, "month"),
        (UWORD, "year"),
        (UWORD, "wday"),
    ]
