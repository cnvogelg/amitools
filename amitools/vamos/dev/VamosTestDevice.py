"""``vamostestdev.device``: the test device used by the unit/suite tests."""

from ..machine.regs import REG_D0, REG_D1
from .base import DeviceImpl


class VamosTestDevice(DeviceImpl):
    """A device used by the tests to exercise the device plumbing.

    Its ``BeginIO``/``AbortIO`` come from :class:`DeviceImpl`; ``Add`` is the
    one real LVO and returns the sum of D0 and D1.
    """

    device_name = "vamostestdev.device"

    def setup_lib(self, ctx, base_addr):
        self.cnt = 0

    def finish_lib(self, ctx):
        super().finish_lib(ctx)
        self.cnt = None

    def open_lib(self, ctx, open_cnt):
        self.cnt = open_cnt

    def close_lib(self, ctx, open_cnt):
        self.cnt = open_cnt

    def get_version(self):
        return 23

    def get_cnt(self):
        return self.cnt

    def Add(self, ctx):
        a = ctx.cpu.r_reg(REG_D0)
        b = ctx.cpu.r_reg(REG_D1)
        return a + b
