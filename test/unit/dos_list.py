from amitools.vamos.lib.dos.dos_list import DosList

LDF_DEVICES = 1 << 2
LDF_VOLUMES = 1 << 3
LDF_ASSIGNS = 1 << 4


def dos_list_get_first_next_entry_test(mem_alloc):
    mem, alloc = mem_alloc
    dos_list = DosList(None, None, mem, alloc)
    vol = dos_list.add_volume("root")
    dh0 = dos_list.add_device("DH0", startup_bptr=1)
    assign = dos_list.add_assign("a", ["root:"])

    # devices only
    assert dos_list.get_first_entry(LDF_DEVICES) is dh0
    assert dos_list.get_next_entry(dh0, LDF_DEVICES) is None
    # volumes only
    assert dos_list.get_first_entry(LDF_VOLUMES) is vol
    assert dos_list.get_next_entry(vol, LDF_VOLUMES) is None
    # several types: link order is volume -> device -> assign
    all_types = LDF_DEVICES | LDF_VOLUMES | LDF_ASSIGNS
    assert dos_list.get_first_entry(all_types) is vol
    assert dos_list.get_next_entry(vol, all_types) is dh0
    assert dos_list.get_next_entry(dh0, all_types) is assign
    assert dos_list.get_next_entry(assign, all_types) is None
    assert dos_list.get_next_entry(None, LDF_DEVICES) is None
    dos_list.free_list()


def dos_list_device_link_test(mem_alloc):
    mem, alloc = mem_alloc
    dos_list = DosList(None, None, mem, alloc)

    volume = dos_list.add_volume("root")
    dh0 = dos_list.add_device(
        "DH0", startup_bptr=0x1234, task=0, exclusive=True, unit=0
    )
    dh1 = dos_list.add_device("DH1", startup_bptr=0x5678, unit=0)

    assert mem.r_bstr(volume.name_addr.addr) == "root"
    assert mem.r_bstr(dh0.name_addr.addr) == "DH0"
    assert mem.r_bstr(dh1.name_addr.addr) == "DH1"
    assert dos_list.get_head_addr() == volume.mem.addr
    assert volume.struct.dol_Next.aptr == dh0.mem.addr
    assert dh0.struct.dol_Next.aptr == dh1.mem.addr
    assert dh1.struct.dol_Next.aptr == 0
    assert dh0.struct.dol_Type.val == 0
    assert dh0.struct.dol_Startup.val == 0x1234
    assert dh0.exclusive is True
    assert dh0.unit == 0

    device_lock = dos_list.lock_dos_list(LDF_DEVICES)
    assert device_lock == dh0.mem.addr + 1
    assert dos_list.next_dos_entry(LDF_DEVICES, device_lock) == dh0.mem.addr
    assert dos_list.next_dos_entry(LDF_DEVICES, dh0.mem.addr) == dh1.mem.addr
    assert dos_list.next_dos_entry(LDF_DEVICES, dh1.mem.addr) == 0
    assert dos_list.lock_dos_list(LDF_VOLUMES) == volume.mem.addr + 1

    assert dos_list.remove_entry(dh0) is True
    assert volume.next is dh1
    assert volume.struct.dol_Next.aptr == dh1.mem.addr
    assert dh0.struct.dol_Next.aptr == 0
    assert dos_list.get_entry_by_name("dh0") is None
    dos_list.free_entry(dh0)
    dos_list.free_list()


def dos_list_remove_head_test(mem_alloc):
    mem, alloc = mem_alloc
    dos_list = DosList(None, None, mem, alloc)
    dh0 = dos_list.add_device("DH0", startup_bptr=1)
    dh1 = dos_list.add_device("DH1", startup_bptr=2)

    assert dos_list.remove_entry(dh0) is True
    assert dos_list.get_head_addr() == dh1.mem.addr
    assert dh0.struct.dol_Next.aptr == 0
    dos_list.free_entry(dh0)
    dos_list.free_list()


