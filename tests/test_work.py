"""The work checker: finds the root mistake, forgives what follows from it, and never passes a wrong figure."""

import random
from fractions import Fraction

import pytest

from redpencil.work import read_figure, verify_work

FACTS = {"cost": 90000, "salvage": 10000, "life": 8, "tax": "25%", "profit": 50000}


def solution(dep=10000, after=40000, tax=10000, net=30000):
    return [
        {"id": "base", "claim": 80000, "formula": "cost - salvage"},
        {"id": "dep", "claim": dep, "formula": "base / life"},
        {"id": "after", "claim": after, "formula": "profit - dep"},
        {"id": "due", "claim": tax, "formula": "after * tax"},
        {"id": "net", "claim": net, "formula": "after - due"},
    ]


def verdicts(out):
    return {s["id"]: s["verdict"] for s in out["steps"]}


def test_a_right_solution_passes():
    out = verify_work(FACTS, solution(), ["net == after - due"], "Net income is $30,000 after tax of 25%.")
    assert out["status"] == "ok" and set(verdicts(out).values()) == {"proved"} and out["answer_numbers_without_support"] == []


def test_the_root_mistake_is_told_apart_from_its_effects():
    out = verify_work(FACTS, solution(11250, 38750, 9687.5, 29062.5))
    assert out["status"] == "check_failed" and out["mistakes"] == ["dep"]
    assert verdicts(out) == {
        "base": "proved",
        "dep": "wrong",
        "after": "carried_forward",
        "due": "carried_forward",
        "net": "carried_forward",
    }
    assert out["steps"][1]["possible_cause"] == ["cost was used instead of base."] and out["steps"][4]["right_figure"] == 30000


def test_a_figure_that_was_never_used_is_shown():
    """Whoever copies the author's wrong formula hides the mistake. The unused figure gives it away."""
    steps = solution(11250, 38750, 9687.5, 29062.5)
    steps[1]["formula"] = "cost / life"
    out = verify_work(FACTS, steps)
    assert out["mistakes"] == [] and out["never_used"] == {"steps": ["base"], "facts": []}
    assert "never_used" not in verify_work(FACTS, solution())


def test_a_second_mistake_after_a_first_one():
    out = verify_work(FACTS, solution(11250, 38750, 9687.5, 48437.5))
    assert out["mistakes"] == ["dep", "net"] and out["steps"][4]["from_the_figures_shown"] == 29062.5
    assert "due was added instead of subtracted." in out["steps"][4]["possible_cause"]


def test_mistakes_that_cancel_out_are_seen():
    out = verify_work(FACTS, solution(dep=11250, after=40000))
    assert verdicts(out)["after"] == "does_not_follow" and out["mistakes"] == ["dep", "after"]


@pytest.mark.parametrize(
    "claim,formula,cause",
    [
        (12435, "a - b", "swapped"),
        (-12345, "a - b", "sign"),
        (1234500, "a - b", "100 times"),
        (37655, "a - b", "added instead"),
        (25000, "a - b", "b was left out"),
    ],
)
def test_usual_slips_are_named(claim, formula, cause):
    out = verify_work({"a": 25000, "b": 12655}, [{"id": "x", "claim": claim, "formula": formula}])
    assert out["mistakes"] == ["x"] and any(cause in c for c in out["steps"][0]["possible_cause"]), out


def test_rounding_is_not_a_mistake():
    out = verify_work(
        {"a": 100, "n": 3}, [{"id": "rate", "claim": 0.33, "formula": "1 / n"}, {"id": "x", "claim": 33, "formula": "rate * a"}]
    )
    assert verdicts(out) == {"rate": "proved", "x": "rounding"} and out["status"] == "ok"
    out = verify_work(
        {"a": 100, "n": 3}, [{"id": "rate", "claim": 0.33, "formula": "1 / n"}, {"id": "x", "claim": 35, "formula": "rate * a"}]
    )
    assert verdicts(out)["x"] == "wrong"
    assert verify_work({"a": 34, "b": 10}, [{"id": "x", "claim": 3, "formula": "a / b"}])["mistakes"] == ["x"]
    assert verify_work({"a": 34, "b": 10}, [{"id": "x", "claim": 3, "formula": "a / b", "within": 0.5}])["mistakes"] == []


