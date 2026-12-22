"""Amiga console.device ESC-code translation.

The Amiga ``console.device`` writes a mostly-ANSI control stream: two forms of
the introducer (``0x9B`` and ``ESC [``), a few C1 controls (``0x84`` IND,
``0x85`` NEL, ``0x88`` HTS, ``0x8D`` RI) and a set of *private* sequences that
collide with real ANSI on a host terminal (``CSI n t`` resizes an xterm, ``CSI
u`` is DECRC, ``CSI 0 q`` is DECLL, ...).

``AmigaToHost`` is a stateless-ish streaming tokenizer for the **output**
direction: it consumes the raw Amiga bytes the guest writes and emits the host
bytes that produce the same effect, using a :class:`HostBackend`. It buffers an
incomplete sequence at the end of a chunk until the next ``feed``.

``HostToAmiga`` is the reverse, for the **input** direction: it consumes the
host's bytes, recognises the special keys (through ``HostBackend.key_map()``) and
emits the Amiga console reports (``CSI A`` for Up, ``CSI 44~`` for Home, ...),
while a typed ``ESC [`` sequence becomes the Amiga ``0x9B`` CSI form. It sits
*below* :class:`~amitools.vamos.console.medium.MediumEditor`, so the editor sees
Amiga sequences and turns the ones it owns (arrows, TAB, Home/End) into TAB
Reports itself.

The mapping is deliberately a *translation*, not full screen emulation: a small
state tracks the newline mode and the DEC-private toggles, but there is no cell
buffer. See ``vibe/ESC_CODES.md`` for the sequence inventory and the rationale.

The accepted sequence set follows the **V53 console.device** baseline (AmigaOS
4.x): the classic 2.0 set plus the V36 background colour (``>N m``) and the V53
SGR additions (slow/fast blink ``5``/``6``, blink off ``25``/``26`` and
strike-through off ``29``).
"""

import os
import select

from .backend import AnsiBackend
from .palette import Palette

# control characters and introducers
ESC = 0x1B
CSI_C1 = 0x9B  # single-byte CSI
BRACKET = 0x5B  # '[' after ESC
SS3 = 0x4F  # 'O': the second byte of an SS3 sequence (ESC O <final>)
C1_IND = 0x84  # index: down one line
C1_NEL = 0x85  # next line
C1_HTS = 0x88  # horizontal tab set
C1_RI = 0x8D  # reverse index: up one line

# ESC final bytes we translate (a program may send the 7-bit form of a C1 code)
ESC_RESET = 0x63  # 'c' -> reset
ESC_IND = 0x44  # 'D' -> index
ESC_NEL = 0x45  # 'E' -> next line
ESC_HTS = 0x48  # 'H' -> set tab
ESC_RI = 0x4D  # 'M' -> reverse index

# Amiga-private CSI finals: never forwarded to the host (they mean something
# else there). ``p`` and the ``?7``/``>1``/``>N`` forms are handled explicitly.
_PRIVATE_FINALS = frozenset(b"tuxyq{}vnrR")


def _split_csi(body):
    """split a CSI body into ``(params, inter)``.

    ECMA-48 orders the bytes parameter (``0x30``-``0x3F``) then intermediate
    (``0x20``-``0x2F``). The Amiga uses a space intermediate for the cursor
    rendition (``CSI [N] SP p``), the window status request (``CSI 0 SP q``)
    and the Right-Amiga-V report (``CSI 0 SP v``), so the two must be kept
    apart.
    """
    k = 0
    n = len(body)
    while k < n and 0x30 <= body[k] <= 0x3F:
        k += 1
    return body[:k], body[k:]


def scan_csi(buf, start):
    """scan a CSI sequence starting at ``buf[start]`` (just past the introducer).

    Returns ``(end, final, params, inter)`` where ``end`` is the index just past
    the sequence, ``final`` its final byte, ``params`` its parameter bytes and
    ``inter`` its intermediate bytes. A malformed sequence returns
    ``(end, None, params, inter)`` with ``end`` pointing at the byte that ended
    it (which is *not* consumed). Returns ``None`` when more bytes are needed.
    """
    i = start
    n = len(buf)
    while i < n:
        b = buf[i]
        if 0x40 <= b <= 0x7E:
            params, inter = _split_csi(bytes(buf[start:i]))
            return i + 1, b, params, inter
        if 0x20 <= b <= 0x3F:
            i += 1
            continue
        # an unexpected byte: abort the sequence, leave the byte to be
        # processed on its own
        params, inter = _split_csi(bytes(buf[start:i]))
        return i, None, params, inter
    return None


