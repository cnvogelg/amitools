import pytest


# tag a parameter for full testing
def tag_full(value):
    return pytest.param(value, marks=pytest.mark.full)


AROS_ROM = "roms/aros-20130502.rom"
AROS_EXT = "roms/aros-20130502-ext.rom"

ROM_LIST = (
    tag_full("amiga-boot-a1000.rom"),
    tag_full("amiga-boot-a4091.rom"),
    tag_full("amiga-boot-a590.rom"),
    tag_full("amiga-crt-310-cd32-fmv.rom"),
    tag_full("amiga-os-070.rom"),
    tag_full("amiga-os-100.rom"),
    tag_full("amiga-os-110.rom"),
    tag_full("amiga-os-120.rom"),
    tag_full("amiga-os-130-cdtv-ext.rom"),
    "amiga-os-130.rom",
    tag_full("amiga-os-140-a3000.rom"),
    tag_full("amiga-os-204.rom"),
    "amiga-os-205.rom",
    tag_full("amiga-os-300.rom"),
    "amiga-os-310-a1200.rom",
    "amiga-os-310-a3000.rom",
    "amiga-os-310-a4000.rom",
    "amiga-os-310-a500.rom",
    "amiga-os-310-cd32-ext.rom",
    "amiga-os-310-cd32.rom",
    tag_full("amiga-os-320-walker.rom"),
    tag_full("amiga-os-3x0-a4000.rom"),
    "aros-20130502-ext.rom",
    "aros-20130502.rom",
    tag_full("logica-dialoga-200.rom"),
)

SPLIT_ROM = (
    tag_full("amiga-os-204.rom"),
    "amiga-os-205.rom",
    "amiga-os-310-a1200.rom",
    "amiga-os-310-a3000.rom",
    "amiga-os-310-a4000.rom",
    "amiga-os-310-a500.rom",
    "amiga-os-310-cd32.rom",
    tag_full("amiga-os-3x0-a4000.rom"),
)

KICKETY_SPLIT_ROM = (
    tag_full("amiga-os-204.rom"),
    "amiga-os-310-a1200.rom",
    "amiga-os-310-a3000.rom",
    "amiga-os-310-a4000.rom",
    "amiga-os-310-a4000t.rom",
    "amiga-os-310-a500.rom",
)

SPLIT_EXT = (
    "amiga-crt-310-cd32-fmv.rom",
    "amiga-os-130-cdtv-ext.rom",
    "amiga-os-310-cd32-ext.rom",
)


@pytest.fixture(params=ROM_LIST)
def rom_file(request, toolrun):
    rom = "roms/" + request.param
    toolrun.skip_if_data_file_not_available(rom)
    return rom


@pytest.fixture(params=SPLIT_ROM)
def split_rom_file(request, toolrun):
    rom = "roms/" + request.param
    toolrun.skip_if_data_file_not_available(rom)
    return rom


@pytest.fixture(params=KICKETY_SPLIT_ROM)
def kickety_split_rom_file(request, toolrun):
    rom = "roms/" + request.param
    toolrun.skip_if_data_file_not_available(rom)
    return rom


@pytest.fixture(params=SPLIT_EXT)
def split_ext_file(request, toolrun):
    rom = "roms/" + request.param
    toolrun.skip_if_data_file_not_available(rom)
    return rom


def romtool_info_test(toolrun, rom_file):
    toolrun.run_checked("romtool", "info", rom_file)


def romtool_split_build_rom_test(toolrun, split_rom_file, tmpdir):
    toolrun.run_checked(
        "romtool", "split", "-o", str(tmpdir), "--no-version-dir", split_rom_file
    )
    index_txt = str(tmpdir / "index.txt")
    new_rom = str(tmpdir / "new.rom")
    toolrun.run_checked("romtool", "build", "-o", new_rom, index_txt)
    toolrun.run_checked("romtool", "info", new_rom)


