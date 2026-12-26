import io
from types import SimpleNamespace

import pytest

from amitools.vamos.handler import (
    HandlerError,
    MODE_NEWFILE,
    MODE_OLDFILE,
    MODE_READWRITE,
)
from amitools.vamos.lib.dos.file_manager import FileManager
from amitools.vamos.machine.mock import MockMemory
from amitools.vamos.mem import MemoryAlloc


def _make_file_mgr(handler_mgr):
    """A FileManager without ports/alloc, so only the routing runs."""
    file_mgr = FileManager.__new__(FileManager)
    file_mgr.handler_mgr = handler_mgr
    file_mgr.files_by_b_addr = {}
    file_mgr.std_input = None
    file_mgr.std_output = None
    file_mgr._register_file = lambda fh: fh
    return file_mgr


def _make_handler():
    return SimpleNamespace()


def _make_handler_file(data=b"data"):
    return SimpleNamespace(
        fobj=io.BytesIO(data),
        is_nil=False,
        need_close=True,
        auto_flush=False,
    )


def dos_filemanager_open_input_test():
    handler = _make_handler()
    handler_file = _make_handler_file()
    calls = []

    def find_input(path, cwd=None):
        calls.append((path, cwd))
        return handler, handler_file

    handler_mgr = SimpleNamespace(find_input=find_input)
    file_mgr = _make_file_mgr(handler_mgr)
    lock = SimpleNamespace(ami_path="work:")

    fh = file_mgr.open(lock, "work:file.txt", "rb")

    assert calls == [("work:file.txt", "work:")]
    assert fh.obj is handler_file.fobj
    assert fh.handler is handler
    assert fh.handler_file is handler_file
    assert fh.name == "file.txt"
    assert fh.ami_path == "work:file.txt"


def dos_filemanager_open_mode_test():
    handler = _make_handler()
    modes = []

    def find_output(path, mode=MODE_NEWFILE, cwd=None):
        modes.append(mode)
        return handler, _make_handler_file()

    handler_mgr = SimpleNamespace(find_output=find_output)
    file_mgr = _make_file_mgr(handler_mgr)
    lock = SimpleNamespace(ami_path="work:")

    file_mgr.open(lock, "work:f", "wb+")
    file_mgr.open(lock, "work:f", "rb+")
    file_mgr.open(lock, "work:f", "rwb+")

    assert modes == [MODE_NEWFILE, MODE_OLDFILE, MODE_READWRITE]


def dos_filemanager_open_error_test():
    def find_input(path, cwd=None):
        raise HandlerError(205)

    handler_mgr = SimpleNamespace(find_input=find_input)
    file_mgr = _make_file_mgr(handler_mgr)
    lock = SimpleNamespace(ami_path="work:")

    assert file_mgr.open(lock, "work:missing", "rb") is None


def dos_filemanager_open_read_only_fallback_test():
    """MODE_OLDFILE/MODE_READWRITE on a write-protected volume falls back to a
    read-only open; MODE_NEWFILE keeps failing with ERROR_WRITE_PROTECTED."""
    handler = _make_handler()
    handler_file = _make_handler_file()
    calls = []

    def find_input(path, cwd=None):
        calls.append(("input", path, cwd))
        return handler, handler_file

    def find_output(path, mode=MODE_NEWFILE, cwd=None):
        calls.append(("output", path, mode))
        raise HandlerError(223)

    handler_mgr = SimpleNamespace(find_input=find_input, find_output=find_output)
    file_mgr = _make_file_mgr(handler_mgr)
    lock = SimpleNamespace(ami_path="work:")

    # an existing file opened MODE_OLDFILE ("rb+") still reads
    fh = file_mgr.open(lock, "work:file.txt", "rb+")
    assert fh is not None
    assert fh.obj is handler_file.fobj

    # MODE_READWRITE ("rwb+") also falls back
    fh = file_mgr.open(lock, "work:file.txt", "rwb+")
    assert fh is not None

    # MODE_NEWFILE must not fall back: creating on a write-protected volume fails
    assert file_mgr.open(lock, "work:file.txt", "wb+") is None

    assert calls == [
        ("output", "work:file.txt", MODE_OLDFILE),
        ("input", "work:file.txt", "work:"),
        ("output", "work:file.txt", MODE_READWRITE),
        ("input", "work:file.txt", "work:"),
        ("output", "work:file.txt", MODE_NEWFILE),
    ]


