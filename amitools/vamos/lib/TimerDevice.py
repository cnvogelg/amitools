import time
from amitools.vamos.libcore import LibImpl
from amitools.vamos.libtypes import TimeVal
from amitools.vamos.libstructs import TimeRequestStruct
from amitools.vamos.log import log_timer

# devices/timer.h: the timer commands follow CMD_NONSTD (9)
TR_ADDREQUEST = 9
TR_GETSYSTIME = 10
TR_SETSYSTIME = 11
# exec/errors.h
IOERR_NOCMD = -3

# seconds between the Unix epoch (1970-01-01) and the Amiga epoch (1978-01-01),
# the same 2922 days dos.library's DateStamp() subtracts
AMIGA_EPOCH_OFFSET = 2922 * 24 * 60 * 60


class TimerDevice(LibImpl):
    # Match the nominal PAL system timing published in ExecBase.
    ECLOCK_HZ = 709_379
    # micros per second
    MICRO_HZ = 1_000_000

    @classmethod
    def get_sys_time(cls):
        """a static method so we could share it if needed

        return secs, micros of the system time, counted (like DateStamp())
        from the Amiga epoch 1978-01-01
        """
        t = time.time() - AMIGA_EPOCH_OFFSET
        secs = int(t)
        micros = t - secs
        micros *= cls.MICRO_HZ
        micros = int(micros)
        return secs, micros

    @classmethod
    def get_eclock_lo_hi(cls):
        # use the monotonic time here to have a suitable clock for benchmarks
        ts_ns = time.monotonic_ns()
        eclk = ts_ns * cls.ECLOCK_HZ // 1_000_000_000
        eclk_lo = eclk & 0xFFFFFFFF
        eclk_hi = eclk >> 32
        return eclk_lo, eclk_hi

    def BeginIO(self, ctx, io_request):
        timer_req = TimeRequestStruct(ctx.mem, io_request)
        io = timer_req.node
        cmd = io.command.val
        io.error.val = 0
        if cmd == TR_ADDREQUEST:
            tv_secs = timer_req.time.secs.val
            tv_micro = timer_req.time.micro.val
            log_timer.info("BeginIO: TR_ADDREQUEST secs=%d micro=%d", tv_secs, tv_micro)
        elif cmd == TR_GETSYSTIME:
            secs, micros = self.get_sys_time()
            log_timer.info("BeginIO: TR_GETSYSTIME -> secs=%d micro=%d", secs, micros)
            timer_req.time.secs.val = secs
            timer_req.time.micro.val = micros
        elif cmd == TR_SETSYSTIME:
            # vamos follows the host clock: accept the request, change nothing
            log_timer.info(
                "BeginIO: TR_SETSYSTIME secs=%d micro=%d (ignored)",
                timer_req.time.secs.val,
                timer_req.time.micro.val,
            )
        else:
            log_timer.warning("BeginIO: unknown command %d", cmd)
            io.error.val = IOERR_NOCMD
        return 0

    def ReadEClock(self, ctx, tv: TimeVal):
        lo, hi = self.get_eclock_lo_hi()
        log_timer.info("ReadEClock(%s) -> lo=%d hi=%d", tv, lo, hi)
        tv.set_time_val(hi, lo)

        # always return eclock freq
        return self.ECLOCK_HZ

    def GetSysTime(self, ctx, tv: TimeVal):
        secs, micros = self.get_sys_time()
        log_timer.info("GetSysTime(%s) -> secs=%d micros=%d", tv, secs, micros)
        tv.set_time_val(secs, micros)

    def AddTime(self, ctx, dest: TimeVal, src: TimeVal):
        d_secs, d_micros = dest.get_time_val()
        s_secs, s_micros = src.get_time_val()
        # add seconds
        sum_secs = d_secs + s_secs
        # add micros
        sum_micros = d_micros + s_micros
        if sum_micros >= self.MICRO_HZ:
            sum_micros = sum_micros % self.MICRO_HZ
            sum_secs += 1
        log_timer.info(
            "AddTime(dest=%s:(%d, %d), src=%s:(%d, %d) -> secs=%d micro=%d",
            dest,
            d_secs,
            d_micros,
            src,
            s_secs,
            s_micros,
            sum_secs,
            sum_micros,
        )
        # write back result
        dest.set_time_val(sum_secs, sum_micros)

    def SubTime(self, ctx, dest: TimeVal, src: TimeVal):
        d_secs, d_micros = dest.get_time_val()
        s_secs, s_micros = src.get_time_val()
        # add seconds
        diff_secs = d_secs - s_secs
        # add micros
        if d_micros >= s_micros:
            diff_micros = d_micros - s_micros
        else:
            diff_micros = d_micros + self.MICRO_HZ - s_micros
            diff_secs -= 1

        # limit values
        if diff_secs < 0:
            diff_secs = 0
        if diff_micros < 0:
            diff_micros = 0

        log_timer.info(
            "SubTime(dest=%s: (%d, %d), src=%s:(%d, %d) -> secs=%d micro=%d",
            dest,
            d_secs,
            d_micros,
            src,
            s_secs,
            s_micros,
            diff_secs,
            diff_micros,
        )
        # write back result
        dest.set_time_val(diff_secs, diff_micros)

    def CmpTime(self, ctx, dest: TimeVal, src: TimeVal):
        # 1: dest<src -1: dest>src 0:(dest==src)
        d_secs, d_micros = dest.get_time_val()
        s_secs, s_micros = src.get_time_val()
        if d_secs < s_secs:
            result = 1
        elif d_secs > s_secs:
            result = -1
        else:
            if d_micros < s_micros:
                result = 1
            elif d_micros > s_micros:
                result = -1
            else:
                result = 0
        log_timer.info("CmpTime(dest=%s, src=%s) -> %d", dest, src, result)
        return result
