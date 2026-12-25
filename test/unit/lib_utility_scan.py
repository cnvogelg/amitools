"""utility.library scan guard (UTILITY.md step 3).

Reports the implemented/missing split for ``utility.library`` after the topic
mixin refactor and the Stage 2 implementation. It guards the structural
contract: every fd function has a method that matches its fd signature, and
the Stage 2 set of implemented functions must not shrink.
"""

from amitools.fd import read_lib_fd
from amitools.vamos.lib.utility_library import UtilityLibrary
from amitools.vamos.libcore.impl import LibImplScanner

# Stage 2: every public LVO is implemented (27 Stage 1 + 16 Stage 2).
# This set must never shrink.
STAGE2_VALID = 43


def _scan():
    fd = read_lib_fd("utility.library")
    return fd, LibImplScanner().scan("utility.library", UtilityLibrary(), fd)


def lib_utility_scan_report_test():
    _fd, scan = _scan()
    print(
        "utility.library: %d valid, %d missing, %d invalid, %d error"
        % (
            scan.get_num_valid_funcs(),
            scan.get_num_missing_funcs(),
            scan.get_num_invalid_funcs(),
            scan.get_num_error_funcs(),
        )
    )
    # a method that does not match its fd entry is a real bug
    assert scan.get_num_invalid_funcs() == 0
    assert scan.get_num_error_funcs() == 0
    # every public LVO is implemented now
    assert scan.get_num_missing_funcs() == 0
    # the implemented set must not shrink
    assert scan.get_num_valid_funcs() >= STAGE2_VALID
