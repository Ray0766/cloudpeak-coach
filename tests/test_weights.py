"""config.yaml's score weights (config.DEFAULTS["weights"]) reach the modules that score: the defaults
are the modules' own values, an override changes the scores, a bad entry is reported and left out.
Synthetic data."""

import pytest

import cloudpeak.augments as augments
import cloudpeak.comps as comps
import cloudpeak.econ as econ
from cloudpeak.config import DEFAULTS, apply_weights

from test_integrate import inp
from cloudpeak.panel import Panel

MODULES = {"comps": comps, "augments": augments, "econ": econ}


@pytest.fixture
def restore():
    yield
    apply_weights({"weights": DEFAULTS["weights"]})


def test_the_defaults_are_the_modules_own_values():
    for mod_name, values in DEFAULTS["weights"].items():
        for name, value in values.items():
            got = getattr(MODULES[mod_name], name)
            assert (list(got) if isinstance(got, tuple) else got) == pytest.approx(value), f"{mod_name}.{name}"
    assert augments.STRENGTH_TABLE == augments.strength_table(DEFAULTS["weights"]["augments"]["STRENGTH_STEP"])


def test_an_override_moves_the_scores_and_bad_entries_are_reported(restore):
    before = Panel().build(inp())["comps"]
    beta = next(r for r in before["ranked"] if r["key"] == "blitz:beta")
    assert beta["breakdown"]["emblems"]["points"] > 0
    skipped = apply_weights({"weights": {"comps": {"W_EMBLEM": 0, "NOPE": 1, "CARRY_RAMP": "3-1"},
                                         "augments": {"STRENGTH_STEP": 0.15, "FIT_CAP": "x"}, "other": {}}})
    assert sorted(skipped) == ["augments.FIT_CAP", "comps.CARRY_RAMP", "comps.NOPE", "other"]
    after = Panel().build(inp())["comps"]
    beta = next(r for r in after["ranked"] if r["key"] == "blitz:beta")
    assert beta["breakdown"]["emblems"]["points"] == 0
    assert augments.STRENGTH_TABLE["danger"]["tempo"] == pytest.approx(-0.30)
    assert augments.STRENGTH_TABLE_TEXT[0]["shift"]["即战力"] == pytest.approx(-0.30)
    assert comps.CARRY_RAMP == ("3-1", "4-1") and augments.FIT_CAP == 0.45  # the bad entries left them alone


@pytest.mark.parametrize("ramp", [["x", "4-1"], ["4-1", "3-1"], ["3-1", "3-1"], ["3-1", "4"]])
def test_a_carry_ramp_that_is_not_two_rising_stages_is_reported_and_left_out(restore, ramp):
    """Two strings that are not stages would switch the missing-carry discount off without a word."""
    assert apply_weights({"weights": {"comps": {"CARRY_RAMP": ramp}}}) == ["comps.CARRY_RAMP"]
    assert comps.CARRY_RAMP == ("3-1", "4-1") and comps.carry_ramp("5-1") == 1.0
    assert apply_weights({"weights": {"comps": {"CARRY_RAMP": ["2-1", "3-5"]}}}) == [] and comps.CARRY_RAMP == ("2-1", "3-5")


def test_the_item_weights_and_their_ramp_come_from_the_config_and_a_falling_ramp_is_reported(restore):
    assert comps.items_weight("3-2", 2)["weight"] == pytest.approx(0.6)
    assert apply_weights({"weights": {"comps": {"W_ITEMS_EARLY": 0.9, "ITEM_RAMP": ["4-6", "4-1"]}}}) == ["comps.ITEM_RAMP"]
    assert comps.items_weight("3-2", 2)["weight"] == pytest.approx(0.9) and comps.ITEM_RAMP == ("4-1", "4-6")
    assert apply_weights({"weights": {"comps": {"ITEM_RAMP": ["3-1", "3-5"], "ITEM_COMMIT_MIN": 3}}}) == []
    assert comps.items_weight("3-3", 2)["weight"] == pytest.approx(comps.W_ITEMS)  # two items: under the new minimum
