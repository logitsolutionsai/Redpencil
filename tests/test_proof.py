"""The prover must never prove something false. Every verdict is attacked with figures that fit the facts."""

import random
from fractions import Fraction

import pytest

from redpencil import proof
from redpencil.proof import System, check_proof, holds, prove


@pytest.mark.parametrize(
    "facts,claim",
    [
        (
            ["roe == ni/equity", "margin == ni/sales", "turnover == sales/assets", "leverage == assets/equity"],
            "roe == margin * turnover * leverage",
        ),
        (["revenue == 100", "costs >= 60", "costs <= 80", "profit == revenue - costs"], "20 <= profit <= 40"),
        (["price > 0", "units > 0", "variable < price"], "units * (price - variable) > 0"),
        ([], "(a + b)**2 == a**2 + 2*a*b + b**2"),
        ([], "a**2 + b**2 >= 2*a*b"),
        (["r > 0"], "1/(1+r) + 1/(1+r)**2 == (1 - 1/(1+r)**2) / r"),
        (["x > 0"], "x != 0"),
        (["debt >= 0", "ebitda > 0", "debt <= 3 * ebitda"], "debt / ebitda <= 3"),
        (
            ["current_assets > current_liabilities", "current_liabilities > 0", "p > 0", "p < current_liabilities"],
            "current_assets * current_liabilities > 0",
        ),
        (["wacc == e/(d+e)*ke + d/(d+e)*kd", "d == e", "e > 0", "ke == 10%", "kd == 6%"], "wacc == 8%"),
        (["a == 1,000", "b = $250"], "a - b ≥ 750"),
        (["0 < x < 1 and y == 1 - x"], "y > 0"),
    ],
)
def test_true_statements_are_proved(facts, claim):
    out = prove(facts, claim)
    assert out["verdict"] == "proved", out


@pytest.mark.parametrize(
    "facts,claim",
    [
        (["revenue == 100", "costs >= 60", "profit == revenue - costs"], "profit > 50"),
        (["x == 5"], "x != 5"),
        (["x > 3"], "x == 2"),
        (["a == b", "b == c"], "a != c"),
    ],
)
def test_false_statements_are_refuted(facts, claim):
    assert prove(facts, claim)["verdict"] == "refuted"


@pytest.mark.parametrize(
    "facts,claim", [(["x >= 0"], "x > 0"), ([], "x / y == x / z"), (["a > b"], "a*c > b*c"), (["a > b"], "a**2 > b**2"), ([], "roe == ni")]
)
def test_open_statements_come_with_checked_examples(facts, claim):
    out = prove(facts, claim)
    assert out["verdict"] == "not_proved"
    world = {k: Fraction(str(v)) if not isinstance(v, str) else Fraction(v.split()[0]) for k, v in out["claim_is_false_when"].items()}
    assert all(holds(f, world) for f in facts) and not holds(claim, world)


def test_contradictions_are_named():
    out = prove(["assets == 500", "liabilities == 300", "equity == 150", "assets == liabilities + equity", "cash == 20"], "cash > 0")
    assert out["verdict"] == "facts_conflict" and len(out["conflict"]) == 4 and "cash == 20" not in out["conflict"]
    assert prove(["x > 1", "x < 1"], "1 == 1")["verdict"] == "facts_conflict"
    assert prove(["x == 5", "x != 5"], "x == 5")["verdict"] == "facts_conflict"


RECORDS = ["opening + purchases - closing == cogs", "sales - cogs == gross", "gross == 25% * sales", "sales == 80,000", "opening == 5,000"]


def test_incomplete_records():
    out = prove([*RECORDS, "closing == 7,000"], find="purchases")
    assert out["verdict"] == "determined" and out["value"] == 62000
    out = prove(RECORDS, find="purchases")
    assert out["verdict"] == "not_determined" and out["would_settle_it"] == ["closing"]
    out = prove([*RECORDS, "closing >= 6,000", "closing <= 7,000"], find="purchases")
    assert (out["lowest"], out["highest"]) == (61000, 62000)
    assert prove(["2*x + y == 7", "x - y == 2"], find="x * 10")["value"] == 30


