"""``[server]`` config section and the ``vamosd`` parser.

``ServerParser`` holds the ``[server]`` section (read from ``.vamosrc`` and the
command line).  ``VamosServerParser`` is the standalone ``vamosd`` top-level
parser: it builds on :class:`~amitools.vamos.cfg.VamosRuntimeParser`, so a
server takes the full machine/runtime configuration (minus the ``vamos``
run-mode options) and adds the server section on top.

The server's ``-H``/``--host`` and ``-p``/``--port`` reuse the short options
the runtime parsers already use for ``--hw-access`` and ``--path``.  The server
section is added last with ``conflict_handler="resolve"`` so the server's short
options win and the runtime options keep their long form (``--hw-access``,
``--path``).
"""

from ..cfgcore import Argument, Parser, Value
from .runtime import VamosRuntimeParser


class ServerParser(Parser):
    def __init__(self, ini_prefix=None):
        def_cfg = {
            "server": {
                "host": "127.0.0.1",
                "port": 6800,
                "unix": "",
                "backlog": 8,
                "session": Value(str, "shell", enum=("shell", "proc")),
                "allow_shell": True,
                "allow_proc": True,
                "raw_fallback": True,
                "detect_timeout_ms": 500,
                "one_shot": False,
                "idle_timeout": 0,
                "max_clients": 0,
                "max_frame": 65536,
                "auth_token": "",
                "auth_token_file": "",
                "tls_cert": "",
                "tls_key": "",
                "tls_ca": "",
            }
        }
        arg_cfg = {
            "server": {
                "host": Argument(
                    "-H",
                    "--host",
                    action="store",
                    help="bind address (default 127.0.0.1; env VAMOS_HOST)",
                ),
                "port": Argument(
                    "-p",
                    "--port",
                    action="store",
                    type=int,
                    help="bind port (default 6800; env VAMOS_PORT)",
                ),
                "unix": Argument(
                    "--unix",
                    action="store",
                    help="bind a unix socket path instead of TCP",
                ),
                "backlog": Argument(
                    "--backlog", action="store", type=int, help="listen backlog"
                ),
                "session": Argument(
                    "--session",
                    action="store",
                    help="session for raw connections: shell or proc",
                ),
                "allow_shell": Argument(
                    "--no-shell",
                    action="store_false",
                    help="refuse shell sessions",
                ),
                "allow_proc": Argument(
                    "--no-proc",
                    action="store_false",
                    help="refuse proc sessions",
                ),
                "raw_fallback": Argument(
                    "--no-raw-fallback",
                    action="store_false",
                    help="refuse non-framed (raw) connections",
                ),
                "detect_timeout_ms": Argument(
                    "--detect-timeout",
                    action="store",
                    type=int,
                    help="MAGIC peek timeout in ms; no MAGIC in time -> raw",
                ),
                "one_shot": Argument(
                    "--one-shot",
                    action="store_true",
                    help="exit after the first session",
                ),
                "idle_timeout": Argument(
                    "--idle-timeout",
                    action="store",
                    type=int,
                    help="keepalive idle timeout in seconds (0 = off)",
                ),
                "max_clients": Argument(
                    "--max-clients",
                    action="store",
                    type=int,
                    help="maximum concurrent sessions (0 = unlimited)",
                ),
                "max_frame": Argument(
                    "--max-frame",
                    action="store",
                    type=int,
                    help="maximum frame payload size",
                ),
                "auth_token": Argument(
                    "--auth-token",
                    action="store",
                    help="shared-secret token a client must present (env VAMOS_TOKEN)",
                ),
                "auth_token_file": Argument(
                    "--auth-token-file",
                    action="store",
                    help="read the auth token from a file instead",
                ),
                "tls_cert": Argument(
                    "--tls-cert",
                    action="store",
                    help="TLS certificate chain (PEM); needs --tls-key",
                ),
                "tls_key": Argument(
                    "--tls-key",
                    action="store",
                    help="TLS private key (PEM); needs --tls-cert",
                ),
                "tls_ca": Argument(
                    "--tls-ca",
                    action="store",
                    help="require a client cert signed by this CA (mTLS)",
                ),
            }
        }
        ini_trafo = {
            "server": {
                "host": ["server", "host"],
                "port": ["server", "port"],
                "unix": ["server", "unix"],
                "backlog": ["server", "backlog"],
                "session": ["server", "session"],
                "allow_shell": ["server", "allow_shell"],
                "allow_proc": ["server", "allow_proc"],
                "raw_fallback": ["server", "raw_fallback"],
                "detect_timeout_ms": ["server", "detect_timeout_ms"],
                "one_shot": ["server", "one_shot"],
                "idle_timeout": ["server", "idle_timeout"],
                "max_clients": ["server", "max_clients"],
                "max_frame": ["server", "max_frame"],
                "auth_token": ["server", "auth_token"],
                "auth_token_file": ["server", "auth_token_file"],
                "tls_cert": ["server", "tls_cert"],
                "tls_key": ["server", "tls_key"],
                "tls_ca": ["server", "tls_ca"],
            }
        }
        Parser.__init__(
            self,
            "server",
            def_cfg,
            arg_cfg,
            "server",
            "vamos server options",
            ini_trafo,
            ini_prefix,
        )


class VamosServerParser(VamosRuntimeParser):
    """the standalone ``vamosd`` parser: the runtime + ``[server]``."""

    def __init__(self, debug=None):
        # resolve: the server's -H/-p win over the runtime --hw-access/--path
        VamosRuntimeParser.__init__(
            self, debug, mode_args=False, conflict_handler="resolve"
        )
        # the server section is added last so its short options take effect
        self.server = ServerParser()
        self.add_parser(self.server)

    def get_server_dict(self):
        return self.server.get_cfg_dict()
