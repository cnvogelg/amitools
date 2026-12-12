"""Unit tests for the ``exec.library`` list LVOs (``ListMixin``)."""

from amitools.vamos.astructs import CSTR
from amitools.vamos.lib.lexec.listfunc import ListMixin
from amitools.vamos.libstructs import NodeType
from amitools.vamos.libtypes import Node
from amitools.vamos.machine.regs import REG_A1
from lib_exec_helper import ExecHost, make_exec_lib


class Host(ExecHost, ListMixin):
    pass


def _add_node(host, alist, addr, name, node_type=NodeType.NT_UNKNOWN):
    """append a named node to ``alist`` and return it."""
    mem = host.mem
    node = Node(mem, addr)
    node.type.set(node_type)
    name_addr = addr + node.get_size()
    mem.w_cstr(name_addr, name)
    node.name.aptr = name_addr
    alist.add_tail(node)
    return node


def _cstr_arg(host, addr):
    """a ``CSTR`` argument holding the string pointer at ``addr`` (a1)."""
    host.ctx.cpu.w_reg(REG_A1, addr)
    return CSTR(cpu=host.ctx.cpu, reg=REG_A1, mem=host.mem)


def exec_find_name_null_list_uses_port_list_test():
    """``FindName(NULL, name)`` searches the exec PortList instead of faulting.

    AmigaOS (and AROS, ``rom/exec/findname.c``) default a NULL list to
    ``SysBase->PortList``.  SetPatch probes the interrupt-server chains
    (``IntVects[n].iv_Data``, NULL in vamos) this way.
    """
    mem, alloc, el = make_exec_lib()
    host = Host(mem, alloc, el)
    port = _add_node(host, el.port_list, 0x2000, "ciaa.resource")
    mem.w_cstr(0x3000, "ciaa.resource")
    found = host.FindName(host.ctx, None, _cstr_arg(host, 0x3000))
    assert found is not None
    assert found.addr == port.addr
    # an unknown name is simply not found
    mem.w_cstr(0x3010, "not.here")
    assert host.FindName(host.ctx, None, _cstr_arg(host, 0x3010)) is None


def exec_find_name_explicit_list_test():
    """an explicit list is searched instead of the PortList."""
    mem, alloc, el = make_exec_lib()
    host = Host(mem, alloc, el)
    dev = _add_node(host, el.device_list, 0x2000, "scsi.device", NodeType.NT_DEVICE)
    mem.w_cstr(0x3000, "scsi.device")
    found = host.FindName(host.ctx, el.device_list, _cstr_arg(host, 0x3000))
    assert found is not None
    assert found.addr == dev.addr
