"""Offline host and member frontends exercising the private Unix client.

Only the host holds the real ledger and fixed fake-provider route. This is not
a production supervisor or an independently supervised cleanup guardian.
"""

import hmac
import os
import socket
import socketserver
import stat
import sys
import threading
import time
from http.server import HTTPServer
from pathlib import Path
from tempfile import mkdtemp
from typing import TYPE_CHECKING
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

if TYPE_CHECKING:
    from taskvalet.swarm_host.native_frontend import NativeFrontend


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

    def __init__(self, core, *, path: Path | None = None):
        """Retain the prepared core and create a fresh host incarnation."""
        self.core = core
        self.requested_path = path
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
        if self.requested_path is None:
            self.path = (
                Path(mkdtemp(prefix="t004-u-", dir=temporary_root)) / "r.sock"
            )
            os.chmod(self.path.parent, 0o700)
        else:
            self.path = self.requested_path
            parent = self.path.parent.lstat()
            if (
                not self.path.is_absolute()
                or ".." in self.path.parts
                or not stat.S_ISDIR(parent.st_mode)
                or parent.st_uid != os.getuid()
                or stat.S_IMODE(parent.st_mode) != 0o700
                or os.path.lexists(self.path)
            ):
                raise TransportError(
                    "New socket under a private owned parent required"
                )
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
                    if getattr(owner.core, "drop_after_settle", False):
                        raise TransportError("Synthetic loss after settlement")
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
                        if getattr(
                            owner.core, "drop_after_settle", False
                        ) and hasattr(owner.core, "delivery_loss"):
                            owner.core.delivery_loss(
                                member, envelope["request_id"]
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
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.02}
        )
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
                if self.requested_path is None:
                    self.path.parent.rmdir()
        except (OSError, TransportError):
            pass


def member_frontend(
    relay: UnixRelay, member: str, *, dialect: str | None = None, tools=None
) -> "NativeFrontend":
    """Use Taskvalet's actual native adapter with the original prepared bounds."""
    from taskvalet.swarm_host.native_frontend import (
        FrontendConfig,
        NativeFrontend,
    )

    policy = relay.core.policies[member]
    expected = "hugin" if policy.runtime == "hugin" else "codex"
    if dialect is not None and dialect != expected:
        raise ValueError("Frontend dialect differs from the original runtime")
    return NativeFrontend(
        relay.client(member),
        FrontendConfig(
            member=member,
            dialect=expected,
            model=policy.model,
            max_request_bytes=policy.max_request_bytes,
            max_output_tokens=policy.max_output_tokens,
        ),
        tools=tools,
    )
