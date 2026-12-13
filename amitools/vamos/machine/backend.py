from amitools.vamos.log import log_machine

# default base of the optional 32-bit high RAM block ("hi RAM"). Zorro III RAM
# on real machines sits above the 24-bit space, conventionally at 0x40000000.
DEFAULT_HIRAM_BASE = 0x40000000


def _has_hiram_support(binding):
    """does the binding expose machine68k's himem API?

    machine68k 0.5.3 (and rmachine68k 0.2.0) added the ``HIMEM_DEFAULT_BASE``
    constant together with the himem arguments; older releases lack it and
    cannot run vamos, so we check for the capability instead of a version
    string.
    """
    return hasattr(binding, "HIMEM_DEFAULT_BASE")


class Backend:
    def create_machine(
        self, cpu_name, ram_size_kib, hiram_size_kib=0, hiram_base=DEFAULT_HIRAM_BASE
    ):
        raise NotImplementedError("implement in derived class")

    @classmethod
    def get_default(cls):
        return Machine68kBackend()

    @classmethod
    def from_cfg(cls, cfg):
        if cfg is None:
            return Machine68kBackend()
        name = cfg.get("name", "machine68k")
        if name in ("m68k", "machine68k"):
            return Machine68kBackend()
        elif name in ("rm68k", "rmachine68k"):
            host = cfg.get("host", "localhost")
            port = int(cfg.get("port", "18861"))
            return RMachine68kBackend(host, port)
        else:
            log_machine.error("invalid backend name '%s'!", name)
            return None


class Machine68kBackend:
    def create_machine(
        self,
        cpu_name="68000",
        ram_size_kib=1024,
        hiram_size_kib=0,
        hiram_base=DEFAULT_HIRAM_BASE,
    ):
        try:
            import machine68k
        except ImportError:
            log_machine.info(
                "can't create machine68k. please install package 'machine68k' first!"
            )
            return None
        # vamos needs machine68k's himem API; refuse an older release instead of
        # silently dropping the configured hi RAM block
        if not _has_hiram_support(machine68k):
            log_machine.error(
                "installed machine68k has no hi RAM support (need machine68k >= 0.5.3)!"
            )
            return None
        cpu_type = machine68k.cpu_type_from_str(cpu_name)
        log_machine.info(
            "create machine68k with cpu_type=%s ram_size=%d hiram=%d@0x%08x",
            cpu_type,
            ram_size_kib,
            hiram_size_kib,
            hiram_base,
        )
        if not hiram_size_kib:
            # only pass the himem arguments when a hi RAM block is requested
            return machine68k.Machine(cpu_type, ram_size_kib)
        return machine68k.Machine(cpu_type, ram_size_kib, hiram_size_kib, hiram_base)


class RMachine68kBackend:
    def __init__(self, host="localhost", port=18861):
        self.host = host
        self.port = port

    def create_machine(
        self,
        cpu_name="68000",
        ram_size_kib=1024,
        hiram_size_kib=0,
        hiram_base=DEFAULT_HIRAM_BASE,
    ):
        try:
            import rmachine68k
        except ImportError:
            log_machine.info(
                "can't create rmachine68k. please install package 'rmachine68k' first!"
            )
            return None
        # vamos needs rmachine68k's himem API (0.2.0, built on machine68k 0.5.3)
        if not _has_hiram_support(rmachine68k):
            log_machine.error(
                "installed rmachine68k has no hi RAM support "
                "(need rmachine68k >= 0.2.0)!"
            )
            return None
        log_machine.info(
            "create rmachine68k client to host=%s port=%d", self.host, self.port
        )
        try:
            client = rmachine68k.create_client(self.host, self.port)
        except OSError as e:
            log_machine.error(
                "rmachine68k: host=%s port=%d: %s",
                self.host,
                self.port,
                e,
            )
            return None
        log_machine.info(
            "create rmachine68k with cpu_type=%s ram_size=%d hiram=%d@0x%08x",
            cpu_name,
            ram_size_kib,
            hiram_size_kib,
            hiram_base,
        )
        if not hiram_size_kib:
            # only pass the himem arguments when a hi RAM block is requested
            return rmachine68k.create_machine(client, cpu_name, ram_size_kib)
        return rmachine68k.create_machine(
            client,
            cpu_name,
            ram_size_kib,
            himem_size_kib=hiram_size_kib,
            himem_base=hiram_base,
        )
