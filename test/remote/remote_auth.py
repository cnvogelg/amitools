"""the shared-secret token helper (remote/auth.py)."""

import pytest

from amitools.vamos.remote import auth


def remote_auth_read_token_file_test(tmp_path):
    p = tmp_path / "tok"
    p.write_text("s3cret\n")
    assert auth.read_token_file(str(p)) == "s3cret"
    # internal spaces are kept, surrounding whitespace is stripped
    p.write_text("  a b c  \n")
    assert auth.read_token_file(str(p)) == "a b c"


def remote_auth_read_token_file_missing_test(tmp_path):
    with pytest.raises(OSError):
        auth.read_token_file(str(tmp_path / "nope"))


def remote_auth_resolve_precedence_test(tmp_path):
    f = tmp_path / "tok"
    f.write_text("from-file\n")
    # CLI token wins over everything
    assert auth.resolve_token("cli", None, "cfg", "", "env") == "cli"
    # CLI file next
    assert auth.resolve_token(None, str(f), "cfg", "", "env") == "from-file"
    # then env
    assert auth.resolve_token(None, None, "cfg", "", "env") == "env"
    # then the config token
    assert auth.resolve_token(None, None, "cfg", "", None) == "cfg"
    # then the config file
    assert auth.resolve_token(None, None, "", str(f), None) == "from-file"
    # nothing configured -> disabled
    assert auth.resolve_token(None, None, "", "", None) == ""


def remote_auth_resolve_mutually_exclusive_test():
    with pytest.raises(ValueError):
        auth.resolve_token("cli", "/tmp/x", "", "", None)
    with pytest.raises(ValueError):
        auth.resolve_token(None, None, "cfg", "/tmp/x", None)


def remote_auth_token_matches_test():
    assert auth.token_matches("abc", "abc") is True
    assert auth.token_matches("abc", "abd") is False
    assert auth.token_matches("abc", "") is False
    assert auth.token_matches("", "abc") is False
    assert auth.token_matches("", "") is False
    assert auth.token_matches("abc", None) is False
