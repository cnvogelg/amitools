from amitools.vamos.display.base import Event
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from amitools.vamos.display import DisplayConfig, create_display, get_display
from amitools.vamos.label import LabelManager
from amitools.vamos.lib.graphics_library import GraphicsLibrary
from amitools.vamos.lib.intuition_library import IntuitionLibrary
from amitools.vamos.lib.graphics import (
    RastPortStruct,
    LayerStruct,
    RectangleStruct,
    BitMapStruct,
)
from amitools.vamos.lib.intuition import (
    IDCMP_NEWSIZE,
    IDCMP_CLOSEWINDOW,
    ScreenStruct,
    TextFontStruct,
    WindowStruct,
)
from amitools.vamos.lib.lexec.msgfunc import MessageMixin
from amitools.vamos.lib.lexec.port_manager import PortManager
from amitools.vamos.libtypes import MsgPort
from amitools.vamos.machine import REG_A0
from amitools.vamos.machine.mock import MockCPU, MockMemory
from amitools.vamos.mem import MemoryAlloc


class MessageHost(MessageMixin):
    """a minimal host for ``MessageMixin`` in tests (no full exec.library)."""

    def __init__(self, ctx, signal, task, port_mgr):
        self.ctx = ctx
        self.port_mgr = port_mgr
        self.soft_int = None
        self.alloc_signal = signal.alloc_signal
        self.free_signal = signal.free_signal
        self.signal = signal.signal
        self.find_task = task.find_task
        self.wait = lambda mask: 0


