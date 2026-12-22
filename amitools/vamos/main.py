import cProfile
import io
import pstats

from .cfg import VamosMainParser
from .log import log_main, log_setup, log_help
from .runtime import (
    RET_CODE_CONFIG_ERROR,
    VamosRuntime,
    wire_handler_transports,
)
from .mode import ModeSetup

__all__ = [
    "RET_CODE_CONFIG_ERROR",
    "VamosRuntime",
    "main",
    "main_profile",
    "wire_handler_transports",
]


def main(
    cfg_files=None,
    args=None,
    cfg_dict=None,
    profile=False,
    mode=None,
    single_return_code=True,
):
    """vamos main entry point.

    setup a vamos session and run it.
    return the error code of the executed Amiga process.

    cfg_files(opt): list/tuple of config files. first found will be read
    args(opt): None=read sys.argv, []=no args, list/tuple=args
    cfg_dict(opt): pass options directly as a dictionary

    mode: give the vamos run mode or auto select by config
    single_return_code: if true then return only one int error code otherwise
    None or list

    if an internal error occurred then return: None
    otherwise and array with exit codes for each added task
    """
    error_code = RET_CODE_CONFIG_ERROR if single_return_code else None

    # --- parse config ---
    mp = VamosMainParser()
    if not mp.parse(cfg_files, args, cfg_dict):
        return error_code

    # --- init logging ---
    log_cfg = mp.get_log_dict().logging
    if not log_setup(log_cfg):
        log_help()
        return error_code

    # build and run one session on a fresh runtime
    runtime = VamosRuntime(mp)
    try:
        if not runtime.setup():
            return error_code

        # select mode via ModeSetup
        if mode is None:
            mode = ModeSetup.select(runtime.proc_cfg.command)

        # run mode
        if mode is None:
            exit_code = error_code
        else:
            exit_code = mode.run(runtime.mode_ctx)
            if single_return_code:
                exit_code = exit_code[0]
    except BaseException as exc:
        runtime.note_execution_error(exc)
        raise
    finally:
        runtime.teardown()

    # exit
    log_main.info("vamos is exiting: code=%r", exit_code)
    return exit_code


def main_profile(
    cfg_files=None, args=None, cfg_dict=None, profile_file=None, dump_profile=True
):
    """Run vamos main with profiling enabled.

    Either dump profile after run or write a profile file.
    """
    # profile run
    cpr = cProfile.Profile()
    cpr.enable()
    ret_code = main(cfg_files, args, cfg_dict)
    cpr.disable()
    # write file
    if profile_file is not None:
        cpr.dump_stats(profile_file)
    # show profile?
    if dump_profile:
        sio = io.StringIO()
        sortby = "cumulative"
        ps = pstats.Stats(cpr, stream=sio).sort_stats(sortby)
        ps.strip_dirs()
        ps.print_stats()
        txt = sio.getvalue()
        lines = txt.split("\n")
        for i in range(min(25, len(lines))):
            print((lines[i]))
    return ret_code