def parse_params(params):
    """split CSI parameter bytes into a list of ints (``None`` for non-digits)"""
    if not params:
        return []
    args = []
    for part in params.split(b";"):
        args.append(int(part) if part.isdigit() else None)
    return args


class AmigaToHost:
    """translate a raw Amiga console output stream into host bytes.

    ``feed(data)`` returns the host bytes ready to write. An incomplete escape
    sequence at the end of ``data`` is kept pending and completed by the next
    call, so the tokenizer is safe to drive with arbitrary chunk boundaries.

    ``reply`` is an optional callable that receives the bytes of a console
    report the device generates in response to a request (a window status or
    device status answer); the caller routes it into the read stream.
    ``geometry`` is the :class:`~amitools.vamos.console.geometry.ConsoleGeometry`
    the report is built from. A small cursor model (``row``/``col``) is tracked
    from the sequences we emit so ``CSI 6 n`` can be answered.
    """

    def __init__(self, backend=None, palette=None, reply=None, geometry=None):
        self.backend = backend if backend is not None else AnsiBackend()
        # the Amiga colour register -> host colour table used by the SGR mapping
        self.palette = palette if palette is not None else Palette()
        # the console report sink (read stream) and the window geometry
        self.reply = reply
        self.geometry = geometry
        self._pending = bytearray()
        # DEC-private / mode state the translation depends on
        # CSI 20 h/l: line feed also returns to column 1. The console.device
        # default is SET (RKM: "Default mode is SET"), so an LF does a CR+LF
        # unless a program resets it with CSI 20 l
        self.newline_mode = True
        self.autowrap = True  # CSI ?7 h/l
        self.scroll = True  # CSI >1 h/l (kept, no host equivalent here)
        # a rough 1-based cursor model (enough to answer CSI 6 n)
        self.row = 1
        self.col = 1

    # ----- streaming entry point -----

    def feed(self, data):
        """translate ``data``; return the host bytes (may be empty)"""
        buf = bytes(self._pending) + bytes(data)
        self._pending = bytearray()
        out = bytearray()
        i = 0
        n = len(buf)
        while i < n:
            b = buf[i]
            if b == ESC:
                # a lone ESC at the end of the chunk: wait for the next byte
                if i + 1 >= n:
                    self._pending += buf[i:]
                    break
                if buf[i + 1] == BRACKET:
                    res = scan_csi(buf, i + 2)
                    if res is None:
                        self._pending += buf[i:]
                        break
                    i = self._emit_csi(out, res)
                else:
                    out += self._emit_esc(buf[i + 1])
                    i += 2
            elif b == CSI_C1:
                res = scan_csi(buf, i + 1)
                if res is None:
                    self._pending += buf[i:]
                    break
                i = self._emit_csi(out, res)
            elif 0x80 <= b <= 0x9F:
                out += self._emit_c1(b)
                i += 1
            else:
                out += self._emit_c0(b)
                i += 1
        return bytes(out)

    # ----- emitters -----

    def _advance(self, n=1):
        """move the cursor model forward ``n`` columns, wrapping on the width"""
        self.col += n
        cols = self.geometry.effective_cols() if self.geometry is not None else None
        if cols:
            while self.col > cols:
                self.col -= cols
                self.row += 1

    def _newline(self, to_col1=False):
        self.row += 1
        if to_col1:
            self.col = 1

    def _back_line(self):
        if self.row > 1:
            self.row -= 1

    def apply_size(self, rows, cols):
        """clamp the cursor model into a new window size (a host resize).

        Mirrors ``console_newwindowsize``: once the page/line length is
        recomputed from the window, the cursor is pulled back into the new
        bounds so ``CSI 6 n`` never reports a position outside the window.
        ``rows``/``cols`` are 1-based bounds (the last row/column).
        """
        if cols and self.col > cols:
            self.col = cols
        if rows and self.row > rows:
            self.row = rows

    def _emit_c0(self, b):
        if b == 0x0B:  # VT: up on the Amiga, down on most hosts
            self._back_line()
            return self.backend.cursor_up(1)
        if b == 0x0C:  # FF: clear the window and home the cursor
            self.row = 1
            self.col = 1
            return self.backend.clear()
        if b == 0x0A:  # LF: move down (and to column 1 in newline mode)
            # the byte backend writes to a host tty, whose ONLCR already turns
            # the LF into CR+LF, so a bare LF is enough; the full-screen writer
            # has no such translation and does its own CR (see FullScreenWriter)
            self._newline(to_col1=self.newline_mode)
            return bytes((b,))
        if b == 0x0D:  # CR: back to column 1
            self.col = 1
            return bytes((b,))
        if b == 0x08:  # BS: left one column
            if self.col > 1:
                self.col -= 1
            return bytes((b,))
        if b == 0x09:  # HT: forward to the next multiple-of-8 tab stop
            self._advance(8 - (self.col - 1) % 8)
            return bytes((b,))
        if b >= 0x20 and b != 0x7F:
            # a printable character (Latin-1 bytes included) advances the model
            self._advance()
        # BEL, SI, SO, DEL and ordinary bytes pass through
        return bytes((b,))

    def _emit_c1(self, b):
        if b == C1_IND:
            self._newline()
            return self.backend.index()
        if b == C1_NEL:
            self._newline(to_col1=True)
            return self.backend.nel()
        if b == C1_HTS:
            return self.backend.set_tab()
        if b == C1_RI:
            self._back_line()
            return self.backend.reverse_index()
        # any other C1 control: drop it rather than emit a raw 0x80..0x9F byte
        # (a UTF-8 host would render it as a replacement character)
        return b""

    def _emit_esc(self, final):
        if final == ESC_RESET:
            self.row = 1
            self.col = 1
            return self.backend.reset()
        if final == ESC_IND:
            self._newline()
            return self.backend.index()
        if final == ESC_NEL:
            self._newline(to_col1=True)
            return self.backend.nel()
        if final == ESC_HTS:
            return self.backend.set_tab()
        if final == ESC_RI:
            self._back_line()
            return self.backend.reverse_index()
        # an ESC sequence we do not translate: pass it through unchanged
        return bytes((ESC, final))

    def _emit_csi(self, out, res):
        end, final, params, inter = res
        if final is None:
            return end
        final = bytes((final,))
        private = b""
        if params[:1] in (b">", b"?", b"<", b"="):
            private = params[:1]
            params = params[1:]
        out += self._translate_csi(private, params, inter, final)
        return end

    def _translate_csi(self, private, params, inter, final):
        backend = self.backend
        args = parse_params(params)

        def arg(i, default):
            if i < len(args) and args[i] is not None:
                return args[i]
            return default

        def count(i=0):
            # a repeat count: an omitted or zero parameter means one
            return arg(i, 0) or 1

        if private == b"?":
            # DEC private modes: only autowrap (7) is translated
            if final in (b"h", b"l") and arg(0, 0) == 7:
                self.autowrap = final == b"h"
                return backend.autowrap(self.autowrap)
            return b""
        if private == b">":
            if final == b"m":
                # >N m: background colour by Amiga colour register
                return backend.set_background(self.palette.lookup(arg(0, 0)))
            if final in (b"h", b"l") and arg(0, 0) == 1:
                self.scroll = final == b"h"
            return b""
        if private:
            return b""

        if inter == b" ":
            # the Amiga uses a space intermediate for the cursor rendition and
            # the window status request (and the Right-Amiga-V report)
            if final == b"p":
                # SET CURSOR RENDITION: an omitted parameter shows the cursor,
                # an explicit 0 hides it
                return backend.cursor_visible(arg(0, 1) != 0)
            if final == b"q":
                # WINDOW STATUS REQUEST: answer with a window bounds report
                self._reply_window_status()
                return b""
            # CSI 0 SP v (Right-Amiga-V press) and anything else: drop
            return b""
        if inter:
            return b""

        if final == b"@":
            return backend.insert_chars(count())
        if final == b"A":
            self.row = max(1, self.row - count())
            return backend.cursor_up(count())
        if final == b"B":
            self.row += count()
            return backend.cursor_down(count())
        if final == b"C":
            self._advance(count())
            return backend.cursor_forward(count())
        if final == b"D":
            self.col = max(1, self.col - count())
            return backend.cursor_backward(count())
        if final == b"E":
            self.row += count()
            self.col = 1
            return backend.next_line(count())
        if final == b"F":
            self.row = max(1, self.row - count())
            self.col = 1
            return backend.previous_line(count())
        if final == b"H":
            row, col = arg(0, 1), arg(1, 1)
            self.row, self.col = max(1, row), max(1, col)
            return backend.cup(row, col)
        if final == b"I":
            return backend.cursor_forward_tab(count())
        if final == b"J":
            return backend.erase_display(arg(0, 0))
        if final == b"K":
            return backend.erase_line(arg(0, 0))
        if final == b"L":
            return backend.insert_lines(count())
        if final == b"M":
            return backend.delete_lines(count())
        if final == b"P":
            return backend.delete_chars(count())
        if final == b"S":
            return backend.scroll_up(count())
        if final == b"T":
            return backend.scroll_down(count())
        if final == b"W":
            return backend.tab_control(arg(0, 0))
        if final == b"Z":
            return backend.cursor_backward_tab(count())
        if final == b"m":
            return self._emit_sgr(params)
        if final in (b"h", b"l"):
            # CSI 20 h/l toggles the newline mode; other non-private modes are
            # not part of the Amiga console and are ignored
            if arg(0, 0) == 20:
                self.newline_mode = final == b"h"
            return b""
        if final == b"p":
            # cursor rendition without the space intermediate (older form):
            # 0 makes the cursor invisible
            return backend.cursor_visible(arg(0, 0) != 0)
        if final == b"n":
            # DEVICE STATUS REPORT: answer with a cursor position report
            if arg(0, 0) == 6:
                self._reply_cursor()
            return b""
        if final == b"q":
            # WINDOW STATUS REQUEST without the space intermediate: answer too
            if arg(0, 0) == 0:
                self._reply_window_status()
            return b""
        if final == b"t":
            # SET PAGE LENGTH: an explicit parameter overrides the live size
            if self.geometry is not None:
                self.geometry.set_page_len(arg(0, 0))
            return b""
        if final == b"u":
            # SET LINE LENGTH: an explicit parameter overrides the live size
            if self.geometry is not None:
                self.geometry.set_line_len(arg(0, 0))
            return b""
        if final[0] in _PRIVATE_FINALS:
            # Amiga-private (window size, DSR, raw events, ...): never forward
            return b""
        # an unrecognised but non-private final: forward it as a host CSI
        return b"\x1b[" + params + final

    def _reply_window_status(self):
        """queue a window bounds report into the read stream"""
        if self.reply is not None and self.geometry is not None:
            self.reply(self.geometry.bounds_report())

    def _reply_cursor(self):
        """queue a cursor position report into the read stream"""
        if self.reply is not None and self.geometry is not None:
            self.reply(self.geometry.cursor_report(self.row, self.col))

    def _emit_sgr(self, params):
        """map an Amiga ``CSI … m`` onto host SGR bytes.

        The Amiga separates character colour (30-37), cell colour (40-47) and
        background colour (``>N``); a host terminal only has a foreground and a
        background, so the Amiga colour registers go through the palette:
        character colour -> foreground, cell colour -> background.
        """
        args = parse_params(params)
        if not args:
            args = [0]  # a bare CSI m means "reset"
        out = bytearray()
        for a in args:
            if a is None:
                continue
            if 30 <= a <= 37:
                out += self.backend.set_foreground(self.palette.lookup(a - 30))
            elif a == 39:
                out += self.backend.set_foreground(None)
            elif 40 <= a <= 47:
                out += self.backend.set_background(self.palette.lookup(a - 40))
            elif a == 49:
                out += self.backend.set_background(None)
            else:
                out += self.backend.sgr_attr(a)
        return bytes(out)


