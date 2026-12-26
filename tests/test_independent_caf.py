"""Works out second-stage answers another way, on random problems."""

import functools
import itertools
import math
from fractions import Fraction

import numpy as np
import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st
from scipy import optimize, stats

from redpencil.engine import calculate

settings.register_profile("independent", max_examples=80, deadline=None)
settings.load_profile("independent")
near = lambda a, b, by=0.011: float(a) == pytest.approx(float(b), rel=1e-6, abs=by)  # noqa: E731
rate = st.integers(1, 30)
whole = lambda low, high: st.integers(low, high)  # noqa: E731


def run(rule, framework=None, **inputs):
    out = calculate(rule, inputs, framework)
    assert out["status"] == "ok", out
    return out["result"]


def pv(rate, flows):
    return sum(f / (1 + rate / 100) ** t for t, f in enumerate(flows))


# --- Finance ---------------------------------------------------------------------------------------


@given(whole(1, 15), whole(50, 150), whole(1, 15), whole(0, 40), st.sampled_from([1, 2, 4]))
def test_cost_of_redeemable_debt(coupon, price, years, tax, times):
    n = years * times
    assume(coupon / times * (1 - tax / 100) * n + 100 > price)
    r = run(
        "finance.cost_of_debt",
        kind="redeemable",
        interest_percent=coupon,
        market_price=price,
        years=years,
        tax_rate_percent=tax,
        payments_per_year=times,
    )
    for keep, key in ((1, "before_tax_percent"), (1 - tax / 100, "after_tax_percent")):
        c = coupon / times * keep
        x = optimize.brentq(lambda i, c=c: sum(c / (1 + i) ** t for t in range(1, n + 1)) + 100 / (1 + i) ** n - price, -0.5, 5, xtol=1e-14)
        assert near(r[key], ((1 + x) ** times - 1) * 100, 1e-5)


@given(
    whole(100, 10**6),
    st.lists(whole(-1000, 10**6), min_size=1, max_size=8),
    rate,
    whole(0, 50),
    whole(0, 1),
    whole(0, 5000),
    whole(0, 5000),
)
def test_project_appraisal(cost, income, r, tax, delay, sale, capital):
    years = len(income)
    out = run(
        "appraisal.project",
        initial_cost=cost,
        years=years,
        lines=[{"name": "Net", "amounts": income}],
        discount_rate_percent=r,
        tax_rate_percent=tax,
        tax_delay_years=delay,
        residual_value=sale,
        working_capital=[capital],
        tax_depreciation={"method": "straight_line"},
    )
    flows = np.zeros(years + 1 + delay)
    flows[0] -= cost + capital
    flows[1 : years + 1] += income
    flows[years] += sale + capital
    depreciation = (cost - sale) / years
    flows[1 + delay : years + 1 + delay] -= (np.array(income) - depreciation) * tax / 100
    assert near(out["npv"], pv(r, flows), 0.03 * (years + 2))


projects = st.lists(st.tuples(whole(1, 200), whole(-50, 300)), min_size=1, max_size=7)


@given(projects, whole(0, 700), st.booleans())
def test_capital_rationing_is_the_best_plan(rows, budget, divisible):
    out = run(
        "appraisal.capital_rationing",
        projects=[{"name": str(i), "investment": a, "npv": b} for i, (a, b) in enumerate(rows)],
        budget=budget,
        divisible=divisible,
    )
    if divisible:
        best = -optimize.linprog([-b for _, b in rows], A_ub=[[a for a, _ in rows]], b_ub=[budget], bounds=(0, 1)).fun
    else:
        best = max(
            sum(rows[i][1] for i in chosen)
            for k in range(len(rows) + 1)
            for chosen in itertools.combinations(range(len(rows)), k)
            if sum(rows[i][0] for i in chosen) <= budget
        )
    assert near(out["total_npv"], best, 0.02)


@given(
    st.tuples(whole(1, 9999), whole(90, 130), whole(90, 130), whole(0, 20), whole(0, 20), whole(1, 24)),
    st.sampled_from(["payment", "receipt"]),
)
def test_money_market_hedge_agrees_with_interest_parity(x, direction):
    amount, spot, _, foreign, home, months = x
    names = (
        ("foreign_deposit_rate_percent", "home_borrowing_rate_percent")
        if direction == "payment"
        else ("foreign_borrowing_rate_percent", "home_deposit_rate_percent")
    )
    out = run(
        "hedging.currency",
        direction=direction,
        amount=amount,
        months=months,
        spot_rate=spot / 100,
        money_market=dict(zip(names, (foreign, home))),
    )
    part = months / 1200
    assert near(out["home_currency"]["money_market"], amount * spot / 100 * (1 + home * part) / (1 + foreign * part), 0.02)