def dos_filemanager_open_read_only_fallback_missing_test():
    """If the fallback read-only open also fails, the open fails (e.g. a
    MODE_OLDFILE on a missing file)."""

    def find_input(path, cwd=None):
        raise HandlerError(205)

    def find_output(path, mode=MODE_NEWFILE, cwd=None):
        raise HandlerError(223)

    handler_mgr = SimpleNamespace(find_input=find_input, find_output=find_output)
    file_mgr = _make_file_mgr(handler_mgr)
    lock = SimpleNamespace(ami_path="work:")

    assert file_mgr.open(lock, "work:missing", "rb+") is None


def dos_filemanager_delete_rename_test():
    calls = []

    def delete_object(path, cwd=None):
        calls.append(("delete", path, cwd))

    def rename_object(old, new, cwd=None):
        calls.append(("rename", old, new, cwd))

    handler_mgr = SimpleNamespace(
        delete_object=delete_object, rename_object=rename_object
    )
    file_mgr = _make_file_mgr(handler_mgr)
    lock = SimpleNamespace(ami_path="work:")

    assert file_mgr.delete(lock, "work:x") == 0
    assert file_mgr.rename(lock, "work:a", "work:b") == 0
    assert calls == [
        ("delete", "work:x", "work:"),
        ("rename", "work:a", "work:b", "work:"),
    ]

    def delete_object_error(path, cwd=None):
        raise HandlerError(216)

    file_mgr.handler_mgr = SimpleNamespace(delete_object=delete_object_error)
    assert file_mgr.delete(lock, "work:full") == 216


def dos_filemanager_create_protect_test():
    calls = []

    def create_dir(path, cwd=None):
        calls.append(("dir", path, cwd))

    def set_protect(path, mask, cwd=None):
        calls.append(("prot", path, mask, cwd))

    def set_comment(path, comment, cwd=None):
        calls.append(("comment", path, comment, cwd))

    handler_mgr = SimpleNamespace(
        create_dir=create_dir, set_protect=set_protect, set_comment=set_comment
    )
    file_mgr = _make_file_mgr(handler_mgr)
    lock = SimpleNamespace(ami_path="work:")

    assert file_mgr.create_dir(lock, "work:d") == 0
    assert file_mgr.set_protection(lock, "work:f", 0) == 0
    assert file_mgr.set_comment(lock, "work:f", "hi") == 0
    assert calls == [
        ("dir", "work:d", "work:"),
        ("prot", "work:f", 0, "work:"),
        ("comment", "work:f", "hi", "work:"),
    ]

    def create_dir_error(path, cwd=None):
        raise HandlerError(203)

    file_mgr.handler_mgr = SimpleNamespace(create_dir=create_dir_error)
    assert file_mgr.create_dir(lock, "work:d") == 203


def dos_filemanager_is_file_system_test():
    devices = ("nil", "console", "notfs")

    def is_filesystem(name):
        return name.lower() not in devices

    handler_mgr = SimpleNamespace(is_filesystem=is_filesystem)
    file_mgr = _make_file_mgr(handler_mgr)

    assert file_mgr.is_file_system(None, "NIL:") is False
    assert file_mgr.is_file_system(None, "CONSOLE:") is False
    assert file_mgr.is_file_system(None, "*") is False
    assert file_mgr.is_file_system(None, "notfs:") is False
    assert file_mgr.is_file_system(None, "work:") is True