# The Amiga console.device input reports (RKRM, "Console Device"): the byte
# sequence the reading program sees for each special key. ``HostToAmiga`` maps
# the host's key sequences (``HostBackend.key_map()``) onto these.
CSI = bytes((CSI_C1,))
AMIGA_KEY_REPORTS = {
    "up": CSI + b"A",
    "down": CSI + b"B",
    "right": CSI + b"C",
    "left": CSI + b"D",
    "shift_up": CSI + b"T",
    "shift_down": CSI + b"S",
    "shift_left": CSI + b" A",
    "shift_right": CSI + b" @",
    "home": CSI + b"44~",
    "end": CSI + b"45~",
    "shift_home": CSI + b"54~",
    "shift_end": CSI + b"55~",
    "insert": CSI + b"40~",
    "pageup": CSI + b"41~",
    "pagedown": CSI + b"42~",
    "pause": CSI + b"43~",
    "f1": CSI + b"0~",
    "f2": CSI + b"1~",
    "f3": CSI + b"2~",
    "f4": CSI + b"3~",
    "f5": CSI + b"4~",
    "f6": CSI + b"5~",
    "f7": CSI + b"6~",
    "f8": CSI + b"7~",
    "f9": CSI + b"8~",
    "f10": CSI + b"9~",
    "f11": CSI + b"20~",
    "f12": CSI + b"21~",
    "delete": b"\x7f",
    "shift_tab": CSI + b"Z",
}


