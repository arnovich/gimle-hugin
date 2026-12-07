"""Fresh synthetic TLS API owned independently behind a private Unix byte route."""

from __future__ import annotations

import socket
import time
from contextlib import ExitStack
from pathlib import Path
from typing import Any

import httpx
from taskvalet.pool_store import PoolStore
from taskvalet.swarm_run import RunRefused

from .private_api_route import ControlRouteOwner
from .tls_fixture import TLSFixture


class RoutedTLSFixture(TLSFixture):
    """Keep trusted control clients Unix-only; native member access is unchanged."""

    def __init__(
        self,
        root: Path,
        instance: str,
        stack: ExitStack,
        *,
        route_seconds: int = 120,
    ) -> None:
        """Keep a fixed, earlier administrative bound within the original run cap."""
        self.route_seconds = route_seconds
        super().__init__(root, instance, stack)

    def _client_options(self) -> dict[str, Any]:
        """Carry TLS through the fixed private Unix socket without TLS termination."""
        context = self._tls_context()
        return {
            "verify": context,
            "transport": httpx.HTTPTransport(
                uds=str(self.route_socket), verify=context, trust_env=False
            ),
        }

    @property
    def server_pid(self) -> int:
        """Return the original API child, separately owned from the forwarder."""
        return self.route_owner.inventory()["processes"]["api"]

    def _start_server(self) -> None:
        """Start one owner only during fresh setup; never replace a consumed route."""
        if hasattr(self, "route_owner"):
            if self.route_owner.process.poll() is not None:
                raise RunRefused("Original control API owner is unavailable")
            return
        self.service.pools = PoolStore(self.root / "pools.sqlite3")
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(32)
        self.origin = f"https://127.0.0.1:{listener.getsockname()[1]}"
        try:
            self.route_owner = ControlRouteOwner(
                self.root,
                self.project,
                self.origin,
                listener,
                seconds=self.route_seconds,
            )
        finally:
            listener.close()
        self._process = self.route_owner.process
        self.route_socket = self.root / "api-route/api.sock"
        self.stack.callback(self._stop_server)
        cutoff = time.monotonic() + 8
        with httpx.Client(
            base_url=self.origin,
            **self._client_options(),
            trust_env=False,
            timeout=0.5,
        ) as client:
            while time.monotonic() < cutoff:
                if self.route_owner.process.poll() is not None:
                    raise RunRefused("Control API failed its original startup")
                try:
                    if client.get("/api/v1/board").status_code == 401:
                        return
                except httpx.TransportError:
                    time.sleep(0.02)
        raise RunRefused(
            "Control API did not authenticate within its startup bound"
        )

    def _stop_server(self) -> None:
        """Ask only the independently retained supervisor to stop original children."""
        self.route_owner.close()