class WindowContext:
    def __init__(self, monkeypatch, labels):
        self.mem = MockMemory(size_kib=256)
        self.cpu = MockCPU()
        self.labels = LabelManager() if labels else None
        self.alloc = MemoryAlloc(self.mem, label_mgr=self.labels)
        self.task = None
        self.font = TextFontStruct.alloc(self.alloc)
        self.font.tf_YSize.val = 8
        self.font.tf_XSize.val = 8
        self.font.tf_Baseline.val = 6
        self.screen = ScreenStruct.alloc(self.alloc)
        self.screen.Width.val = 64
        self.screen.Height.val = 32
        self.base_free = self.alloc.get_free_bytes()
        self.base_objects = set(self.alloc.mem_objs)
        self.base_labels = self.labels.get_all_labels() if labels else []
        self.events = []
        self.windows = set()
        self.timers = set()
        self.renderers = set()
        self.textures = set()
        self.next_window_id = 7
        self.next_timer_id = 1000
        self.next_texture = 2000
        self.sdl = SimpleNamespace(
            SDL_WINDOWPOS_CENTERED=0,
            SDL_WINDOW_SHOWN=0,
            SDL_WINDOW_RESIZABLE=1,
            SDL_RENDERER_ACCELERATED=1,
            SDL_RENDERER_PRESENTVSYNC=2,
            SDL_PIXELFORMAT_RGBA8888=0,
            SDL_TEXTUREACCESS_TARGET=1,
            SDL_MOUSEMOTION=1,
            SDL_MOUSEBUTTONDOWN=2,
            SDL_MOUSEBUTTONUP=3,
            SDL_KEYDOWN=4,
            SDL_KEYUP=7,
            SDL_QUIT=5,
            SDL_WINDOWEVENT=6,
            SDL_WINDOWEVENT_RESIZED=10,
            SDL_WINDOWEVENT_EXPOSED=11,
            SDL_WINDOWEVENT_CLOSE=12,
            SDL_CreateWindow=self.create_host_window,
            SDL_GetWindowID=lambda window: window,
            SDL_DestroyWindow=self.destroy_host_window,
            SDL_AddTimer=self.add_timer,
            SDL_RemoveTimer=self.remove_timer,
            SDL_CreateRenderer=self.create_renderer,
            SDL_CreateTexture=self.create_texture,
            SDL_DestroyRenderer=self.destroy_renderer,
            SDL_DestroyTexture=self.destroy_texture,
            SDL_SetRenderTarget=Mock(),
            SDL_SetRenderDrawColor=Mock(),
            SDL_RenderClear=Mock(),
        )
        monkeypatch.setitem(sys.modules, "sdl2", self.sdl)
        signal = SimpleNamespace(
            get_my_sched_task=lambda: None,
            signal=Mock(),
            alloc_signal=lambda bit: 16,
            free_signal=Mock(),
        )
        task = SimpleNamespace(find_task=lambda name: None)
        self.messages = MessageHost(self, signal, task, PortManager(self.alloc))
        self.exec_lib = SimpleNamespace(
            CreateMsgPort=lambda ctx: self.messages.create_msg_port(),
            DeleteMsgPort=self.delete_port,
            put_msg=self.messages.put_msg,
            port_mgr=self.messages.port_mgr,
        )
        self.graphics = GraphicsLibrary()
        from amitools.vamos.display.base import Color

        self.graphics.palette = {n: Color(n, n, n) for n in range(256)}
        self.graphics.alloc = self.alloc
        self.graphics.topaz_font = self.font.get_addr()
        self.intuition = IntuitionLibrary()
        # this suite exercises the SDL backend; the default is now headless
        self.display = DisplayConfig(create_display("sdl"))
        self.intuition.setup_lib(self, 0)
        self.exec_lib.intuition_lib = self.intuition
        self.intuition.alloc = self.alloc
        self.intuition.graphics_lib = self.graphics
        self.intuition.default_screen = self.screen

    def create_host_window(self, *args):
        window_id = self.next_window_id
        self.next_window_id += 1
        self.windows.add(window_id)
        return window_id

    def destroy_host_window(self, window):
        self.events.append(("window", window))
        self.windows.remove(window)

    def add_timer(self, interval, callback, param):
        timer = self.next_timer_id
        self.next_timer_id += 1
        self.timers.add(timer)
        return timer

    def remove_timer(self, timer):
        self.events.append(("timer", timer))
        self.timers.remove(timer)
        return True

    def create_renderer(self, window, *args):
        self.renderers.add(window)
        return window

    def destroy_renderer(self, renderer):
        self.events.append(("renderer", renderer))
        self.renderers.remove(renderer)

    def create_texture(self, *args):
        texture = self.next_texture
        self.next_texture += 1
        self.textures.add(texture)
        return texture

    def destroy_texture(self, texture):
        self.events.append(("texture", texture))
        self.textures.remove(texture)

    def delete_port(self, ctx, port):
        self.events.append(("port", port.get_addr()))
        self.messages.delete_msg_port(port)

    def open(self):
        return self.intuition.create_window_struct(
            self,
            0,
            0,
            64,
            32,
            IDCMP_NEWSIZE | IDCMP_CLOSEWINDOW,
            "test",
            self.screen.get_addr(),
            0,
        )

    def close(self, addr):
        self.cpu.w_reg(REG_A0, addr)
        self.intuition.CloseWindow(self)

    def resize(self, window_id, width=123, height=45):
        return Event("resize", window_id, width, height)

    def close_all(self):
        for addr in tuple(self.intuition.window_addresses.values()):
            self.close(addr)
        assert self.screen.FirstWindow.val == 0
        assert self.alloc.get_free_bytes() == self.base_free
        assert set(self.alloc.mem_objs) == self.base_objects
        if self.labels:
            assert self.labels.get_all_labels() == self.base_labels
        assert not self.windows
        assert not self.timers
        assert not self.renderers
        assert not self.textures
        assert not self.intuition.rp_2_win_addr
        assert not self.intuition.refresh_pending
        assert not self.intuition.host_windows
        self.screen.free()
        self.font.free()
        assert self.alloc.is_all_free()
        assert not self.alloc.mem_objs
        if self.labels:
            assert not self.labels.get_all_labels()


@pytest.fixture(params=[False, True], ids=["unlabelled", "labelled"])
def ctx(monkeypatch, request):
    return WindowContext(monkeypatch, request.param)


