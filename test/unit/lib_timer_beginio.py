"""timer.device BeginIO commands and the TimeVal helpers (issue #216).

The command numbers follow devices/timer.h: TR_ADDREQUEST is CMD_NONSTD (9),
TR_GETSYSTIME is CMD_NONSTD+1 (10) and TR_SETSYSTIME is CMD_NONSTD+2 (11).
"""

import time
from types import SimpleNamespace
from unittest.mock import Mock

from amitools.vamos.dev import IOERR_NOCMD
from amitools.vamos.dev.timer_device import (
    AMIGA_EPOCH_OFFSET,
    TR_ADDREQUEST,
    TR_GETSYSTIME,
    TR_SETSYSTIME,
    TimerDevice,
)
from amitools.vamos.libstructs import TimeRequestStruct
from amitools.vamos.machine.mock import MockMemory
from amitools.vamos.mem import MemoryAlloc

# 2026-12-12 12:34:56.25 UTC on the host clock
HOST_TIME = 1_797_078_896.25


def _request(cmd, secs=0, micro=0):
    mem = MockMemory()
    alloc = MemoryAlloc(mem)
    req = alloc.alloc_astruct(TimeRequestStruct, label="timereq")
    req.tr_node.io_Command.val = cmd
    req.tr_node.io_Error.val = 0
    req.tr_time.tv_secs.val = secs
    req.tr_time.tv_micro.val = micro
    return SimpleNamespace(mem=mem), req


def timer_command_numbers_test():
    # devices/timer.h: CMD_NONSTD, CMD_NONSTD+1, CMD_NONSTD+2
    assert (TR_ADDREQUEST, TR_GETSYSTIME, TR_SETSYSTIME) == (9, 10, 11)


def timer_beginio_getsystime_test(monkeypatch):
    monkeypatch.setattr(time, "time", lambda: HOST_TIME)
    ctx, req = _request(10)
    assert TimerDevice().BeginIO(ctx, req.addr) == 0
    assert req.tr_node.io_Error.val == 0
    # seconds count from the Amiga epoch 1978-01-01, like DateStamp()
    assert req.tr_time.tv_secs.val == int(HOST_TIME) - AMIGA_EPOCH_OFFSET
    assert req.tr_time.tv_micro.val == 250_000


def timer_beginio_setsystime_keeps_request_test(monkeypatch):
    monkeypatch.setattr(time, "time", lambda: HOST_TIME)
    ctx, req = _request(11, secs=1234, micro=5678)
    assert TimerDevice().BeginIO(ctx, req.addr) == 0
    assert req.tr_node.io_Error.val == 0
    # TR_SETSYSTIME must not be mistaken for TR_GETSYSTIME
    assert req.tr_time.tv_secs.val == 1234
    assert req.tr_time.tv_micro.val == 5678


def timer_beginio_unknown_command_test():
    ctx, req = _request(42)
    TimerDevice().BeginIO(ctx, req.addr)
    assert req.tr_node.io_Error.val == IOERR_NOCMD


def timer_getsystime_matches_datestamp_epoch_test(monkeypatch):
    from amitools.vamos.lib.dos.ami_time import sys_to_ami_time

    monkeypatch.setattr(time, "time", lambda: HOST_TIME)
    secs, _ = TimerDevice.get_sys_time_values()
    at = sys_to_ami_time(HOST_TIME)
    assert secs == at.tday * 86400 + at.tmin * 60 + at.tick // 50


def _time_val(secs, micros):
    tv = Mock()
    tv.get_time_val.return_value = (secs, micros)
    return tv


def timer_subtime_equal_micros_test():
    # (10s, 500000us) - (4s, 500000us) is exactly 6s: no borrow
    dest = _time_val(10, 500_000)
    TimerDevice().SubTime(None, dest, _time_val(4, 500_000))
    dest.set_time_val.assert_called_once_with(6, 0)


def timer_subtime_borrow_test():
    dest = _time_val(10, 100_000)
    TimerDevice().SubTime(None, dest, _time_val(4, 600_000))
    dest.set_time_val.assert_called_once_with(5, 500_000)


def timer_subtime_zero_test():
    dest = _time_val(0, 0)
    TimerDevice().SubTime(None, dest, _time_val(0, 0))
    dest.set_time_val.assert_called_once_with(0, 0)
