from amitools.vamos.libstructs import ClockDataStruct
from amitools.vamos.lib.util.ami_date import (
    date_at,
    read_clock_data,
    seconds_since,
    write_clock_data,
)
from amitools.vamos.log import log_utility
from amitools.vamos.machine.regs import REG_A0, REG_D0


class DateMixin:
    """utility.library date LVOs (fd banner: date functions)."""

    def Amiga2Date(self, ctx):
        seconds = ctx.cpu.r_reg(REG_D0)
        date_ptr = ctx.cpu.r_reg(REG_A0)

        t = date_at(seconds)
        log_utility.info("Amiga2Date: seconds=%d -> time=%s", seconds, t)
        write_clock_data(t, ctx.mem, date_ptr)

    def Date2Amiga(self, ctx, date: ClockDataStruct):
        if date is None:
            log_utility.debug("Date2Amiga: invalid date @00000000")
            return 0
        t = read_clock_data(ctx.mem, date.addr)
        if t is None:
            log_utility.debug("Date2Amiga: invalid date @%08x", date.addr)
            return 0
        seconds = seconds_since(t)
        log_utility.info("Date2Amige: time=%s -> seconds=%u", t, seconds)
        return seconds

    def CheckDate(self, ctx, date: ClockDataStruct):
        if date is None:
            log_utility.debug("CheckDate: invalid date @00000000")
            return 0
        t = read_clock_data(ctx.mem, date.addr)
        if t is None:
            log_utility.debug("CheckDate: invalid date @%08x", date.addr)
            return 0
        seconds = seconds_since(t)
        log_utility.info("CheckDate: time=%s -> seconds=%u", t, seconds)
        return seconds