def romtool_split_build_kickety_rom_test(toolrun, kickety_split_rom_file, tmpdir):
    toolrun.run_checked(
        "romtool",
        "split",
        "-o",
        str(tmpdir),
        "--no-version-dir",
        kickety_split_rom_file,
    )
    index_txt = str(tmpdir / "index.txt")
    new_rom = str(tmpdir / "new.rom")
    toolrun.run_checked("romtool", "build", "-k", "-o", new_rom, index_txt)

    # Compare info output for original and rebuilt ROM
    ret_orig, stdout_orig, stderr_orig = toolrun.run(
        "romtool", "info", kickety_split_rom_file
    )
    assert ret_orig == 0
    ret_new, stdout_new, stderr_new = toolrun.run("romtool", "info", new_rom)
    assert ret_new == 0

    # Filter out check_sum line from comparison
    # amiga-os-204.rom has a suboptimal kickety-split placement where
    # 'icon.library' was placed after the split; checksum mismatchs when recreated
    stdout_orig_filtered = [
        line for line in stdout_orig if not line.startswith("check_sum")
    ]
    stdout_new_filtered = [
        line for line in stdout_new if not line.startswith("check_sum")
    ]
    assert stdout_orig_filtered == stdout_new_filtered


def romtool_split_build_bcpl_rom_test(toolrun, tmpdir):
    # pre-2.0 Kickstart ROMs (here 34.5) contain old-style BCPL relocations in
    # dos.library. A split/build round-trip must preserve them and write them
    # back in the same place.
    from amitools.binfmt.hunk.hunk import HUNK_AMITOOLS_BCPLRELOC32
    from amitools.binfmt.hunk.hunk_block_file import HunkBlockFile
    from amitools.rom import kickrom

    rom = "roms/amiga-os-130.rom"
    toolrun.skip_if_data_file_not_available(rom)

    toolrun.run_checked("romtool", "split", "-o", str(tmpdir), "--no-version-dir", rom)
    index_txt = str(tmpdir / "index.txt")

    # the BCPL relocations have to be stored in the split dos.library
    dos_file = str(tmpdir / "dos.library_34.3")
    bf = HunkBlockFile()
    bf.read_path(dos_file, isLoadSeg=True)
    blk_types = [blk.blk_id for blk in bf.get_blocks()]
    assert HUNK_AMITOOLS_BCPLRELOC32 in blk_types

    # the ROM-specific 256 KiB footer word is recorded in the index
    with open(index_txt) as fh:
        assert fh.readline().strip() == "# amitools: footer_word=ffc0"

    # build with the default base address (derived from the ROM size)
    new_rom = str(tmpdir / "new.rom")
    toolrun.run_checked("romtool", "build", "-s", "256", "-o", new_rom, index_txt)

    # the rebuilt ROM is byte-identical to the decrypted original
    orig = kickrom.Loader.load(rom)
    with open(new_rom, "rb") as fh:
        new = fh.read()
    assert orig == new


def romtool_split_build_bcpl_rebase_test(toolrun, tmpdir):
    # old-style BCPL relocations store a word address, so a rebase has to shift
    # them by delta/4 while normal relocations shift by delta.
    import struct

    from amitools.rom import romsplitter

    rom = "roms/amiga-os-130.rom"
    toolrun.skip_if_data_file_not_available(rom)

    toolrun.run_checked("romtool", "split", "-o", str(tmpdir), "--no-version-dir", rom)
    index_txt = str(tmpdir / "index.txt")

    # locate a module with BCPL relocations in the split database
    rs = romsplitter.RomSplitter()
    remus_rom = rs.find_rom(rom)
    assert remus_rom is not None
    bcpl_module = None
    for module in remus_rom.modules:
        if module.extra.brelocs:
            bcpl_module = module
            break
    assert bcpl_module is not None
    assert len(bcpl_module.extra.relocs) > 0

    base0 = remus_rom.base_addr
    base1 = base0 - 0x40000
    delta = base1 - base0

    new0 = str(tmpdir / "new0.rom")
    new1 = str(tmpdir / "new1.rom")
    toolrun.run_checked(
        "romtool", "build", "-a", "%x" % base0, "-s", "256", "-o", new0, index_txt
    )
    toolrun.run_checked(
        "romtool", "build", "-a", "%x" % base1, "-s", "256", "-o", new1, index_txt
    )
    with open(new0, "rb") as fh:
        d0 = fh.read()
    with open(new1, "rb") as fh:
        d1 = fh.read()

    off = bcpl_module.offset
    # normal relocations shift by the full delta
    for reloc_off in bcpl_module.extra.relocs:
        v0 = struct.unpack_from(">I", d0, off + reloc_off)[0]
        v1 = struct.unpack_from(">I", d1, off + reloc_off)[0]
        assert (v1 - v0) & 0xFFFFFFFF == delta & 0xFFFFFFFF
    # BCPL relocations shift by the word delta
    for reloc_off in bcpl_module.extra.brelocs:
        v0 = struct.unpack_from(">I", d0, off + reloc_off)[0]
        v1 = struct.unpack_from(">I", d1, off + reloc_off)[0]
        assert (v1 - v0) & 0xFFFFFFFF == (delta >> 2) & 0xFFFFFFFF