@pytest.mark.parametrize(
    "facts,options",
    [
        (["x"], {"claim": "x > 0"}),
        ([], {"claim": "x"}),
        ([], {}),
        ([], {"claim": "1 == 1", "find": "x"}),
        ("x == 1", {"claim": "x == 1"}),
        ([1], {"claim": "x == 1"}),
    ]
    + [
        ([], {"claim": c})
        for c in (
            "__import__('os') == 1",
            "x.y == 1",
            "x[0] == 1",
            "(lambda: 1) == 1",
            "min(x) == 1",
            "x == 'a'",
            "x == 1e5",
            "x == 0x10",
            "x ** y == 1",
            "x ** 0.5 == 1",
            "1/0 == 1",
            "net income == 1",
            "",
            "x" * 2000 + " == 1",
            "é == 1",
            "x in y",
            "x == True",
        )
    ],
)
def test_nonsense_is_refused(facts, options):
    assert prove(facts, **options)["status"] == "invalid_input"


@pytest.mark.parametrize(
    "claim", ["(a+b+c+d+e+f)**60 == 1", "(" * 400 + "x" + ")" * 400 + " == 1", "((((x**100)**100)**100)**100) == 1", "-" * 900 + "x == 1"]
)
def test_huge_formulas_end_quickly(claim):
    assert prove([], claim)["status"] in ("too_large", "invalid_input", "ok")


def _random_case(rng):
    names = "abcd"[: rng.randint(2, 4)]
    side = lambda: " + ".join(f"{rng.randint(-4, 4)}*{v}" for v in rng.sample(names, rng.randint(1, len(names)))).replace("+ -", "- ")  # noqa: E731
    facts = [f"{side()} {rng.choice(['==', '>=', '<=', '>', '<', '>='])} {rng.randint(-9, 9)}" for _ in range(rng.randint(1, 5))]
    return names, facts, f"{side()} {rng.choice(['==', '>=', '<=', '>', '<', '!='])} {rng.randint(-9, 9)}"


@pytest.mark.parametrize("seed", range(40))
def test_verdicts_agree_with_linear_programming(seed):
    """scipy decides the same questions by another method."""
    import numpy as np
    from scipy.optimize import linprog

    rng = random.Random(seed)
    for _ in range(15):
        names, facts, claim = _random_case(rng)
        rows = {"ub": [], "eq": []}
        bounds = [(None, None)] * len(names) + [(0, 1)]

        def row(text, strict_gap=True, names=names):
            (a, kind, b), *_ = proof.comparisons(text)
            poly, k, _ = System([]).normal(a, kind, b)
            line = [-float(poly.get(((v, 1),), 0)) for v in names]
            return line + [1.0 if k == ">" and strict_gap else 0.0], float(poly.get((), 0)), k

        for f in facts:
            line, c, k = row(f)
            rows["eq" if k == "==" else "ub"].append((line, c))

        def gap(extra, rows=rows, bounds=bounds, names=names):
            ub, eq = rows["ub"] + [e for e in extra if e], rows["eq"]
            out = linprog(
                [0] * len(names) + [-1],
                A_ub=np.array([r for r, _ in ub]) if ub else None,
                b_ub=[c for _, c in ub] if ub else None,
                A_eq=np.array([r for r, _ in eq]) if eq else None,
                b_eq=[c for _, c in eq] if eq else None,
                bounds=bounds,
            )
            return out.x[-1] if out.status == 0 else -1

        verdict = prove(facts, claim)["verdict"]
        possible = gap([]) > 1e-7
        if not possible:
            assert verdict == "facts_conflict", (facts, claim)
            continue
        line, c, kind = row(claim)
        less, more = ([-x for x in line[:-1]] + [1.0], -c), (line[:-1] + [1.0], c)
        weak = lambda r: (r[0][:-1] + [0.0], r[1])  # noqa: E731
        above, below, equal_or_above, equal_or_below = (gap([r]) > 1e-7 for r in (more, less, weak(more), weak(less)))
        can_be_false = {">=": below, ">": equal_or_below, "==": above or below, "!=": equal_or_above and equal_or_below}[kind]
        can_be_true = {">=": equal_or_above, ">": above, "==": equal_or_above and equal_or_below, "!=": above or below}[kind]
        want = "not_proved" if can_be_false and can_be_true else "proved" if can_be_true else "refuted"
        assert verdict == want, (facts, claim, verdict, want)


