from amitools.vamos.libnative import InitRes, InitStruct, MakeFuncs, MakeLib
from amitools.vamos.log import log_exec
from amitools.vamos.machine.regs import REG_A0, REG_A1, REG_A2, REG_D0, REG_D1


class ModuleMixin:
    """exec.library module-creation LVOs (fd banner: module creation)."""

    def InitCode(self, ctx, startClass, version):
        # ROM module initialisation: no ROM modules in vamos
        log_exec.info(
            "InitCode(startClass=%d, version=%d) -> 0: no ROM modules",
            startClass,
            version,
        )
        return 0

    def MakeFunctions(self, ctx):
        target = ctx.cpu.r_reg(REG_A0)
        func_array = ctx.cpu.r_reg(REG_A1)
        func_disp = ctx.cpu.r_reg(REG_A2)
        log_exec.info(
            "MakeFunctions: target=%08x, func_array=%08x, func_disp=%08x",
            target,
            func_array,
            func_disp,
        )
        mf = MakeFuncs(ctx.mem)
        return mf.make_functions(target, func_array, func_disp)

    def InitStruct(self, ctx):
        init_tab = ctx.cpu.r_reg(REG_A1)
        memory = ctx.cpu.r_reg(REG_A2)
        size = ctx.cpu.r_reg(REG_D0)
        log_exec.info(
            "InitStruct: init_tab=%08x, memory=%08x, size=%08x", init_tab, memory, size
        )
        i = InitStruct(ctx.mem)
        i.init_struct(init_tab, memory, size)

    def MakeLibrary(self, ctx):
        vectors = ctx.cpu.r_reg(REG_A0)
        struct = ctx.cpu.r_reg(REG_A1)
        init = ctx.cpu.r_reg(REG_A2)
        dsize = ctx.cpu.r_reg(REG_D0)
        seglist = ctx.cpu.r_reg(REG_D1)
        ml = MakeLib(ctx.machine.get_mem(), ctx.alloc, ctx.runner)
        lib_base, mobj = ml.make_library(vectors, struct, init, dsize, seglist)
        log_exec.info(
            "MakeLibrary: vectors=%08x, struct=%08x, init=%08x, "
            "dsize=%08x seglist=%08x -> lib_base=%08x, mobj=%s",
            vectors,
            struct,
            init,
            dsize,
            seglist,
            lib_base,
            mobj,
        )
        return lib_base

    def InitResident(self, ctx):
        resident = ctx.cpu.r_reg(REG_A1)
        seglist = ctx.cpu.r_reg(REG_D1)
        ir = InitRes(ctx.machine.get_mem(), ctx.alloc, ctx.runner)
        base, mobj = ir.init_resident(resident, seglist)
        log_exec.info(
            "InitResident: res=%08x, seglist=%08x -> base=%08x, mobj=%s",
            resident,
            seglist,
            base,
            mobj,
        )
        return base

    def FindResident(self, ctx):
        name_ptr = ctx.cpu.r_reg(REG_A1)
        name = ctx.mem.r_cstr(name_ptr)
        log_exec.info("FindResident: '%s'" % (name))
        return 0