def dos_filemanager_open_nil_test():
    from amitools.vamos.handler import NilHandler

    nil = NilHandler("nil")
    handler_mgr = SimpleNamespace(
        find_input=lambda path, cwd=None: (nil, nil.find_input(path)),
    )
    file_mgr = _make_file_mgr(handler_mgr)

    fh = file_mgr.open(None, "NIL:", "r")

    assert fh.is_nil is True
    assert fh.handler is nil
    assert fh.read(10) == b""


def dos_filemanager_open_console_test():
    import sys

    from amitools.vamos.handler import ConsoleHandler

    console = ConsoleHandler("console")
    calls = []

    def find_output(path, mode=MODE_NEWFILE, cwd=None):
        calls.append((path, mode))
        return console, console.find_output(path, mode)

    handler_mgr = SimpleNamespace(find_output=find_output)
    file_mgr = _make_file_mgr(handler_mgr)

    # '*' is an alias for the console device
    fh = file_mgr.open(None, "*", "rw")

    assert calls == [("console:", MODE_READWRITE)]
    assert fh.obj.backend.out_obj is sys.stdout.buffer
    assert fh.handler_file.direction == "out"
    assert fh.need_close is False
    assert fh.auto_flush is True
    assert fh.is_nil is False


def dos_filemanager_open_console_instance_test():
    # Open("*")/Open("CONSOLE:") must use the *caller's* console instance, not
    # the default handler
    inst_file_in = _make_handler_file(b"in")
    inst_file_out = _make_handler_file(b"out")
    inst_handler = SimpleNamespace(
        find_input=lambda path: inst_file_in,
        find_output=lambda path, mode=MODE_NEWFILE: inst_file_out,
    )
    console_instance = SimpleNamespace(name="console", handler=inst_handler)

    def default_boom(*a, **k):
        raise AssertionError("default console handler was used")

    file_mgr = _make_file_mgr(
        SimpleNamespace(find_input=default_boom, find_output=default_boom)
    )

    # '*' and the explicit device name both go through the instance's handler
    fh = file_mgr.open(None, "*", "rw", console_instance=console_instance)
    assert fh.handler is inst_handler
    assert fh.handler_file is inst_file_out
    fh = file_mgr.open(None, "CONSOLE:", "rb", console_instance=console_instance)
    assert fh.handler is inst_handler
    assert fh.handler_file is inst_file_in

    # a non-console path still resolves through the handler manager
    calls = []

    def find_output(path, mode=MODE_NEWFILE, cwd=None):
        calls.append(path)
        return inst_handler, inst_file_out

    file_mgr.handler_mgr = SimpleNamespace(find_output=find_output)
    file_mgr.open(None, "work:x", "wb", console_instance=console_instance)
    assert calls == ["work:x"]

    # without an instance the default console handler is used
    default_file = _make_handler_file()
    default_handler = _make_handler()
    file_mgr.handler_mgr = SimpleNamespace(
        find_output=lambda path, mode=MODE_NEWFILE, cwd=None: (
            default_handler,
            default_file,
        )
    )
    fh = file_mgr.open(None, "*", "rw")
    assert fh.handler is default_handler


def dos_filemanager_console_redirect_test():
    from amitools.vamos.handler import ConsoleHandler

    console = ConsoleHandler("console")

    def find_input(path, cwd=None):
        return console, console.find_input(path)

    def find_output(path, mode=MODE_NEWFILE, cwd=None):
        return console, console.find_output(path, mode)

    handler_mgr = SimpleNamespace(find_input=find_input, find_output=find_output)
    file_mgr = _make_file_mgr(handler_mgr)
    # build the default console handles and register them manually
    file_mgr.std_input = file_mgr._create_stdin_fh()
    file_mgr.std_output = file_mgr._create_stdout_fh()
    file_mgr.std_input.b_addr = 1
    file_mgr.std_output.b_addr = 2
    file_mgr.files_by_b_addr = {1: file_mgr.std_input, 2: file_mgr.std_output}

    # writing to the console input handle is redirected to the output handle
    assert file_mgr.get_by_b_addr(1, True) is file_mgr.std_output
    # reading from the console output handle is redirected to the input handle
    assert file_mgr.get_by_b_addr(2, False) is file_mgr.std_input
    # matching directions are not redirected
    assert file_mgr.get_by_b_addr(2, True) is file_mgr.std_output
    assert file_mgr.get_by_b_addr(1, False) is file_mgr.std_input


