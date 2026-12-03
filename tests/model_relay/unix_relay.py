"""Offline host and member frontends exercising the private Unix client.

Only the host holds the real ledger and fixed fake-provider route. This is not
a production supervisor or an independently supervised cleanup guardian.
"""

import hmac
import os
import socket
import socketserver
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import mkdtemp
from types import SimpleNamespace
from uuid import uuid4

from gimle.hugin.integrations.unix_transport import (
    VERSION,
    TransportError,
    UnixRelayClient,
    private_identity,
    receive_frame,
    require_owner_peer,
    send_frame,
)

from .metered_gateway import PATHS, decode_json


class _BoundedThreads(socketserver.ThreadingMixIn):
    """Join a bounded number of owned connections during shutdown."""

    daemon_threads = False
    block_on_close = True

    def __init__(self, *args):
        self.slots = threading.BoundedSemaphore(8)
        self.active = set()
        self.active_lock = threading.Lock()
        super().__init__(*args)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        with self.active_lock:
            self.active.add(request)
        try:
            super().process_request(request, client_address)
        except BaseException:
            with self.active_lock:
                self.active.discard(request)
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            with self.active_lock:
                self.active.discard(request)
            self.slots.release()

    def server_close(self):
        """Interrupt owned idle I/O before waiting for non-daemon handlers."""
        with self.active_lock:
            for connection in self.active:
                try:
                    connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
        super().server_close()


class _Server(_BoundedThreads, socketserver.UnixStreamServer):
    """An owned Unix listener with bounded handler concurrency."""


class _HTTPServer(_BoundedThreads, HTTPServer):
    """An owned compatibility listener with the same connection bound."""


class UnixRelay:
    """Own a fresh private socket; never adopt or unlink an existing endpoint."""

    def __init__(self, core):
        """Retain the prepared core and create a fresh host incarnation."""
        self.core = core
        self.run = (
            core.budget.spec.run_id + ":" + core.budget.spec.package_sha256
        )
        self.incarnation = str(uuid4())
        self.acknowledged = []
        self._condition = threading.Condition()
        self._closed = threading.Event()

    def client(self, member: str) -> UnixRelayClient:
        """Issue only that member's fixture capability for this incarnation."""
        return UnixRelayClient(
            self.path,
            self.run,
            self.incarnation,
            member,
            self.core.budget.tokens[member],
        )

    def wait_for_acks(self, count: int) -> None:
        """Bound test synchronization rather than assuming handler scheduling."""
        with self._condition:
            if not self._condition.wait_for(
                lambda: len(self.acknowledged) >= count, timeout=2
            ):
                raise TransportError("Private delivery acknowledgement missing")

    def __enter__(self):
        """Bind under a new 0700 directory with a short macOS socket path."""
        temporary_root = "/private/tmp" if sys.platform == "darwin" else "/tmp"
        self.path = (
            Path(mkdtemp(prefix="t004-u-", dir=temporary_root)) / "r.sock"
        )
        os.chmod(self.path.parent, 0o700)
        owner = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                """Authenticate a closed exchange envelope before admission."""
                settled = False
                deadline = time.monotonic() + 8
                try:
                    require_owner_peer(self.request)
                    envelope = receive_frame(self.request, deadline)
                    fields = {
                        "version",
                        "run",
                        "incarnation",
                        "member",
                        "request_id",
                        "token",
                        "body",
                    }
                    member = envelope.get("member")
                    expected = (
                        owner.core.budget.tokens.get(member)
                        if type(member) is str
                        else None
                    )
                    if (
                        owner._closed.is_set()
                        or set(envelope) != fields
                        or envelope["version"] != VERSION
                        or envelope["run"] != owner.run
                        or envelope["incarnation"] != owner.incarnation
                        or type(envelope["token"]) is not str
                        or expected is None
                        or not hmac.compare_digest(expected, envelope["token"])
                    ):
                        raise TransportError("Private admission refused")
                    result = owner.core.exchange(
                        member,
                        envelope["token"],
                        envelope["request_id"],
                        envelope["body"],
                    )
                    settled = True
                    scope = {k: envelope[k] for k in fields - {"token", "body"}}
                    send_frame(
                        self.request, {**scope, "result": result}, deadline
                    )
                    ack = receive_frame(self.request, deadline)
                    if (
                        ack != {**scope, "ack": True}
                        or type(ack["ack"]) is not bool
                    ):
                        raise TransportError("Private acknowledgement refused")
                    with owner._condition:
                        owner.acknowledged.append(envelope["request_id"])
                        owner._condition.notify_all()
                except Exception:
                    if settled:
                        owner.core.budget.ledger.fence(
                            "Private result delivery unconfirmed"
                        )
                    try:
                        send_frame(
                            self.request,
                            {"error": "private_relay_refused"},
                            deadline,
                        )
                    except (OSError, TransportError):
                        pass

        self.server = _Server(str(self.path), Handler)
        os.chmod(self.path, 0o600)
        self._identity = private_identity(self.path)
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()
        return self

    def __exit__(self, *args):
        """Quiesce and join handlers, preserving ledger uncertainty and identity."""
        self._closed.set()
        self.core.closed.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        # If another process replaced the path, leave it alone for inspection.
        try:
            if private_identity(self.path) == self._identity:
                self.path.unlink()
                self.path.parent.rmdir()
        except (OSError, TransportError):
            pass


