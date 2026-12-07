"""Fresh heartbeat reads tolerate atomic publication without trusting old authority."""

import importlib
import os
from pathlib import Path

import pytest

try:
    importlib.import_module("taskvalet")
except ModuleNotFoundError as error:
    if error.name != "taskvalet":
        raise
    pytest.skip(
        "Optional Taskvalet SDK is not installed", allow_module_level=True
    )
save_private = importlib.import_module(
    "taskvalet.swarm_host.notebook_profile"
).save_private
RunRefused = importlib.import_module("taskvalet.swarm_run").RunRefused
route = importlib.import_module(".private_api_route", __package__)


def test_opened_old_heartbeat_reopens_current_path(heartbeat_case, monkeypatch):
    """An atomic replacement after open cannot falsely fence a healthy owner."""
    c = heartbeat_case
    original = os.open
    used = []

    def replaced(path, *args, **kwargs):
        fd = original(path, *args, **kwargs)
        if Path(path) == c.path and not used:
            used.append(True)
            save_private(c.path, c.value)
        return fd

    monkeypatch.setattr(os, "open", replaced)
    route.check_heartbeat(c.root, c.owner, c.scope)
    assert used


@pytest.mark.parametrize("at", [1, 2])
def test_replacement_after_stat_cannot_return_old_authority(
    heartbeat_case, monkeypatch, at
):
    """Current-path identity must be checked after descriptor inspection and read."""
    c = heartbeat_case
    inode = c.path.stat().st_ino
    original = os.fstat
    count = [0]

    def replaced(fd):
        info = original(fd)
        if info.st_ino == inode:
            count[0] += 1
            if count[0] == at:
                save_private(c.path, {**c.value, "owner_sha256": "f" * 64})
        return info

    monkeypatch.setattr(os, "fstat", replaced)
    with pytest.raises(RunRefused):
        route.check_heartbeat(c.root, c.owner, c.scope)
    assert count[0] >= at


def test_continuous_replacement_is_bounded(heartbeat_case, monkeypatch):
    """No observation is accepted when every opened inode is superseded."""
    c = heartbeat_case
    original = os.open
    count = [0]

    def replaced(path, *args, **kwargs):
        fd = original(path, *args, **kwargs)
        if Path(path) == c.path:
            count[0] += 1
            save_private(c.path, c.value)
        return fd

    monkeypatch.setattr(os, "open", replaced)
    with pytest.raises((RunRefused, ValueError)):
        route.check_heartbeat(c.root, c.owner, c.scope)
    assert 1 <= count[0] <= 3


@pytest.mark.parametrize(
    "bad", ["hardlink", "symlink", "permissions", "in_place"]
)
def test_private_heartbeat_safety_checks_remain(
    heartbeat_case, monkeypatch, bad
):
    """Atomic publication tolerance never accepts unsafe or in-place observations."""
    c = heartbeat_case
    if bad == "hardlink":
        os.link(c.path, c.path.with_name("other-link"))
    elif bad == "symlink":
        other = c.path.with_name("other.json")
        c.path.rename(other)
        c.path.symlink_to(other)
    elif bad == "permissions":
        c.path.chmod(0o644)
    else:
        original = os.fstat
        changed = []
        inode = c.path.stat().st_ino

        def modify(fd):
            info = original(fd)
            if info.st_ino == inode and not changed:
                changed.append(True)
                with c.path.open("ab") as stream:
                    stream.write(b" ")
            return info

        monkeypatch.setattr(os, "fstat", modify)
    with pytest.raises((OSError, RunRefused)):
        route.check_heartbeat(c.root, c.owner, c.scope)


def test_heartbeat_read_does_not_renew_caller_cutoff(heartbeat_case):
    """Even a valid stable heartbeat cannot turn an expired read into a fresh window."""
    with pytest.raises(RunRefused, match="bounded fresh read"):
        route.check_heartbeat(
            heartbeat_case.root,
            heartbeat_case.owner,
            heartbeat_case.scope,
            deadline=0,
        )


def test_private_heartbeat_rejects_foreign_owner(heartbeat_case, monkeypatch):
    """A different file owner never gains the original process authority."""
    expected = os.getuid()
    monkeypatch.setattr(os, "getuid", lambda: expected + 1)
    with pytest.raises(RunRefused):
        route.check_heartbeat(
            heartbeat_case.root, heartbeat_case.owner, heartbeat_case.scope
        )
