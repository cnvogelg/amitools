from math import trunc

from amitools.vamos.libcore.util import SR_OVERFLOW
from amitools.vamos.log import log_utility
from amitools.vamos.machine.regs import REG_D0, REG_D1, REG_D2

_U32 = 0xFFFFFFFF
_U64 = 0xFFFFFFFFFFFFFFFF


def _signed32(value):
    if value >= 0x80000000:
        return value - 0x100000000
    return value


def _signed64(value):
    if value >= 0x8000000000000000:
        return value - 0x10000000000000000
    return value


def _set_overflow(ctx):
    """set the V processor flag and leave D0/D1 untouched"""
    ctx.cpu.w_sr(ctx.cpu.r_sr() | SR_OVERFLOW)


class IntMixin:
    """utility.library integer math LVOs (fd banner: 32/64 bit math)."""

    def UDivMod32(self, ctx):
        dividend = ctx.cpu.r_reg(REG_D0)
        divisor = ctx.cpu.r_reg(REG_D1)
        quot = dividend // divisor
        rem = dividend % divisor
        log_utility.info(
            "UDivMod32(dividend=%u, divisor=%u) => (quotient=%u, remainder=%u)"
            % (dividend, divisor, quot, rem)
        )
        return [quot, rem]

    def SDivMod32(self, ctx):
        dividend = _signed32(ctx.cpu.r_reg(REG_D0))
        divisor = _signed32(ctx.cpu.r_reg(REG_D1))

        # python modulos differs from c modulo
        quot = trunc(float(dividend) / divisor)
        rem = dividend - divisor * quot

        if quot < 0:
            quot = quot + 0x100000000
        if rem < 0:
            rem = rem + 0x100000000
        log_utility.info(
            "SDivMod32(dividend=%u, divisor=%u) => (quotient=%u, remainder=%u)"
            % (dividend, divisor, quot, rem)
        )
        return [quot, rem]

    def UMult32(self, ctx):
        a = ctx.cpu.r_reg(REG_D0)
        b = ctx.cpu.r_reg(REG_D1)
        c = (a * b) & _U32
        log_utility.info("UMult32(a=%u, b=%u) => %u", a, b, c)
        return c

    def SMult32(self, ctx):
        # Z_{2^32} is a ring. It does not matter whether we multiply signed or unsigned
        a = ctx.cpu.r_reg(REG_D0)
        b = ctx.cpu.r_reg(REG_D1)
        c = (a * b) & _U32
        log_utility.info("SMult32(a=%d, b=%d) => %d", a, b, c)
        return c

    def UMult64(self, ctx):
        a = ctx.cpu.r_reg(REG_D0)
        b = ctx.cpu.r_reg(REG_D1)
        c = (a * b) & _U64
        hi = (c >> 32) & _U32
        lo = c & _U32
        log_utility.info("UMult64(a=%u, b=%u) => %08x:%08x", a, b, hi, lo)
        return [hi, lo]

    def SMult64(self, ctx):
        a = _signed32(ctx.cpu.r_reg(REG_D0))
        b = _signed32(ctx.cpu.r_reg(REG_D1))
        c = (a * b) & _U64
        hi = (c >> 32) & _U32
        lo = c & _U32
        log_utility.info("SMult64(a=%d, b=%d) => %08x:%08x", a, b, hi, lo)
        return [hi, lo]

    def UDivMod64(self, ctx):
        hi = ctx.cpu.r_reg(REG_D1)
        lo = ctx.cpu.r_reg(REG_D0)
        divisor = ctx.cpu.r_reg(REG_D2)
        dividend = (hi << 32) | lo
        if divisor == 0 or (dividend // divisor) > _U32:
            log_utility.info("UDivMod64(%08x:%08x, %u) => overflow", hi, lo, divisor)
            _set_overflow(ctx)
            return None
        quot = dividend // divisor
        rem = dividend % divisor
        log_utility.info(
            "UDivMod64(%08x:%08x, %u) => (quotient=%u, remainder=%u)",
            hi,
            lo,
            divisor,
            quot,
            rem,
        )
        return [quot, rem]

    def SDivMod64(self, ctx):
        hi = ctx.cpu.r_reg(REG_D1)
        lo = ctx.cpu.r_reg(REG_D0)
        divisor = _signed32(ctx.cpu.r_reg(REG_D2))
        dividend = _signed64((hi << 32) | lo)
        if divisor == 0:
            log_utility.info("SDivMod64(%08x:%08x, %d) => overflow", hi, lo, divisor)
            _set_overflow(ctx)
            return None
        # C-style truncated division: remainder takes the dividend's sign
        neg = (dividend < 0) != (divisor < 0)
        quot = abs(dividend) // abs(divisor)
        if neg:
            quot = -quot
        rem = dividend - quot * divisor
        if quot < -0x80000000 or quot > 0x7FFFFFFF:
            log_utility.info("SDivMod64(%08x:%08x, %d) => overflow", hi, lo, divisor)
            _set_overflow(ctx)
            return None
        log_utility.info(
            "SDivMod64(%08x:%08x, %d) => (quotient=%d, remainder=%d)",
            hi,
            lo,
            divisor,
            quot,
            rem,
        )
        return [quot & _U32, rem & _U32]