class MemberFrontend:
    """A native HTTP compatibility endpoint with only one Unix capability."""

    def __init__(self, client: UnixRelayClient, *, dialect: str | None = None):
        """Bind one Unix member capability and a separate native HTTP token."""
        self.client = client
        self.dialect = client.member if dialect is None else dialect
        if self.dialect not in PATHS:
            raise TransportError("Unsupported native dialect")
        self.token = str(uuid4()) + str(uuid4())

    def endpoint(self):
        """Expose only this member's HTTP compatibility URL to its runtime."""
        return SimpleNamespace(
            server=self.server,
            base_url=(
                f"http://127.0.0.1:{self.server.server_port}"
                f"/members/{self.client.member}/v1"
            ),
        )

    def __enter__(self):
        """Start a fixture endpoint; no upstream URL or budget lives here."""
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def setup(self):
                """Bound the entire connection, including slow HTTP headers."""
                super().setup()
                self.timer = threading.Timer(10, self.expire)
                self.timer.daemon = True
                self.timer.start()

            def expire(self):
                """Interrupt blocked I/O without accepting a replacement call."""
                try:
                    self.connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

            def finish(self):
                """Reap the owned deadline timer with this connection."""
                self.timer.cancel()
                self.timer.join()
                super().finish()

            def log_message(self, *args):
                """Do not log credential-bearing headers or model bodies."""

            def do_POST(self):
                """Translate native HTTP into one authenticated Unix exchange."""
                self.close_connection = True
                self.connection.settimeout(5)
                try:
                    expected_path = (
                        f"/members/{owner.client.member}/v1"
                        + PATHS[owner.dialect]
                    )
                    size = int(self.headers.get("Content-Length", "0"))
                    if (
                        self.path != expected_path
                        or not 0 < size <= 1_000_000
                        or len(self.headers.get_all("Content-Length", [])) != 1
                        or len(self.headers.get_all("Authorization", [])) != 1
                        or len(self.headers.get_all("Idempotency-Key", [])) > 1
                        or self.headers.get("Transfer-Encoding")
                        or self.headers.get("Content-Encoding")
                        or not hmac.compare_digest(
                            self.headers.get("Authorization", ""),
                            "Bearer " + owner.token,
                        )
                    ):
                        raise TransportError("Native frontend refused")
                    raw = self.rfile.read(size)
                    if len(raw) != size:
                        raise TransportError("Native request ended early")
                    body = decode_json(raw.decode("utf-8"))
                    attempt = self.headers.get("Idempotency-Key") or str(
                        uuid4()
                    )
                    with owner.client.exchange(attempt, body) as result:
                        wire = result["body"].encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", result["content_type"])
                        self.send_header("Content-Length", str(len(wire)))
                        self.end_headers()
                        self.wfile.write(wire)
                        self.wfile.flush()
                except Exception:
                    try:
                        wire = b'{"error":{"message":"private relay refused"}}'
                        self.send_response(503)
                        self.send_header("Content-Length", str(len(wire)))
                        self.end_headers()
                        self.wfile.write(wire)
                    except OSError:
                        pass

        self.server = _HTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()
        return self

    def __exit__(self, *args):
        """Join only this frontend's owned HTTP handlers."""
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