def dos_list_host_device_volume_pairs_test(mem_alloc):
    from types import SimpleNamespace

    mem, alloc = mem_alloc
    ports = {"system": 0x111, "ram": 0x222}

    def get_handler(name):
        return SimpleNamespace(dispatcher=SimpleNamespace(port=ports[name]))

    handler_mgr = SimpleNamespace(
        is_filesystem=lambda name: True,
        get_all_names=lambda: ["system", "ram"],
        get_handler=get_handler,
    )
    listing = DosList(None, None, mem, alloc, handler_mgr=handler_mgr)
    first = listing.add_volume("system")
    second = listing.add_volume("ram")
    # each volume's device entry reports that handler's own packet port
    listing.add_host_devices()
    cursor = listing.lock_dos_list(LDF_DEVICES)
    found = []
    while cursor:
        cursor = listing.next_dos_entry(LDF_DEVICES, cursor)
        if cursor:
            found.append(listing.get_entry_by_b_addr(cursor >> 2))
    assert [entry.name for entry in found] == ["system", "ram"]
    for volume, device in zip((first, second), found):
        assert volume.struct.dol_Task.aptr == device.struct.dol_Task.aptr
        assert listing.get_entry_by_name(device.name) is volume
        assert listing.get_entry_by_name(device.name, LDF_DEVICES) is device
        assert device.struct.dol_Startup.val == 0
    assert first.struct.dol_Task.aptr == ports["system"]
    assert second.struct.dol_Task.aptr == ports["ram"]
    listing.free_list()
    assert alloc.is_all_free()


def dos_list_publish_unpublish_test(mem_alloc):
    from types import SimpleNamespace
    from amitools.vamos.libstructs import DosListVolumeStruct

    mem, alloc = mem_alloc
    port = 0x444
    handler_mgr = SimpleNamespace(is_filesystem=lambda name: True)
    listing = DosList(None, None, mem, alloc, handler_mgr=handler_mgr)

    entry = listing.publish_volume("work", port)
    assert entry.struct_def is DosListVolumeStruct
    # the volume entry is visible ...
    assert listing.get_entry_by_name("work") is entry
    # ... and paired with a device entry carrying the handler port
    device = listing.get_entry_by_name("work", LDF_DEVICES)
    assert device is not None
    assert device.struct.dol_Task.aptr == port
    assert entry.struct.dol_Task.aptr == port

    assert listing.unpublish_volume("work") is True
    assert listing.get_entry_by_name("work") is None
    assert listing.get_entry_by_name("work", LDF_DEVICES) is None
    assert listing.unpublish_volume("work") is False
    assert alloc.is_all_free()


def dos_list_publish_binds_volume_node_test(mem_alloc):
    from types import SimpleNamespace

    mem, alloc = mem_alloc
    instance = SimpleNamespace(volume_node=None)
    handler_mgr = SimpleNamespace(
        is_filesystem=lambda name: True,
        get_default_instance=lambda name: instance if name == "work" else None,
    )
    listing = DosList(None, None, mem, alloc, handler_mgr=handler_mgr)

    entry = listing.publish_volume("work", 0x444)
    # the volume instance holds its DOS-list node while mounted ...
    assert instance.volume_node is entry
    assert listing.unpublish_volume("work") is True
    # ... and drops it again when the entry goes away
    assert instance.volume_node is None
    assert alloc.is_all_free()


def dos_list_publish_device_test(mem_alloc):
    from types import SimpleNamespace

    mem, alloc = mem_alloc
    handler_mgr = SimpleNamespace(is_filesystem=lambda name: name != "nil")
    listing = DosList(None, None, mem, alloc, handler_mgr=handler_mgr)

    # a non-filesystem handler is device-only (no volume entry)
    assert listing.publish_volume("nil", 0x55) is None
    device = listing.get_entry_by_name("nil", LDF_DEVICES)
    assert device is not None
    # no volume entry was created (get_entry_by_name falls back to devices)
    assert listing.entries_by_name.get("nil") is None
    assert device.struct.dol_Task.aptr == 0x55

    assert listing.unpublish_volume("nil") is True
    assert alloc.is_all_free()


def dos_list_publish_volume_lock_test(mem_alloc):
    from types import SimpleNamespace

    mem, alloc = mem_alloc
    locked = []

    class _LockMgr:
        def create_lock(self, cur_dir, path, exclusive):
            lock = SimpleNamespace(
                mem=SimpleNamespace(addr=0x1000 + len(locked) * 0x100),
                ami_path=path,
            )
            locked.append(lock)
            return lock

        def release_lock(self, lock):
            locked.remove(lock)

    handler_mgr = SimpleNamespace(is_filesystem=lambda name: True)
    listing = DosList(None, None, mem, alloc, handler_mgr=handler_mgr)
    listing.lock_mgr = _LockMgr()

    entry = listing.publish_volume("work", 0)
    # the volume entry gets its root lock ...
    assert len(entry.locks) == 1
    assert entry.struct.dol_Lock.aptr == 0x1000
    # ... which unpublish releases again
    assert listing.unpublish_volume("work") is True
    assert locked == []
    assert alloc.is_all_free()


