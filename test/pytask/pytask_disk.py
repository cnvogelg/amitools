import amitools.fs.dostype as DosType
from amitools.fs.fs_string import FSString
from amitools.fs.blkdev.adf_block_device import ADFBlockDevice
from amitools.fs.blkdev.disk_geometry import DiskGeometry
from amitools.fs.blkdev.raw_block_device import RawBlockDevice
from amitools.fs.block.boot_block import BootBlock
from amitools.fs.rdb.rdisk import RDisk
from amitools.vamos.dev.scsi_device import (
    CMD_READ,
    CMD_WRITE,
    TDERR_BAD_UNIT_NUM,
    TDERR_WRITE_PROT,
)
from amitools.vamos.lib.dos.error import DOSFALSE, DOSTRUE
from amitools.vamos.libstructs import (
    DevProcStruct,
    DosEnvecStruct,
    DosListDeviceStruct,
    FileSysStartupMsgStruct,
    IORequestStruct,
)

LDF_DEVICES = 1 << 2
TD_PROTSTATUS = 15


def _make_rdb(path):
    raw = RawBlockDevice(str(path), read_only=False, block_bytes=512)
    raw.create(320)
    rdisk = RDisk(raw)
    rdisk.create(DiskGeometry(10, 1, 32), rdb_cyls=1)
    rdisk.add_partition(FSString("DH0"), (1, 9))
    raw.flush()
    rdisk.close()
    raw.close()


def pytask_disk_exposes_rdb_partition_and_raw_device_test(vamos_task, tmp_path):
    image_path = tmp_path / "disk.hdf"
    _make_rdb(image_path)

    def proc(ctx, task):
        dos_proxy = ctx.proxies.get_dos_lib_proxy()
        exec_proxy = ctx.proxies.get_exec_lib_proxy()
        name = ctx.alloc.alloc_cstr("DH0")

        device_addr = dos_proxy.FindDosEntry(0, name.addr, LDF_DEVICES)
        assert device_addr != 0
        device = DosListDeviceStruct(ctx.mem, device_addr)
        assert device.dol_Type.val == 0
        assert device.dol_Name.str == "DH0"
        assert ctx.dos_lib.dos_info.di_DevInfo.aptr != 0

        startup = FileSysStartupMsgStruct(ctx.mem, device.dol_Startup.val << 2)
        assert startup.fssm_Unit.val == 0
        assert startup.fssm_Device.str == "scsi.device"
        env = DosEnvecStruct(ctx.mem, startup.fssm_Environ.aptr)
        assert env.de_LowCyl.val == 1
        assert env.de_HighCyl.val == 9
        assert env.de_Surfaces.val == 1
        assert env.de_BlocksPerTrack.val == 32

        inhibit_name = ctx.alloc.alloc_cstr("DH0:")
        missing_name = ctx.alloc.alloc_cstr("MISSING:")
        assert dos_proxy.Inhibit(inhibit_name.addr, DOSTRUE) == DOSTRUE
        assert dos_proxy.Inhibit(inhibit_name.addr, DOSFALSE) == DOSTRUE
        assert dos_proxy.Inhibit(missing_name.addr, DOSTRUE) == DOSFALSE

        port = exec_proxy.CreateMsgPort()
        request_addr = exec_proxy.CreateIORequest(port, IORequestStruct.get_byte_size())
        request = IORequestStruct(ctx.mem, request_addr)
        data = ctx.alloc.alloc_memory(512, label="disk read")

        assert exec_proxy.OpenDevice("scsi.device", 0, request_addr, 0) == 0
        request.command.val = CMD_READ
        request.offset.val = 0
        request.length.val = 512
        request.data.val = data.addr
        assert exec_proxy.DoIO(request_addr) == 0
        assert request.error.val == 0
        assert request.actual.val == 512
        assert ctx.mem.r_block(data.addr, 4) == b"RDSK"

        exec_proxy.CloseDevice(request_addr)
        exec_proxy.DeleteIORequest(request_addr)
        exec_proxy.DeleteMsgPort(port)
        ctx.alloc.free_memory(data)
        ctx.alloc.free_cstr(inhibit_name)
        ctx.alloc.free_cstr(missing_name)
        ctx.alloc.free_cstr(name)
        return 0

    exit_codes = vamos_task.run(
        [proc],
        process=True,
        args=[
            "--vols-base-dir",
            str(tmp_path / "volumes"),
            "--disk",
            str(image_path),
        ],
    )
    assert exit_codes == [0]


