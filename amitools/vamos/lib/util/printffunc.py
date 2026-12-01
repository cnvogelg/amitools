from amitools.vamos.lib.dos.Printf import printf
from amitools.vamos.log import log_utility
from amitools.vamos.machine.regs import REG_A0, REG_A1, REG_A2, REG_D0


class PrintfMixin:
    """utility.library printf LVOs (fd banner: formatted output)."""

    def VSNPrintf(self, ctx) -> int:
        buffer = ctx.cpu.r_reg(REG_A0)
        bufsize = ctx.cpu.r_reg(REG_D0)
        fmt = ctx.cpu.r_reg(REG_A1)
        data = ctx.cpu.r_reg(REG_A2)

        if fmt == 0:
            log_utility.info("VSNPrintf(fmt=NULL) => 1")
            if buffer and bufsize:
                ctx.mem.w8(buffer, 0)
            return 1

        output = printf(ctx.mem.r_cstr(fmt), ctx.mem, data)
        raw = output.encode("latin-1", "replace")
        required = len(raw) + 1
        if buffer and bufsize:
            room = bufsize - 1
            ctx.mem.w_block(buffer, raw[:room] + b"\0")
        log_utility.info(
            "VSNPrintf(buffer=%08x, bufsize=%u, fmt=%08x) => %u",
            buffer,
            bufsize,
            fmt,
            required,
        )
        return required
