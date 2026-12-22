vamos - Remote console protocol
===============================

``vamosd`` (the server) and ``vamos-rcli`` (the client) speak a small framed
protocol over TCP or a Unix domain socket. This page is the wire reference: the
framing, the handshake and every message. For the user-facing workflow see
:doc:`../user/running`; for how the pieces fit together see :doc:`architecture`.

The protocol is implemented once in :mod:`amitools.vamos.remote.protocol` (the
socket-free codecs and the framing) and used by both sides through
:class:`amitools.vamos.remote.channel.FrameChannel`. The server lives in
:mod:`amitools.vamos.remote.server`, the client in
:mod:`amitools.vamos.remote.client`.

Transport
---------

The server binds a TCP socket (``-H``/``-p``, default ``127.0.0.1:6800``) or a
Unix domain socket (``--unix``); the client connects to the same. The choice is
purely a transport detail: the frames are identical over either.

When a connection arrives the server *peeks* at the first bytes to decide
whether it is framed. It reads up to the length of the :data:`MAGIC` banner
(``b"vamos\x00\x01"``, eight bytes) within ``[server] detect_timeout_ms``
(``--detect-timeout``, default 500 ms):

* the bytes equal :data:`MAGIC` -- a **framed** session: the magic is consumed
  and the framed handshake begins;
* anything else (a different prefix, a short read or a timeout) -- a **raw**
  session: the bytes already read are prepended to the raw stream's input and
  the server runs its default session kind over a byte passthrough backend
  (``telnet``/``nc``). ``--no-raw-fallback`` refuses such connections instead.

Framing
-------

A framed session is a stream of length-prefixed, binary-safe frames:

.. code-block:: text

    +--------+--------+----------------+------------------+
    | type:u8| flags:u8| length:u32 BE  | payload (len)    |
    +--------+--------+----------------+------------------+

All multi-byte fields are **big-endian**. The header is six bytes
(:data:`FRAME_HEADER_SIZE`); ``length`` is the payload length only. A payload
larger than ``[server] max_frame`` (``--max-frame``, default 65536) is split
into several frames of the *same* type, and the receiver concatenates the
payloads of consecutive frames of the same type, so a large ``OUTPUT`` is
transparent to the reader. A single frame longer than ``max_frame`` is a
protocol error.

``flags`` is normally ``0``. Bit 0 is :data:`FLAG_OPTIONAL`: an **unknown**
message type with this bit set is skipped by a receiver that does not know it,
instead of being treated as an error.

Strings inside a payload are length-prefixed with a big-endian ``u16`` and
UTF-8 encoded. Byte payloads (``OUTPUT``/``INPUT``/``FORCE``) are passed through
untouched.

Handshake
---------

The client opens a framed session with, in order:

#. the :data:`MAGIC` banner (``b"vamos\x00\x01"``);
#. ``HELLO`` -- protocol version, client capabilities and a client name;
#. ``SESSION`` -- the requested session kind and its command line.

The server replies with either

* ``WELCOME`` -- the session is accepted and running; or
* ``ERROR`` followed by ``CLOSE`` -- the session was refused, and the server
  closes the connection.

``WELCOME`` is sent **before** the session's process is built: the console
engine emits its first ``SET_MODE`` while the unit is constructed on the first
open, so the client must already know the connection is live. A client that
receives ``ERROR`` (or an unexpected frame) must treat the session as failed.

Both ``HELLO`` and ``SESSION`` must arrive within ``detect_timeout_ms`` of the
previous frame; a missing one is ``HANDSHAKE_TIMEOUT``. A ``HELLO`` whose
protocol version does not match the server is ``PROTO_MISMATCH``; a requested
session kind that the server forbids (``--no-shell``/``--no-proc``) is
``SESSION_DENIED``; a connection accepted past ``[server] max_clients`` is
``TOO_MANY_CLIENTS``.

Messages
--------

