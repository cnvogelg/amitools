import sys


class CommandStream:
    """A small write-only output stream for a command.

    Output is routed through an Amiga DOS file handle when one is available
    (so it shows up on the emulated console and is captured like any other
    program output). Otherwise it falls back to a host stream, which lets the
    same command code run inside a bare unit test machine.
    """

    def __init__(self, dos_lib=None, file_handle=None, alloc=None, host_stream=None):
        self.dos_lib = dos_lib
        self.file_handle = file_handle
        self.alloc = alloc
        self.host_stream = host_stream

    def _get_fh_b_addr(self):
        # accept either a FileHandle or a plain BPTR
        return getattr(self.file_handle, "b_addr", self.file_handle)

    def _write_dos(self, data):
        # place the bytes in Amiga memory and hand the buffer to dos.Write()
        mem_obj = self.alloc.alloc_memory(len(data))
        try:
            self.alloc.get_mem().w_block(mem_obj.addr, data)
            return self.dos_lib.Write(self._get_fh_b_addr(), mem_obj.addr, len(data))
        finally:
            self.alloc.free_memory(mem_obj)

    def _has_dos(self):
        return (
            self.dos_lib is not None
            and self.file_handle is not None
            and self.alloc is not None
        )

    def write(self, text):
        if not isinstance(text, str):
            text = str(text)
        data = text.encode("latin-1", "replace")
        if self._has_dos():
            self._write_dos(data)
        else:
            stream = self.host_stream if self.host_stream is not None else sys.stdout
            stream.write(text)
        return len(data)

    def writeln(self, text=""):
        return self.write(text + "\n")

    def flush(self):
        if self._has_dos():
            self.dos_lib.Flush(self._get_fh_b_addr())
        else:
            stream = self.host_stream if self.host_stream is not None else sys.stdout
            stream.flush()


class CommandContext:
    """The object passed to a command's ``main`` function.

    It exposes the ``exec`` and ``dos`` library proxies plus the low level
    machine handles and the ``stdout``/``stderr`` streams. The proxies are
    optional so a command can also run in a bare machine (unit tests).
    """

    def __init__(
        self,
        machine,
        alloc,
        runner,
        cmd=None,
        exec_lib=None,
        dos_lib=None,
        out_fh=None,
        err_fh=None,
        mount=None,
        assign=None,
        disk=None,
    ):
        self.machine = machine
        self.mem = machine.get_mem() if machine is not None else None
        self.alloc = alloc
        self.runner = runner
        self.exec = exec_lib
        self.dos = dos_lib
        self.name = cmd.name if cmd is not None else None
        # optional runtime path controllers (built by main), exposed to the
        # built-in vamos command as ctx.mount / ctx.assign / ctx.disk
        self.mount = mount
        self.assign = assign
        self.disk = disk
        self.stdout = CommandStream(dos_lib, out_fh, alloc, sys.stdout)
        # stderr falls back to the output handle when no separate error
        # handle exists (AmigaDOS normally has a single console)
        if err_fh is None:
            err_fh = out_fh
        self.stderr = CommandStream(dos_lib, err_fh, alloc, sys.stderr)

    def print(self, *args):
        self.stdout.writeln(" ".join(str(a) for a in args))
