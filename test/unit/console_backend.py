"""Tests for the host backend classes (``console/backend.py``).

The deterministic mapping is pinned by the golden vectors in
``esc_amiga_to_host.py``; here we check the terminfo-backed ``TerminfoBackend``
(with an injected fake database, so the test does not depend on the runner's
terminfo), the ``DumbBackend`` fallback and the ``get_host_backend`` selection.
"""

import os

import pytest

from amitools.vamos.console.backend import (
    AnsiBackend,
    BackendError,
    DumbBackend,
    TerminfoBackend,
    TerminfoError,
    get_host_backend,
)


class _FakeTerminfo:
    """a scripted terminfo database: ``name -> bytes`` or ``name -> callable``"""

    def __init__(self, strings):
        self._strings = strings

    def tigetstr(self, name):
        value = self._strings.get(name)
        return value if isinstance(value, bytes) else None

    def tparm(self, name, *args):
        value = self._strings.get(name)
        if callable(value):
            return value(*args)
        return value if isinstance(value, bytes) else None


def console_backend_terminfo_uses_database_test():
    ti = _FakeTerminfo(
        {
            "cuu": lambda n: b"<up%d>" % n,
            "cup": lambda r, c: b"<at%d,%d>" % (r, c),
            "civis": b"<hide>",
            "cnorm": b"<show>",
            "clear": b"<clear>",
            "smam": b"<wrapon>",
            "el": b"<eol>",
        }
    )
    backend = TerminfoBackend(ti=ti)
    assert backend.cursor_up(3) == b"<up3>"
    assert backend.cup(5, 10) == b"<at5,10>"
    assert backend.cursor_visible(False) == b"<hide>"
    assert backend.cursor_visible(True) == b"<show>"
    assert backend.clear() == b"<clear>"
    assert backend.autowrap(True) == b"<wrapon>"
    assert backend.erase_line(0) == b"<eol>"
    # a capability the database lacks falls back to deterministic ANSI
    assert backend.cursor_down(1) == b"\x1b[1B"
    assert backend.erase_line(2) == b"\x1b[2K"
    # an SGR attribute without a terminfo capability falls back to ANSI
    assert backend.sgr_attr(1) == b"\x1b[1m"


def console_backend_ansi_colours_test():
    backend = AnsiBackend()
    # foreground: 0-7 normal, 8-15 bright, 16-255 256-colour, None default
    assert backend.set_foreground(0) == b"\x1b[30m"
    assert backend.set_foreground(7) == b"\x1b[37m"
    assert backend.set_foreground(15) == b"\x1b[97m"
    assert backend.set_foreground(200) == b"\x1b[38;5;200m"
    assert backend.set_foreground(None) == b"\x1b[39m"
    assert backend.set_background(0) == b"\x1b[40m"
    assert backend.set_background(9) == b"\x1b[101m"
    assert backend.set_background(200) == b"\x1b[48;5;200m"
    assert backend.set_background(None) == b"\x1b[49m"
    assert backend.sgr_attr(1) == b"\x1b[1m"
    assert backend.sgr_attr(0) == b"\x1b[0m"


def console_backend_terminfo_sgr_test():
    ti = _FakeTerminfo(
        {
            "bold": b"<bold>",
            "sgr0": b"<reset>",
            "setaf": lambda n: b"<fg%d>" % n,
            "setab": lambda n: b"<bg%d>" % n,
        }
    )
    backend = TerminfoBackend(ti=ti)
    assert backend.sgr_attr(1) == b"<bold>"
    assert backend.sgr_attr(0) == b"<reset>"
    # 22 has no terminfo form -> ANSI fallback
    assert backend.sgr_attr(22) == b"\x1b[22m"
    # base colours use setaf/setab, bright colours the ANSI form
    assert backend.set_foreground(3) == b"<fg3>"
    assert backend.set_background(5) == b"<bg5>"
    assert backend.set_foreground(15) == b"\x1b[97m"
    assert backend.set_foreground(None) == b"\x1b[39m"


def console_backend_terminfo_repeats_one_form_test():
    # no count form, only the one-step capability: repeat it n times
    ti = _FakeTerminfo({"cuu1": b"<u>", "cuf1": b"<f>"})
    backend = TerminfoBackend(ti=ti)
    assert backend.cursor_up(1) == b"<u>"
    assert backend.cursor_up(3) == b"<u><u><u>"
    assert backend.cursor_forward(2) == b"<f><f>"