.. list-table::
   :header-rows: 1
   :widths: 10 12 18 60

   * - Type
     - Value
     - Direction
     - Meaning
   * - ``HELLO``
     - ``0x01``
     - client → server
     - open the framed handshake: protocol version, client caps, client name
   * - ``WELCOME``
     - ``0x02``
     - server → client
     - handshake accepted: protocol version, server caps, policy, initial mode,
       server name
   * - ``ERROR``
     - ``0x03``
     - server → client
     - a wire error code and a human-readable message
   * - ``PING``
     - ``0x04``
     - either
     - keepalive probe carrying a sequence number
   * - ``PONG``
     - ``0x05``
     - either
     - reply to a ``PING``, echoing the sequence number
   * - ``CLOSE``
     - ``0x06``
     - server → client
     - the session is ending; carries a close reason
   * - ``EXIT``
     - ``0x07``
     - server → client
     - the session's process ended; carries the exit code
   * - ``SESSION``
     - ``0x08``
     - client → server
     - the requested session kind and command line
   * - ``OUTPUT``
     - ``0x10``
     - server → client
     - console bytes to write to the client's terminal
   * - ``SET_MODE``
     - ``0x11``
     - server → client
     - the console buffer mode changed (and whether medium mode is allowed)
   * - ``FORCE``
     - ``0x12``
     - server → client
     - inject bytes into the client's input (reserved; unused by the built-in
       client)
   * - ``INPUT``
     - ``0x20``
     - client → server
     - keystrokes from the client's terminal
   * - ``BREAK``
     - ``0x21``
     - client → server
     - an explicit break, carrying an exec ``SIGBREAKF_*`` mask (the built-in
       client sends the raw byte instead)
   * - ``EOF``
     - ``0x22``
     - client → server
     - the client's input ended; carries an EOF reason
   * - ``WINDOW``
     - ``0x23``
     - client → server
     - the client's terminal size (reserved; unused by the built-in client)
   * - ``MODE_ACK``
     - ``0x24``
     - client → server
     - confirmation of a ``SET_MODE`` (the server records it; the built-in
       client does not send it)

Payloads
~~~~~~~~

.. list-table::
   :header-rows: 1
   :widths: 14 86

   * - Message
     - Payload
   * - ``HELLO``
     - ``u8 proto``, ``u16 caps``, ``string client``
   * - ``WELCOME``
     - ``u8 proto``, ``u16 caps``, ``u8 policy``, ``u8 mode``,
       ``string server``
   * - ``ERROR``
     - ``u16 code``, ``string msg``
   * - ``PING`` / ``PONG``
     - ``u32 seq``
   * - ``CLOSE``
     - ``u8 reason``
   * - ``EXIT``
     - ``i32 code``
   * - ``SESSION``
     - ``u8 kind``, ``string cmdline``
   * - ``SET_MODE``
     - ``u8 mode``, ``u8 medium_ok``
   * - ``BREAK``
     - ``u32 mask``
   * - ``EOF``
     - ``u8 reason``
   * - ``WINDOW``
     - ``u16 cols``, ``u16 rows``
   * - ``MODE_ACK``
     - ``u8 mode``, ``u8 ok``
   * - ``OUTPUT`` / ``INPUT`` / ``FORCE``
     - raw bytes

Capabilities and policy
-----------------------

``HELLO.caps`` and ``WELCOME.caps`` are a bit set. The built-in client
advertises ``CAP_RAW_TTY | CAP_EDITOR`` when its input and output are both a
real tty (and it is not a ``--proc`` passthrough), and nothing otherwise, so a
piped client stays a plain byte stream. The server currently advertises no
capabilities of its own (:data:`SERVER_CAPS` is ``0``).

.. list-table::
   :header-rows: 1
   :widths: 16 20 64

   * - Cap
     - Bit
     - Meaning
   * - ``CAP_EDITOR``
     - ``1 << 0``
     - the server's line editor may drive the client's tty
   * - ``CAP_MEDIUM``
     - ``1 << 1``
     - the client can render medium-mode TAB reports
   * - ``CAP_RAW_TTY``
     - ``1 << 2``
     - the client's streams are a real interactive tty
   * - ``CAP_WINDOW``
     - ``1 << 3``
     - the client reports its window size
   * - ``CAP_BREAK``
     - ``1 << 4``
     - the client sends explicit ``BREAK`` frames
   * - ``CAP_PASSTHRU``
     - ``1 << 5``
     - the client passes bytes through without editing

``WELCOME.policy`` describes how the server's console will behave:

.. list-table::
   :header-rows: 1
   :widths: 24 20 56

   * - Policy
     - Bit
     - Meaning
   * - ``POLICY_RAW_CONSOLE``
     - ``1 << 0``
     - a raw byte stream: no editor and no break handling
   * - ``POLICY_CTRL_SIGNALS``
     - ``1 << 1``
     - the engine delivers ``Ctrl+C``/``Ctrl+D``/... as exec break signals
   * - ``POLICY_MEDIUM_MODE``
     - ``1 << 2``
     - the engine runs the medium-mode line editor

