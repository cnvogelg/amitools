"""Layout and constant checks for the serial.device request (devices/serial.h).

``struct IOExtSer`` embeds ``struct IOStdReq`` (0x30 bytes) and adds the serial
parameters, for 0x52 bytes total.  The ``IOSer`` subfield aliases expose the
common IOStdReq fields directly on the struct.
"""

from amitools.vamos.libstructs import (
    IOExtSerStruct,
    IORequestStruct,
    NSCMD_DEVICEQUERY,
    NSDEVTYPE_SERIAL,
    SDCMD_BREAK,
    SDCMD_QUERY,
    SDCMD_SETPARAMS,
    SERF_EOFMODE,
    SERF_SHARED,
    SerErr_DevBusy,
    SerErr_UnitBusy,
)
from amitools.vamos.machine.mock import MockMemory


def libstructs_serial_iorequest_layout_test():
    # NDK exec/io.h: struct IOStdReq is 0x30 bytes
    assert IORequestStruct.get_byte_size() == 0x30
    # NDK devices/serial.h: IOExtSer = IOStdReq + serial parameters = 0x52
    assert IOExtSerStruct.get_byte_size() == 0x52


def libstructs_serial_field_offsets_test():
    def off(name):
        return IOExtSerStruct.sdef.find_field_def_by_name(name).offset

    assert off("IOSer") == 0x00
    assert off("io_CtlChar") == 0x30
    assert off("io_RBufLen") == 0x34
    assert off("io_ExtFlags") == 0x38
    assert off("io_Baud") == 0x3C
    assert off("io_BrkTime") == 0x40
    assert off("io_TermArray") == 0x44
    assert off("io_ReadLen") == 0x4C
    assert off("io_WriteLen") == 0x4D
    assert off("io_StopBits") == 0x4E
    assert off("io_SerFlags") == 0x4F
    assert off("io_Status") == 0x50


def libstructs_serial_iostdreq_aliases_test():
    mem = MockMemory()
    io = IOExtSerStruct(mem, 0x100)

    # the IOStdReq fields resolve through the IOSer subfield aliases
    io.length.val = 5
    io.data.val = 0x2000
    io.actual.val = 3
    io.command.val = SDCMD_QUERY
    io.error.val = SerErr_DevBusy
    io.unit.aptr = 0x3000

    # the serial parameters are direct fields
    io.baud.val = 9600
    io.ser_flags.val = SERF_SHARED | SERF_EOFMODE
    io.status.val = 0

    assert io.length.addr == 0x100 + 0x24
    assert io.data.addr == 0x100 + 0x28
    assert io.actual.addr == 0x100 + 0x20
    assert io.offset.addr == 0x100 + 0x2C
    assert io.baud.addr == 0x100 + 0x3C
    assert io.status.addr == 0x100 + 0x50
    # the embedded IOStdReq is the message the framework replies to
    assert io.message.addr == 0x100 + 0x00


def libstructs_serial_constants_test():
    # commands (devices/serial.h): SDCMD_* follow CMD_NONSTD
    assert (SDCMD_QUERY, SDCMD_BREAK, SDCMD_SETPARAMS) == (9, 10, 11)
    # NSD (exec/io.h)
    assert NSCMD_DEVICEQUERY == 0x4000
    assert NSDEVTYPE_SERIAL == 9
    # error codes
    assert SerErr_DevBusy == 1
    assert SerErr_UnitBusy == 16
