"""Private route metadata becomes readable only after a completed publication."""

import importlib

import pytest

try:
    importlib.import_module("taskvalet")
except ModuleNotFoundError as error:
    if error.name != "taskvalet":
        raise
    pytest.skip(
        "Optional Taskvalet SDK is not installed", allow_module_level=True
    )
route = importlib.import_module(".private_api_route", __package__)


def test_unannounced_payload_cannot_be_consumed(tmp_path):
    """Existence alone never announces a complete immutable control record."""
    path = tmp_path / "owner.json"
    route._exclusive_json(path, {"identity": "original"})
    with pytest.raises(route.RunRefused, match="published"):
        route.read_json(path)


def test_publication_announces_after_private_payload(tmp_path):
    """The ready marker follows the completed payload and preserves exclusivity."""
    path = tmp_path / "owner.json"
    route.publish_json(path, {"identity": "original"})
    assert route.is_published(path)
    assert route.read_json(path) == {"identity": "original"}
    with pytest.raises(FileExistsError):
        route.publish_json(path, {"identity": "replacement"})
    assert route.read_json(path) == {"identity": "original"}


def test_failed_publication_never_announces(tmp_path, monkeypatch):
    """An interrupted first write leaves evidence but grants no readiness."""
    path = tmp_path / "owner.json"

    def interrupted(path, value):
        path.touch(mode=0o600)
        raise OSError("synthetic interrupted first publication")

    monkeypatch.setattr(route, "_exclusive_json", interrupted)
    with pytest.raises(OSError):
        route.publish_json(path, {"identity": "original"})
    assert path.exists() and not route.is_published(path)


def test_linked_ready_marker_cannot_announce(tmp_path):
    """An untrusted marker cannot certify otherwise private payload bytes."""
    path = tmp_path / "owner.json"
    route._exclusive_json(path, {"identity": "original"})
    target = tmp_path / "foreign"
    target.touch(mode=0o600)
    path.with_name(path.name + ".ready").symlink_to(target)
    with pytest.raises(route.RunRefused):
        route.is_published(path)