def _make_adf(path, dos_type=DosType.DOS3):
    adf = ADFBlockDevice(str(path))
    adf.create()
    boot = BootBlock(adf, 0)
    boot.create(dos_type=dos_type)
    boot.write()
    adf.close()


def pytask_disk_exposes_raw_adf_device_test(vamos_task, tmp_path):
    adf_path = tmp_path / "floppy.adf"
    _make_adf(adf_path)

    def proc(ctx, task):
        dos_proxy = ctx.proxies.get_dos_lib_proxy()
        exec_proxy = ctx.proxies.get_exec_lib_proxy()

        name = ctx.alloc.alloc_cstr("DF0")
        device_addr = dos_proxy.FindDosEntry(0, name.addr, LDF_DEVICES)
        assert device_addr != 0
        device = DosListDeviceStruct(ctx.mem, device_addr)
        assert device.dol_Type.val == 0
        assert device.dol_Name.str == "DF0"

        startup = FileSysStartupMsgStruct(ctx.mem, device.dol_Startup.val << 2)
        assert startup.fssm_Unit.val == 0
        assert startup.fssm_Device.str == "scsi.device"
        env = DosEnvecStruct(ctx.mem, startup.fssm_Environ.aptr)
        assert env.de_SizeBlock.val == 128  # longwords
        assert env.de_LowCyl.val == 0
        assert env.de_HighCyl.val == 79
        assert env.de_Surfaces.val == 2
        assert env.de_BlocksPerTrack.val == 11
        assert env.de_DosType.val == DosType.DOS3

        # the device node is reachable through GetDeviceProc
        devproc_name = ctx.alloc.alloc_cstr("DF0:")
        devproc_addr = dos_proxy.GetDeviceProc(devproc_name.addr, 0)
        assert devproc_addr != 0
        devproc = DevProcStruct(ctx.mem, devproc_addr)
        assert devproc.dvp_DevNode.aptr == device_addr
        dos_proxy.FreeDeviceProc(devproc_addr)

        # and the whole-disk backend answers a raw block read
        port = exec_proxy.CreateMsgPort()
        request_addr = exec_proxy.CreateIORequest(port, IORequestStruct.get_byte_size())
        request = IORequestStruct(ctx.mem, request_addr)
        data = ctx.alloc.alloc_memory(512, label="disk read")
        assert exec_proxy.OpenDevice("scsi.device", 0, request_addr, 0) == 0
        request.command.val = CMD_READ
        request.offset.val = 0
        request.length.val = 512
        request.data.val = data.addr
        assert exec_proxy.DoIO(request_addr) == 0
        assert request.error.val == 0
        assert request.actual.val == 512
        assert ctx.mem.r_block(data.addr, 4) == b"DOS\x03"

        exec_proxy.CloseDevice(request_addr)
        exec_proxy.DeleteIORequest(request_addr)
        exec_proxy.DeleteMsgPort(port)
        ctx.alloc.free_memory(data)
        ctx.alloc.free_cstr(devproc_name)
        ctx.alloc.free_cstr(name)
        return 0

    exit_codes = vamos_task.run(
        [proc],
        process=True,
        args=[
            "--vols-base-dir",
            str(tmp_path / "volumes"),
            "--disk",
            str(adf_path) + "?name=DF0",
        ],
    )
    assert exit_codes == [0]


