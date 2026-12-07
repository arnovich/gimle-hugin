"""Bounded local API child for synthetic TLS conformance; never configured production state."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import signal
import socket
from pathlib import Path
from typing import Any

import uvicorn
from taskvalet.api import create_app
from taskvalet.auth import Credentials
from taskvalet.compute import ComputeQueue
from taskvalet.pool_store import PoolStore
from taskvalet.service import TaskService
from taskvalet.sqlite_store import SQLiteStore
from taskvalet.swarm_run import RunLedger


class WireEvidence:
    """Record bounded path/status observations and lose only explicitly armed replies."""

    def __init__(self, app: Any, root: Path) -> None:
        """Retain only the synthetic application and private evidence directory."""
        self.app, self.root = app, root
        self.count = 0

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        """Observe bounded replies and drop only an explicitly armed success."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        self.count += 1
        if self.count > 1500 or len(scope["path"]) > 512:
            raise RuntimeError("Synthetic API request bound exceeded")
        label = hashlib.sha256(
            (scope["method"] + scope["path"]).encode()
        ).hexdigest()
        intent = self.root / "faults" / label
        lose = intent.exists()
        if lose:
            RunLedger._check_private(intent, directory=False)
            intent.unlink()
        messages = []
        status = None
        response_bytes = 0

        async def capture(message: dict) -> None:
            nonlocal status, response_bytes
            if message["type"] == "http.response.start":
                status = message["status"]
            response_bytes += len(message.get("body", b""))
            if response_bytes > 1024 * 1024:
                raise RuntimeError(
                    "Synthetic API response exceeds its bounded evidence size"
                )
            if lose:
                messages.append(message)
            else:
                await send(message)

        await self.app(scope, receive, capture)
        committed_loss = lose and status is not None and 200 <= status < 300
        event = {
            "method": scope["method"],
            "path": scope["path"],
            "lost": committed_loss,
            "status": status,
        }
        with (self.root / "wire.jsonl").open("a") as stream:
            stream.write(json.dumps(event) + "\n")
        if committed_loss:
            # The transaction completed. Send headers promising a body, then fail;
            # Uvicorn closes this actual TLS connection without a complete reply.
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [(b"content-length", b"1")],
                }
            )
            raise ConnectionResetError("Synthetic post-commit response loss")
        if lose:
            for message in messages:
                await send(message)


def main() -> None:
    """Open the exact private fixture stores and serve a passed loopback socket once."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--fd", type=int, required=True)
    parser.add_argument("--seconds", type=int, default=180)
    parser.add_argument("--owner-pid", type=int)
    parser.add_argument("--deadline-monotonic", type=float)
    parser.add_argument("--deadline-wall", type=float)
    args = parser.parse_args()
    root = args.root
    RunLedger._check_private(root, directory=True)
    if root != root.resolve() or not re.fullmatch(
        r"fixture_[a-z][a-z0-9_]{0,24}", args.project
    ):
        raise ValueError(
            "Only the private synthetic fixture origin is supported"
        )
    if not 1 <= args.seconds <= 360:
        raise ValueError("Synthetic API lifetime is bounded")
    if args.owner_pid is None:
        signal.alarm(args.seconds)
    else:
        import time

        if args.deadline_monotonic is None or args.deadline_wall is None:
            raise ValueError("Owned API requires absolute lifetime pins")
        left = min(
            args.deadline_monotonic - time.monotonic(),
            args.deadline_wall - time.time(),
        )
        if not 0 < left <= 360:
            raise ValueError("Owned API original cutoff expired")
        signal.setitimer(signal.ITIMER_REAL, left)
    if args.owner_pid is not None:
        from .private_api_route import watch_parent

        watch_parent(args.owner_pid)

    def no_outbound(*_args: Any, **_kwargs: Any) -> Any:
        raise OSError("Synthetic API cannot initiate network connections")

    socket.socket.connect = no_outbound
    socket.socket.connect_ex = no_outbound
    socket.socket.sendto = no_outbound
    socket.getaddrinfo = no_outbound
    auth = Credentials(root / "access.sqlite3", "fixture-owner")
    service = TaskService(
        {args.project: SQLiteStore(args.project, "", root / "tasks.sqlite3")},
        owner="fixture-owner",
        github=False,
        authorize=auth.authorize_command,
    )
    service.compute = ComputeQueue(root / "compute.sqlite3")
    service.pools = PoolStore(root / "pools.sqlite3")
    listener = socket.socket(fileno=args.fd)
    host, port = listener.getsockname()
    if host != "127.0.0.1":
        raise ValueError("Synthetic API requires a reserved loopback socket")
    app = create_app(
        service, auth=auth, public_origin=f"https://127.0.0.1:{port}"
    )
    server = uvicorn.Server(
        uvicorn.Config(
            WireEvidence(app, root),
            host=host,
            port=port,
            ssl_certfile=str(root / "tls/server.pem"),
            ssl_keyfile=str(root / "tls/server.key"),
            access_log=False,
            log_level="critical",
            timeout_keep_alive=1,
            timeout_graceful_shutdown=2,
            limit_concurrency=32,
        )
    )
    server.run(sockets=[listener])


if __name__ == "__main__":
    main()
