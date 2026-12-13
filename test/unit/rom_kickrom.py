import pytest

from amitools.rom.kickrom import KickRomAccess, create_fake_rom


def rom_kickrom_fake_test():
    data = create_fake_rom()
    assert len(data) == 512 * 1024
    access = KickRomAccess(data)
    # the synthetic image is a fully valid Kickstart ROM
    assert access.detect_kick_rom() == "ok"
    assert access.read_rom_ver_rev() == (40, 68)
    assert access.read_exec_ver_rev() == (40, 10)
    assert access.read_rom_size_field() == len(data)
    assert access.get_base_addr() == 0xF80000
    # no Kickstart code, just the version information
    assert data[0x100:0x200] == b"\x00" * 0x100


def rom_kickrom_fake_256k_test():
    data = create_fake_rom(256 * 1024)
    assert len(data) == 256 * 1024
    access = KickRomAccess(data)
    assert access.detect_kick_rom() == "ok"
    assert access.read_rom_size_field() == len(data)
    assert access.get_base_addr() == 0xFC0000


def rom_kickrom_fake_version_banner_test():
    # xvs.library/VirusExecutor scan the ROM version banner in this window
    # and expect the Kickstart marketing version there
    data = create_fake_rom()
    assert b"3.1 ROM " in data[0x64:0xC8]


def rom_kickrom_fake_bad_size_test():
    with pytest.raises(ValueError):
        create_fake_rom(1024)


def rom_kickrom_footer_word_test():
    # the ROM-specific word at size-0x10 of a 256 KiB ROM is restored on build
    data = bytearray(create_fake_rom(256 * 1024))
    access = KickRomAccess(data)
    access.write_footer(extra_word=0xFFC0)
    access.write_rom_size_field()
    access.write_check_sum()
    assert access.read_word(access.size - 0x10) == 0xFFC0
    # the word is not part of the footer signature but the ROM stays valid
    assert access.check_footer()
    assert access.detect_kick_rom() == "ok"
    # a 512 KiB ROM ignores extra_word and writes its own 0x0018
    data = bytearray(create_fake_rom(512 * 1024))
    access = KickRomAccess(data)
    access.write_footer(extra_word=0xFFC0)
    assert access.read_word(access.size - 0x10) == 0x0018