def pytask_floppy_mounts_adf_on_trackdisk_test(vamos_task, tmp_path):
    adf_path = tmp_path / "workbench.adf"
    _make_adf(adf_path)

    def proc(ctx, task):
        dos_proxy = ctx.proxies.get_dos_lib_proxy()
        exec_proxy = ctx.proxies.get_exec_lib_proxy()

        # the floppy is published as DF0: on trackdisk.device
        name = ctx.alloc.alloc_cstr("DF0")
        device_addr = dos_proxy.FindDosEntry(0, name.addr, LDF_DEVICES)
        assert device_addr != 0
        device = DosListDeviceStruct(ctx.mem, device_addr)
        assert device.dol_Type.val == 0
        assert device.dol_Name.str == "DF0"

        startup = FileSysStartupMsgStruct(ctx.mem, device.dol_Startup.val << 2)
        assert startup.fssm_Unit.val == 0
        assert startup.fssm_Device.str == "trackdisk.device"
        env = DosEnvecStruct(ctx.mem, startup.fssm_Environ.aptr)
        assert env.de_SizeBlock.val == 128  # longwords
        assert env.de_LowCyl.val == 0
        assert env.de_HighCyl.val == 79
        assert env.de_Surfaces.val == 2
        assert env.de_BlocksPerTrack.val == 11
        assert env.de_DosType.val == DosType.DOS3

        # and it is reachable through GetDeviceProc
        devproc_name = ctx.alloc.alloc_cstr("DF0:")
        devproc_addr = dos_proxy.GetDeviceProc(devproc_name.addr, 0)
        assert devproc_addr != 0
        devproc = DevProcStruct(ctx.mem, devproc_addr)
        assert devproc.dvp_DevNode.aptr == device_addr
        dos_proxy.FreeDeviceProc(devproc_addr)

        # trackdisk.device unit 0 serves the raw ADF blocks
        port = exec_proxy.CreateMsgPort()
        request_addr = exec_proxy.CreateIORequest(port, IORequestStruct.get_byte_size())
        request = IORequestStruct(ctx.mem, request_addr)
        data = ctx.alloc.alloc_memory(512, label="floppy read")
        assert exec_proxy.OpenDevice("trackdisk.device", 0, request_addr, 0) == 0

        # read-only by default: TD_PROTSTATUS reports write protection
        request.command.val = TD_PROTSTATUS
        request.offset.val = 0
        request.length.val = 0
        request.data.val = 0
        assert exec_proxy.DoIO(request_addr) == 0
        assert request.error.val == 0
        assert request.actual.val == 1

        request.command.val = CMD_READ
        request.offset.val = 0
        request.length.val = 512
        request.data.val = data.addr
        assert exec_proxy.DoIO(request_addr) == 0
        assert request.error.val == 0
        assert request.actual.val == 512
        assert ctx.mem.r_block(data.addr, 4) == b"DOS\x03"

        # a write through the protected image fails
        request.command.val = CMD_WRITE
        request.offset.val = 0
        request.length.val = 512
        request.data.val = data.addr
        assert exec_proxy.DoIO(request_addr) == TDERR_WRITE_PROT
        assert request.error.val == TDERR_WRITE_PROT
        assert request.actual.val == 0

        exec_proxy.CloseDevice(request_addr)
        exec_proxy.DeleteIORequest(request_addr)
        exec_proxy.DeleteMsgPort(port)
        ctx.alloc.free_memory(data)
        ctx.alloc.free_cstr(devproc_name)
        ctx.alloc.free_cstr(name)
        return 0

    exit_codes = vamos_task.run(
        [proc],
        process=True,
        args=[
            "--vols-base-dir",
            str(tmp_path / "volumes"),
            "--floppy",
            str(adf_path),
        ],
    )
    assert exit_codes == [0]


def pytask_floppy_rw_allows_writes_test(vamos_task, tmp_path):
    adf_path = tmp_path / "data.adf"
    _make_adf(adf_path)

    def proc(ctx, task):
        exec_proxy = ctx.proxies.get_exec_lib_proxy()
        port = exec_proxy.CreateMsgPort()
        request_addr = exec_proxy.CreateIORequest(port, IORequestStruct.get_byte_size())
        request = IORequestStruct(ctx.mem, request_addr)
        data = ctx.alloc.alloc_memory(512, label="floppy write")
        ctx.mem.w_block(data.addr, b"\xa5" * 512)
        assert exec_proxy.OpenDevice("trackdisk.device", 1, request_addr, 0) == 0

        # ?rw is not write-protected ...
        request.command.val = TD_PROTSTATUS
        request.offset.val = 0
        request.length.val = 0
        request.data.val = 0
        assert exec_proxy.DoIO(request_addr) == 0
        assert request.actual.val == 0

        # ... and the write reaches the image
        request.command.val = CMD_WRITE
        request.offset.val = 0
        request.length.val = 512
        request.data.val = data.addr
        assert exec_proxy.DoIO(request_addr) == 0
        assert request.error.val == 0
        assert request.actual.val == 512

        exec_proxy.CloseDevice(request_addr)
        exec_proxy.DeleteIORequest(request_addr)
        exec_proxy.DeleteMsgPort(port)
        ctx.alloc.free_memory(data)
        return 0

    exit_codes = vamos_task.run(
        [proc],
        process=True,
        args=[
            "--vols-base-dir",
            str(tmp_path / "volumes"),
            "--floppy",
            str(adf_path) + "?rw,unit=1",
        ],
    )
    assert exit_codes == [0]

    # the write actually modified the host image
    from amitools.fs.blkdev.adf_block_device import ADFBlockDevice

    adf = ADFBlockDevice(str(adf_path))
    adf.open()
    try:
        assert adf.read_block(0) == b"\xa5" * 512
    finally:
        adf.close()