def lease(claim, **more):
    inputs = {"rate_percent_per_period": {"$from": "rate"}, "periods": 5, "payment": {"$from": "rent"}, "timing": "end"}
    return [{"id": "liability", "claim": claim, "rule": "tvm.annuity", "inputs": inputs, "take": "present_value", **more}]


def test_rules_justify_steps():
    out = verify_work({"rent": 1000, "rate": 6, "n": 5}, lease("4,212.36"))
    assert out["status"] == "ok" and out["steps"][0]["sources"] and out["steps"][0]["reviewed_by_accountant"] is False
    out = verify_work({"rent": 1000, "rate": 6, "n": 5}, lease("4,465.11"))
    assert out["mistakes"] == ["liability"] and any("timing" in c or "start" in c for c in out["steps"][0]["possible_cause"]), out
    out = verify_work({"rent": 1000, "rate": 6}, lease("4,212.36", take="nothing"))
    assert verdicts(out) == {"liability": "not_supported"} and "present_value" in out["steps"][0]["why"]


def test_what_is_missing_or_invented_is_shown():
    out = verify_work(
        {"a": 10},
        [
            {"id": "x", "claim": 47, "formula": "a + 37"},
            {"id": "y", "claim": 5},
            {"id": "z", "claim": 6, "formula": "y + 1"},
            {"id": "w", "claim": 1, "formula": "q"},
        ],
    )
    assert out["numbers_not_among_the_facts"] == {"x": [37]}
    assert (
        verdicts(out) == {"x": "proved", "y": "not_supported", "z": "not_supported", "w": "not_supported"}
        and out["status"] == "check_failed"
    )
    out = verify_work({"a": 10}, [{"id": "x", "claim": 20, "formula": "a * 2"}], [], "In 2025 the total was 20.00, up 12.5%, or $3,400.")
    assert out["answer_numbers_without_support"] == ["12.5%", "$3,400"] and out["status"] == "check_failed"


def test_relations_between_figures():
    steps = [{"id": "assets", "claim": 500, "formula": "cash + stock"}, {"id": "claims", "claim": 490, "formula": "debt + equity"}]
    out = verify_work({"cash": 200, "stock": 300, "debt": 190, "equity": 300}, steps, ["assets == claims"])
    assert out["status"] == "check_failed" and out["must_hold"] == [{"relation": "assets == claims", "holds": False, "difference": 10}]


@pytest.mark.parametrize(
    "text,value",
    [("47,479.28", "47479.28"), ("(1,200)", "-1200"), ("25%", "0.25"), ("-$5.50", "-5.5"), ("$3", "3"), (0.1, "0.1"), ("−7", "-7")],
)
def test_figures(text, value):
    assert read_figure(text)[0] == Fraction(value)


ONE = [{"id": "x", "claim": 1, "formula": "a"}]


@pytest.mark.parametrize(
    "facts,steps",
    [
        ({}, []),
        ([], ONE),
        ({"a b": 1}, ONE),
        ({"a": "x"}, ONE),
        ({"a": True}, ONE),
        ({"a": None}, ONE),
        ({"a": 1}, [1]),
        ({"a": 1}, ONE * 2),
        ({"a": 1}, [{"id": "a", "claim": 1, "formula": "a"}]),
    ]
    + [
        ({"a": 1}, [{"id": "x", "formula": "a"}]),
        ({"a": 1}, [{**ONE[0], "rule": "tvm.annuity"}]),
        ({"a": 1}, [{**ONE[0], "colour": 1}]),
        ({"a": float("nan")}, ONE),
        ({"min": 1}, ONE),
    ],
)
def test_bad_input_is_refused(facts, steps):
    assert verify_work(facts, steps)["status"] == "invalid_input"


