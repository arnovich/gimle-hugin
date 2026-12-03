"""Bounded private Unix RPC, independent of providers and budget authority.

This buffered transport never retries. A successful context exit acknowledges
local delivery; it does not assert that a remote model client consumed it.
"""

import ctypes
import json
import os
import socket
import stat
import struct
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

MAX_FRAME = 2_000_000
VERSION = "task004.private-native-unix/v1"


class TransportError(RuntimeError):
    """A private RPC failed without a safe retry implication."""


def _unique(pairs: list) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise TransportError("Ambiguous private frame")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise TransportError("Nonfinite private frame")


def _timeout(connection: socket.socket, deadline: float) -> None:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TransportError("Private frame deadline")
    connection.settimeout(remaining)


def _read(connection: socket.socket, size: int, deadline: float) -> bytes:
    result = bytearray()
    while len(result) < size:
        _timeout(connection, deadline)
        chunk = connection.recv(size - len(result))
        if not chunk:
            raise TransportError("Private frame ended early")
        result.extend(chunk)
    return bytes(result)


def receive_frame(connection: socket.socket, deadline: float) -> dict:
    """Read one strict UTF-8 JSON object under an absolute I/O deadline."""
    try:
        size = struct.unpack("!I", _read(connection, 4, deadline))[0]
        if not 0 < size <= MAX_FRAME:
            raise TransportError("Private frame size refused")
        result = json.loads(
            _read(connection, size, deadline).decode("utf-8"),
            object_pairs_hook=_unique,
            parse_constant=_reject_constant,
        )
        if type(result) is not dict:
            raise TransportError("Private frame must be an object")
        # Also reject overflowed floats, e.g. 1e999, and excessive nesting.
        json.dumps(result, allow_nan=False)
        pending: list[tuple[object, int]] = [(result, 0)]
        while pending:
            value, depth = pending.pop()
            if depth > 24:
                raise TransportError("Private frame nesting refused")
            if isinstance(value, dict):
                pending.extend((v, depth + 1) for v in value.values())
            elif isinstance(value, list):
                pending.extend((v, depth + 1) for v in value)
        return result
    except (OSError, ValueError, RecursionError) as error:
        raise TransportError("Private frame refused") from error


def send_frame(connection: socket.socket, value: dict, deadline: float) -> None:
    """Write one bounded frame; a partial write must never be retried."""
    try:
        if type(value) is not dict:
            raise TransportError("Private frame must be an object")
        raw = json.dumps(value, allow_nan=False).encode("utf-8")
        if not 0 < len(raw) <= MAX_FRAME:
            raise TransportError("Private frame size refused")
        _timeout(connection, deadline)
        connection.sendall(struct.pack("!I", len(raw)) + raw)
    except (OSError, ValueError, RecursionError) as error:
        raise TransportError("Private frame write failed") from error


def require_owner_peer(connection: socket.socket) -> None:
    """Verify the kernel-reported peer UID on supported Unix platforms."""
    if sys.platform == "darwin":
        libc = ctypes.CDLL(None, use_errno=True)
        uid, gid = ctypes.c_uint(), ctypes.c_uint()
        function = libc.getpeereid
        function.argtypes = [
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_uint),
            ctypes.POINTER(ctypes.c_uint),
        ]
        function.restype = ctypes.c_int
        if function(connection.fileno(), ctypes.byref(uid), ctypes.byref(gid)):
            raise TransportError("Private peer lookup failed")
        peer_uid = uid.value
    elif sys.platform.startswith("linux"):
        credentials = connection.getsockopt(
            socket.SOL_SOCKET, socket.SO_PEERCRED, 12
        )
        _, peer_uid, _ = struct.unpack("3i", credentials)
    else:
        raise TransportError("Private peer verification unsupported")
    if peer_uid != os.getuid():
        raise TransportError("Private peer UID refused")


def private_identity(path: Path) -> tuple:
    """Refuse symlinks, foreign owners and permissive socket directories."""
    try:
        directory, endpoint = path.parent.lstat(), path.lstat()
    except OSError as error:
        raise TransportError("Private endpoint unavailable") from error
    if (
        not stat.S_ISDIR(directory.st_mode)
        or directory.st_uid != os.getuid()
        or stat.S_IMODE(directory.st_mode) != 0o700
        or not stat.S_ISSOCK(endpoint.st_mode)
        or endpoint.st_uid != os.getuid()
        or stat.S_IMODE(endpoint.st_mode) != 0o600
    ):
        raise TransportError("Private endpoint permissions refused")
    return (
        directory.st_dev,
        directory.st_ino,
        endpoint.st_dev,
        endpoint.st_ino,
    )


class UnixRelayClient:
    """One member's capability for a trusted same-UID host endpoint.

    Filesystem identity detects observed replacement before connecting; it is
    not authentication against a malicious same-UID check/connect race. The
    runtime isolation layer must exclude untrusted access to this socket and
    capability. Incarnation scope prevents accidental stale-host admission.
    """

    def __init__(
        self, path: Path, run: str, incarnation: str, member: str, token: str
    ) -> None:
        """Bind one explicit host endpoint without connecting or discovering it."""
        self.path = path
        self.run = run
        self.incarnation = incarnation
        self.member = member
        self._token = token
        self._identity = private_identity(path)

    @contextmanager
    def exchange(
        self, request_id: str, body: dict, *, timeout: float = 8.0
    ) -> Iterator[dict]:
        """Yield a settled result; acknowledge only successful local delivery."""
        deadline = time.monotonic() + timeout
        if private_identity(self.path) != self._identity:
            raise TransportError("Private endpoint replaced")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            try:
                _timeout(connection, deadline)
                connection.connect(str(self.path))
                require_owner_peer(connection)
                scope = {
                    "version": VERSION,
                    "run": self.run,
                    "incarnation": self.incarnation,
                    "member": self.member,
                    "request_id": request_id,
                }
                send_frame(
                    connection,
                    {**scope, "token": self._token, "body": body},
                    deadline,
                )
                response = receive_frame(connection, deadline)
                if set(response) != {*scope, "result"} or any(
                    response[key] != value for key, value in scope.items()
                ):
                    raise TransportError("Private response scope refused")
                result = response["result"]
                if (
                    type(result) is not dict
                    or set(result) != {"content_type", "body"}
                    or result["content_type"]
                    not in {"application/json", "text/event-stream"}
                    or type(result["body"]) is not str
                ):
                    raise TransportError("Private result refused")
                yield result
                send_frame(connection, {**scope, "ack": True}, deadline)
            except OSError as error:
                raise TransportError("Private relay unavailable") from error
