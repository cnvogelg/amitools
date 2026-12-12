"""``.uaem`` sidecar format tests (FS-UAE record + vamos extension lines)."""

from amitools.vamos.handler.uaem import UaemInfo, format_uaem, parse_uaem

DATE = 1700000000.0


def uaem_format_label_test():
    info = UaemInfo(comment="hello", protect=0x12345678, uid=7, gid=9, label="Work2")
    text = format_uaem(info, DATE)
    # the FS-UAE record stays the first line; the extension lines follow
    lines = text.splitlines()
    assert lines[0][8] == " "  # 8-char owner flag field, then a space
    assert lines[0].endswith(" hello")
    assert lines[1] == "#vamos 0x12345678 7 9"
    assert lines[2] == "#vamos-label Work2"


def uaem_parse_label_test():
    text = (
        "-------- 2023-11-14 22:13:20.00 note\n"
        "#vamos 0x00000008 1 2\n"
        "#vamos-label My Vol\n"
    )
    info = parse_uaem(text)
    assert info.comment == "note"
    assert info.protect == 0x8
    assert info.uid == 1
    assert info.gid == 2
    assert info.has_extra_line is True
    # a label may contain spaces (AmigaDOS volume names do)
    assert info.label == "My Vol"


def uaem_label_roundtrip_test():
    info = UaemInfo(comment="c", protect=0x1, uid=3, gid=4, label="Vol")
    back = parse_uaem(format_uaem(info, DATE))
    assert back.comment == "c"
    assert back.protect == 0x1
    assert back.uid == 3
    assert back.gid == 4
    assert back.label == "Vol"


def uaem_label_only_test():
    # a root sidecar may carry only a label: the FS-UAE first line stays valid
    text = format_uaem(UaemInfo(label="JustLabel"), DATE)
    assert text.splitlines() == [
        "-------- 2023-11-14 22:13:20.00 ",
        "#vamos-label JustLabel",
    ]
    info = parse_uaem(text)
    assert info.label == "JustLabel"
    assert info.has_extra_line is False


def uaem_label_prefix_test():
    # ``#vamos-label`` must not be mistaken for the ``#vamos`` extension line
    text = "-------- 2023-11-14 22:13:20.00\n#vamos-label X\n"
    info = parse_uaem(text)
    assert info.label == "X"
    assert info.has_extra_line is False


def uaem_plain_record_test():
    # a genuine FS-UAE sidecar (no extension) parses with no label
    text = "hsparwed 2023-11-14 22:13:20.00 comment\n"
    info = parse_uaem(text)
    assert info.label == ""
    assert info.has_extra_line is False
    # "hsparwed" is every owner bit set
    assert info.protect == 0xFF