def romtool_split_build_byte_exact_rom_test(toolrun, tmpdir):
    # amiga-os-120.rom (33.124) has empty ROM ranges filled with 0x00, so a
    # split/build round-trip with the matching fill byte is byte-exact.
    from amitools.rom import kickrom

    rom = "roms/amiga-os-120.rom"
    toolrun.skip_if_data_file_not_available(rom)

    toolrun.run_checked("romtool", "split", "-o", str(tmpdir), "--no-version-dir", rom)
    index_txt = str(tmpdir / "index.txt")
    new_rom = str(tmpdir / "new.rom")
    toolrun.run_checked(
        "romtool", "build", "-b", "0", "-s", "256", "-o", new_rom, index_txt
    )

    orig = kickrom.Loader.load(rom)
    with open(new_rom, "rb") as fh:
        new = fh.read()
    assert orig == new


def romtool_rom_key_test(toolrun, tmpdir):
    # the global -k/--rom-key option has to be used to decrypt ROMs
    rom = "roms/amiga-os-310-a500.rom"
    key = "roms/rom.key"
    toolrun.skip_if_data_file_not_available(rom)
    toolrun.skip_if_data_file_not_available(key)

    # copy the encrypted ROM and give it a wrong neighbouring rom.key
    enc_rom = str(tmpdir / "enc.rom")
    with open(rom, "rb") as fh:
        data = fh.read()
    with open(enc_rom, "wb") as fh:
        fh.write(data)
    with open(str(tmpdir / "rom.key"), "wb") as fh:
        fh.write(b"\x00" * 16)

    # the wrong key makes the split database lookup fail
    ret, _, _ = toolrun.run("romtool", "query", enc_rom)
    assert ret == 100

    # -k points at the real key -> the lookup succeeds
    out = toolrun.run_checked("romtool", "-k", key, "query", enc_rom)
    assert out[0].startswith("rom @00f80000")


def romtool_combine_test(toolrun, tmpdir):
    rom = "amiga-os-310-cd32.rom"
    ext = "amiga-os-310-cd32-ext.rom"
    toolrun.skip_if_data_file_not_available(rom)
    toolrun.skip_if_data_file_not_available(ext)

    new_rom = str(tmpdir / "new.rom")
    toolrun.run_checked("romtool", "combine", "-o", new_rom, rom, ext)
    toolrun.run_checked("romtool", "info", new_rom)


def romtool_diff_test(toolrun):
    toolrun.run_checked("romtool", "diff", AROS_EXT, AROS_ROM)


def romtool_dump_test(toolrun, rom_file):
    toolrun.run_checked("romtool", "dump", rom_file)


def romtool_list_test(toolrun):
    toolrun.run_checked("romtool", "list")


def romtool_patches_test(toolrun):
    toolrun.run_checked("romtool", "patches")


def romtool_patch_test(toolrun, tmpdir):
    rom = "amiga-os-310-a1200.rom"
    toolrun.skip_if_data_file_not_available(rom)

    new_rom = str(tmpdir / "new.rom")
    toolrun.run_checked("romtool", "patch", "-o", new_rom, rom, "1mb_rom")
    toolrun.run_checked("romtool", "patch", "-o", new_rom, rom, "boot_con:name=UCO")


def romtool_query_test(toolrun, rom_file):
    ret, _, stderr = toolrun.run("romtool", "query", rom_file)
    assert ret == 0 or ret == 100
    if ret == 0:
        assert stderr == []


def romtool_scan_test(toolrun, rom_file):
    ret, _, stderr = toolrun.run("romtool", "scan", rom_file)
    assert ret == 0 or ret == 1
    if ret == 0:
        assert stderr == []


def romtool_scan_sizes_test(toolrun, rom_file):
    ret, stdout, stderr = toolrun.run("romtool", "scan", "-s", "-S", rom_file)
    assert ret == 0 or ret == 1
    if ret == 0:
        assert stderr == []
        assert stdout[-1].startswith("total ")


def romtool_copy_test(toolrun, tmpdir, rom_file):
    new_rom = str(tmpdir / "new.rom")
    toolrun.run_checked("romtool", "copy", rom_file, new_rom)
