#!/usr/bin/env python3
#
# vamosd [options]
#
# run the vamos remote-console server
#
# written by Christian Vogelgsang (chris@vogelgsang.org)

import os
import sys
from amitools.vamos.remote.server.main import main as server_main


def main(args=None):
    cfg_files = (
        # first look in current dir
        os.path.join(os.getcwd(), ".vamosrc"),
        # then in home dir
        os.path.expanduser("~/.vamosrc"),
    )
    return server_main(cfg_files, args=args)


if __name__ == "__main__":
    sys.exit(main())
