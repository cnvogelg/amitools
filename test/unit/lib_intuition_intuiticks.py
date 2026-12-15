"""IDCMP_INTUITICKS and the active window.

Intuition considers a tick about ten times a second and sends it only to the
active window, only if that window asked for IDCMP_INTUITICKS, and only once
the previous tick has been replied (V40 intuition: isdefault.c itTIMER,
idcmp.c clearPending).
"""

import pytest

from amitools.vamos.display.base import Event
from amitools.vamos.lib.intuition import (
    IDCMP_ACTIVEWINDOW,
    IDCMP_CLOSEWINDOW,
    IDCMP_INACTIVEWINDOW,
    IDCMP_INTUITICKS,
    IntuiMessageStruct,
    WA_Activate,
    WA_Flags,
    WA_IDCMP,
    WFLG_ACTIVATE,
    WFLG_WINDOWACTIVE,
    WindowStruct,
)
from amitools.vamos.libtypes import MsgPort
from amitools.vamos.machine import REG_A0, REG_A1, REG_D0

from lib_intuition_closewindow import WindowContext


@pytest.fixture
def ctx(monkeypatch):
    return WindowContext(monkeypatch, False)


def _open(ctx, idcmp=IDCMP_INTUITICKS, flags=0):
    return ctx.intuition.create_window_struct(
        ctx, 0, 0, 64, 32, idcmp, "ticks", ctx.screen.get_addr(), 0, flags
    )


def _port(ctx, win_addr):
    return MsgPort(ctx.mem, WindowStruct(ctx.mem, win_addr).UserPort.val)


def _classes(ctx, win_addr):
    """drain and reply the window's messages, return their classes"""
    port = _port(ctx, win_addr)
    result = []
    while True:
        msg = ctx.messages.get_msg(port)
        if msg is None:
            return result
        result.append(IntuiMessageStruct(ctx.mem, msg.addr).Class.val)
        ctx.messages.reply_msg(msg)


def _activate(ctx, win_addr):
    ctx.intuition.ActivateWindow(ctx, win_addr)


def _is_active(ctx, win_addr):
    return bool(WindowStruct(ctx.mem, win_addr).Flags.val & WFLG_WINDOWACTIVE)


def intuiticks_active_window_test(ctx):
    intui = ctx.intuition
    target = _open(ctx)
    # no active window yet: nothing to tick
    assert intui.send_intuitick(ctx, now=1.0) is None
    _activate(ctx, target)
    assert _is_active(ctx, target)
    addr = intui.send_intuitick(ctx, now=2.0)
    assert addr
    msg = ctx.messages.get_msg(_port(ctx, target))
    assert msg.addr == addr
    tick = IntuiMessageStruct(ctx.mem, addr)
    assert tick.Class.val == IDCMP_INTUITICKS
    assert tick.IDCMPWindow.val == target
    # stamped with the system time, like every IntuiMessage
    assert tick.Seconds.val > 0
    ctx.messages.reply_msg(msg)
    ctx.close_all()


def intuiticks_ten_per_second_test(ctx):
    intui = ctx.intuition
    target = _open(ctx)
    _activate(ctx, target)
    sent = []
    for step in range(25):
        now = 10.0 + step * 0.02
        if intui.send_intuitick(ctx, now=now):
            sent.append(now)
            assert _classes(ctx, target) == [IDCMP_INTUITICKS]
    # 0.5 s of 20 ms pump calls: a tick every 100 ms
    assert len(sent) == 5
    ctx.close_all()


def intuiticks_one_unreplied_tick_test(ctx):
    intui = ctx.intuition
    target = _open(ctx)
    _activate(ctx, target)
    assert intui.send_intuitick(ctx, now=1.0)
    # the program has not replied: no second tick queues up
    assert intui.send_intuitick(ctx, now=1.2) is None
    assert intui.send_intuitick(ctx, now=1.4) is None
    port = _port(ctx, target)
    msg = ctx.messages.get_msg(port)
    assert ctx.messages.get_msg(port) is None
    ctx.messages.reply_msg(msg)
    # replied: the next tick goes out
    assert intui.send_intuitick(ctx, now=1.6)
    assert _classes(ctx, target) == [IDCMP_INTUITICKS]
    ctx.close_all()


def intuiticks_need_the_idcmp_flag_test(ctx):
    intui = ctx.intuition
    target = _open(ctx, idcmp=IDCMP_CLOSEWINDOW)
    _activate(ctx, target)
    assert intui.send_intuitick(ctx, now=1.0) is None
    assert _classes(ctx, target) == []
    # ModifyIDCMP() turns them on
    ctx.cpu.w_reg(REG_A0, target)
    ctx.cpu.w_reg(REG_D0, IDCMP_CLOSEWINDOW | IDCMP_INTUITICKS)
    intui.ModifyIDCMP(ctx)
    assert intui.send_intuitick(ctx, now=2.0)
    assert _classes(ctx, target) == [IDCMP_INTUITICKS]
    ctx.close_all()