The policy is derived from the server's console configuration
(``[console] raw_console``/``ctrl_signals``/``medium_mode``): a raw console
sets only ``POLICY_RAW_CONSOLE``; otherwise ``ctrl_signals`` and ``medium_mode``
map onto the other two bits.

Session kinds, close/EOF reasons and break masks
------------------------------------------------

``SESSION.kind`` is ``0`` (``SESSION_SHELL``, an interactive shell) or ``1``
(``SESSION_PROC``, a single command from the client's command line).

``CLOSE.reason`` is ``0`` (``CLOSE_DONE``), ``1`` (``CLOSE_ERROR``) or ``2``
(``CLOSE_TIMEOUT``). ``EOF.reason`` is ``0`` (``EOF_INPUT``, the client's input
ended) or ``1`` (``EOF_DETACH``). ``BREAK.mask`` uses the exec signal bits
``SIGBREAKF_CTRL_C`` (``1 << 12``) through ``SIGBREAKF_CTRL_F`` (``1 << 15``).

Error codes
-----------

.. list-table::
   :header-rows: 1
   :widths: 10 34 56

   * - Code
     - Name
     - Meaning
   * - ``1``
     - ``PROTO_MISMATCH``
     - the client's protocol version differs from the server's
   * - ``2``
     - ``BAD_MESSAGE``
     - a malformed frame or an unexpected message
   * - ``3``
     - ``SESSION_DENIED``
     - the requested session kind is disabled or cannot be built
   * - ``4``
     - ``HANDSHAKE_TIMEOUT``
     - ``HELLO``/``SESSION`` did not arrive in time
   * - ``5``
     - ``TOO_MANY_CLIENTS``
     - ``[server] max_clients`` reached
   * - ``6``
     - ``IDLE_TIMEOUT``
     - ``[server] idle_timeout`` reaped the session

Raw sessions
------------

A raw session carries no framing: the server writes the console's bytes to the
socket and feeds the socket's bytes back to the engine's input, with no banner
and no handshake. It runs the ``[server] session`` kind (``shell`` by default)
over a byte passthrough backend, so it is enough to point ``telnet`` or ``nc``
at the port. Because there is no ``SET_MODE``/``CLOSE`` exchange, a raw client
gets no mode control and no exit code; a raw connection is simply dropped when
``--no-raw-fallback`` is set or ``max_clients`` is reached.

Keepalive and reaping
---------------------

``PING``/``PONG`` is a keepalive both ways. ``vamos-rcli --ping-interval`` sends
a ``PING`` every *N* seconds; each side answers a ``PING`` with a ``PONG``
carrying the same sequence number. ``[server] idle_timeout`` uses this to reap a
session whose process is parked waiting for input and whose client has stopped
sending: a session whose process is still running is never reaped.

Client and server modules
-------------------------

* :mod:`amitools.vamos.remote.protocol` -- the constants, the per-message
  codecs and the framing (``encode_frame``/``read_frame``/``write_payload``/
  ``FrameBuffer``/``detect_magic``).
* :mod:`amitools.vamos.remote.channel` -- :class:`FrameChannel`, the socket
  wrapper both sides use.
* :mod:`amitools.vamos.remote.server` -- the accept loop and the per-connection
  session; :mod:`~amitools.vamos.remote.server.console` is the ``RemoteBackend``
  that backs a session's ``CONSOLE:``.
* :mod:`amitools.vamos.remote.client` -- the thin byte terminal
  (:mod:`~amitools.vamos.remote.client.console`) and its local tty handling
  (:mod:`~amitools.vamos.remote.client.terminal`).

Testing
-------

The protocol and feature tests live in ``test/remote``: the codecs
(``remote_protocol.py``), the server session/console/main
(``remote_server_*.py``), the client console/terminal (``client_*.py``) and the
live end-to-end server (``remote_server.py``).

See also
--------

* :doc:`../user/running` -- the server workflow (user's view)
* :doc:`../user/options` -- every ``vamosd``/``vamos-rcli`` option
* :doc:`architecture` -- where ``remote/`` sits in the package layout
