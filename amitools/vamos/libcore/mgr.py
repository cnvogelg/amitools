import datetime
import logging
from amitools.vamos.log import log_lib, log_libmgr
from amitools.vamos.libcore import (
    LibCreator,
    LibInfo,
    LibCtx,
    LibRegistry,
    LibProfiler,
)
from amitools.vamos.libtypes import ExecLibrary


class VLibManager(object):
    """handle a set of vlib instances"""

    def __init__(
        self,
        machine,
        alloc,
        runner,
        main_profiler=None,
        prof_names=None,
        prof_calls=False,
    ):
        self.machine = machine
        self.runner = runner
        self.mem = machine.get_mem()
        self.alloc = alloc
        self.lib_reg = LibRegistry()
        self.ctx_map = {}
        self.lib_profiler = LibProfiler(prof_names, prof_calls)
        if main_profiler:
            main_profiler.add_profiler(self.lib_profiler)
        # strict-LVO audit (off by default; see HANDLER.md step 23h)
        self.strict_lvo = False
        # tools
        self._setup_creator()
        # state
        self.exec_lib = None
        self.addr_vlib = {}
        self.name_vlib = {}
        self.ctx_extra_attr = {}
        # optional callback ``fn(name, ctx)`` run for every context built
        self.ctx_setup = None

    def _setup_creator(self):
        # tools
        log_missing = None
        log_valid = None
        if log_lib.isEnabledFor(logging.WARNING):
            log_missing = log_lib
        if log_lib.isEnabledFor(logging.INFO):
            log_valid = log_lib
        self.creator = LibCreator(
            self.alloc,
            self.machine.get_traps(),
            log_missing=log_missing,
            log_valid=log_valid,
            lib_profiler=self.lib_profiler,
            strict_missing=self.strict_lvo,
        )

    def set_strict_lvo(self, flag):
        """enable/disable the strict-LVO audit (must be set before libs open)"""
        self.strict_lvo = bool(flag)
        self._setup_creator()

    def set_ctx_extra_attr(self, key, val):
        """set extra attributes automatically added to each context"""
        self.ctx_extra_attr[key] = val

    def set_ctx_setup(self, ctx_setup):
        """register a callback ``fn(name, ctx)`` run for each context built.

        The callback adds caller-specific entries to a context (e.g. the shared
        console configuration or the host display) and receives the context's
        name (the library it is registered for) plus the context itself. It runs
        after the global ``ctx_extra_attr`` are applied, so it may override
        them. A context shared by several libraries (e.g. the exec/dos context)
        is reported once per name, so the callback should be idempotent.
        ``None`` removes the callback.
        """
        self.ctx_setup = ctx_setup

    def _setup_ctx(self, name, ctx):
        for key, val in self.ctx_extra_attr.items():
            setattr(ctx, key, val)
        if self.ctx_setup is not None:
            self.ctx_setup(name, ctx)

    def add_impl_cls(self, name, impl_cls):
        # a loaded vlib keeps the impl it was made with, so registering one
        # now would only take effect after an expunge: an embedder that adds
        # its own impl too late would silently get the stock one instead
        if name in self.name_vlib:
            raise RuntimeError(
                "can't register an impl for '%s': it is already loaded" % name
            )
        self.lib_reg.add_lib_impl(name, impl_cls)

    def remove_impl_cls(self, name):
        """drop a registered impl so the lib is no longer available

        Like :meth:`add_impl_cls` this only affects libs that have not been
        loaded yet: a vlib already made keeps its impl until expunged.
        """
        if name in self.name_vlib:
            raise RuntimeError(
                "can't remove an impl for '%s': it is already loaded" % name
            )
        self.lib_reg.remove_lib_impl(name)

    def add_ctx(self, name, ctx):
        self.ctx_map[name] = ctx
        self._setup_ctx(name, ctx)

    def bootstrap_exec(self, exec_info=None, version=0, revision=0):
        """setup exec library"""
        if exec_info is None:
            date = datetime.date(day=7, month=7, year=2007)
            exec_info = LibInfo("exec.library", version, revision, date)
        # make sure its an exec info
        assert exec_info.get_name() == "exec.library"
        # create vlib
        vlib = self._create_vlib(exec_info, False)
        assert vlib
        assert vlib.impl
        # setup exec_lib
        lib_base = vlib.get_library().get_addr()
        self.exec_lib = ExecLibrary(self.mem, lib_base)
        # store lib base
        self.machine.set_zero_mem(0, lib_base)
        # with exec_lib in place we can add exec's vlib
        self._add_vlib(vlib)
        # inc exec's open cnt so lib gets never expunged
        self.exec_lib.lib_node.inc_open_cnt()
        return vlib

    def get_vlib_by_addr(self, addr):
        """return associated vlib for a base lib address"""
        if addr in self.addr_vlib:
            return self.addr_vlib[addr]

    def get_vlib_by_name(self, name):
        """return associated vlib for a name"""
        if name in self.name_vlib:
            return self.name_vlib[name]

    def get_profiler(self):
        return self.lib_profiler

    def shutdown(self):
        """cleanup libs

        try to expunge all libs and report still open ones
        """
        log_libmgr.info("[vamos] +shutdown")
        # dec exec's open cnt
        self.exec_lib.lib_node.dec_open_cnt()
        # now expunge all libs
        left_libs = self.expunge_libs()
        left_devs = self.expunge_devs()
        log_libmgr.info(
            "[vamos] +shutdown: left libs=%d, devs=%d", left_libs, left_devs
        )
        return left_libs + left_devs

    def expunge_libs(self):
        """expunge all unused vlibs

        return number of libs _not_ expunged
        """
        return self._expunge_list(self.exec_lib.lib_list)

    def expunge_devs(self):
        """expunge all unused vlibs

        return number of libs _not_ expunged
        """
        return self._expunge_list(self.exec_lib.device_list)

    def _expunge_list(self, node_list):
        left_libs = 0
        for node in node_list:
            lib_base = node.get_addr()
            # is it a vlib?
            if lib_base in self.addr_vlib:
                vlib = self.addr_vlib[lib_base]
                if not self.expunge_lib(vlib):
                    lib = vlib.get_library()
                    log_libmgr.warning(
                        "can't expunge: '%s' with open count %d",
                        lib.name,
                        lib.open_cnt.val,
                    )
                    left_libs += 1
        return left_libs

    def expunge_lib(self, vlib):
        """expunge a vlib"""
        lib = vlib.get_library()
        # still open?
        if lib.open_cnt.val > 0:
            return False
        # vlib?
        self._rem_vlib(vlib)
        return True

    def make_lib_name(self, name, version=0, revision=0, fake=False, lib_cfg=None):
        date = datetime.date(day=7, month=7, year=2007)
        info = LibInfo(name, version, revision, date)
        return self.make_lib(info, fake, lib_cfg)

    def make_lib(self, lib_info, fake=False, lib_cfg=None):
        vlib = self._create_vlib(lib_info, fake, lib_cfg)
        if vlib:
            self._add_vlib(vlib)
        return vlib

    def open_lib_name(self, name, version=0, revision=0, fake=False, lib_cfg=None):
        vlib = self.get_vlib_by_name(name)
        if not vlib:
            vlib = self.make_lib_name(name, version, revision, fake, lib_cfg)
        if vlib:
            vlib.open()
        return vlib

    def open_lib(self, lib_info, fake=False, lib_cfg=None):
        vlib = self.get_vlib_by_name(lib_info.name)
        if not vlib:
            vlib = self.make_lib(lib_info, fake, lib_cfg)
        if vlib:
            vlib.open()
        return vlib

    def close_lib(self, vlib):
        vlib.close()
        return self.expunge_lib(vlib)

    def _create_vlib(self, lib_info, fake, lib_cfg=None):
        # get lib ctx
        name = lib_info.get_name()
        ctx = self.ctx_map.get(name, None)
        # create new context?
        if not ctx:
            ctx = LibCtx(self.machine, self.runner, self.alloc)
            self.ctx_map[name] = ctx
            self._setup_ctx(name, ctx)
        # get impl
        if fake:
            impl = None
        else:
            name = lib_info.get_name()
            impl_cls = self.lib_reg.get_lib_impl(name)
            if impl_cls:
                impl = impl_cls()
                # adjust version?
                if lib_info.version == 0:
                    lib_info.version = impl.get_version()
            else:
                return None
        # create lib
        vlib = self.creator.create_lib(lib_info, ctx, impl, lib_cfg)
        # store vlib in context
        ctx.vlib = vlib
        return vlib

    def _add_vlib(self, vlib):
        addr = vlib.get_addr()
        name = vlib.get_name()
        # store internally
        self.addr_vlib[addr] = vlib
        self.name_vlib[name] = vlib
        # add lib to exec lib list
        lib = vlib.get_library()
        if vlib.is_device():
            self.exec_lib.device_list.enqueue(lib.node)
        else:
            self.exec_lib.lib_list.enqueue(lib.node)

    def _rem_vlib(self, vlib):
        addr = vlib.get_addr()
        name = vlib.get_name()
        # remove internally
        del self.addr_vlib[addr]
        del self.name_vlib[name]
        # remove from exec lib list
        lib = vlib.get_library()
        lib.node.remove()
        # free vlib
        vlib.free()
