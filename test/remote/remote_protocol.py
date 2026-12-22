"""wire protocol: framing, message codecs and connection detection."""

import socket

import pytest

from amitools.vamos.remote import protocol as p


@pytest.fixture
def pair():
    a, b = socket.socketpair()
    yield a, b
    a.close()
    b.close()


def remote_protocol_constants_test():
    assert p.MAGIC == b"vamos\x00\x01"
    assert p.PROTO_VERSION == 1
    # the magic ends with the protocol version byte
    assert p.MAGIC[-1] == p.PROTO_VERSION


def remote_protocol_magic_detect_framed_test(pair):
    a, b = pair
    b.sendall(p.MAGIC)
    framed, prefix = p.detect_magic(a, 500)
    assert framed is True
    # the magic is consumed by detection
    assert prefix == p.MAGIC


def remote_protocol_magic_detect_raw_test(pair):
    a, b = pair
    b.sendall(b"get /\r\n")
    framed, prefix = p.detect_magic(a, 500)
    assert framed is False
    # the read prefix is returned to be prepended to the raw input
    assert prefix == b"get /\r\n"[: len(p.MAGIC)]


def remote_protocol_magic_detect_timeout_test(pair):
    a, b = pair
    framed, prefix = p.detect_magic(a, 50)
    assert framed is False
    assert prefix == b""


def remote_protocol_magic_detect_partial_timeout_test(pair):
    a, b = pair
    b.sendall(p.MAGIC[:3])
    framed, prefix = p.detect_magic(a, 50)
    assert framed is False
    assert prefix == p.MAGIC[:3]


def remote_protocol_magic_detect_closed_test(pair):
    a, b = pair
    b.close()
    framed, prefix = p.detect_magic(a, 500)
    assert framed is False
    assert prefix == b""


def remote_protocol_frame_roundtrip_test(pair):
    a, b = pair
    p.write_frame(b, p.MSG_OUTPUT, b"hello")
    frame = p.read_frame(a)
    assert frame.type == p.MSG_OUTPUT
    assert frame.flags == 0
    assert frame.payload == b"hello"


def remote_protocol_frame_encode_decode_test():
    wire = p.encode_frame(p.MSG_INPUT, b"abc", flags=p.FLAG_OPTIONAL)
    msg_type, flags, length = p.decode_frame_header(wire[: p.FRAME_HEADER_SIZE])
    assert (msg_type, flags, length) == (p.MSG_INPUT, p.FLAG_OPTIONAL, 3)
    assert wire[p.FRAME_HEADER_SIZE :] == b"abc"


def remote_protocol_frame_empty_payload_test(pair):
    a, b = pair
    p.write_frame(b, p.MSG_PING, p.pack_ping(7))
    frame = p.read_frame(a)
    assert frame.type == p.MSG_PING
    assert p.unpack_ping(frame.payload) == 7


def remote_protocol_frame_bad_length_test(pair):
    a, b = pair
    # a header claiming more than max_frame is rejected
    b.sendall(p.encode_frame(p.MSG_OUTPUT, b"x" * 10))
    with pytest.raises(p.BadFrame):
        p.read_frame(a, max_frame=4)


def remote_protocol_connection_closed_test(pair):
    a, b = pair
    b.close()
    with pytest.raises(p.ConnectionClosed):
        p.read_frame(a)


def remote_protocol_read_exact_truncated_test(pair):
    a, b = pair
    b.sendall(b"\x01\x02")
    b.close()
    with pytest.raises(p.ConnectionClosed):
        p.read_exact(a, 6)


def remote_protocol_unknown_type_name_test():
    assert p.msg_name(0x7F) == "0x7f"
    assert p.msg_name(p.MSG_HELLO) == "HELLO"


def remote_protocol_hello_test():
    payload = p.pack_hello(p.PROTO_VERSION, p.CAP_EDITOR | p.CAP_BREAK, "cli")
    assert p.unpack_hello(payload) == (
        p.PROTO_VERSION,
        p.CAP_EDITOR | p.CAP_BREAK,
        "cli",
    )


def remote_protocol_welcome_test():
    payload = p.pack_welcome(
        1, p.CAP_MEDIUM, p.POLICY_CTRL_SIGNALS | p.POLICY_MEDIUM_MODE, 2, "srv"
    )
    assert p.unpack_welcome(payload) == (
        1,
        p.CAP_MEDIUM,
        p.POLICY_CTRL_SIGNALS | p.POLICY_MEDIUM_MODE,
        2,
        "srv",
    )


def remote_protocol_error_test():
    payload = p.pack_error(p.ERR_SESSION_DENIED, "no proc")
    assert p.unpack_error(payload) == (p.ERR_SESSION_DENIED, "no proc")
    assert p.ERROR_NAMES[p.ERR_PROTO_MISMATCH] == "PROTO_MISMATCH"
    assert p.ERROR_NAMES[p.ERR_AUTH_REQUIRED] == "AUTH_REQUIRED"
    assert p.ERROR_NAMES[p.ERR_AUTH_FAILED] == "AUTH_FAILED"


