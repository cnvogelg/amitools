"""``[client]`` config section and the ``vamos-rcli`` parser.

``ClientParser`` holds the ``[client]`` section (read from ``.vamosrc`` and the
command line).  ``VamosClientParser`` is the standalone ``vamos-rcli`` top-level
parser: it reuses the shared :class:`~amitools.vamos.cfg.LogParser` and adds the
client section, a ``--ping-interval`` keepalive option and the positional
command line used by ``--proc``.

Like the server it is a standalone tool parser: the client needs no machine
configuration (it never builds a runtime), so it only has the logging and
client sections plus its own command line.
"""

from ..cfgcore import Argument, MainParser, Parser
from .log import LogParser


class ClientParser(Parser):
    def __init__(self, ini_prefix=None):
        def_cfg = {
            "client": {
                "host": "127.0.0.1",
                "port": 6800,
                "unix": "",
                "proc": False,
                "auth_token": "",
                "auth_token_file": "",
                "tls": False,
                "tls_ca": "",
                "tls_verify": True,
                "tls_server_name": "",
                "tls_cert": "",
                "tls_key": "",
            }
        }
        arg_cfg = {
            "client": {
                "host": Argument(
                    "-H",
                    "--host",
                    action="store",
                    help="server host (default 127.0.0.1; env VAMOS_HOST)",
                ),
                "port": Argument(
                    "-p",
                    "--port",
                    action="store",
                    type=int,
                    help="server port (default 6800; env VAMOS_PORT)",
                ),
                "unix": Argument(
                    "--unix",
                    action="store",
                    help="connect to a unix socket path instead of TCP",
                ),
                "proc": Argument(
                    "--proc",
                    action="store_true",
                    help="run one command (raw passthrough) instead of a shell",
                ),
                "auth_token": Argument(
                    "--auth-token",
                    action="store",
                    help="token to present to the server (env VAMOS_TOKEN)",
                ),
                "auth_token_file": Argument(
                    "--auth-token-file",
                    action="store",
                    help="read the auth token from a file instead",
                ),
                "tls": Argument(
                    "--tls",
                    action="store_true",
                    help="connect with TLS",
                ),
                "tls_ca": Argument(
                    "--tls-ca",
                    action="store",
                    help="CA certificate to verify the server (PEM)",
                ),
                "tls_verify": Argument(
                    "--tls-no-verify",
                    action="store_false",
                    help="do not verify the server certificate or hostname",
                ),
                "tls_server_name": Argument(
                    "--tls-server-name",
                    action="store",
                    help="hostname to verify against (default: the host)",
                ),
                "tls_cert": Argument(
                    "--tls-cert",
                    action="store",
                    help="client certificate for mTLS (PEM); needs --tls-key",
                ),
                "tls_key": Argument(
                    "--tls-key",
                    action="store",
                    help="client private key for mTLS (PEM); needs --tls-cert",
                ),
            }
        }
        ini_trafo = {
            "client": {
                "host": ["client", "host"],
                "port": ["client", "port"],
                "unix": ["client", "unix"],
                "proc": ["client", "proc"],
                "auth_token": ["client", "auth_token"],
                "auth_token_file": ["client", "auth_token_file"],
                "tls": ["client", "tls"],
                "tls_ca": ["client", "tls_ca"],
                "tls_verify": ["client", "tls_verify"],
                "tls_server_name": ["client", "tls_server_name"],
                "tls_cert": ["client", "tls_cert"],
                "tls_key": ["client", "tls_key"],
            }
        }
        Parser.__init__(
            self,
            "client",
            def_cfg,
            arg_cfg,
            "client",
            "vamos client options",
            ini_trafo,
            ini_prefix,
        )


class VamosClientParser(MainParser):
    """the standalone ``vamos-rcli`` parser: logging + ``[client]``."""

    def __init__(self, debug=None):
        MainParser.__init__(self, debug)
        # logging
        self.log = LogParser("vamos")
        self.add_parser(self.log)
        # client
        self.client = ClientParser()
        self.add_parser(self.client)
        # the command line for --proc (Amiga paths only)
        self.get_arg_parser().add_argument(
            "args",
            nargs="*",
            help="command line for --proc (Amiga paths only)",
        )
        self.get_arg_parser().add_argument(
            "--ping-interval",
            action="store",
            type=float,
            default=None,
            help="keepalive PING interval in seconds (default: off)",
        )

    def get_log_dict(self):
        return self.log.get_cfg_dict()

    def get_client_dict(self):
        return self.client.get_cfg_dict()