# --- Financial reporting ---------------------------------------------------------------------------


@given(st.lists(whole(0, 10**5), min_size=1, max_size=12), rate, st.sampled_from(["start", "end"]), st.sampled_from(["ifrs", "us_gaap"]))
def test_lease_liability(payments, r, timing, framework):
    assume(sum(payments) > 0)
    extra = {} if framework == "ifrs" else {"classification": "finance"}
    out = run("leases.lessee", framework, payments=payments, rate_percent_per_period=r, timing=timing, **extra)
    flows = payments if timing == "start" else [0, *payments]
    paid_now = payments[0] if timing == "start" else 0
    assert near(out["lease_liability"], pv(r, flows)) or near(out["lease_liability"], pv(r, flows) - paid_now)
    assert near(out["schedule"][-1]["liability"], 0)


@given(whole(1000, 10**6), whole(0, 15), whole(1, 15), rate)
def test_bond_amortisation(face, coupon, n, market):
    out = run(
        "instruments.amortised_cost", party="issuer", face_value=face, coupon_rate_percent=coupon, periods=n, market_rate_percent=market
    )
    price = pv(market, [0] + [face * coupon / 100] * (n - 1) + [face * coupon / 100 + face])
    assert near(out["initial_amount"], price)
    assert near(out["total_interest"], face * coupon / 100 * n + face - price, 0.02 * n + 0.02)


side = whole(0, 5000)


@given(side, side, side, side, whole(51, 100), side, st.sampled_from(["fair_value", "proportionate"]))
def test_consolidation_balances(parent_equity, parent_debt, child_equity, child_debt, percent, premium, how):
    child_equity += 1
    child_cash, paid = child_equity + child_debt, child_equity + child_debt + premium
    parent_cash = parent_equity + parent_debt
    old = min(100, child_cash - child_debt)
    extra = {"nci_fair_value": paid * (100 - percent) / 100} if how == "fair_value" and percent < 100 else {}
    out = run(
        "group.consolidate",
        "ifrs",
        parent={
            "assets": {"Cash": parent_cash, "Investment": paid},
            "liabilities": {"Loans": parent_debt},
            "equity": {"share_capital": 0, "retained_earnings": parent_cash + paid - parent_debt},
        },
        subsidiary={
            "assets": {"Cash": child_cash},
            "liabilities": {"Loans": child_debt},
            "equity": {"share_capital": old, "retained_earnings": child_cash - child_debt - old},
        },
        ownership_percent=percent,
        equity_at_acquisition={"share_capital": old, "retained_earnings": 0},
        investment_line="Investment",
        nci_method=how if percent < 100 else "proportionate",
        **extra,
    )
    grown = child_cash - child_debt - old
    nci = (extra["nci_fair_value"] if extra else old * (100 - percent) / 100) + grown * (100 - percent) / 100
    assert near(out["non_controlling_interest"], nci) and near(
        out["retained_earnings"], parent_cash + paid - parent_debt + grown * percent / 100
    )
    assert near(out["total_assets"], parent_cash + child_cash + paid + nci - grown * (100 - percent) / 100 - old)


# --- Costing ---------------------------------------------------------------------------------------


@given(whole(1, 500), whole(50, 100), whole(0, 40), whole(1, 60))
def test_learning_curve(first, percent, made, more):
    out = run("costing.learning_curve", first_time=first, learning_rate_percent=percent, total_units=made + more, units_already_made=made)
    total = lambda n: 0 if n == 0 else first * n ** (1 + math.log2(percent / 100))  # noqa: E731
    assert near(out["time_for_these_units"], total(made + more) - total(made), 0.02)


@given(st.lists(st.tuples(whole(1, 90), whole(1, 9), whole(0, 200)), min_size=1, max_size=5), whole(0, 3000))
def test_limiting_factor_is_the_best_plan(rows, available):
    out = run(
        "decisions.limiting_factor",
        available=available,
        products=[
            {"name": str(i), "price": m + 10, "variable_cost": 10, "resource_per_unit": u, "demand": d} for i, (m, u, d) in enumerate(rows)
        ],
    )
    best = -optimize.linprog(
        [-m for m, _, _ in rows], A_ub=[[u for _, u, _ in rows]], b_ub=[available], bounds=[(0, d) for _, _, d in rows]
    ).fun
    assert float(out["contribution"]) <= best + 0.01 and float(out["contribution"]) >= best - 90 - 0.01