@pytest.mark.parametrize("index", [0, 1, 2])
def intuition_close_window_resources_test(ctx, index):
    windows = [ctx.open() for _ in range(3)]
    target = windows[index]
    window_id = ctx.intuition.find_window_id(target)
    ctx.intuition.refresh_pending.update(windows)
    ctx.close(target)
    assert window_id not in ctx.intuition.window_addresses
    assert target not in ctx.intuition.refresh_pending
    assert ctx.intuition.refresh_pending == set(windows) - {target}
    assert ctx.alloc.get_memory(target) is None
    # Creation prepends windows to the screen list. Closing its head,
    # middle or tail must preserve the remaining list and host windows.
    linked = []
    addr = ctx.screen.FirstWindow.val
    while addr:
        linked.append(addr)
        addr = WindowStruct(ctx.mem, addr).NextWindow.val
    assert linked == [addr for addr in reversed(windows) if addr != target]
    assert len(ctx.windows) == 2
    kinds = [kind for kind, _ in ctx.events]
    assert "timer" not in kinds
    assert kinds[-1] == "window"
    assert kinds.index("texture") < kinds.index("renderer") < kinds.index("window")
    ctx.close_all()


def intuition_close_window_queued_resize_test(ctx):
    target = ctx.open()
    other = ctx.open()
    window_id = ctx.intuition.find_window_id(target)
    ctx.close(target)
    replacement = ctx.alloc.alloc_memory(WindowStruct.get_size())
    marker = bytes([0xA5]) * replacement.size
    ctx.mem.w_block(replacement.addr, marker)
    assert ctx.intuition.ingest_event(ctx, ctx.resize(window_id)) is None
    assert ctx.mem.r_block(replacement.addr, replacement.size) == marker
    # The live window must continue to receive its own events.
    other_id = ctx.intuition.find_window_id(other)
    event = ctx.intuition.ingest_event(ctx, ctx.resize(other_id))
    assert event.win_addr == other
    assert WindowStruct(ctx.mem, other).Width.val == 123
    ctx.alloc.free_memory(replacement)
    ctx.close_all()


@pytest.mark.parametrize("fail", [None, "texture", "planes"])
def intuition_window_resize_storage_test(ctx, monkeypatch, fail):
    target = ctx.open()
    window = WindowStruct(ctx.mem, target)
    rp = RastPortStruct(ctx.mem, window.RPort.val)
    bm = BitMapStruct(ctx.mem, rp.BitMap.val)
    backing = ctx.graphics.rp_graphics_map[rp.addr]
    ctx.mem.w8(bm.Planes[0].val + bm.BytesPerRow.val, 0x80)
    original = bytes(ctx.mem.r_block(bm.addr, bm.get_size()))
    old_texture = backing.frame.texture
    old_free = ctx.alloc.get_free_bytes()
    if fail == "texture":
        monkeypatch.setattr(ctx.sdl, "SDL_CreateTexture", lambda *args: 0)
    elif fail == "planes":
        monkeypatch.setattr(ctx.graphics, "init_bitmap_canonical", lambda *args: False)
    success = ctx.intuition._resize_window(ctx, target, 96, 48)
    assert success == (fail is None)
    if fail:
        assert bytes(ctx.mem.r_block(bm.addr, bm.get_size())) == original
        assert backing.frame.texture == old_texture
        assert (window.Width.val, window.Height.val) == (64, 32)
        assert ctx.alloc.get_free_bytes() == old_free
    else:
        assert (window.Width.val, window.Height.val) == (96, 48)
        assert (window.GZZWidth.val, window.GZZHeight.val) == (96, 48)
        assert (bm.BytesPerRow.val, bm.Rows.val) == (12, 48)
        assert ctx.mem.r8(bm.Planes[0].val + 12) == 0x80
        assert ctx.mem.r8(bm.Planes[0].val + 12 * 40) == 0
        assert backing.surface.pixels[96] == 1
        assert old_texture not in ctx.textures
        assert backing.frame.texture in ctx.textures
        assert rp.BitMap.val == bm.addr
    ctx.close_all()


