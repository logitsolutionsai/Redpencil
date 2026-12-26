"""Breaks known problems in every place: the engine may refuse, but must never fail."""

import copy
import json
from collections import defaultdict
from pathlib import Path

import pytest

from redpencil import engine

CASES = defaultdict(list)
for path in sorted((Path(__file__).parents[1] / "datasets/testset").glob("*.json")):
    for case in json.loads(path.read_text(encoding="utf-8"))["cases"]:
        CASES[case["rule"]].append(case)


def places(value, path=()):
    if path:
        yield path
    for key, inner in value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ():
        yield from places(inner, (*path, key))


def broken(inputs):
    """Copies of the inputs with one part removed, zero, negative or huge."""
    for *way, last in places(inputs):
        for new in ("remove", 0, -1, 10**12):
            x = copy.deepcopy(inputs)
            spot = x
            for key in way:
                spot = spot[key]
            if new == "remove":
                del spot[last]
            elif isinstance(spot[last], (int, float)) and not isinstance(spot[last], bool):
                spot[last] = new
            else:
                continue
            yield x


@pytest.mark.parametrize("rule", sorted(CASES))
def test_broken_inputs_never_crash_a_rule(rule):
    for case in CASES[rule][:4]:
        for inputs in broken(case["inputs"]):
            out = engine.calculate(rule, inputs, case.get("framework"), case.get("as_of"))
            assert out["status"] != "engine_error", inputs
            json.dumps(out, allow_nan=False)


def test_fractions_of_a_cent_do_not_fail_a_check():
    inputs = {
        "earlier_percent": 30,
        "earlier_kind": "associate",
        "earlier_carrying_amount": 320,
        "earlier_fair_value": 400 / 3,
        "bought_percent": 50,
        "price_paid": 2101 / 3,
        "net_assets_fair_value": 1000,
        "nci_method": "proportionate",
    }
    out = engine.calculate("group.step_acquisition", inputs, "ifrs")
    assert out["status"] == "ok" and "rounded to cents" in out["assumptions"][-1]
    lines = [{"account": "A", "debit": 10, "credit": 0}, {"account": "B", "debit": 0, "credit": 9.99}]
    assert engine.check("journal", {"lines": lines})["status"] == "check_failed"


def test_whole_numbers_may_be_written_as_decimals_and_dates_have_limits():
    steel = {"name": "Steel", "scope": 1.0, "amount": 5, "kg_per_unit": 1900}
    assert engine.calculate("emissions.inventory", {"activities": [steel]})["result"]["scope_1"] == 9.5
    far = {"percent": 6, "holder": "institution", "event_date": "9999-12-31"}
    assert engine.calculate("securities.ownership_report", far)["status"] == "invalid_input"