def console_backend_terminfo_falls_back_to_ansi_test():
    # an empty database behaves exactly like AnsiBackend
    ti = _FakeTerminfo({})
    backend = TerminfoBackend(ti=ti)
    ansi = AnsiBackend()
    assert backend.cursor_up(2) == ansi.cursor_up(2)
    assert backend.clear() == ansi.clear()
    assert backend.cursor_visible(True) == ansi.cursor_visible(True)


def console_backend_dumb_drops_capabilities_test():
    backend = DumbBackend()
    # cursor addressing / erasing / colour are dropped
    assert backend.cursor_up(2) == b""
    assert backend.cup(3, 4) == b""
    assert backend.clear() == b""
    assert backend.erase_display(0) == b""
    assert backend.sgr_attr(1) == b""
    assert backend.set_foreground(4) == b""
    assert backend.set_background(4) == b""
    assert backend.cursor_visible(False) == b""
    assert backend.autowrap(False) == b""
    assert backend.set_tab() == b""
    # line advancing still works
    assert backend.index() == b"\n"
    assert backend.nel() == b"\n"


def console_backend_get_host_backend_dumb_test():
    # a dumb or unknown terminal uses the deterministic ANSI backend
    assert isinstance(get_host_backend("dumb"), AnsiBackend)
    assert isinstance(get_host_backend(""), AnsiBackend)


def console_backend_get_host_backend_terminfo_error_test(monkeypatch):
    # when terminfo cannot be set up the backend falls back to deterministic ANSI.
    # (curses keeps its global state once set up, so an unknown TERM is not a
    # reliable way to trigger this; force the error instead.)
    import amitools.vamos.console.backend as backend_mod

    def boom(term=None):
        raise TerminfoError("no terminfo")

    monkeypatch.setattr(backend_mod, "_Terminfo", boom)
    backend = get_host_backend("xterm-256color")
    assert isinstance(backend, AnsiBackend)
    assert not isinstance(backend, TerminfoBackend)


def console_backend_get_host_backend_unknown_term_test():
    pytest.importorskip("curses")
    # an unknown TERM must never crash: whatever the platform does, the result
    # is usable (it either falls back to ANSI or keeps the current entry)
    backend = get_host_backend("no-such-term-xyzzy")
    assert isinstance(backend.cursor_up(1), bytes)
    assert isinstance(backend.clear(), bytes)


def console_backend_terminfo_real_test():
    pytest.importorskip("curses")
    term = os.environ.get("TERM") or "xterm"
    try:
        backend = TerminfoBackend(term)
    except TerminfoError:
        pytest.skip("no usable terminfo for %s" % term)
    # whatever the database holds, the calls must return bytes
    assert isinstance(backend.cursor_up(1), bytes)
    assert isinstance(backend.clear(), bytes)


def console_backend_forced_test():
    # the explicit backends do not probe: ansi and dumb are always available
    assert isinstance(get_host_backend(backend="ansi"), AnsiBackend)
    assert not isinstance(get_host_backend(backend="ansi"), DumbBackend)
    assert isinstance(get_host_backend(backend="dumb"), DumbBackend)
    # the name is case-insensitive
    assert isinstance(get_host_backend(backend="DUMB"), DumbBackend)


def console_backend_term_unavailable_test(monkeypatch):
    # 'term' without a usable terminfo entry raises instead of degrading
    import amitools.vamos.console.backend as backend_mod

    def boom(term=None):
        raise TerminfoError("no terminfo")

    monkeypatch.setattr(backend_mod, "_Terminfo", boom)
    with pytest.raises(BackendError):
        get_host_backend("xterm-256color", backend="term")


def console_backend_term_dumb_term_test(monkeypatch):
    # TERM=dumb has no terminfo entry, so a forced 'term' fails
    import amitools.vamos.console.backend as backend_mod

    monkeypatch.setattr(backend_mod.win32, "IS_WINDOWS", False)
    monkeypatch.delenv("TERM", raising=False)
    with pytest.raises(BackendError):
        get_host_backend(backend="term")


def console_backend_unknown_test():
    with pytest.raises(BackendError):
        get_host_backend(backend="nonsense")


def console_backend_full_test():
    # 'full' resolves to the full-screen console backend (when curses is
    # available; the backend reports BackendError when it is not)
    from amitools.vamos.console.backend import BACKEND_FULL, BACKENDS

    assert BACKEND_FULL in BACKENDS
    try:
        backend = get_host_backend(backend="full")
    except BackendError:
        pytest.skip("curses not available")
    from amitools.vamos.console.fullscreen import FullScreenBackend

    assert isinstance(backend, FullScreenBackend)
    assert backend.full_screen is True