def intuition_window_programmatic_resize_test(ctx):
    target = ctx.open()
    window = WindowStruct(ctx.mem, target)
    window.Flags.val = 1  # size gadget: honor limits
    assert ctx.intuition.WindowLimits(ctx, target, 20, 10, 100, 60) == 1
    assert ctx.intuition.WindowLimits(ctx, target, 70, 0, 0, 30) == 0
    assert (window.MinWidth.val, window.MaxHeight.val) == (20, 60)
    ctx.intuition.SizeWindow(ctx, target, 80, 20)
    assert ctx.intuition._pending_window_sizes[target] == (100, 52)
    assert window.Width.val == 64  # waits for input servicing
    ctx.sdl.SDL_SetWindowSize = Mock()
    ctx.intuition._perform_refresh = Mock()
    ctx.intuition.check_refresh(ctx)
    assert (window.Width.val, window.Height.val) == (100, 52)
    ctx.sdl.SDL_SetWindowSize.assert_called_once_with(
        ctx.intuition.find_window_id(target), 100, 52
    )
    message = ctx.messages.get_msg(MsgPort(ctx.mem, window.UserPort.val))
    assert message is not None
    assert ctx.mem.r32(message.addr + 20) == IDCMP_NEWSIZE
    ctx.messages.reply_msg(message)
    # Closing also cancels requests that have not yet reached the host.
    ctx.intuition.SizeWindow(ctx, target, 0, 5)
    ctx.close_all()
    assert not ctx.intuition._pending_window_sizes


def intuition_close_window_translated_event_reused_address_test(ctx):
    target = ctx.open()
    window_id = ctx.intuition.find_window_id(target)
    pending = ctx.intuition.ingest_event(ctx, ctx.resize(window_id))
    ctx.close(target)
    replacement = ctx.open()
    assert replacement == target
    assert ctx.intuition.find_window_id(replacement) != window_id
    ctx.intuition.queue_idcmp = Mock()
    ctx.intuition.drain_pending_intui_events(ctx, pending)
    ctx.intuition.queue_idcmp.assert_not_called()
    ctx.close_all()


def intuition_close_window_damage_rectangles_test(ctx):
    target = ctx.open()
    window = WindowStruct(ctx.mem, target)
    raster = RastPortStruct(ctx.mem, window.RPort.val)
    layer = LayerStruct(ctx.mem, raster.Layer.val)
    rect = RectangleStruct.alloc(ctx.alloc)
    for left in [0, 20]:
        rect.MinX.val = left
        rect.MinY.val = 0
        rect.MaxX.val = left + 10
        rect.MaxY.val = 10
        ctx.graphics._or_rect_region(ctx, layer.DamageList.val, rect.get_addr())
    rect.free()
    ctx.close(target)
    ctx.close_all()


def intuition_close_window_direct_late_message_test(ctx, monkeypatch):
    target = ctx.open()
    ctx.close(target)
    read = ctx.mem.r32

    def guard(addr):
        assert not target <= addr < target + WindowStruct.get_size()
        return read(addr)

    monkeypatch.setattr(ctx.mem, "r32", guard)
    ctx.intuition.queue_idcmp(ctx, target, IDCMP_NEWSIZE)
    ctx.close_all()


def intuition_close_window_queued_event_during_host_close_test(ctx):
    target = ctx.open()
    window_id = ctx.intuition.find_window_id(target)
    close = get_display(ctx).close_window

    def close_with_event(window):
        assert ctx.intuition.ingest_event(ctx, ctx.resize(window_id)) is None
        close(window)

    get_display(ctx).close_window = close_with_event
    ctx.close(target)
    ctx.close_all()


def intuition_close_window_port_before_guest_free_test(ctx, monkeypatch):
    target = ctx.open()
    free = ctx.alloc.free_mem

    def poison(addr, size):
        free(addr, size)
        if addr == target:
            ctx.mem.clear_block(addr, size, 0xA5)

    monkeypatch.setattr(ctx.alloc, "free_mem", poison)
    ctx.close(target)
    ctx.close_all()


def intuition_close_window_cleanup_exception_test(ctx):
    target = ctx.open()

    def delete(ctx_arg, port):
        ctx.delete_port(ctx_arg, port)
        raise RuntimeError("delete port")

    ctx.exec_lib.DeleteMsgPort = delete
    with pytest.raises(RuntimeError, match="delete port"):
        ctx.close(target)
    ctx.close_all()


