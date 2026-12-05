"""Emergency cleanup is not equivalent to reconciled accounting."""

import pytest

pytest.importorskip("taskvalet")


def test_monitor_failure_requires_stops_without_claiming_reconciliation():
    """The kernel may be clean while the original ledger remains unavailable."""
    from .linux_recovery import verify_recovery

    receipt = {
        "complete": False,
        "resources_stopped": True,
        "trigger": {"reason": "ledger_unavailable"},
    }
    verify_recovery(
        receipt, "ledger_unavailable", units_stopped=True, unrelated_alive=True
    )
    with pytest.raises(ValueError):
        verify_recovery(
            {**receipt, "complete": True},
            "ledger_unavailable",
            units_stopped=True,
            unrelated_alive=True,
        )
    with pytest.raises(ValueError):
        verify_recovery(
            receipt,
            "ledger_unavailable",
            units_stopped=False,
            unrelated_alive=True,
        )
    with pytest.raises(ValueError):
        verify_recovery(
            receipt,
            "ledger_unavailable",
            units_stopped=True,
            unrelated_alive=False,
        )


def test_expected_corruption_does_not_skip_other_teardown(
    corrupt_recovery_stack,
):
    """Evidence of emergency stopping survives the expected failed ledger cancel."""
    from .linux_recovery import close_recovery_stack

    case = corrupt_recovery_stack
    assert close_recovery_stack(case.stack, allow_accounting_failure=True)
    assert case.observed == ["remaining_teardown_completed"]
    assert case.path.read_bytes().startswith(b"INVALID-SQLITE!!")


def test_unexpected_teardown_database_error_still_fails(corrupt_recovery_stack):
    """The expected-fault allowance cannot suppress other accounting failures."""
    import sqlite3

    from .linux_recovery import close_recovery_stack

    case = corrupt_recovery_stack
    with pytest.raises(sqlite3.DatabaseError):
        close_recovery_stack(case.stack, allow_accounting_failure=False)
    assert case.observed == ["remaining_teardown_completed"]
