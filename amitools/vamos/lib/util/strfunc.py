from amitools.vamos.log import log_utility
from amitools.vamos.machine.regs import REG_A0, REG_A1, REG_D0


class StringMixin:
    """utility.library string LVOs (fd banner: international strings)."""

    def ToUpper(self, ctx):
        # Latin-1 only, the inverse of ToLower: str.upper() turns sharp s into
        # "SS" and maps y diaeresis and the micro sign outside Latin-1
        value = ctx.cpu.r_reg(REG_D0) & 0xFF
        if 97 <= value <= 122 or 224 <= value <= 254 and value != 247:
            return value - 32
        return value

    def ToLower(self, ctx):
        value = ctx.cpu.r_reg(REG_D0) & 0xFF
        if 65 <= value <= 90 or 192 <= value <= 222 and value != 215:
            return value + 32
        return value

    def Stricmp(self, ctx):
        str1_addr = ctx.cpu.r_reg(REG_A0)
        str2_addr = ctx.cpu.r_reg(REG_A1)
        str1 = ctx.mem.r_cstr(str1_addr)
        str2 = ctx.mem.r_cstr(str2_addr)
        log_utility.info(
            'Stricmp(%08x="%s",%08x="%s")' % (str1_addr, str1, str2_addr, str2)
        )
        if str1.lower() < str2.lower():
            return -1
        elif str1.lower() > str2.lower():
            return +1
        else:
            return 0

    def Strnicmp(self, ctx):
        str1_addr = ctx.cpu.r_reg(REG_A0)
        str2_addr = ctx.cpu.r_reg(REG_A1)
        length = ctx.cpu.r_reg(REG_D0)
        str1 = ctx.mem.r_cstr(str1_addr)[:length]
        str2 = ctx.mem.r_cstr(str2_addr)[:length]
        log_utility.info(
            'Strnicmp(%08x="%s",%08x="%s")' % (str1_addr, str1, str2_addr, str2)
        )
        if str1.lower() < str2.lower():
            return -1
        elif str1.lower() > str2.lower():
            return +1
        else:
            return 0

    def Strncpy(self, ctx) -> int:
        dst = ctx.cpu.r_reg(REG_A1)
        src = ctx.cpu.r_reg(REG_A0)
        size = ctx.cpu.r_reg(REG_D0)
        return self._strn_copy(ctx, dst, src, size, append=False)

    def Strncat(self, ctx) -> int:
        dst = ctx.cpu.r_reg(REG_A1)
        src = ctx.cpu.r_reg(REG_A0)
        size = ctx.cpu.r_reg(REG_D0)
        return self._strn_copy(ctx, dst, src, size, append=True)

    def _strn_copy(self, ctx, dst, src, size, append):
        """shared Strncpy/Strncat: returns the NUL address or 0 on truncation"""
        if dst == 0 or size == 0:
            log_utility.info(
                "Strn%s(dst=%08x, src=%08x, size=%u) => NULL",
                "cat" if append else "cpy",
                dst,
                src,
                size,
            )
            return 0
        data = b"" if src == 0 else ctx.mem.r_cstr(src).encode("latin-1")
        base = 0
        if append:
            base = len(ctx.mem.r_cstr(dst).encode("latin-1"))
        room = size - 1 - base
        if room < 0:
            room = 0
        if len(data) <= room:
            ctx.mem.w_block(dst + base, data + b"\0")
            end = dst + base + len(data)
            log_utility.info(
                "Strn%s(dst=%08x, src=%08x, size=%u) => %08x",
                "cat" if append else "cpy",
                dst,
                src,
                size,
                end,
            )
            return end
        # truncated: keep a partial copy, still NUL terminated
        ctx.mem.w_block(dst + base, data[:room] + b"\0")
        log_utility.info(
            "Strn%s(dst=%08x, src=%08x, size=%u) => truncated",
            "cat" if append else "cpy",
            dst,
            src,
            size,
        )
        return 0