def intuition_close_window_needs_no_host_timer_test(ctx):
    ctx.sdl.SDL_AddTimer = Mock(side_effect=AssertionError("unexpected timer"))
    assert ctx.open()
    ctx.close_all()
    ctx.sdl.SDL_AddTimer.assert_not_called()


def intuition_close_window_missing_host_test(ctx):
    target = ctx.open()
    window_id = ctx.intuition.find_window_id(target)
    ctx.intuition.host_windows.pop(window_id)
    display = get_display(ctx)
    display.close_window(display.windows[window_id])
    ctx.close(target)
    assert [event for event in ctx.events if event == ("window", window_id)] == [
        ("window", window_id)
    ]
    ctx.close_all()


def intuition_window_unknown_id_test(ctx):
    ctx.next_window_id = 1
    target = ctx.open()
    before = ctx.mem.r_block(target, WindowStruct.get_size())
    assert ctx.intuition.ingest_event(ctx, ctx.resize(0)) is None
    assert ctx.mem.r_block(target, WindowStruct.get_size()) == before
    ctx.close_all()


def intuition_window_global_quit_test(ctx):
    windows = [ctx.open(), ctx.open()]
    ctx.intuition.queue_idcmp = Mock()
    event = Event("quit")
    assert ctx.intuition.ingest_event(ctx, event) is None
    assert {call.args[1] for call in ctx.intuition.queue_idcmp.call_args_list} == set(
        windows
    )
    ctx.close_all()


def intuition_close_library_with_live_windows_test(ctx):
    ctx.open()
    ctx.open()
    lib = ctx.intuition
    lib._lib_opened = True
    lib._default_title_memory = ctx.alloc.alloc_memory(10)
    lib.display.opened = True
    ctx.sdl.SDL_INIT_VIDEO = 2
    ctx.sdl.SDL_INIT_TIMER = 1
    lib.graphics_lib_addr = 0x1234
    ctx.sdl.SDL_QuitSubSystem = Mock()

    def close_graphics(addr):
        assert addr == 0x1234
        assert not ctx.windows
        assert not ctx.renderers
        assert ctx.alloc.get_memory(ctx.screen.get_addr()) is None
        ctx.font.free()

    ctx.lib_mgr = SimpleNamespace(close_lib=close_graphics)
    lib.close_lib(ctx, 0)
    assert not lib._lib_opened
    assert not ctx.windows
    assert not ctx.timers
    assert not ctx.textures
    assert not ctx.alloc.mem_objs
    assert ctx.alloc.is_all_free()
    ctx.sdl.SDL_QuitSubSystem.assert_called_once_with(3)
    if ctx.labels:
        assert not ctx.labels.get_all_labels()


def graphics_window_rastport_initialization_test(ctx):
    target = ctx.open()
    window = WindowStruct(ctx.mem, target)
    raster = RastPortStruct(ctx.mem, window.RPort.val)
    assert raster.BitMap.val != 0
    assert raster.Layer.val == window.WLayer.val != 0
    layer = LayerStruct(ctx.mem, raster.Layer.val)
    assert layer.rp.val == raster.get_addr()
    assert raster.Font.val == ctx.font.get_addr()
    assert raster.FgPen.val == 1
    assert raster.AOlPen.val == 0
    assert raster.cp_y.val == raster.TxBaseline.val == 6
    assert raster.DrawMode.val == 1
    ctx.close_all()