# --- Audit -----------------------------------------------------------------------------------------


@given(st.sampled_from([1, 5, 10]), whole(3, 20), whole(0, 5))
def test_control_sample_is_the_smallest_that_works(risk, tolerable, expected):
    assume(expected * 2 <= tolerable)
    out = run("audit.control_sample_size", risk_percent=risk, tolerable_rate_percent=tolerable, expected_rate_percent=expected)
    n = next(n for n in range(1, 5000) if stats.binom.cdf(-(-n * expected // 100), n, tolerable / 100) <= risk / 100)
    assert out["sample_size"] == n


@given(whole(1, 400), whole(0, 20), st.sampled_from([1, 5, 10]))
def test_upper_failure_limit(n, k, risk):
    assume(k < n)
    out = run("audit.control_sample_result", sample_size=n, failures=k, risk_percent=risk, tolerable_rate_percent=5)
    assert near(out["upper_limit_percent"], stats.beta.ppf(1 - risk / 100, k + 1, n - k) * 100, 1e-5)


@given(whole(100, 10**5), st.sampled_from([5, 10, 20]), st.lists(st.tuples(whole(1, 90), whole(0, 100)), max_size=8))
def test_monetary_sample_limit(interval, risk, errors):
    out = run(
        "audit.monetary_sample_result",
        sampling_interval=interval,
        risk_percent=risk,
        tolerable_misstatement=10**6,
        misstatements=[{"book": b, "audited": b * (100 - t) / 100} for b, t in errors],
    )
    taints = sorted((t / 100 for _, t in errors), reverse=True)
    factor = [stats.gamma.ppf(1 - risk / 100, i + 1) for i in range(len(taints) + 1)]
    assert near(out["upper_limit"], interval * (factor[0] + sum(t * (factor[i + 1] - factor[i]) for i, t in enumerate(taints))))


@given(whole(5, 20), whole(0, 60))
def test_monetary_sample_size(risk, expected):
    out = run("audit.monetary_sample_size", book_value=10**6, tolerable_misstatement=100, risk_percent=risk, expected_misstatement=expected)
    c = float(out["confidence_factor"])
    assert near(stats.gamma.cdf(c, 1 + expected / 100 * c), 1 - risk / 100, 1e-6)


@given(st.lists(whole(-(10**6), 10**6), min_size=1, max_size=400))
def test_first_digits(amounts):
    digits = [int(str(abs(a))[0]) for a in amounts if a]
    assume(digits)
    out = run("audit.data_tests", amounts=amounts)
    found = [digits.count(d) for d in range(1, 10)]
    assert [r["found"] for r in out["first_digits"]] == found
    expected = np.log10(1 + 1 / np.arange(1, 10)) * len(digits)
    assert near(out["chi_square"], stats.chisquare(found, expected).statistic, 1e-5)


# --- Law -------------------------------------------------------------------------------------------


@given(
    st.lists(st.tuples(whole(-500, 5000), whole(1, 9), whole(0, 500), st.booleans()), min_size=2, max_size=5),
    whole(0, 20000),
    whole(0, 5000),
    st.sampled_from(["profit_share", "capital"]),
)
def test_partnership_settlement_pays_out_all_cash(rows, proceeds, debts, how):
    assume(sum(r[0] for r in rows) >= 0 and any(not r[3] and r[0] > 0 for r in rows))
    partners = [
        {"name": str(i), "capital": c, "profit_share": s, "loan": loan, "insolvent": poor} for i, (c, s, loan, poor) in enumerate(rows)
    ]
    out = run("law.partnership_settlement", partners=partners, sale_proceeds=proceeds, outside_debts=debts, insolvent_loss_shared_by=how)
    got = sum(p["receives"] - p["pays_in"] for p in out["partners"])
    assert near(got, proceeds - debts)
    assert all(p["pays_in"] == 0 for p, r in zip(out["partners"], rows) if r[3])


claim = st.tuples(st.sampled_from(["secured", "priority", "unsecured"]), whole(1, 1000), whole(1, 3))


@given(st.lists(claim, min_size=1, max_size=8), whole(0, 2000), whole(0, 2000))
def test_creditors_get_all_the_money_in_order(rows, building, other):
    claims = [
        {"name": str(i), "class": c, "amount": a, "rank": r} | ({"collateral": "B"} if c == "secured" else {})
        for i, (c, a, r) in enumerate(rows)
    ]
    out = run("law.creditor_priority", claims=claims, collateral=[{"name": "B", "value": building}], other_assets=other)
    assert near(sum(c["paid"] for c in out["claims"]) + out["left_for_owners"], building + other)
    assert all(near(c["paid"] + c["unpaid"], a) and c["unpaid"] >= 0 for c, (_, a, _) in zip(out["claims"], rows))
    if out["left_for_owners"] > 0:
        assert all(c["unpaid"] == 0 for c in out["claims"])
    if any(c["unpaid"] > 0 for c, r in zip(out["claims"], rows) if r[0] == "priority"):
        assert all(c["paid"] == 0 for c, r in zip(out["claims"], rows) if r[0] == "unsecured")


@given(whole(1, 2000), whole(1, 9), whole(0, 2000))
def test_cumulative_voting(total, seats, own):
    assume(own <= total)
    wins = lambda mine, n: n == 0 or Fraction(mine * seats, n) > Fraction((total - mine) * seats, seats - n + 1)  # noqa: E731
    out = run("law.cumulative_voting", votes_present=total, directors=seats, own_shares=own, seats_wanted=1)
    assert out["seats_certain"] == max(n for n in range(seats + 1) if wins(own, n))
    assert out["shares_needed"] == next(m for m in range(total + 2) if wins(m, 1))


# --- Databases -------------------------------------------------------------------------------------

FIELDS = "abcdef"
part = st.sets(st.sampled_from(FIELDS), min_size=1, max_size=3)


@functools.lru_cache(None)
def _closure(start, rules):
    known = set(start)
    for _ in FIELDS:
        for left, right in rules:
            if left <= known:
                known |= right
    return known


def closure(start, rules):
    return _closure(frozenset(start), tuple((frozenset(a), frozenset(b)) for a, b in rules))


@given(st.lists(st.tuples(part, part), max_size=7))
def test_normal_form(rules):
    out = run("data.normal_form", fields=list(FIELDS), dependencies=[{"from": sorted(a), "to": sorted(b)} for a, b in rules])
    superkeys = [set(c) for k in range(7) for c in itertools.combinations(FIELDS, k) if closure(c, rules) == set(FIELDS)]
    keys = [k for k in superkeys if not any(o < k for o in superkeys)]
    assert sorted(map(sorted, keys)) == sorted(map(sorted, out["candidate_keys"]))
    prime = set().union(*keys)
    everything = [(set(c), a) for k in range(7) for c in itertools.combinations(FIELDS, k) for a in closure(c, rules) - set(c)]
    second = not any(a not in prime and any(left < k for k in keys) for left, a in everything)
    third = second and all(left in superkeys or a in prime for left, a in everything)
    boyce = all(left in superkeys for left, a in everything)
    assert out["normal_form"] == ("BCNF" if boyce else "3NF" if third else "2NF" if second else "1NF")
    tables = [(set(t["key"]), set(t["fields"])) for t in out["third_normal_form_tables"]]
    assert set().union(*(f for _, f in tables)) == set(FIELDS)
    assert any(k <= f for k in keys for _, f in tables)  # nothing is lost when the tables are joined
    kept = [(set(k), f) for t in out["third_normal_form_tables"] for f in [set(t["fields"])] for k in [t["key"], *t["other_keys"]]]
    assert all(closure(k, rules) >= f for k, f in kept)
    kept += [(set(c), closure(c, rules) & f) for _, f in tables for k in range(len(f)) for c in itertools.combinations(sorted(f), k)]
    assert all(closure(left, kept) >= right for left, right in rules)  # every dependency is kept
    for key, fields in tables:  # each new table is itself in third normal form
        inside = [set(c) for k in range(len(fields) + 1) for c in itertools.combinations(sorted(fields), k) if closure(c, rules) >= fields]
        table_prime = set().union(*(k for k in inside if not any(o < k for o in inside)))
        assert key in inside
        assert all(left in inside or a in table_prime for left, a in everything if left <= fields and a in fields)