# ----- handler-file wrapping / OpenFromLock (step 12d) -----


def _make_real_file_mgr(handler_mgr=None):
    """A FileManager with a real allocator, so files register for real."""
    mem = MockMemory(size_kib=64)
    alloc = MemoryAlloc(mem)
    file_mgr = FileManager.__new__(FileManager)
    file_mgr.handler_mgr = handler_mgr
    file_mgr.alloc = alloc
    file_mgr.mem = mem
    file_mgr.files_by_b_addr = {}
    file_mgr.std_input = None
    file_mgr.std_output = None
    return file_mgr


def _make_lock(handler, handler_lock, ami_path="work:file.txt", name="file.txt"):
    return SimpleNamespace(
        handler=handler,
        handler_lock=handler_lock,
        ami_path=ami_path,
        name=name,
    )


def dos_filemanager_registers_in_instance_keyspace_test():
    from amitools.vamos.handler.base import HandlerInstance

    handler = _make_handler()
    instance = HandlerInstance("work", handler, kind="volume")
    handler_mgr = SimpleNamespace(
        get_instance_by_handler=lambda h: instance if h is handler else None
    )
    file_mgr = _make_real_file_mgr(handler_mgr)

    fh = file_mgr.wrap_handler_file(handler, _make_handler_file(), "work:file.txt")

    # the handle's fh_Args key lives in the owning instance's key space
    assert fh.key is not None
    assert fh.struct.fh_Args.val == fh.key
    assert list(instance.files) == [fh]
    assert instance.files.by_key[fh.key] == [fh]
    assert file_mgr.get_by_b_addr(fh.b_addr) is fh

    file_mgr._unregister_file(fh)
    assert list(instance.files) == []
    assert file_mgr.files_by_b_addr == {}


def dos_filemanager_wrap_handler_file_test():
    handler = _make_handler()
    handler_file = _make_handler_file()
    file_mgr = _make_real_file_mgr()

    fh = file_mgr.wrap_handler_file(handler, handler_file, "work:file.txt")

    # the handle is registered under its own b_addr and reachable again
    assert fh.b_addr != 0
    assert file_mgr.get_by_b_addr(fh.b_addr) is fh
    assert fh.name == "file.txt"
    assert fh.ami_path == "work:file.txt"
    assert fh.handler is handler
    assert fh.handler_file is handler_file
    assert fh.obj is handler_file.fobj
    assert fh.need_close is handler_file.need_close


def dos_filemanager_wrap_handler_file_explicit_name_test():
    file_mgr = _make_real_file_mgr()

    fh = file_mgr.wrap_handler_file(
        _make_handler(), _make_handler_file(), "work:d/x", name="x"
    )

    assert fh.name == "x"
    assert fh.ami_path == "work:d/x"


def dos_filemanager_open_from_lock_test():
    handler_file = _make_handler_file()
    calls = []

    def fh_from_lock(handler_lock, mode=MODE_OLDFILE):
        calls.append((handler_lock, mode))
        return handler_file

    handler = SimpleNamespace(fh_from_lock=fh_from_lock)
    file_mgr = _make_real_file_mgr()
    handler_lock = object()
    lock = _make_lock(handler, handler_lock, "work:file.txt", "file.txt")

    fh = file_mgr.open_from_lock(lock)

    assert calls == [(handler_lock, MODE_OLDFILE)]
    assert fh.handler is handler
    assert fh.handler_file is handler_file
    assert fh.name == "file.txt"
    assert fh.ami_path == "work:file.txt"
    assert file_mgr.get_by_b_addr(fh.b_addr) is fh


def dos_filemanager_open_from_lock_mode_test():
    modes = []
    handler = SimpleNamespace(
        fh_from_lock=lambda handler_lock, mode: (
            modes.append(mode) or _make_handler_file()
        )
    )
    file_mgr = _make_real_file_mgr()

    file_mgr.open_from_lock(_make_lock(handler, object()), MODE_READWRITE)

    assert modes == [MODE_READWRITE]


