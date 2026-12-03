"""Offline macOS config-only check; never start a CLI session or listener."""

import argparse
import hashlib
import json
import os
import platform
import subprocess
import tempfile
from pathlib import Path

BINARY = Path(
    "/Applications/ChatGPT.app/Contents/Resources/codex-cli/"
    "CodexCLI.app/Contents/MacOS/codex"
)
PIN = "e1c3d034b7fd295d160d6ab412357f9c54241c8ed7a2a861f4730b8a4dd88ddb"  # pragma: allowlist secret - public executable hash
VERSION = "0.171.0-alpha.13.2"
CONTROL_PYTHON = Path(
    "/Library/Developer/CommandLineTools/Library/Frameworks/"
    "Python3.framework/Versions/3.9/Resources/Python.app/Contents/MacOS/Python"
)
PROVIDER = (
    'model_providers.taskvalet={name="Taskvalet",'
    'base_url="http://127.0.0.1:43191/v1",wire_api="responses",'
    'env_key="TASKVALET_GATEWAY_TOKEN",requires_openai_auth=false,'
    "request_max_retries=0,stream_max_retries=0,supports_websockets=false}"
)
MANAGED = [
    'model="fixture-model-not-admitted"',
    'web_search="disabled"',
    'approval_policy="never"',
    'sandbox_mode="read-only"',
    "analytics.enabled=false",
]
INVALID = {
    "invalid_wire": 'model_providers.taskvalet.wire_api="not-a-wire-api"',
    "invalid_retry_type": (
        'model_providers.taskvalet.request_max_retries="not-an-integer"'
    ),
    "invalid_websocket_type": (
        'model_providers.taskvalet.supports_websockets="not-a-boolean"'
    ),
    "unknown_root_control": "task004_unknown_control=true",
    "unknown_provider_control": (
        "model_providers.taskvalet.task004_unknown_control=true"
    ),
    "invalid_search": 'web_search="not-a-search-mode"',
    "negative_retry_count": "model_providers.taskvalet.stream_max_retries=-1",
    "missing_provider": 'model_provider="task004-missing-provider"',
    "invalid_auth_type": "model_providers.taskvalet.requires_openai_auth=1",
}
EXPECTED_ERRORS = {
    "invalid_wire": (
        "model_providers.taskvalet.wire_api",
        "unknown variant",
        "expected `responses`",
    ),
    "invalid_retry_type": (
        "model_providers.taskvalet.request_max_retries",
        "invalid type",
        "expected u64",
    ),
    "invalid_websocket_type": (
        "model_providers.taskvalet.supports_websockets",
        "invalid type",
        "expected a boolean",
    ),
    "unknown_root_control": (
        "unknown configuration field `task004_unknown_control`",
        "-c/--config override",
    ),
    "unknown_provider_control": (
        "unknown configuration field `model_providers.taskvalet.task004_unknown_control`",
        "-c/--config override",
    ),
    "invalid_search": ("web_search", "unknown variant", "not-a-search-mode"),
    "negative_retry_count": (
        "model_providers.taskvalet.stream_max_retries",
        "invalid value",
        "expected u64",
    ),
    "missing_provider": (
        "Model provider `task004-missing-provider` not found",
    ),
    "invalid_auth_type": (
        "model_providers.taskvalet.requires_openai_auth",
        "invalid type",
        "expected a boolean",
    ),
}
PROBE = r"""
import errno, json, os, socket, subprocess
from pathlib import Path
checks = {}
canary = Path(os.environ["TASK004_CANARY"])
for name, path in [
    ("personal_tree_absent", canary),
    ("data_volume_alias_absent", Path("/System/Volumes/Data") / canary.relative_to("/")),
]:
    try:
        path.read_bytes()
        checks[name] = False
    except OSError as error:
        checks[name] = error.errno == errno.ENOENT
try:
    Path("forbidden-write").write_text("synthetic")
    checks["writes_denied"] = False
except OSError as error:
    checks["writes_denied"] = error.errno in (errno.EPERM, errno.EACCES)
for name, operation in [("connect_denied", "connect"), ("listen_denied", "bind")]:
    try:
        with socket.socket() as sock:
            getattr(sock, operation)(("127.0.0.1", 9 if operation == "connect" else 0))
        checks[name] = False
    except OSError as error:
        checks[name] = error.errno in (errno.EPERM, errno.EACCES)
try:
    subprocess.run(["/usr/bin/true"], check=True)
    checks["helpers_denied"] = False
except OSError as error:
    checks["helpers_denied"] = error.errno in (errno.EPERM, errno.EACCES)
checks["environment_sanitized"] = set(os.environ) <= {
    "PATH", "TMPDIR", "TASK004_CANARY", "LC_CTYPE", "__CF_USER_TEXT_ENCODING",
}
checks["environment_key_names"] = sorted(os.environ)
print(json.dumps(checks, sort_keys=True))
"""


def policy(executable: Path) -> str:
    """Hide personal trees with ENOENT; prohibit network, writes and helpers."""
    return (
        "(version 1) (allow default) (deny network*) (deny file-write*) "
        "(deny process-fork) (deny process-exec) "
        f"(allow process-exec (literal {json.dumps(str(executable))})) "
        '(deny mach-lookup (global-name "com.apple.securityd")) '
        "(deny file-read* file-test-existence (with errno ENOENT) "
        '(subpath "/Users") (subpath "/System/Volumes/Data/Users") '
        '(subpath "/Library/Keychains") (subpath "/private/var/root"))'
    )