def dos_list_add_host_devices_skip_test(mem_alloc):
    from types import SimpleNamespace

    mem, alloc = mem_alloc
    ports = {"work": 0x777}

    def get_handler(name):
        return SimpleNamespace(dispatcher=SimpleNamespace(port=ports[name]))

    handler_mgr = SimpleNamespace(
        is_filesystem=lambda name: True,
        get_all_names=lambda: ["work"],
        get_handler=get_handler,
    )
    listing = DosList(None, None, mem, alloc, handler_mgr=handler_mgr)
    entry = listing.publish_volume("work", 0x999)
    device = listing.get_entry_by_name("work", LDF_DEVICES)

    # add_host_devices must not add a second device entry nor overwrite the
    # port of the entry a runtime mount already published
    listing.add_host_devices()
    assert listing.get_entry_by_name("work", LDF_DEVICES) is device
    assert device.struct.dol_Task.aptr == 0x999
    assert entry.struct.dol_Task.aptr == 0x999
    listing.free_list()
    assert alloc.is_all_free()


def dos_list_free_guest_startup_test(mem_alloc):
    """a device mounted with MakeDosEntry()/AddDosEntry() reclaims its
    FileSysStartupMsg chain when the DOS list frees the entry."""
    from amitools.vamos.libstructs import (
        DosEnvecStruct,
        DosListDeviceStruct,
        FileSysStartupMsgStruct,
    )

    mem, alloc = mem_alloc
    dos_list = DosList(None, None, mem, alloc)

    # a program (C:Mount) allocates the entry, its name and the startup chain
    device = alloc.alloc_astruct(DosListDeviceStruct, label="MakeDosEntry")
    name = alloc.alloc_bstr("FOO", label="DosListName")
    env = alloc.alloc_astruct(DosEnvecStruct, label="DosEnvec")
    dev_name = alloc.alloc_bstr("mfm.device", label="DeviceName")
    fssm = alloc.alloc_astruct(FileSysStartupMsgStruct, label="FileSysStartupMsg")
    fssm.fssm_Unit.val = 0
    fssm.fssm_Device.aptr = dev_name.addr
    fssm.fssm_Environ.aptr = env.addr
    device.dol_Startup.val = fssm.addr >> 2

    entry = dos_list.add_existing_entry("FOO", device, name)
    # a DLT_DEVICE adopted this way owns the startup chain ...
    assert entry.owns_startup is True
    # ... a host device (add_device) does not
    host = dos_list.add_device("host", startup_bptr=0)
    assert host.owns_startup is False

    dos_list.remove_entry(host)
    dos_list.free_entry(host)
    dos_list.remove_entry(entry)
    dos_list.free_entry(entry)
    assert alloc.is_all_free()


def dos_list_device_handler_test(mem_alloc):
    from types import SimpleNamespace
    from amitools.vamos.libstructs import DosListVolumeStruct

    mem, alloc = mem_alloc

    def is_filesystem(name):
        return name != "nil"

    handler_mgr = SimpleNamespace(
        is_filesystem=is_filesystem,
        get_all_names=lambda: ["work", "nil"],
        get_handler=lambda name: None,
    )
    listing = DosList(None, None, mem, alloc, handler_mgr=handler_mgr)
    path_mgr = SimpleNamespace(
        get_all_volume_names=lambda: ["work", "nil"],
        get_all_assign_names=lambda: [],
    )
    listing.build_list(path_mgr)
    # a filesystem volume becomes a volume entry ...
    work = listing.get_entry_by_name("work")
    assert work.struct_def is DosListVolumeStruct
    # ... while a device handler is not a volume
    assert listing.get_entry_by_name("nil", LDF_VOLUMES) is None
    # a handler without a dispatcher yields a device entry with no port
    listing.add_host_devices()
    nil = listing.get_entry_by_name("nil", LDF_DEVICES)
    assert nil is not None
    assert nil.struct.dol_Type.val == 0
    assert nil.struct.dol_Task.aptr == 0
    assert listing.get_entry_by_name("nil") is nil
    listing.free_list()
    assert alloc.is_all_free()
