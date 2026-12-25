"""exec.library message/port LVO tests (``msgfunc.py``).

``PutMsg`` delivers through the exec ``PortManager``. A Python-owned port
(``create_port``) is answered by its handler or queue and has no real exec
``MsgPort`` struct, so it must not be signalled. A guest port registered from
Amiga code (``register_port``) does own a struct and signals its
``mp_SigTask`` like the real exec.
"""

from types import SimpleNamespace

from unittest.mock import Mock

from amitools.vamos.lib.lexec.msgfunc import MessageMixin
from amitools.vamos.lib.lexec.port_manager import PortManager
from amitools.vamos.libstructs import MessageStruct, MsgPortStruct, MsgPortFlags
from amitools.vamos.libtypes import Message, MsgPort
from amitools.vamos.machine.mock import MockMemory
from amitools.vamos.mem import MemoryAlloc


class _Host(MessageMixin):
    """a minimal host for ``MessageMixin`` (no full exec.library)."""

    def __init__(self, mem, port_mgr, signal):
        self.ctx = SimpleNamespace(mem=mem)
        self.port_mgr = port_mgr
        self.soft_int = None
        self.signal = signal


def _make_env():
    mem = MockMemory(size_kib=64)
    alloc = MemoryAlloc(mem)
    port_mgr = PortManager(alloc)
    signal = Mock()
    host = _Host(mem, port_mgr, signal)
    return host, mem, alloc, port_mgr, signal


def _make_msg(mem, alloc):
    msg_mem = alloc.alloc_astruct(MessageStruct, label="Message")
    msg = Message(mem, msg_mem.addr)
    msg.new()
    return msg


def exec_putmsg_python_port_not_signalled_test():
    """a Python port is served by its queue; PutMsg must not notify it."""
    host, mem, alloc, port_mgr, signal = _make_env()
    # ``create_port`` with no handler is a queue port, like the shell startup
    # port; its MsgPort struct is a dummy (flags=0, sig_task=0)
    port_addr = port_mgr.create_port("PyPort", None)
    assert not port_mgr.is_guest_port(port_addr)
    port = MsgPort(mem, port_addr)
    msg = _make_msg(mem, alloc)
    # a Python port has no owner task, so PutMsg must not reach notify_port
    host.notify_port = Mock()

    host.put_msg(port, msg)

    assert port_mgr.has_msg(port_addr)
    assert port_mgr.get_msg(port_addr) == msg.addr
    host.notify_port.assert_not_called()
    signal.assert_not_called()


def exec_putmsg_guest_port_signalled_test():
    """a guest port owns a real MsgPort and signals its mp_SigTask."""
    host, mem, alloc, port_mgr, signal = _make_env()
    port_mem = alloc.alloc_astruct(MsgPortStruct, label="GuestPort")
    port = MsgPort(mem, port_mem.addr)
    port.new(flags=MsgPortFlags.PA_SIGNAL, sig_bit=4)
    port.sig_task.aptr = 0xABCD
    port_mgr.register_port(port.addr)
    assert port_mgr.is_guest_port(port.addr)
    msg = _make_msg(mem, alloc)

    host.put_msg(port, msg)

    assert port_mgr.has_msg(port.addr)
    signal.assert_called_once_with(0xABCD, 1 << 4)


def exec_putmsg_guest_ignore_port_not_signalled_test():
    """a PA_IGNORE guest port queues the message without notifying."""
    host, mem, alloc, port_mgr, signal = _make_env()
    port_mem = alloc.alloc_astruct(MsgPortStruct, label="IgnorePort")
    port = MsgPort(mem, port_mem.addr)
    port.new(flags=MsgPortFlags.PA_IGNORE)
    port_mgr.register_port(port.addr)
    msg = _make_msg(mem, alloc)

    host.put_msg(port, msg)

    assert port_mgr.has_msg(port.addr)
    signal.assert_not_called()
