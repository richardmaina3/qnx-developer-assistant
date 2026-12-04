"""The run limit the user sets in the MCP client's server entry."""

import pytest

from qnx_dev_assistant.settings import DEFAULT_RUN_CEILING, RUN_CEILING_VAR, run_ceiling
from qnx_dev_assistant.validation import MAX_RUN_SECONDS


def test_the_default_limit_is_below_the_hard_maximum():
    assert run_ceiling({}) == DEFAULT_RUN_CEILING == 60 and DEFAULT_RUN_CEILING < MAX_RUN_SECONDS == 120


def test_a_set_value_is_used_with_surrounding_space_ignored():
    assert run_ceiling({RUN_CEILING_VAR: " 45 "}) == 45
    assert run_ceiling({RUN_CEILING_VAR: "120"}) == 120 and run_ceiling({RUN_CEILING_VAR: "1"}) == 1
    assert run_ceiling({RUN_CEILING_VAR: ""}) == DEFAULT_RUN_CEILING


@pytest.mark.parametrize("value", ["0", "121", "-1", "ten", "30.5", "30 s", "0x20"])
def test_a_value_that_is_not_a_whole_number_of_seconds_in_range_is_an_error_naming_the_setting(value):
    with pytest.raises(ValueError, match=f"{RUN_CEILING_VAR} must be a whole number of seconds from 1 to 120"):
        run_ceiling({RUN_CEILING_VAR: value})
