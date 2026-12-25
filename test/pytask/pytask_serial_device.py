"""End-to-end serial.device round-trip through exec.library.

The device is registered by the runtime when ``--serial`` configures a unit;
without it ``serial.device`` is absent.  The loopback backend lets the guest
write bytes and read them back through the normal ``DoIO`` path.
"""

import pytest

from amitools.vamos.dev.base import CMD_READ, CMD_WRITE
from amitools.vamos.libstructs import IOExtSerStruct, SDCMD_QUERY


def pytask_serial_device_loopback_test(vamos_task):
    def task(ctx, task):
        exec_proxy = ctx.proxies.get_exec_lib_proxy()
        port = exec_proxy.CreateMsgPort()
        size = IOExtSerStruct.get_byte_size()
        req_addr = exec_proxy.CreateIORequest(port, size)
        io = IOExtSerStruct(ctx.mem, req_addr)

        assert exec_proxy.OpenDevice("serial.device", 0, req_addr, 0) == 0
        assert io.device.aptr != 0

        buf = ctx.alloc.alloc_memory(16)
        ctx.mem.w_block(buf.addr, b"hello")

        # write 5 bytes: the loopback buffers them
        io.command.val = CMD_WRITE
        io.length.val = 5
        io.data.val = buf.addr
        assert exec_proxy.DoIO(req_addr) == 0
        assert io.error.val == 0
        assert io.actual.val == 5

        # read them back
        ctx.mem.w_block(buf.addr, bytes(5))
        io.command.val = CMD_READ
        io.length.val = 16
        io.data.val = buf.addr
        assert exec_proxy.DoIO(req_addr) == 0
        assert io.error.val == 0
        assert io.actual.val == 5
        assert bytes(ctx.mem.r_block(buf.addr, 5)) == b"hello"

        # SDCMD_QUERY: nothing left, cable lines connected (active low)
        io.command.val = SDCMD_QUERY
        assert exec_proxy.DoIO(req_addr) == 0
        assert io.error.val == 0
        assert io.actual.val == 0
        assert io.status.val == 0

        exec_proxy.CloseDevice(req_addr)
        assert io.device.aptr == 0
        ctx.alloc.free_memory(buf)
        exec_proxy.DeleteIORequest(req_addr)
        exec_proxy.DeleteMsgPort(port)
        return 0

    exit_codes = vamos_task.run([task], args=["--serial", "loopback"])
    assert exit_codes == [0]


def pytask_serial_device_absent_test(vamos_task):
    def task(ctx, task):
        exec_proxy = ctx.proxies.get_exec_lib_proxy()
        port = exec_proxy.CreateMsgPort()
        size = IOExtSerStruct.get_byte_size()
        req_addr = exec_proxy.CreateIORequest(port, size)

        # no --serial: serial.device is not available
        assert exec_proxy.OpenDevice("serial.device", 0, req_addr, 0) != 0

        exec_proxy.DeleteIORequest(req_addr)
        exec_proxy.DeleteMsgPort(port)
        return 0

    exit_codes = vamos_task.run([task])
    assert exit_codes == [0]


def pytask_serial_device_unknown_unit_test(vamos_task):
    def task(ctx, task):
        exec_proxy = ctx.proxies.get_exec_lib_proxy()
        port = exec_proxy.CreateMsgPort()
        size = IOExtSerStruct.get_byte_size()
        req_addr = exec_proxy.CreateIORequest(port, size)

        # only unit 0 is configured
        assert exec_proxy.OpenDevice("serial.device", 1, req_addr, 0) != 0

        exec_proxy.DeleteIORequest(req_addr)
        exec_proxy.DeleteMsgPort(port)
        return 0

    exit_codes = vamos_task.run([task], args=["--serial", "loopback"])
    assert exit_codes == [0]


def pytask_serial_device_async_read_test(vamos_task):
    import socket

    # a free TCP port for the tcp: backend
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()

    def task(ctx, task):
        exec_proxy = ctx.proxies.get_exec_lib_proxy()
        port_obj = exec_proxy.CreateMsgPort()
        req_addr = exec_proxy.CreateIORequest(port_obj, IOExtSerStruct.get_byte_size())
        io = IOExtSerStruct(ctx.mem, req_addr)
        assert exec_proxy.OpenDevice("serial.device", 0, req_addr, 0) == 0
        buf = ctx.alloc.alloc_memory(16)

        # issue an async read with no input: it is held (IOF_QUICK cleared)
        io.command.val = CMD_READ
        io.length.val = 16
        io.data.val = buf.addr
        assert exec_proxy.SendIO(req_addr) == 0
        assert exec_proxy.CheckIO(req_addr) == 0

        # the host sends data, then the task blocks; the scheduler idle
        # callback accepts/reads it and completes the held request
        client = socket.create_connection(("127.0.0.1", port), timeout=2)
        client.sendall(b"async")
        sig_mask = 1 << port_obj.sig_bit.val
        got = exec_proxy.Wait(sig_mask)
        assert got & sig_mask == sig_mask

        assert io.error.val == 0
        assert io.actual.val == 5
        assert bytes(ctx.mem.r_block(buf.addr, 5)) == b"async"
        client.close()

        exec_proxy.CloseDevice(req_addr)
        ctx.alloc.free_memory(buf)
        exec_proxy.DeleteIORequest(req_addr)
        exec_proxy.DeleteMsgPort(port_obj)
        return 0

    exit_codes = vamos_task.run([task], args=["--serial", "tcp:%d" % port])
    assert exit_codes == [0]


def pytask_serial_device_pyserial_loop_test(vamos_task):
    pytest.importorskip("serial")

    def task(ctx, task):
        exec_proxy = ctx.proxies.get_exec_lib_proxy()
        port = exec_proxy.CreateMsgPort()
        req_addr = exec_proxy.CreateIORequest(port, IOExtSerStruct.get_byte_size())
        io = IOExtSerStruct(ctx.mem, req_addr)
        # the serial: transport through pyserial's loop:// echo
        assert exec_proxy.OpenDevice("serial.device", 0, req_addr, 0) == 0

        buf = ctx.alloc.alloc_memory(16)
        ctx.mem.w_block(buf.addr, b"port")
        io.command.val = CMD_WRITE
        io.length.val = 4
        io.data.val = buf.addr
        assert exec_proxy.DoIO(req_addr) == 0
        assert io.error.val == 0
        assert io.actual.val == 4

        ctx.mem.w_block(buf.addr, bytes(4))
        io.command.val = CMD_READ
        io.length.val = 16
        io.data.val = buf.addr
        assert exec_proxy.DoIO(req_addr) == 0
        assert io.error.val == 0
        assert io.actual.val == 4
        assert bytes(ctx.mem.r_block(buf.addr, 4)) == b"port"

        exec_proxy.CloseDevice(req_addr)
        ctx.alloc.free_memory(buf)
        exec_proxy.DeleteIORequest(req_addr)
        exec_proxy.DeleteMsgPort(port)
        return 0

    exit_codes = vamos_task.run([task], args=["--serial", "serial:loop://"])
    assert exit_codes == [0]
