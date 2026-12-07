"""Optional SDK absence skips integration tests; broken SDK imports stay failures."""

import importlib.abc
import runpy
import sys
from pathlib import Path

import pytest

MODULES = (
    "test_archive_tls.py",
    "test_private_api_route.py",
    "test_route_heartbeat.py",
    "test_route_publication.py",
    "test_tls_cleanup.py",
    "test_tls_transport.py",
)


@pytest.mark.parametrize("module", MODULES)
@pytest.mark.parametrize("failure", ["absent", "dependency", "import-error"])
def test_only_missing_root_sdk_skips(module, failure, monkeypatch):
    """An import failure inside an installed SDK must never become a quiet skip."""
    for name in list(sys.modules):
        if name == "taskvalet" or name.startswith("taskvalet."):
            monkeypatch.delitem(sys.modules, name)
    expected = (
        ImportError("synthetic broken SDK")
        if failure == "import-error"
        else ModuleNotFoundError(
            "synthetic missing module",
            name="taskvalet" if failure == "absent" else "sdk_dependency",
        )
    )

    class RefusedSDK(importlib.abc.MetaPathFinder):
        """Emulate the precise root-import failure without replacing installed files."""

        def find_spec(self, fullname, path=None, target=None):
            if fullname == "taskvalet":
                raise expected
            return None

    monkeypatch.setattr(sys, "meta_path", [RefusedSDK(), *sys.meta_path])
    try:
        runpy.run_path(str(Path(__file__).with_name(module)))
    except BaseException as error:
        if failure == "absent":
            assert isinstance(error, pytest.skip.Exception)
        else:
            assert error is expected
    else:
        pytest.fail("SDK import failure was not enforced")