@pytest.mark.parametrize(
    "stage",
    [
        "Window title",
        "Intuition window",
        "BitMapStruct",
        "LayerStruct",
        "RastPortStruct",
        "Graphics region",
        "port",
        "plane",
        "renderer",
        "texture",
    ],
)
def intuition_open_window_rollback_test(ctx, monkeypatch, stage):
    allocate = ctx.alloc.alloc_memory
    if stage in {
        "Window title",
        "Intuition window",
        "BitMapStruct",
        "LayerStruct",
        "RastPortStruct",
        "Graphics region",
    }:

        def fail(size, **kwargs):
            return None if kwargs.get("label") == stage else allocate(size, **kwargs)

        monkeypatch.setattr(ctx.alloc, "alloc_memory", fail)
    elif stage == "port":
        ctx.exec_lib.CreateMsgPort = lambda ctx: None
    elif stage == "plane":
        alloc_mem = ctx.alloc.alloc_mem
        planes = []

        def fail(size, *args, **kwargs):
            if size == 256:
                planes.append(size)
                if len(planes) == 2:
                    return 0
            return alloc_mem(size, *args, **kwargs)

        monkeypatch.setattr(ctx.alloc, "alloc_mem", fail)
    elif stage in ("renderer", "texture", "timer"):
        entry = {
            "renderer": "SDL_CreateRenderer",
            "texture": "SDL_CreateTexture",
            "timer": "SDL_AddTimer",
        }[stage]
        setattr(ctx.sdl, entry, lambda *args: 0)
    elif stage in ("target", "clear"):
        entry = "SDL_SetRenderTarget" if stage == "target" else "SDL_RenderClear"
        setattr(ctx.sdl, entry, lambda *args: -1)
    else:
        ctx.exec_lib.register_SDL_poll = Mock(side_effect=RuntimeError("poll"))
    if stage == "poll":
        with pytest.raises(RuntimeError, match="poll"):
            ctx.open()
    else:
        assert ctx.open() == 0
    assert not ctx.graphics.rp_graphics_map
    assert not ctx.graphics._rastport_resources
    ctx.close_all()


def graphics_window_cleanup_tracks_owned_objects_test(ctx):
    target = ctx.open()
    win = WindowStruct(ctx.mem, target)
    # Public reset discards its links, but cannot change the owner's records.
    ctx.graphics.init_rastport_canonical(ctx, win.RPort.val)
    ctx.close(target)
    ctx.close_all()


@pytest.mark.parametrize("custom", [False, True])
@pytest.mark.parametrize("control", [False, True])
def intuition_open_window_taglist_test(ctx, custom, control):
    from amitools.vamos.lib.intuition import WA_Width, WA_Height, WA_CustomScreen
    from amitools.vamos.machine import REG_A1, REG_D0

    ctx.sdl.SDL_WINDOW_SHOWN = 1
    ctx.sdl.SDL_WINDOW_RESIZABLE = 2
    tags = ctx.alloc.alloc_memory(64)
    try:
        items = [(WA_Width, 53), (WA_Height, 29)]
        if custom:
            items.append((WA_CustomScreen, ctx.screen.get_addr()))
        if control:
            # Ignore and skip misleading widths, then follow TAG_MORE.
            prefix = [(1, 99), (3, 1), (WA_Width, 999), (2, tags.addr + 32)]
        else:
            prefix = []
        for index, (tag, data) in enumerate(prefix + items + [(0, 0)]):
            ctx.mem.w32(tags.addr + index * 8, tag)
            ctx.mem.w32(tags.addr + index * 8 + 4, data)
        ctx.cpu.w_reg(REG_A0, 0)
        ctx.cpu.w_reg(REG_A1, tags.addr)
        ctx.intuition.OpenWindowTagList(ctx)
        addr = ctx.cpu.r_reg(REG_D0)
        assert addr
        win = WindowStruct(ctx.mem, addr)
        assert (win.Width.val, win.Height.val) == (53, 29)
        assert win.WScreen.val == ctx.screen.get_addr()
        assert win.IDCMPFlags.val == 0
        raster = RastPortStruct(ctx.mem, win.RPort.val)
        layer = LayerStruct(ctx.mem, raster.Layer.val)
        assert (layer.Width.val, layer.Height.val) == (53, 29)
    finally:
        ctx.alloc.free_memory(tags)
        ctx.close_all()


def intuition_idcmp_reply_frees_allocation_test(ctx):
    from amitools.vamos.libtypes import MsgPort

    target = ctx.open()
    port = MsgPort(ctx.mem, WindowStruct(ctx.mem, target).UserPort.val)
    ctx.alloc.get_free_bytes()
    ctx.intuition.queue_idcmp(ctx, target, IDCMP_NEWSIZE, code=123)
    msg = ctx.messages.get_msg(port)
    assert msg is not None
    assert msg.length.val > 20
    assert msg.reply_port.aptr != 0xFFEDCB
    assert ctx.alloc.get_memory(msg.addr)
    ctx.messages.reply_msg(msg)
    assert ctx.alloc.get_memory(msg.addr) is None
    ctx.close(target)
    ctx.close_all()


