"""Judge configuration-check evidence without executing the CLI."""

import pytest

from .check_cli_configuration import INVALID, configuration_result_matches


@pytest.mark.parametrize("name", list(INVALID))
def test_unrelated_config_failure_never_passes_negative_control(
    name, unrelated_config_error
):
    """A generic configLoad failure cannot establish a setting's validation."""
    assert not configuration_result_matches(name, unrelated_config_error)