def pytask_floppy_num_drives_zero_removes_device_test(vamos_task, tmp_path):
    """--num-floppy-drives 0 leaves no trackdisk.device at all"""

    def proc(ctx, task):
        exec_proxy = ctx.proxies.get_exec_lib_proxy()
        port = exec_proxy.CreateMsgPort()
        request_addr = exec_proxy.CreateIORequest(port, IORequestStruct.get_byte_size())
        # the device is absent, so OpenDevice fails
        assert exec_proxy.OpenDevice("trackdisk.device", 0, request_addr, 0) != 0
        exec_proxy.DeleteIORequest(request_addr)
        exec_proxy.DeleteMsgPort(port)
        return 0

    exit_codes = vamos_task.run(
        [proc],
        process=True,
        args=[
            "--vols-base-dir",
            str(tmp_path / "volumes"),
            "--num-floppy-drives",
            "0",
        ],
    )
    assert exit_codes == [0]


def pytask_floppy_num_drives_limits_units_test(vamos_task, tmp_path):
    """--num-floppy-drives 2 keeps DF0/DF1 and rejects DF2"""

    def proc(ctx, task):
        exec_proxy = ctx.proxies.get_exec_lib_proxy()
        port = exec_proxy.CreateMsgPort()
        request_addr = exec_proxy.CreateIORequest(port, IORequestStruct.get_byte_size())
        # DF1 exists (an empty drive opens) ...
        assert exec_proxy.OpenDevice("trackdisk.device", 1, request_addr, 0) == 0
        exec_proxy.CloseDevice(request_addr)
        # ... but DF2 is outside the configured drives
        assert exec_proxy.OpenDevice("trackdisk.device", 2, request_addr, 0) != 0
        exec_proxy.DeleteIORequest(request_addr)
        exec_proxy.DeleteMsgPort(port)
        return 0

    exit_codes = vamos_task.run(
        [proc],
        process=True,
        args=[
            "--vols-base-dir",
            str(tmp_path / "volumes"),
            "--num-floppy-drives",
            "2",
        ],
    )
    assert exit_codes == [0]


def pytask_scsi_device_present_cold_test(vamos_task, tmp_path):
    """scsi.device is installed even with no --disk, so attach works cold"""

    def proc(ctx, task):
        exec_proxy = ctx.proxies.get_exec_lib_proxy()
        port = exec_proxy.CreateMsgPort()
        request_addr = exec_proxy.CreateIORequest(port, IORequestStruct.get_byte_size())
        # the device exists but has no unit 0 (TDERR_BAD_UNIT_NUM)
        assert exec_proxy.OpenDevice("scsi.device", 0, request_addr, 0) == (
            TDERR_BAD_UNIT_NUM
        )
        exec_proxy.DeleteIORequest(request_addr)
        exec_proxy.DeleteMsgPort(port)
        return 0

    exit_codes = vamos_task.run(
        [proc],
        process=True,
        args=["--vols-base-dir", str(tmp_path / "volumes")],
    )
    assert exit_codes == [0]


def pytask_no_scsi_device_removes_device_test(vamos_task, tmp_path):
    """--no-scsi-device leaves no scsi.device at all"""

    def proc(ctx, task):
        exec_proxy = ctx.proxies.get_exec_lib_proxy()
        port = exec_proxy.CreateMsgPort()
        request_addr = exec_proxy.CreateIORequest(port, IORequestStruct.get_byte_size())
        # the device is absent, so OpenDevice fails (device not found, -1 as a
        # 32-bit return)
        assert exec_proxy.OpenDevice("scsi.device", 0, request_addr, 0) == 0xFFFFFFFF
        exec_proxy.DeleteIORequest(request_addr)
        exec_proxy.DeleteMsgPort(port)
        return 0

    exit_codes = vamos_task.run(
        [proc],
        process=True,
        args=[
            "--vols-base-dir",
            str(tmp_path / "volumes"),
            "--no-scsi-device",
        ],
    )
    assert exit_codes == [0]