def remote_protocol_ping_pong_test():
    assert p.unpack_ping(p.pack_ping(0xDEADBEEF)) == 0xDEADBEEF
    assert p.unpack_pong(p.pack_pong(1)) == 1


def remote_protocol_close_exit_test():
    assert p.unpack_close(p.pack_close(p.CLOSE_DONE)) == p.CLOSE_DONE
    # EXIT is a signed code
    assert p.unpack_exit(p.pack_exit(-1)) == -1
    assert p.unpack_exit(p.pack_exit(7)) == 7


def remote_protocol_session_test():
    assert p.unpack_session(p.pack_session(p.SESSION_SHELL)) == (
        p.SESSION_SHELL,
        "",
    )
    assert p.unpack_session(p.pack_session(p.SESSION_PROC, "dir work:")) == (
        p.SESSION_PROC,
        "dir work:",
    )
    assert p.SESSION_KIND_NAMES[p.SESSION_PROC] == "proc"


def remote_protocol_auth_test():
    assert p.msg_name(p.MSG_AUTH) == "AUTH"
    assert p.unpack_auth(p.pack_auth("s3cret")) == "s3cret"
    # the token is a length-prefixed UTF-8 string like every other string
    assert p.unpack_auth(p.pack_auth("")) == ""
    with pytest.raises(p.BadFrame):
        p.unpack_auth(b"\x00\x05")  # length says 5, no bytes follow


def remote_protocol_set_mode_test():
    assert p.unpack_set_mode(p.pack_set_mode(2, True)) == (2, True)
    assert p.unpack_set_mode(p.pack_set_mode(0, False)) == (0, False)


def remote_protocol_break_test():
    mask = p.SIGBREAKF_CTRL_C | p.SIGBREAKF_CTRL_D
    assert p.unpack_break(p.pack_break(mask)) == mask
    assert p.SIGBREAKF_CTRL_C == 1 << 12
    assert p.SIGBREAKF_CTRL_F == 1 << 15


def remote_protocol_eof_test():
    assert p.unpack_eof(p.pack_eof(p.EOF_DETACH)) == p.EOF_DETACH


def remote_protocol_window_test():
    assert p.unpack_window(p.pack_window(80, 24)) == (80, 24)


def remote_protocol_mode_ack_test():
    assert p.unpack_mode_ack(p.pack_mode_ack(2, True)) == (2, True)


def remote_protocol_write_payload_split_test(pair):
    a, b = pair
    payload = bytes(range(256)) * 4  # 1024 bytes
    p.write_payload(b, p.MSG_OUTPUT, payload, max_frame=64)
    # the payload arrives as several OUTPUT frames of the same type
    received = b""
    frames = 0
    while len(received) < len(payload):
        frame = p.read_frame(a)
        assert frame.type == p.MSG_OUTPUT
        received += frame.payload
        frames += 1
    assert received == payload
    assert frames > 1


def remote_protocol_payload_reader_truncated_test():
    with pytest.raises(p.BadFrame):
        p.unpack_error(b"\x00")  # code is u16, only one byte
    with pytest.raises(p.BadFrame):
        # string length says 5 but no bytes follow
        p.PayloadReader(b"\x00\x05").string()


def remote_protocol_payload_reader_string_utf8_test():
    payload = p.PayloadWriter().string("grüß").build()
    assert p.PayloadReader(payload).string() == "grüß"
    with pytest.raises(p.BadFrame):
        p.PayloadReader(b"\x00\x01\xff").string()  # invalid utf-8


def remote_protocol_encode_payload_test():
    # the byte-string counterpart of write_payload
    assert p.encode_payload(p.MSG_OUTPUT, b"") == p.encode_frame(p.MSG_OUTPUT, b"")
    assert p.encode_payload(p.MSG_OUTPUT, b"hello") == p.encode_frame(
        p.MSG_OUTPUT, b"hello"
    )
    payload = bytes(range(256)) * 4  # 1024 bytes
    wire = p.encode_payload(p.MSG_OUTPUT, payload, max_frame=64)
    buf = p.FrameBuffer()
    buf.feed(wire)
    assert b"".join(f.payload for f in buf.frames()) == payload


def remote_protocol_frame_buffer_partial_test():
    buf = p.FrameBuffer()
    wire = p.encode_frame(p.MSG_INPUT, b"abc")
    # a partial frame yields nothing until it is complete
    buf.feed(wire[:4])
    assert list(buf.frames()) == []
    buf.feed(wire[4:])
    frames = list(buf.frames())
    assert len(frames) == 1
    assert frames[0].type == p.MSG_INPUT
    assert frames[0].payload == b"abc"


def remote_protocol_frame_buffer_two_frames_test():
    buf = p.FrameBuffer()
    buf.feed(p.encode_frame(p.MSG_INPUT, b"a"))
    buf.feed(p.encode_frame(p.MSG_EOF, p.pack_eof()))
    assert [f.type for f in buf.frames()] == [p.MSG_INPUT, p.MSG_EOF]


def remote_protocol_frame_buffer_too_large_test():
    buf = p.FrameBuffer(max_frame=8)
    buf.feed(p.encode_frame(p.MSG_OUTPUT, b"x" * 100))
    with pytest.raises(p.BadFrame):
        list(buf.frames())