@pytest.mark.parametrize("delivered", [False, True])
def intuition_idcmp_close_message_lifetime_test(ctx, delivered):
    from amitools.vamos.libtypes import MsgPort

    target = ctx.open()
    port = MsgPort(ctx.mem, WindowStruct(ctx.mem, target).UserPort.val)
    ctx.intuition.queue_idcmp(ctx, target, IDCMP_NEWSIZE)
    msg = ctx.messages.get_msg(port) if delivered else None
    ctx.close(target)
    if delivered:
        # A later window may reuse the old window address. Returning this
        # message must release its original owner without touching that window.
        other = ctx.open()
        assert ctx.alloc.get_memory(msg.addr)
        ctx.messages.reply_msg(msg)
        assert ctx.alloc.get_memory(msg.addr) is None
        ctx.close(other)
    assert not ctx.messages.port_mgr.ports
    ctx.close_all()


@pytest.mark.parametrize(
    "stage", ["exec_port", "Intuition reply port", "Intuition message"]
)
def intuition_idcmp_allocation_failure_test(ctx, monkeypatch, stage):
    allocate = ctx.alloc.alloc_memory
    if stage == "exec_port":
        monkeypatch.setattr(
            ctx.alloc,
            "alloc_memory",
            lambda size, **kwargs: (
                None if kwargs.get("label") == stage else allocate(size, **kwargs)
            ),
        )
        assert not ctx.open()
    else:
        target = ctx.open()
        monkeypatch.setattr(
            ctx.alloc,
            "alloc_memory",
            lambda size, **kwargs: (
                None if kwargs.get("label") == stage else allocate(size, **kwargs)
            ),
        )
        ctx.intuition.queue_idcmp(ctx, target, IDCMP_NEWSIZE)
        ctx.close(target)
    assert not ctx.messages.port_mgr.ports
    ctx.close_all()


def intuition_modify_idcmp_creates_and_releases_ports_test(ctx):
    from amitools.vamos.machine import REG_D0
    from amitools.vamos.libtypes import MsgPort

    target = ctx.open()
    ctx.cpu.w_reg(REG_A0, target)
    ctx.cpu.w_reg(REG_D0, 0)
    ctx.intuition.ModifyIDCMP(ctx)
    win = WindowStruct(ctx.mem, target)
    assert ctx.cpu.r_reg(REG_D0) == 1
    assert win.IDCMPFlags.val == win.UserPort.val == 0
    ctx.cpu.w_reg(REG_D0, IDCMP_NEWSIZE)
    ctx.intuition.ModifyIDCMP(ctx)
    assert ctx.cpu.r_reg(REG_D0) == 1
    assert win.UserPort.val
    ctx.intuition.queue_idcmp(ctx, target, IDCMP_NEWSIZE)
    assert ctx.messages.get_msg(MsgPort(ctx.mem, win.UserPort.val)) is not None
    # Final teardown also owns delivered messages that cannot be replied.
    ctx.close(target)
    ctx.intuition.finish_lib(ctx)
    ctx.close_all()


def intuition_modify_idcmp_allocation_failure_test(ctx):
    from amitools.vamos.machine import REG_D0

    target = ctx.open()
    ctx.cpu.w_reg(REG_A0, target)
    ctx.cpu.w_reg(REG_D0, 0)
    ctx.intuition.ModifyIDCMP(ctx)
    ctx.exec_lib.CreateMsgPort = lambda ctx: None
    ctx.cpu.w_reg(REG_D0, IDCMP_NEWSIZE)
    ctx.intuition.ModifyIDCMP(ctx)
    assert ctx.cpu.r_reg(REG_D0) == 0
    win = WindowStruct(ctx.mem, target)
    assert win.IDCMPFlags.val == win.UserPort.val == 0
    ctx.close_all()


