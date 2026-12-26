"""Checks that hold for any input, using random data and separate, simpler calculations."""

from hypothesis import given, settings
from hypothesis import strategies as st

from redpencil.engine import calculate, check

settings.register_profile("fast", max_examples=150, deadline=None)
settings.load_profile("fast")

amount = st.integers(0, 1_000_000)
units = st.integers(1, 60)
price = st.integers(1, 100)


@st.composite
def stock(draw):
    """A list of movements that never sells more than is on hand."""
    moves, on_hand = [], 0
    for _ in range(draw(st.integers(1, 8))):
        if on_hand and draw(st.booleans()):
            n = draw(st.integers(1, on_hand))
            moves.append({"type": "sale", "units": n})
            on_hand -= n
        else:
            n = draw(units)
            moves.append({"type": "purchase", "units": n, "unit_cost": draw(price)})
            on_hand += n
    return moves


def unit_by_unit(moves, newest_first):
    shelf, cost = [], 0
    for m in moves:
        if m["type"] == "purchase":
            shelf += [m["unit_cost"]] * m["units"]
        else:
            for _ in range(m["units"]):
                cost += shelf.pop() if newest_first else shelf.pop(0)
    return cost, sum(shelf)


@given(stock())
def test_cost_flow_matches_a_unit_by_unit_count(moves):
    for method, newest in (("fifo", False), ("lifo", True)):
        out = calculate("inventory.cost_flow", {"method": method, "system": "perpetual", "movements": moves}, "us_gaap")
        assert out["status"] == "ok"
        assert (out["result"]["cost_of_sales"], out["result"]["closing_inventory"]) == unit_by_unit(moves, newest)


@given(stock(), st.sampled_from(["perpetual", "periodic"]))
def test_average_keeps_total_cost_and_empties_to_zero(moves, system):
    out = calculate("inventory.cost_flow", {"method": "average", "system": system, "movements": moves}, "ifrs")
    r = out["result"]
    assert out["status"] == "ok"
    assert round(r["cost_of_sales"] + r["closing_inventory"], 2) == r["cost_available"]
    if r["closing_units"] == 0:
        assert r["closing_inventory"] == 0


@given(
    cost=st.integers(1, 1_000_000),
    residual=st.integers(0, 100),
    life=st.integers(1, 40),
    method=st.sampled_from(["straight_line", "double_declining", "sum_of_years_digits"]),
    month=st.integers(1, 12),
    convention=st.sampled_from(["monthly", "daily", "full_year"]),
)
def test_depreciation_never_passes_residual_value(cost, residual, life, method, month, convention):
    keep = cost * residual // 100
    out = calculate(
        "ppe.depreciation",
        {
            "cost": cost,
            "residual_value": keep,
            "useful_life_years": life,
            "method": method,
            "years": life + 1,
            "start_date": f"2025-{month:02d}-01",
            "first_year_end": "2025-12-31",
            "convention": convention,
        },
    )
    assert out["status"] == "ok"
    rows = out["result"]["schedule"]
    assert all(r["charge"] >= 0 and r["carrying_amount"] >= keep for r in rows)
    if method != "double_declining":
        assert rows[-1]["carrying_amount"] == keep


@given(
    profit=st.integers(-1_000_000, 1_000_000),
    ratios=st.lists(st.integers(1, 9), min_size=2, max_size=6),
    salary=amount,
    minimum=amount,
    basis=st.sampled_from(["total", "residual"]),
)
def test_partner_shares_always_add_up(profit, ratios, salary, minimum, basis):
    partners = [{"name": str(i), "ratio": r} for i, r in enumerate(ratios)]
    partners[0]["salary"] = salary
    out = calculate(
        "partnership.distribution",
        {"profit": profit, "partners": partners, "guarantee": {"partner": "0", "minimum": minimum, "basis": basis}},
    )
    assert out["status"] == "ok"
    assert round(sum(p["total"] for p in out["result"]["partners"]), 2) == profit


@given(book=st.integers(-(10**6), 10**6), items=st.lists(amount, min_size=3, max_size=3))
def test_bank_reconciliation_solves_both_ways(book, items):
    facts = {
        "unpresented_cheques": [{"amount": items[0]}],
        "outstanding_deposits": [{"amount": items[1]}],
        "cash_book_adjustments": [{"description": "Charges", "amount": -items[2]}],
    }
    bank = calculate("bank.reconciliation", {"cash_book_balance": book, **facts})["result"]["bank_statement_balance"]
    back = calculate("bank.reconciliation", {"bank_statement_balance": bank, **facts})
    assert back["result"]["cash_book_balance"] == book


@given(gross=st.integers(1, 10**6), rate=st.integers(0, 100), opening=amount)
def test_allowance_entries_balance_and_match_the_movement(gross, rate, opening):
    out = calculate("receivables.allowance", {"gross_receivables": gross, "general_rate_percent": rate, "opening_allowance": opening})
    assert out["status"] == "ok"
    assert round(opening + out["result"]["change_in_allowance"], 2) == out["result"]["closing_allowance"]


def test_bad_input_never_gives_a_number():
    good = {"cost": 100, "method": "straight_line", "years": 1, "useful_life_years": 5}
    for bad in (
        {"cost": -1},
        {"cost": "100"},
        {"cost": True},
        {"cost": float("nan")},
        {"cost": float("inf")},
        {"useful_life_years": 0},
        {"surprise": 1},
        {"residual_value": 101},
        {"start_date": "2025-02-30"},
        {"start_date": "2025-01-01", "first_year_end": "2027-12-31"},
    ):
        out = calculate("ppe.depreciation", {**good, **bad})
        assert out["status"] in ("invalid_input", "needs_input") and "result" not in out, bad
    assert calculate("nope", {})["status"] == "unknown_rule"
    assert calculate("ppe.depreciation", good, "uk_gaap")["status"] == "not_covered"
    assert calculate("ppe.depreciation", good, as_of="yesterday")["status"] == "invalid_input"
    assert calculate("ppe.depreciation", [])["status"] == "invalid_input"


def test_check_tool():
    assert (
        check("journal", {"lines": [{"account": "A", "debit": 0.1}, {"account": "B", "debit": 0.2}, {"account": "C", "credit": 0.3}]})[
            "status"
        ]
        == "ok"
    )
    out = check("financial_position", {"assets": {"Cash": 10}, "equity": {"Capital": 7}, "liabilities": {"Loan": 2}})
    assert (out["status"], out["difference"]) == ("check_failed", 1)
    assert check("total", {"parts": [1, 2], "stated_total": 4})["status"] == "check_failed"
    assert check("total", {"parts": ["1"], "stated_total": 1})["status"] == "invalid_input"
    assert check("vibes", {})["status"] == "invalid_input"