@pytest.mark.parametrize("seed", range(30))
def test_nothing_false_is_proved_about_products(seed):
    """Random statements with products and quotients, tested against many figures that fit the facts."""
    rng = random.Random(seed)
    for _ in range(8):
        parts = ["a", "b", "c", "a*b", "a/b", "b*c", "a**2", "(a+b)/c", "a*b/c", "1/a", "2", "3"]
        side = lambda parts=parts: f"{rng.choice(parts)} {rng.choice('+-*')} {rng.choice(parts)}"  # noqa: E731
        kinds = ["==", ">=", "<=", ">", "<"]
        facts = [f"{side()} {rng.choice(kinds[1:])} {rng.choice(parts)}" for _ in range(rng.randint(0, 3))] + rng.sample(
            ["a > 0", "b > 0", "c > 0", "a >= 1", "b < a"], rng.randint(0, 3)
        )
        claim = f"{side()} {rng.choice(kinds)} {side()}"
        out = prove(facts, claim)
        if out["status"] != "ok" or out["verdict"] == "not_proved":
            continue
        for _ in range(300):
            world = {v: Fraction(rng.randint(-8, 12), rng.choice((1, 2, 5))) for v in "abc"}
            try:
                if not all(holds(f, world) for f in facts):
                    continue
                truth = holds(claim, world)
            except ZeroDivisionError:
                continue
            assert out["verdict"] != "facts_conflict", (facts, world)
            assert truth is (out["verdict"] == "proved"), (facts, claim, world, out)


def test_random_text_never_crashes_the_checkers():
    from redpencil.work import verify_work

    parts = "a b 1 0 5% 1,000 a*b (a a) ** /0 == <= > != and or not lambda 'x' a**99 a/b - é min(a,b) a==b 1e9 0.1".split()
    rng = random.Random(7)
    text = lambda n: " ".join(rng.choice(parts) for _ in range(rng.randint(1, n)))  # noqa: E731
    for _ in range(3000):
        assert "status" in prove([text(5) for _ in range(rng.randint(0, 3))], text(6))
        assert "status" in verify_work(
            {"a": rng.choice((1, 0, "7%", 1e30, "x"))}, [{"id": "x", "claim": rng.choice((1, None, "(3)")), "formula": text(5)}]
        )
    assert prove(["x == 2"], "y ** x == 4")["status"] in ("ok", "invalid_input")


def test_the_checker_rejects_tampered_proofs():
    facts = ["costs <= 80", "revenue >= 100"]
    system = System(facts)
    (poly, kind, _), *_ = proof._claims(system, "revenue - costs >= 20")
    good = [(Fraction(1), [0]), (Fraction(1), [1])]
    assert check_proof(system, (poly, kind), good)
    for bad in ([], good[:1], [(Fraction(2), [0]), good[1]], [(Fraction(-1), [0]), good[1]], [(Fraction(1), ["costs"]), good[1]]):
        try:
            assert not check_proof(system, (poly, kind), bad)
        except proof.Stop:
            pass
    (poly, kind, _), *_ = proof._claims(system, "revenue - costs > 20")
    assert not check_proof(system, (poly, kind), good)