class HostToAmiga:
    """recognise the host's key sequences and emit the Amiga console reports.

    ``read(size)`` reads host bytes (blocking) and returns the Amiga bytes: a
    recognised special key becomes its Amiga report (``CSI 44~`` for Home, ...),
    a typed ``ESC [`` sequence becomes the Amiga ``0x9B`` CSI form and ordinary
    bytes pass through. A trailing incomplete escape sequence is buffered; when
    the host sends a lone ``ESC`` the reader waits a moment
    (``esc_next_timeout``) for the rest before emitting it literally, exactly
    like the old ``EscCsiConverter``.

    It runs *below* :class:`~amitools.vamos.console.medium.MediumEditor`: the
    editor consumes the Amiga sequences and turns the keys it owns (arrows,
    TAB, Home/End) into TAB Reports, so the mapper never double-handles them.
    """

    def __init__(self, backend=None, esc_next_timeout=0.2, charset_conv=None):
        self.esc_next_timeout = esc_next_timeout
        self.backend = backend if backend is not None else AnsiBackend()
        self.fd = self.backend.fileno()
        # decode the host's UTF-8 input into the guest's Latin-1 bytes before
        # the key scan (a multi-byte character must not be split into two
        # Amiga bytes); None passes the host bytes through
        self.charset_conv = charset_conv
        # host bytes -> Amiga report, longest sequence first is irrelevant for a
        # dict lookup because the scanner hands us the exact sequence bytes
        self._keys = {}
        for name, seqs in self.backend.key_map().items():
            report = AMIGA_KEY_REPORTS.get(name)
            if report is None:
                continue
            for seq in seqs:
                self._keys[bytes(seq)] = report
        self._buffer = bytearray()

    # ----- reader interface -----

    def read(self, size):
        assert size > 0
        # drain whatever is already buffered (a complete sequence may still be
        # waiting after the previous read)
        out = self._drain()
        if out:
            return out
        while True:
            data = self._read_raw(size)
            if data == -1:
                return -1
            if not data:
                # EOF: flush any pending escape sequence as literal bytes
                return self._flush()
            self._buffer += data
            out = self._drain()
            if out:
                return out
            # the buffer holds an incomplete escape sequence: keep reading
            # while the rest is available right away (a tty may deliver the
            # sequence one byte at a time), then give it a moment before
            # treating it as a literal ESC
            if self._wait_for_more():
                continue
            return self._flush()

    # ----- internals -----

    def _read_raw(self, size):
        # read straight from the fd when we have one: the backend's reader may
        # already hold the rest of a key sequence in its buffer, and then
        # ``select`` on the fd would wrongly report "no more data" (the console
        # input is the only reader of the tty, so bypassing the buffer is safe
        # and keeps the ESC timeout decision correct)
        while True:
            try:
                if self.fd is not None:
                    data = os.read(self.fd, size)
                else:
                    data = self.backend.read1(size)
            except (IOError, OSError, ValueError):
                return -1
            if self.charset_conv is None or data == -1 or not data:
                return data
            data = self.charset_conv.convert(data)
            if data:
                return data
            # the charset converter held back a partial multi-byte character:
            # read the rest before treating the empty result as EOF

    def _wait_for_more(self):
        if select is None or self.fd is None:
            return False
        try:
            rx, _, _ = select.select([self.fd], [], [], self.esc_next_timeout)
        except (OSError, ValueError):
            return False
        return self.fd in rx

    def _drain(self):
        """resolve the complete units in the buffer; leave a partial tail.

        Returns the Amiga bytes; an incomplete escape sequence at the end stays
        in ``self._buffer`` for the next call.
        """
        out = bytearray()
        buf = self._buffer
        i = 0
        n = len(buf)
        while i < n:
            b = buf[i]
            if b != ESC:
                out.append(b)
                i += 1
                continue
            if i + 1 >= n:
                break  # a lone ESC: wait for the next byte
            nxt = buf[i + 1]
            if nxt == BRACKET:
                res = scan_csi(buf, i + 2)
                if res is None:
                    break  # incomplete CSI
                end, final, params, inter = res
                if final is None:
                    # malformed: emit the Amiga CSI introducer and reprocess the
                    # byte that ended the sequence
                    out += CSI + params + inter
                    i = end
                    continue
                report = self._keys.get(bytes(buf[i:end]))
                if report is not None:
                    out += report
                else:
                    out += CSI + params + inter + bytes((final,))
                i = end
                continue
            if nxt == SS3:
                if i + 2 >= n:
                    break  # incomplete SS3
                seq = bytes(buf[i : i + 3])
                out += self._keys.get(seq, seq)
                i += 3
                continue
            seq = bytes(buf[i : i + 2])
            out += self._keys.get(seq, seq)
            i += 2
        del buf[:i]
        return bytes(out)

    def _flush(self):
        """emit an incomplete escape sequence as literal Amiga bytes"""
        buf = bytes(self._buffer)
        self._buffer = bytearray()
        if buf[:2] == b"\x1b[":
            return CSI + buf[2:]
        return buf
