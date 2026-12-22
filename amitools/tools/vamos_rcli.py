#!/usr/bin/env python3
#
# vamos-rcli [options] [command line]
#
# connect to a running vamos remote-console server
#
# written by Christian Vogelgsang (chris@vogelgsang.org)

import os
import sys
from amitools.vamos.remote.client.main import main as client_main


def main(args=None):
    cfg_files = (
        # first look in current dir
        os.path.join(os.getcwd(), ".vamosrc"),
        # then in home dir
        os.path.expanduser("~/.vamosrc"),
    )
    return client_main(cfg_files, args=args)


if __name__ == "__main__":
    sys.exit(main())
