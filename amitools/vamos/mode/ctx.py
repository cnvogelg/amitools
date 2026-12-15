class ModeContext:
    """context shared with all modes"""

    def __init__(
        self,
        proc_cfg,
        exec_ctx,
        dos_ctx,
        scheduler,
        def_runtime,
        proc_args,
        console_instance=None,
    ):
        self.proc_cfg = proc_cfg
        self.exec_ctx = exec_ctx
        self.dos_ctx = dos_ctx
        self.scheduler = scheduler
        self.def_runtime = def_runtime
        self.proc_args = proc_args
        # the console instance the mode's process talks to (None = host default)
        self.console_instance = console_instance