def intuiticks_only_active_window_test(ctx):
    intui = ctx.intuition
    idcmp = IDCMP_INTUITICKS | IDCMP_ACTIVEWINDOW | IDCMP_INACTIVEWINDOW
    first = _open(ctx, idcmp)
    second = _open(ctx, idcmp)
    _activate(ctx, first)
    assert _classes(ctx, first) == [IDCMP_ACTIVEWINDOW]
    first_tick = intui.send_intuitick(ctx, now=1.0)
    held = ctx.messages.get_msg(_port(ctx, first))
    assert held.addr == first_tick
    assert _classes(ctx, second) == []
    # activating the second window moves the flag, the messages and the
    # ticks; the first window's unreplied tick does not hold them up
    _activate(ctx, second)
    assert not _is_active(ctx, first)
    assert _is_active(ctx, second)
    assert _classes(ctx, first) == [IDCMP_INACTIVEWINDOW]
    assert _classes(ctx, second) == [IDCMP_ACTIVEWINDOW]
    assert intui.send_intuitick(ctx, now=2.0)
    assert _classes(ctx, second) == [IDCMP_INTUITICKS]
    assert _classes(ctx, first) == []
    ctx.messages.reply_msg(held)
    ctx.close_all()


def intuiticks_click_activates_test(ctx):
    intui = ctx.intuition
    first = _open(ctx)
    second = _open(ctx)
    _activate(ctx, first)
    host = intui.find_window_id(second)
    intui.ingest_event(ctx, Event("button_down", host, 5, 5, button=1))
    assert _is_active(ctx, second)
    assert not _is_active(ctx, first)
    assert intui.send_intuitick(ctx, now=1.0)
    assert _classes(ctx, second) == [IDCMP_INTUITICKS]
    ctx.close_all()


def intuiticks_activate_on_open_test(ctx):
    intui = ctx.intuition
    plain = _open(ctx)
    assert not _is_active(ctx, plain)
    # a caller cannot claim WFLG_WINDOWACTIVE itself
    claimed = _open(ctx, flags=WFLG_WINDOWACTIVE)
    assert not _is_active(ctx, claimed)
    active = _open(ctx, IDCMP_INTUITICKS | IDCMP_ACTIVEWINDOW, flags=WFLG_ACTIVATE)
    assert _is_active(ctx, active)
    assert _classes(ctx, active) == [IDCMP_ACTIVEWINDOW]
    assert intui.send_intuitick(ctx, now=1.0)
    assert _classes(ctx, active) == [IDCMP_INTUITICKS]
    ctx.close_all()


@pytest.mark.parametrize(
    "tags,active",
    [
        ([(WA_Activate, 1)], True),
        ([(WA_Activate, 0)], False),
        # a boolean tag wins over WA_Flags, in either order
        ([(WA_Activate, 1), (WA_Flags, 0)], True),
        ([(WA_Flags, WFLG_ACTIVATE), (WA_Activate, 0)], False),
        ([(WA_Flags, WFLG_ACTIVATE)], True),
    ],
)
def intuiticks_wa_activate_test(ctx, tags, active):
    items = [(WA_IDCMP, IDCMP_INTUITICKS)] + tags + [(0, 0)]
    taglist = ctx.alloc.alloc_memory(len(items) * 8)
    try:
        for index, (tag, data) in enumerate(items):
            ctx.mem.w32(taglist.addr + index * 8, tag)
            ctx.mem.w32(taglist.addr + index * 8 + 4, data)
        ctx.cpu.w_reg(REG_A0, 0)
        ctx.cpu.w_reg(REG_A1, taglist.addr)
        ctx.intuition.OpenWindowTagList(ctx)
        win_addr = ctx.cpu.r_reg(REG_D0)
        assert win_addr
        assert _is_active(ctx, win_addr) is active
        assert bool(ctx.intuition.send_intuitick(ctx, now=1.0)) is active
        _classes(ctx, win_addr)
    finally:
        ctx.alloc.free_memory(taglist)
        ctx.close_all()


def intuiticks_close_active_window_test(ctx):
    intui = ctx.intuition
    target = _open(ctx)
    other = _open(ctx)
    _activate(ctx, target)
    assert intui.send_intuitick(ctx, now=1.0)
    # closing with the tick still queued frees it and leaves no active window
    ctx.close(target)
    assert not intui._ticked
    assert intui.send_intuitick(ctx, now=2.0) is None
    assert _classes(ctx, other) == []
    ctx.close_all()


def intuiticks_modify_idcmp_drops_queued_tick_test(ctx):
    intui = ctx.intuition
    target = _open(ctx)
    _activate(ctx, target)
    assert intui.send_intuitick(ctx, now=1.0)
    # ModifyIDCMP(0) frees the queued, never replied tick ...
    ctx.cpu.w_reg(REG_A0, target)
    ctx.cpu.w_reg(REG_D0, 0)
    intui.ModifyIDCMP(ctx)
    ctx.cpu.w_reg(REG_A0, target)
    ctx.cpu.w_reg(REG_D0, IDCMP_INTUITICKS)
    intui.ModifyIDCMP(ctx)
    # ... and must not leave the window waiting for its reply forever
    assert intui.send_intuitick(ctx, now=2.0)
    assert _classes(ctx, target) == [IDCMP_INTUITICKS]
    ctx.close_all()


@pytest.mark.parametrize("interactive", [False, True])
def intuiticks_only_with_interactive_display_test(ctx, monkeypatch, interactive):
    # a headless or capture run has no user: it gets no ticks, so a program
    # that waits for them still ends once every task waits
    intui = ctx.intuition
    target = _open(ctx)
    _activate(ctx, target)
    monkeypatch.setattr(intui.display, "interactive", interactive)
    monkeypatch.setattr(intui.display, "poll", lambda wait_ms=0, limit=64: [])
    monkeypatch.setattr(intui, "check_refresh", lambda ctx: None)
    intui._pump_display_events(ctx)
    assert _classes(ctx, target) == ([IDCMP_INTUITICKS] if interactive else [])
    ctx.close_all()
