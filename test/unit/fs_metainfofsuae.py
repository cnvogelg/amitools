from amitools.fs.meta_info_fsuae import MetaInfoFSUAE


def fs_metainfofsuae_is_file_test():
    assert MetaInfoFSUAE.is_meta_file("bla.uaem")
    assert not MetaInfoFSUAE.is_meta_file("bla.txt")


def check_parse(line):
    mif = MetaInfoFSUAE()
    mi = mif.parse_data(line)
    assert mi
    line_g = mif.generate_data(mi)
    assert line_g == line


def fs_metainfofsuae_parse_test():
    check_parse("----rwed 2019-02-22 22:36:14.24 \n")
    check_parse("hspa---- 2019-01-31 08:36:14.24 bla fasel\n")


def fs_metainfofsuae_vamos_extension_test():
    # the group/other bits and the owner ids have no FS-UAE field, so they are
    # kept in a ``#vamos`` second line that the upstream readers ignore
    line = "----rwed 2019-02-22 22:36:14.24 hello\n#vamos 0x00000800 1000 1000\n"
    check_parse(line)
    mif = MetaInfoFSUAE()
    mi = mif.parse_data(line)
    assert mi.get_protect() == 0x00000800
    assert mi.get_owner_uid() == 1000
    assert mi.get_owner_gid() == 1000
    assert mi.get_comment().get_unicode() == "hello"


def check_file(path, line):
    mif = MetaInfoFSUAE()
    mi = mif.parse_data(line)
    mif.save_meta(path, mi)
    mi2 = mif.load_meta(path)
    line_g = mif.generate_data(mi2)
    assert line == line_g


def fs_metinfofsuae_rw_test(tmpdir):
    path = str(tmpdir.join("bla.uaem"))
    check_file(path, "----rwed 2019-02-22 22:36:14.24 \n")
    check_file(path, "hspa---- 2019-01-31 08:36:14.24 bla fasel\n")
    check_file(
        path,
        "----rwed 2019-02-22 22:36:14.24 hello\n#vamos 0x00000800 1000 1000\n",
    )