def dos_filemanager_open_from_lock_error_test():
    def fh_from_lock(handler_lock, mode=MODE_OLDFILE):
        raise HandlerError(212)

    handler = SimpleNamespace(fh_from_lock=fh_from_lock)
    file_mgr = _make_real_file_mgr()
    lock = _make_lock(handler, object())

    with pytest.raises(HandlerError) as exc:
        file_mgr.open_from_lock(lock)
    assert exc.value.code == 212


def dos_filemanager_open_from_lock_no_handler_test():
    file_mgr = _make_real_file_mgr()
    lock = SimpleNamespace(handler=None, handler_lock=None, ami_path="work:f", name="f")

    with pytest.raises(HandlerError) as exc:
        file_mgr.open_from_lock(lock)
    assert exc.value.code == 205


# ----- per-console-instance handles (step 3) -----


class _FakeConsoleInstance:
    """a minimal console handler instance: a handler plus its packet port."""

    def __init__(self, handler, port=0):
        self.handler = handler
        self.port = port


def _make_console_pair_handler(data_in=b"in", data_out=b"out"):
    in_file = _make_handler_file(data_in)
    out_file = _make_handler_file(data_out)
    ended = []
    handler = SimpleNamespace(
        find_input=lambda path: in_file,
        find_output=lambda path: out_file,
        end=ended.append,
    )
    return handler, in_file, out_file, ended


def dos_filemanager_console_handles_test():
    default_inst = _FakeConsoleInstance(_make_handler(), port=0x100)
    other_inst = _FakeConsoleInstance(_make_handler(), port=0x200)

    file_mgr = _make_real_file_mgr()
    file_mgr.console_instance = default_inst
    file_mgr._console_handles = {}
    std_in = file_mgr._make_file_handle(
        default_inst.handler, _make_handler_file(), True
    )
    std_out = file_mgr._make_file_handle(
        default_inst.handler, _make_handler_file(), False
    )
    file_mgr.std_input = std_in
    file_mgr.std_output = std_out

    # get_console_instance: None -> the default, otherwise the given instance
    assert file_mgr.get_console_instance() is default_inst
    assert file_mgr.get_console_instance(other_inst) is other_inst

    # the default instance (and None) reuses the shared std pair
    assert file_mgr.console_handles() == (std_in, std_out)
    assert file_mgr.console_handles(default_inst) == (std_in, std_out)
    assert file_mgr._console_handles == {}

    # a non-default instance gets its own registered pair, cached
    handler, in_file, out_file, ended = _make_console_pair_handler()
    other_inst.handler = handler
    in_fh, out_fh = file_mgr.console_handles(other_inst)
    assert in_fh is not std_in and out_fh is not std_out
    assert in_fh.name == "<STDIN>"
    assert out_fh.name == "<STDOUT>"
    assert in_fh.obj is in_file.fobj
    assert out_fh.obj is out_file.fobj
    assert file_mgr.get_by_b_addr(in_fh.b_addr) is in_fh
    assert file_mgr.get_by_b_addr(out_fh.b_addr) is out_fh
    # cached: a second call returns the same pair, not a new one
    assert file_mgr.console_handles(other_inst) == (in_fh, out_fh)
    assert file_mgr._console_handles[other_inst] == (in_fh, out_fh)

    # closing drops the pair, unregisters and ends both handles
    file_mgr.close_console_handles(other_inst)
    assert file_mgr._console_handles == {}
    assert in_fh.b_addr not in file_mgr.files_by_b_addr
    assert out_fh.b_addr not in file_mgr.files_by_b_addr
    assert ended == [in_file, out_file]

    # closing the default instance is a no-op (the shared pair stays)
    file_mgr.close_console_handles(default_inst)
    assert file_mgr._console_handles == {}
    assert file_mgr.std_input is std_in
    assert file_mgr.std_output is std_out