@pytest.mark.parametrize(
    "formula",
    [
        "a / 0",
        "a ** 99999",
        "sqrt(0 - a)",
        "ln(0)",
        "exp(9999)",
        "a.b",
        "open('x')",
        "a if a else a",
        "9**9**9",
        "[a]",
        "(" * 300 + "a" + ")" * 300,
        "round(a, 99)",
    ],
)
def test_bad_formulas_are_not_supported(formula):
    out = verify_work({"a": 5}, [{"id": "x", "claim": 1, "formula": formula}])
    assert out["status"] in ("check_failed", "invalid_input") and (
        out["status"] == "invalid_input" or verdicts(out) == {"x": "not_supported"}
    )


@pytest.mark.parametrize("seed", range(60))
def test_random_solutions_with_one_planted_mistake(seed):
    """Builds a chain of steps, breaks one, works the rest out from the broken figure, and asks which one it was."""
    rng = random.Random(seed)
    facts = {f"f{i}": rng.randint(2, 9999) for i in range(4)}
    true = {k: Fraction(v) for k, v in facts.items()}
    shown, steps, bad = dict(true), [], rng.randrange(8)
    for i in range(8):
        a, b, op = *rng.sample(list(true)[-5:], 2), rng.choice("++--*/")
        f = {"+": lambda x, y: x + y, "-": lambda x, y: x - y, "*": lambda x, y: x * y, "/": lambda x, y: x / y}[op]
        if op == "/" and (not true[b] or not shown[b]) or op == "*" and max(abs(true[a]), abs(true[b])) > 10**6:
            op, f = "+", lambda x, y: x + y
        name = f"s{i}"
        true[name], mine = f(true[a], true[b]), f(shown[a], shown[b])
        if i == bad:
            mine += rng.choice((-1, 1)) * (abs(mine) / rng.randint(3, 50) + 1)
        text = f"{float(mine):.8f}"
        shown[name] = Fraction(text)
        steps.append({"id": name, "claim": text, "formula": f"{a} {op} {b}"})
    out = verify_work(facts, steps)
    assert out["mistakes"] == [f"s{bad}"], out
    spoiled = {f"s{bad}"}
    for s in out["steps"]:
        name = s["id"]
        if any(x in spoiled for x in steps[int(name[1:])]["formula"].split()):
            spoiled.add(name)
        if name != f"s{bad}" and abs(shown[name] - true[name]) <= Fraction(1, 10**7):
            spoiled.discard(name)  # x + a - a is right again, and the smallest figures may count as either
            assert s["verdict"] not in ("wrong", "not_supported")
            continue
        assert s["verdict"] in (("wrong",) if name == f"s{bad}" else ("carried_forward",) if name in spoiled else ("proved", "rounding")), s


def test_every_rule_can_justify_a_step():
    """Each stored problem, claimed as it is and then claimed wrong."""
    import json
    from pathlib import Path

    seen = set()
    for path in sorted((Path(__file__).parents[1] / "datasets/testset").glob("*.json")):
        for case in json.loads(path.read_text(encoding="utf-8"))["cases"]:
            figures = [
                (k, v)
                for k, v in case.get("expected", {}).items()
                if isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) > 20
            ]
            if case["rule"] in seen or case.get("status", "ok") != "ok" or not figures:
                continue
            seen.add(case["rule"])
            take, value = figures[0]
            step = {
                "id": "x",
                "rule": case["rule"],
                "inputs": case["inputs"],
                "take": take,
                "framework": case.get("framework"),
                "as_of": case.get("as_of"),
            }
            assert verdicts(verify_work({}, [step | {"claim": value}])) == {"x": "proved"}, case["id"]
            assert verdicts(verify_work({}, [step | {"claim": round(value * 1.0371, 4)}])) == {"x": "wrong"}, case["id"]
    assert len(seen) > 250
