"""DosTag enum values (dos/dostags.h).

The numeric tag values are part of the dos.library ABI: a guest passes raw
longwords to ``SystemTagList()``/``CreateNewProc()``, so the enum has to match
the NDK exactly (notably the NewCLI/NewShell tags ``SYS_CmdStream`` and
``SYS_InName``).
"""

from amitools.vamos.libtypes.dostag import (
    ADO_Dummy,
    NP_Dummy,
    SYS_Dummy,
    DosTag,
)
from amitools.vamos.libtypes.tag import CommonTag

TAG_USER = CommonTag.TAG_USER


def libtypes_dostag_base_test():
    # the private tag bases are TAG_USER + a fixed offset (dos/dostags.h)
    assert TAG_USER == 0x80000000
    assert SYS_Dummy == TAG_USER + 32
    assert NP_Dummy == TAG_USER + 1000
    assert ADO_Dummy == TAG_USER + 2000


def libtypes_dostag_sys_test():
    # System()/SystemTagList() tags (RKRM DOS, "Processes")
    assert DosTag.SYS_Input == TAG_USER + 33
    assert DosTag.SYS_Output == TAG_USER + 34
    assert DosTag.SYS_Asynch == TAG_USER + 35
    assert DosTag.SYS_UserShell == TAG_USER + 36
    assert DosTag.SYS_CustomShell == TAG_USER + 37
    assert DosTag.SYS_Error == TAG_USER + 38
    # the NewCLI/NewShell tags; +7 and +10 are reserved
    assert DosTag.SYS_CmdStream == TAG_USER + 40
    assert DosTag.SYS_InName == TAG_USER + 41
    assert DosTag.SYS_ScriptInput == TAG_USER + 43
    assert DosTag.SYS_Background == TAG_USER + 44
    assert DosTag.SYS_CliNumPtr == TAG_USER + 45
    assert DosTag.SYS_CliType == TAG_USER + 46


def libtypes_dostag_newcli_tags_test():
    # the exact tags C:NewCLI passes (see newcli.asm, cli 47.2)
    assert DosTag.SYS_CmdStream == 0x80000028
    assert DosTag.SYS_InName == 0x80000029
    assert DosTag.SYS_UserShell == 0x80000024
    assert DosTag.SYS_Asynch == 0x80000023
    assert DosTag.SYS_Output == 0x80000022
    assert DosTag.NP_Name == 0x800003F4