def intuition_close_window_preserves_borrowed_user_port_test(ctx):

    borrowed = ctx.messages.create_msg_port()
    target = ctx.open()
    WindowStruct(ctx.mem, target).UserPort.val = borrowed.addr
    ctx.intuition.queue_idcmp(ctx, target, IDCMP_NEWSIZE)
    ctx.close(target)
    assert ctx.alloc.get_memory(borrowed.addr)
    assert ctx.messages.get_msg(borrowed) is None
    ctx.messages.delete_msg_port(borrowed)
    ctx.close_all()


def intuition_mouse_requires_reporting_test(ctx):
    target = ctx.open()
    host = ctx.intuition.find_window_id(target)
    event = Event("motion", host, 20, 30)
    assert ctx.intuition.ingest_event(ctx, event) is None
    ctx.intuition.ReportMouse(ctx, 1, target)
    assert ctx.intuition.ingest_event(ctx, event).idcmp_flag == 0x10
    ctx.intuition.ReportMouse(ctx, 0, target)
    assert ctx.intuition.ingest_event(ctx, event) is None
    # Menus still track the host pointer when application motion is disabled.
    ctx.intuition.menu_active = True
    ctx.intuition.render = Mock()
    assert ctx.intuition.ingest_event(ctx, event) is None
    ctx.intuition.render.assert_called_once()
    ctx.close_all()


def intuition_rawkey_history_lifetime_test(ctx):
    from amitools.vamos.lib.intuition import IDCMP_RAWKEY, IntuiMessageStruct

    target = ctx.open()
    win = WindowStruct(ctx.mem, target)
    win.IDCMPFlags.val |= IDCMP_RAWKEY
    port = MsgPort(ctx.mem, win.UserPort.val)
    ctx.intuition.queue_idcmp(ctx, target, IDCMP_RAWKEY, code=0x20)
    message = ctx.messages.get_msg(port)
    raw = IntuiMessageStruct(ctx.mem, message.addr)
    pointer = raw.IAddress.val
    memory = ctx.alloc.get_memory(message.addr)
    assert message.addr <= pointer < pointer + 4 <= memory.addr + memory.size
    assert bytes(ctx.mem.r_block(pointer, 4)) == bytes(4)
    ctx.close(target)
    assert ctx.alloc.get_memory(message.addr) is memory
    assert bytes(ctx.mem.r_block(pointer, 4)) == bytes(4)
    ctx.messages.reply_msg(message)
    assert ctx.alloc.get_memory(message.addr) is None
    ctx.close_all()


def intuition_close_deactivates_gadget_before_free_test(ctx):
    target = ctx.open()
    ctx.intuition._active_gadget = (target, 0x100)
    calls = []

    def deactivate(context, abort):
        assert abort
        assert ctx.alloc.get_memory(target) is not None
        calls.append(target)
        ctx.intuition._active_gadget = (None, None)

    ctx.intuition._deactivate_gadget = deactivate
    ctx.close(target)
    assert calls == [target]
    ctx.close_all()


@pytest.mark.parametrize("release", [False, True])
def intuition_gadget_rastport_clone_lifetime_test(ctx, release):
    target = ctx.open()
    win = WindowStruct(ctx.mem, target)
    info = ctx.alloc.alloc_memory(58)
    try:
        ctx.mem.w32(info.addr + 4, target)
        ctx.mem.w32(info.addr + 12, win.RPort.val)
        original = RastPortStruct(ctx.mem, win.RPort.val)
        copied = ctx.intuition.ObtainGIRPort(ctx, info.addr)
        assert copied and copied != win.RPort.val
        port = RastPortStruct(ctx.mem, copied)
        assert port.BitMap.val == original.BitMap.val
        assert ctx.graphics.get_rp_graphics(copied) is ctx.graphics.get_rp_graphics(
            win.RPort.val
        )
        port.FgPen.val = original.FgPen.val ^ 1
        assert port.FgPen.val != original.FgPen.val
        if release:
            ctx.intuition.ReleaseGIRPort(ctx, copied)
            ctx.intuition.ReleaseGIRPort(ctx, copied)
        ctx.close(target)
        assert ctx.alloc.get_memory(copied) is None
        assert copied not in ctx.graphics.rp_graphics_map
        assert copied not in ctx.intuition.rp_2_win_addr
    finally:
        ctx.alloc.free_memory(info)
        ctx.close_all()
