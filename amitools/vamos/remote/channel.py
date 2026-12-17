"""a framed connection shared by the server and the client.

:class:`FrameChannel` wraps a socket with the protocol framing (optionally
sending the :data:`~amitools.vamos.remote.protocol.MAGIC` banner) so neither
side depends on the raw socket API.
"""

from . import protocol


class FrameChannel:
    """read/write protocol frames over a socket."""

    def __init__(self, sock, max_frame=protocol.MAX_FRAME_DEFAULT):
        self.sock = sock
        self.max_frame = max_frame
        self.closed = False

    def send_magic(self):
        self.sock.sendall(protocol.MAGIC)

    def read_frame(self):
        return protocol.read_frame(self.sock, self.max_frame)

    def write_frame(self, msg_type, payload=b"", flags=0):
        protocol.write_frame(self.sock, msg_type, payload, flags)

    def write_payload(self, msg_type, payload=b"", flags=0):
        protocol.write_payload(
            self.sock, msg_type, payload, flags, max_frame=self.max_frame
        )

    def fileno(self):
        return self.sock.fileno()

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            self.sock.close()
        except OSError:
            pass
