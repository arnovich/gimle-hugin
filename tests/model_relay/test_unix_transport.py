"""Private framed transport must fail closed before relay admission."""

import socket
import struct
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from gimle.hugin.integrations.unix_transport import (
    TransportError,
    receive_frame,
    send_frame,
)


def test_frame_round_trip(socket_pair):
    """One length-prefixed object preserves nested native wire data."""
    with socket_pair() as (sender, receiver):
        deadline = time.monotonic() + 1
        send_frame(sender, {"native": {"tools": ["α"]}}, deadline)
        assert receive_frame(receiver, deadline) == {"native": {"tools": ["α"]}}


@pytest.mark.parametrize(
    "wire, reason",
    [
        (struct.pack("!I", 2_000_001), "size"),
        (struct.pack("!I", 0), "size"),
        (struct.pack("!I", 10) + b"{}", "ended early"),
        (struct.pack("!I", 13) + b'{"x":1,"x":2}', "Ambiguous"),
        (struct.pack("!I", 9) + b'{"x":NaN}', "Nonfinite"),
        (struct.pack("!I", 2) + b"[]", "object"),
        (struct.pack("!I", 11) + b'{"x":1e999}', "refused"),
        (
            struct.pack("!I", 57)
            + b'{"x":'
            + b"[" * 25
            + b"0"
            + b"]" * 25
            + b"}",
            "nesting",
        ),
    ],
)
def test_bad_frame_refused(wire, reason, socket_pair):
    """No ambiguous, truncated, unbounded or non-object RPC is admitted."""
    with socket_pair() as (sender, receiver):
        sender.sendall(wire)
        sender.shutdown(socket.SHUT_WR)
        with pytest.raises(TransportError, match=reason):
            receive_frame(receiver, time.monotonic() + 0.1)


def test_frame_deadline_is_not_reset_by_each_byte(socket_pair):
    """A slow sender cannot extend the whole-frame I/O deadline."""
    with socket_pair() as (sender, receiver):

        def drip():
            try:
                for byte in struct.pack("!I", 100) + b" " * 100:
                    sender.sendall(bytes([byte]))
                    time.sleep(0.01)
            except OSError:
                pass

        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(drip)
            started = time.monotonic()
            with pytest.raises(TransportError):
                receive_frame(receiver, started + 0.06)
            assert time.monotonic() - started < 0.3
            receiver.close()
            future.result()


def test_send_refuses_oversize_or_nonfinite_objects(socket_pair):
    """Client-side output is bounded before any frame is written."""
    with socket_pair() as (sender, receiver):
        for value in [{"x": "x" * 2_000_000}, {"x": float("inf")}]:
            with pytest.raises(TransportError):
                send_frame(sender, value, time.monotonic() + 0.1)
        receiver.settimeout(0.02)
        with pytest.raises(TimeoutError):
            receiver.recv(1)
