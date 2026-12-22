"""Charset translation for the Amiga console: Latin-1 <-> host UTF-8.

The Amiga console.device works in the console's charset, which is Latin-1 in
vamos. A host terminal usually speaks UTF-8, so the engine has to translate in
both directions:

* **output**: the guest writes Latin-1 bytes and a UTF-8 host needs them encoded
  as UTF-8 (:class:`Latin1ToUtf8Converter`);
* **input**: the host delivers UTF-8 bytes and the guest expects Latin-1
  (:class:`Utf8ToLatin1Converter`).

The :class:`~amitools.vamos.console.backend.HostBackend` only *reports* the
host's encoding (:meth:`~amitools.vamos.console.backend.HostBackend.out_encoding`
/ ``in_encoding``); the :class:`~amitools.vamos.console.device.ConsoleUnit` owns
the converters and applies them. A raw door or a redirected byte stream reports
no encoding, so its bytes pass through untouched.
"""

import codecs


def is_utf8(encoding):
    """is the host ``encoding`` a UTF-8 variant (``utf-8``/``utf8``/...)?"""
    return bool(encoding) and encoding.lower().replace("-", "") == "utf8"


class Latin1ToUtf8Converter:
    """turn Latin-1 console output into UTF-8 (for a UTF-8 host stdout)"""

    def convert(self, buffer):
        return buffer.decode("latin-1").encode("utf-8")


class Utf8ToLatin1Converter:
    """turn the host's UTF-8 input into the Amiga's Latin-1 bytes.

    The host may split a multi-byte UTF-8 character across two reads, so the
    decoder is incremental: a trailing partial character is held back and
    completed by the next :meth:`convert` call (which then returns the byte).
    A character with no Latin-1 representation, or a malformed byte, becomes
    ``?``.
    """

    def __init__(self):
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")

    def convert(self, buffer):
        return self._decoder.decode(buffer).encode("latin-1", "replace")
