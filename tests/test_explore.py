"""Goal seek, what-if tables and sensitivity on any rule."""

import pytest

from redpencil import engine
from redpencil.explore import explore

LOAN = {"amount": 100000, "rate_percent": 6, "months": 360, "finance_charges": 3000}


def test_goal_seek_is_checked_by_the_rule_itself():
    out = explore("loan.apr", LOAN, "payment", find="rate_percent", target=700)
    x = out["answers"][0]["rate_percent"]
    assert out["status"] == "ok" and engine.calculate("loan.apr", LOAN | {"rate_percent": x})["result"]["payment"] == pytest.approx(
        700, abs=1e-3
    )


def test_all_answers_are_found():
    out = explore("appraisal.npv", {"cash_flows": [-1000, 2500, -1540], "rate_percent": 10}, "npv", find="rate_percent", target=0)
    assert [round(a["rate_percent"], 4) for a in out["answers"]] == [10, 40] and "note" in out


def test_no_answer_is_said():
    out = explore(
        "tvm.annuity",
        {"payment": 1000, "rate_percent_per_period": 6, "periods": 5, "timing": "end"},
        "present_value",
        find="periods",
        target=9000,
    )
    assert out["status"] == "no_solution" and out["passes_without_reaching"][0]["from"]["periods"] == 13
    out = explore("loan.apr", LOAN, "payment", find="rate_percent", target=1)
    assert out["status"] == "no_solution" and "runs from" in out["message"]
    out = explore("loan.apr", LOAN, "payment", find="rate_percent", target=700, between=[1, 2])
    assert out["status"] == "no_solution"


def test_tables_nested_inputs_and_ranking():
    flows = {"cash_flows": [-1000, 600, 600], "rate_percent": 10}
    out = explore("appraisal.npv", flows, "npv", find="cash_flows.2", target=0)
    assert out["answers"][0]["cash_flows.2"] == pytest.approx(550, abs=0.01)
    out = explore("appraisal.npv", flows, "npv", table={"rate_percent": [5, 10], "cash_flows.1": [500, 600, 700]})
    assert len(out["rows"]) == 6 and flows["cash_flows"][1] == 600
    out = explore("appraisal.npv", flows, "npv")
    assert out["most_important_first"][0]["input"] == "cash_flows.0" and out["most_important_first"][-1]["input"] == "rate_percent"


@pytest.mark.parametrize(
    "change",
    [
        {"find": "nothing", "target": 1},
        {"find": "rate_percent"},
        {"target": 5},
        {"find": "rate_percent", "target": float("nan")},
        {"find": 5, "target": 5},
    ]
    + [{"find": "rate_percent", "target": 5, "between": b} for b in ([5, 1], [1], "ab", [0, float("inf")], [True, 5])]
    + [{"table": t} for t in ({}, [], {"rate_percent": 5}, {"rate_percent": list(range(500))}, {"a.b.c": [1]})]
    + [{"take": "x"}, {"rule_id": "none"}, {"inputs": []}, {"framework": "x"}, {"find": "rate_percent.0", "target": 5}],
)
def test_bad_questions(change):
    out = explore(**({"rule_id": "loan.apr", "inputs": LOAN, "take": "payment"} | change))
    assert out["status"] not in ("ok", "engine_error"), out


@pytest.mark.parametrize("seed", range(6))
def test_every_rule_can_be_explored(seed):
    """Turns stored problems round: from the answer back to the input."""
    import json
    import random
    from pathlib import Path

    rng, cases = random.Random(seed), []
    for path in sorted((Path(__file__).parents[1] / "datasets/testset").glob("*.json")):
        cases += [c for c in json.loads(path.read_text(encoding="utf-8"))["cases"] if c.get("status", "ok") == "ok" and "expected" in c]
    tried = back = 0
    for c in rng.sample(cases, 60):
        numbers = [k for k, v in c["inputs"].items() if isinstance(v, (int, float)) and not isinstance(v, bool) and v]
        out = engine.calculate(c["rule"], c["inputs"], c.get("framework"), c.get("as_of"))
        takes = [k for k, v in out.get("result", {}).items() if isinstance(v, (int, float)) and not isinstance(v, bool) and v]
        if not numbers or not takes:
            continue
        find, take = rng.choice(numbers), rng.choice(takes)
        found = explore(
            c["rule"], c["inputs"], take, find=find, target=out["result"][take], framework=c.get("framework"), as_of=c.get("as_of")
        )
        assert found["status"] in ("ok", "too_large"), (c["id"], find, take, found)
        tried += 1
        for a in found.get("answers", []):
            assert a[take] == pytest.approx(out["result"][take], rel=2e-6, abs=4e-6)
            back += 1
    assert tried > 15 and back >= tried * 0.8