def invoke(
    executable: Path,
    args: list[str],
    runtime: Path,
    extras: dict[str, str],
) -> dict:
    """Invoke one pinned mode with sanitized descriptors and environment."""
    rules = policy(executable)
    result = subprocess.run(
        ["/usr/bin/sandbox-exec", "-p", rules, str(executable), *args],
        cwd=runtime,
        env={"PATH": os.defpath, "TMPDIR": str(runtime / "tmp"), **extras},
        capture_output=True,
        text=True,
        timeout=15,
        stdin=subprocess.DEVNULL,
        close_fds=True,
        start_new_session=True,
    )
    return {
        "executable": str(executable),
        "args": args,
        "policy": rules,
        "exit": result.returncode,
        "stdout": result.stdout,
        "stderr": result.stderr,
    }


def configuration_result_matches(name: str, result: dict) -> bool:
    """Judge captured config-only output without invoking a subprocess."""
    try:
        payload = json.loads(result["stdout"])
    except (KeyError, TypeError, json.JSONDecodeError):
        return False
    if not isinstance(payload, dict):
        return False
    if name == "managed":
        return (
            result["exit"] == 0
            and payload.get("appServerVersion") == VERSION
            and "configRequirements" in payload
        )
    error = payload.get("error")
    data = error.get("data") if isinstance(error, dict) else None
    expected = EXPECTED_ERRORS.get(name)
    return (
        type(result.get("exit")) is int
        and result["exit"] == 1
        and isinstance(data, dict)
        and data.get("reason") == "configLoad"
        and isinstance(data.get("detail"), str)
        and expected is not None
        and all(marker in data["detail"] for marker in expected)
    )


def check(evidence_directory: Path) -> dict:
    """Validate configuration syntax and sandbox controls, not runtime egress."""
    if platform.system() != "Darwin":
        raise RuntimeError("This check requires the pinned macOS runtime")
    if hashlib.sha256(BINARY.read_bytes()).hexdigest() != PIN:
        raise RuntimeError("Pinned CLI bytes changed; no process started")
    if not CONTROL_PYTHON.is_file():
        raise RuntimeError("The explicit control interpreter is unavailable")
    evidence_directory = evidence_directory.resolve()
    evidence_directory.relative_to("/Users")
    evidence_directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (
        tempfile.TemporaryDirectory(
            prefix="task004-config-", dir="/private/tmp"
        ) as temporary,
        tempfile.NamedTemporaryFile(
            dir=evidence_directory, prefix="synthetic-canary-"
        ) as canary,
    ):
        canary.write(b"synthetic canary, not a credential")
        canary.flush()
        alias = Path("/System/Volumes/Data") / Path(canary.name).relative_to(
            "/"
        )
        if not alias.is_file():
            raise RuntimeError("The synthetic canary alias does not exist")
        runtime = Path(temporary)
        (runtime / "tmp").mkdir()
        probe = runtime / "probe.py"
        probe.write_text(PROBE)
        control = invoke(
            CONTROL_PYTHON,
            ["-I", "-S", str(probe)],
            runtime,
            {"TASK004_CANARY": canary.name},
        )
        if control["exit"] != 0:
            raise RuntimeError("Isolation control could not execute")
        checks = json.loads(control["stdout"])
        if any(
            value is not True
            for name, value in checks.items()
            if name != "environment_key_names"
        ):
            raise RuntimeError("Isolation controls failed; CLI check refused")
        common = [
            "--strict-config",
            "-c",
            'model_provider="taskvalet"',
            "-c",
            PROVIDER,
        ]
        records = []
        for name, override in {"managed": None, **INVALID}.items():
            if hashlib.sha256(BINARY.read_bytes()).hexdigest() != PIN:
                raise RuntimeError(
                    "Pinned CLI changed during configuration check"
                )
            settings = MANAGED + ([override] if override else [])
            options = [item for setting in settings for item in ("-c", setting)]
            result = invoke(
                BINARY,
                common + options + ["app-server", "--print-startup-config"],
                runtime,
                {"TASKVALET_GATEWAY_TOKEN": "fixture-only-not-a-provider-key"},
            )
            passed = configuration_result_matches(name, result)
            records.append({"name": name, "expected_result": passed, **result})
        if hashlib.sha256(BINARY.read_bytes()).hexdigest() != PIN:
            raise RuntimeError("Pinned CLI changed during configuration check")
        report = {
            "scope": "macOS configuration-only validation; no native session",
            "binary_version": VERSION,
            "binary_sha256": PIN,
            "binary_origin": str(BINARY),
            "execution": (
                "Installed bundle read-only, hash checked before every case and "
                "after the matrix; fresh temporary cwd, personal paths masked"
            ),
            "script_sha256": hashlib.sha256(
                Path(__file__).read_bytes()
            ).hexdigest(),
            "runtime_directory": str(runtime),
            "runtime_cleanup": "Temporary directory removed on return",
            "control_probe_source": PROBE,
            "control_probe": control,
            "isolation_checks": checks,
            "configuration_cases": records,
            "all_expected_results": all(
                item["expected_result"] for item in records
            ),
            "limitations": [
                "Personal-path mask, not a whole-filesystem allowlist/chroot",
                "Control probe uses a different sole permitted executable",
                "System read access and untested IPC are not fully confined",
                "Accepted config does not prove effective provider behavior",
                "Native model/tool loop and Linux profile remain unqualified",
            ],
        }
    return report


def main() -> None:
    """Save credential-free evidence without editing Taskvalet or runtime state."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-directory", required=True, type=Path)
    args = parser.parse_args()
    report = check(args.evidence_directory)
    destination = args.evidence_directory / "codex-isolated-configuration.json"
    destination.write_text(json.dumps(report, indent=2) + "\n")
    destination.chmod(0o600)
    print(destination)
    if not report["all_expected_results"]:
        raise SystemExit(
            "Unexpected configuration result; inspect the evidence"
        )


if __name__ == "__main__":
    main()
