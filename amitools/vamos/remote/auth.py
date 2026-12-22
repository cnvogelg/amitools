"""shared-secret token handling for the remote server and client.

A ``vamosd`` can require a token before it serves a session: the client sends
it in an ``AUTH`` frame during the handshake and the server compares it in
constant time.  The token is a bearer secret, so it can also be read from a
file (keeping it out of ``ps`` and the shell history) or taken from the
``VAMOS_TOKEN`` environment variable.
"""

import hmac

# the environment variable that supplies the token when it is not given on the
# command line (matching VAMOS_HOST/VAMOS_PORT)
TOKEN_ENV = "VAMOS_TOKEN"


def read_token_file(path):
    """read a token from ``path``, stripping surrounding whitespace.

    A single trailing newline (as written by ``echo``/``printf``) is dropped;
    internal spaces are kept.  Raises :class:`OSError` if the file cannot be
    read.
    """
    with open(path, "r", encoding="utf-8") as fh:
        return fh.read().strip()


def resolve_token(
    cli_token=None,
    cli_file=None,
    cfg_token="",
    cfg_file="",
    env=None,
):
    """resolve the effective token, or ``""`` when auth is disabled.

    The precedence is command line, then the ``VAMOS_TOKEN`` environment
    variable, then the ``[server]``/``[client]`` configuration.  A token and a
    token file at the *same* level are mutually exclusive and raise
    :class:`ValueError`; a configured token file that cannot be read raises
    :class:`OSError`.
    """
    if cli_token and cli_file:
        raise ValueError("--auth-token and --auth-token-file are mutually exclusive")
    if cfg_token and cfg_file:
        raise ValueError("auth_token and auth_token_file are mutually exclusive")
    if cli_token:
        return cli_token
    if cli_file:
        return read_token_file(cli_file)
    if env:
        return env
    if cfg_token:
        return cfg_token
    if cfg_file:
        return read_token_file(cfg_file)
    return ""


def token_matches(expected, given):
    """constant-time comparison of the expected and presented token.

    ``False`` when either side is empty, so a server with no token configured
    never matches (the caller only calls this when it requires a token).
    """
    if not expected or given is None:
        return False
    return hmac.compare_digest(expected.encode("utf-8"), given.encode("utf-8"))
