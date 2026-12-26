"""Works out third-stage answers another way, on random problems."""

import calendar
import itertools
import math
from datetime import date, timedelta

import numpy as np
import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st
from scipy import optimize, stats

from redpencil.engine import calculate
from redpencil.rules.us_planning import UNDERPAYMENT_RATES

settings.register_profile("independent", max_examples=80, deadline=None)
settings.load_profile("independent")
near = lambda a, b, by=1e-4: float(a) == pytest.approx(float(b), rel=1e-6, abs=by)  # noqa: E731
whole = lambda low, high: st.integers(low, high)  # noqa: E731
many = lambda of, low, high: st.lists(of, min_size=low, max_size=high)  # noqa: E731
N = stats.norm.cdf


def run(rule, framework=None, **inputs):
    out = calculate(rule, inputs, framework)
    assert out["status"] == "ok", out
    return out["result"]


# --- Options, bonds and portfolios -----------------------------------------------------------------


def black_scholes(kind, s, k, t, r, v, q=0.0):
    d1 = (math.log(s / k) + (r - q + v * v / 2) * t) / (v * math.sqrt(t))
    d2 = d1 - v * math.sqrt(t)
    call = s * math.exp(-q * t) * N(d1) - k * math.exp(-r * t) * N(d2)
    return call if kind == "call" else call - s * math.exp(-q * t) + k * math.exp(-r * t)


option = (st.sampled_from(["call", "put"]), whole(50, 150), whole(50, 150), whole(1, 12), whole(0, 15), whole(10, 60))


@given(*option, whole(0, 8))
def test_option_price_and_volatility(kind, s, k, months, r, v, q):
    t = months / 4
    want = black_scholes(kind, s, k, t, r / 100, v / 100, q / 100)
    common = dict(kind=kind, spot=s, strike=k, years=t, risk_free_percent=r, yield_percent=q)
    out = run("options.black_scholes", volatility_percent=v, **common)
    assert near(out["price"], want)
    up = black_scholes(kind, s + 0.01, k, t, r / 100, v / 100, q / 100) - black_scholes(kind, s - 0.01, k, t, r / 100, v / 100, q / 100)
    assert near(out["greeks"]["delta"], up / 0.02, 1e-3)
    if want > 1 and out["greeks"]["vega_per_point"] > 0.05:
        assert near(run("options.black_scholes", market_price=round(want, 8), **common)["volatility_percent"], v, 1e-2)


@given(*option, whole(1, 40), st.booleans())
def test_binomial_tree(kind, s, k, months, r, v, steps, american):
    t = months / 4
    dt = t / steps
    u = math.exp(v / 100 * math.sqrt(dt))
    grow = math.exp(r / 100 * dt)
    p = (grow - 1 / u) / (u - 1 / u)
    assume(0.01 < p < 0.99)
    pay = lambda x: np.maximum(x - k if kind == "call" else k - x, 0)
    values = pay(s * u ** np.arange(-steps, steps + 1, 2.0))
    for n in range(steps - 1, -1, -1):
        values = (p * values[1:] + (1 - p) * values[:-1]) / grow
        if american:
            values = np.maximum(values, pay(s * u ** np.arange(-n, n + 1, 2.0)))
    out = run(
        "options.binomial",
        kind=kind,
        spot=s,
        strike=k,
        years=t,
        risk_free_percent=r,
        volatility_percent=v,
        steps_count=steps,
        american=american,
    )
    assert near(out["price"], values[0])


@given(
    many(
        st.tuples(st.sampled_from(["buy", "sell"]), st.sampled_from(["call", "put", "share"]), whole(10, 90), whole(1, 20), whole(1, 3)),
        1,
        4,
    )
)
def test_option_strategy_against_a_price_grid(legs):
    rows = [
        dict(side=a, type=b, price=d if b != "share" else c, quantity=q, **({} if b == "share" else {"strike": c}))
        for a, b, c, d, q in legs
    ]
    out = run("options.strategy", legs=rows)

    def profit(x):
        total = 0
        for g in rows:
            worth = x if g["type"] == "share" else max(x - g["strike"], 0) if g["type"] == "call" else max(g["strike"] - x, 0)
            total += (1 if g["side"] == "buy" else -1) * g["quantity"] * (worth - g["price"])
        return total

    grid = [profit(x) for x in range(0, 101)]
    slope = profit(1001) - profit(1000)
    assert out["profit_unlimited"] == (slope > 0) and out["loss_unlimited"] == (slope < 0)
    if slope <= 0:
        assert near(out["highest_profit"], max(grid))
    if slope >= 0:
        assert near(out["largest_loss"], max(-min(grid), 0)) or near(out["largest_loss"], -min(grid))
    assert all(abs(profit(float(x))) < 1e-3 for x in out["break_even_prices"])


@given(whole(0, 12), whole(1, 30), whole(1, 15), st.sampled_from([1, 2, 4]))
def test_bond_price_yield_and_duration(coupon, years, y, m):
    n = years * m
    price = lambda y: sum(coupon / m / (1 + y / m) ** t for t in range(1, n + 1)) + 100 / (1 + y / m) ** n
    p = price(y / 100)
    out = run("bonds.value", coupon_percent=coupon, years=years, payments_per_year=m, yield_percent=y)
    slope = (price(y / 100 - 1e-5) - price(y / 100 + 1e-5)) / 2e-5 / p
    assert near(out["price"], p, 0.006) and near(out["modified_duration"], slope, 1e-3)
    assert near(
        run("bonds.value", coupon_percent=coupon, years=years, payments_per_year=m, price=round(p, 8))["yield_to_maturity_percent"], y, 1e-3
    )


@given(many(whole(1, 12), 2, 6), st.data())
def test_yield_curve_prices_its_own_bonds(coupons, data):
    spots = [data.draw(whole(2, 9)) / 100 for _ in coupons]
    bonds = []
    for n, c in enumerate(coupons, 1):
        price = sum(c / (1 + spots[t - 1]) ** t for t in range(1, n + 1)) + 100 / (1 + spots[n - 1]) ** n
        bonds.append(dict(years=n, coupon_percent=c, price=round(price, 9)))
    assert run("bonds.yield_curve", bonds=bonds)["spot_rates_percent"] == pytest.approx([s * 100 for s in spots], abs=1e-4)


@given(many(st.tuples(whole(6, 20), whole(5, 40)), 3, 3), many(whole(-3, 7), 3, 3), whole(1, 4), st.booleans())
def test_best_portfolio(assets, pairs, free, short):
    mu, sd = np.array([a for a, _ in assets], float), np.array([b for _, b in assets], float)
    corr = np.eye(3)
    for (i, j), c in zip([(0, 1), (0, 2), (1, 2)], pairs):
        corr[i, j] = corr[j, i] = c / 10
    assume(np.linalg.eigvalsh(corr)[0] > 0.05)
    cov = corr * np.outer(sd, sd)
    inverse = np.linalg.inv(cov)
    names = "ABC"
    inputs = dict(
        assets=[dict(name=n, return_percent=a, deviation_percent=b) for n, (a, b) in zip(names, assets)],
        correlations=[dict(first=names[i], second=names[j], correlation=c / 10) for (i, j), c in zip([(0, 1), (0, 2), (1, 2)], pairs)],
        risk_free_percent=free,
        short_sales=short,
    )
    low = inverse @ np.ones(3)
    best = inverse @ (mu - free)
    if short:
        assume(best.sum() > 1e-3)
        out = run("portfolio.best_mix", **inputs)
        want = [low / low.sum(), best / best.sum()]
        for key, w in zip(("lowest_risk", "best_mix"), want):
            assert [float(out[key]["weights_percent"][n]) for n in names] == pytest.approx(list(w * 100), abs=1e-3)
        return
    out = run("portfolio.best_mix", **inputs)
    grid = [np.array([a, b, 40 - a - b]) / 40 for a in range(41) for b in range(41 - a)]
    risk = lambda w: math.sqrt(w @ cov @ w)
    assert float(out["lowest_risk"]["deviation_percent"]) <= min(map(risk, grid)) + 1e-5
    assert float(out["best_mix"]["reward_for_risk"]) >= max((mu @ w - free) / risk(w) for w in grid) - 1e-5
    for key in ("lowest_risk", "best_mix"):
        w = np.array([float(out[key]["weights_percent"][n]) for n in names]) / 100
        assert w.min() > -1e-9 and near(w.sum(), 1) and near(out[key]["deviation_percent"], risk(w), 1e-3)


@given(whole(1, 20), many(st.tuples(whole(1, 6), whole(-5, 25)), 0, 3), whole(-3, 8), whole(1, 9))
def test_dividend_value_is_the_sum_of_all_dividends(last, stages, final, above):
    need = max(final, 0) + above + 3
    d, total, t = float(last), 0.0, 0
    for years, g in stages + [(3000, final)]:
        for _ in range(years):
            t += 1
            d *= 1 + g / 100
            total += d / (1 + need / 100) ** t
    out = run(
        "valuation.dividends",
        required_return_percent=need,
        last_dividend=last,
        stages=[dict(years=a, growth_percent=b) for a, b in stages],
        final_growth_percent=final,
    )
    assert near(out["value_per_share"], total)


@given(st.sampled_from([90, 95, 99]), many(st.tuples(whole(1, 1000), whole(1, 9)), 2, 3), whole(-2, 9), whole(1, 20))
def test_value_at_risk(confidence, positions, c, days):
    money = np.array([v * d / 100 for v, d in positions], float)
    corr = np.full((len(money),) * 2, c / 10) + np.eye(len(money)) * (1 - c / 10)
    sd = math.sqrt(money @ corr @ money * days)
    names = "ABC"[: len(money)]
    out = run(
        "risk.value_at_risk",
        confidence_percent=confidence,
        days=days,
        positions=[dict(name=n, value=v, deviation_percent=d) for n, (v, d) in zip(names, positions)],
        correlations=[dict(first=a, second=b, correlation=c / 10) for a, b in itertools.combinations(names, 2)],
    )
    z = stats.norm.ppf(confidence / 100)
    assert near(out["value_at_risk"], z * sd, 1e-3)
    assert near(out["expected_shortfall"], stats.norm.pdf(z) / (1 - confidence / 100) * sd, 1e-3)


# --- Corporate finance -----------------------------------------------------------------------------


@given(many(st.tuples(whole(1, 90), whole(1, 60), whole(0, 60)), 2, 7), whole(40, 160), whole(40, 160), st.booleans())
def test_capital_plan_is_the_best(rows, first, second, divisible):
    out = run(
        "appraisal.capital_plan",
        projects=[dict(name=str(i), npv=v, outlays=[a, b]) for i, (v, a, b) in enumerate(rows)],
        budgets=[first, second],
        divisible=divisible,
    )
    if divisible:
        want = -optimize.linprog(
            [-v for v, *_ in rows], A_ub=[[a for _, a, _ in rows], [b for *_, b in rows]], b_ub=[first, second], bounds=(0, 1)
        ).fun
    else:
        plans = itertools.product((0, 1), repeat=len(rows))
        want = max(
            sum(x * r[0] for x, r in zip(p, rows))
            for p in plans
            if sum(x * r[1] for x, r in zip(p, rows)) <= first and sum(x * r[2] for x, r in zip(p, rows)) <= second
        )
    assert near(out["total_npv"], want, 1e-3)


@given(whole(500, 2000), whole(10, 70), many(whole(50, 300), 1, 6), whole(0, 15), whole(0, 40), whole(500, 4000))
def test_leveraged_buyout(price, percent, cash, rate, tax, exit_value):
    debt = start = price * percent / 100
    extra = 0.0
    for c in cash:
        left = c - debt * rate / 100 * (1 - tax / 100)
        assume(left >= 0)
        paid = min(left, debt)
        debt -= paid
        extra += left - paid
    end = exit_value - debt + extra
    assume(end > 0)
    out = run(
        "mergers.leveraged_buyout",
        price=price,
        debt=start,
        yearly_cash_before_interest=cash,
        interest_rate_percent=rate,
        tax_rate_percent=tax,
        exit_value=exit_value,
    )
    assert near(out["equity_at_exit"], end, 1e-3)
    assert near(out["yearly_return_percent"], ((end / (price - start)) ** (1 / len(cash)) - 1) * 100, 1e-3)


@given(whole(2, 15), whole(0, 5), whole(2, 15), whole(0, 5), whole(0, 5))
def test_swap_leaves_each_side_better_off(f1, m1, f2, m2, fee):
    out = run(
        "swaps.gain",
        first=dict(name="A", wants="floating", fixed_percent=f1, floating_margin_percent=m1 / 10),
        second=dict(name="B", wants="fixed", fixed_percent=f2, floating_margin_percent=m2 / 10),
        bank_fee_percent=fee / 10,
    )
    gain = (f2 + m1 / 10) - (f1 + m2 / 10) - fee / 10
    assert out["worth_doing"] == (gain > 1e-9)
    if out["worth_doing"]:
        assert near(out["gain_percent"], gain)
        assert near(m1 / 10 - float(out["cost_after_swap"]["A"]["floating_margin_percent"]), gain / 2)
        assert near(f2 - float(out["cost_after_swap"]["B"]["fixed_percent"]), gain / 2)


@given(many(st.tuples(st.sampled_from("ABCD"), st.sampled_from("ABCD"), whole(1, 500)), 1, 12))
def test_netting_settles_everyone(rows):
    rows = [r for r in rows if r[0] != r[1]]
    assume(rows)
    out = run("fx.netting", home_currency="USD", payments=[dict(payer=a, receiver=b, amount=c, currency="USD") for a, b, c in rows])
    owed = {n: sum(c for _, b, c in rows if b == n) - sum(c for a, _, c in rows if a == n) for n in "ABCD"}
    for p in out["payments"]:
        owed[p["from"]] += p["amount"]
        owed[p["to"]] -= p["amount"]
    assert all(near(v, 0) for v in owed.values()) and len(out["payments"]) <= 3


@given(st.sampled_from(["buy", "sell"]), whole(1, 5), many(whole(80, 120), 1, 10), whole(500, 1500))
def test_margin_account(side, contracts, prices, initial):
    keep = initial * 3 // 4
    out = run(
        "futures.margin_account",
        side=side,
        contracts=contracts,
        contract_size=10,
        price_at_start=100,
        settlement_prices=prices,
        initial_margin=initial,
        maintenance_margin=keep,
    )
    balance, last, calls = initial * contracts, 100, 0
    for p in prices:
        balance += (p - last) * 10 * contracts * (1 if side == "buy" else -1)
        last = p
        if balance < keep * contracts:
            calls += initial * contracts - balance
            balance = initial * contracts
    assert near(out["margin_calls"], calls) and near(out["closing_balance"], balance)


@given(many(st.tuples(whole(0, 10**6), whole(1, 30), whole(1, 5000), whole(0, 10**5)), 1, 6), whole(0, 15), whole(1, 9000))
def test_cheapest_emission_cuts_come_first(rows, r, wanted):
    out = run(
        "climate.abatement_cost",
        measures=[dict(name=str(i), investment=a, years=n, tonnes_each_year=t, yearly_saving=s) for i, (a, n, t, s) in enumerate(rows)],
        discount_rate_percent=r,
        tonnes_wanted=wanted,
    )
    yearly = lambda a, n: a / n if r == 0 else a / sum((1 + r / 100) ** -k for k in range(1, n + 1))
    cost = {str(i): (yearly(a, n) - s) / t for i, (a, n, t, s) in enumerate(rows)}
    assert all(near(x["cost_for_each_tonne"], cost[x["name"]], 0.02) for x in out["ranking"])
    assert [float(x["cost_for_each_tonne"]) for x in out["ranking"]] == sorted(float(x["cost_for_each_tonne"]) for x in out["ranking"])
    assert out["target_reached"] == (sum(t for _, _, t, _ in rows) >= wanted)


# --- Reporting -------------------------------------------------------------------------------------


@given(whole(51, 100), whole(51, 100), many(whole(0, 900), 8, 8), whole(1100, 3000), whole(1100, 3000))
def test_group_with_a_subsidiary_of_a_subsidiary(s_pct, t_pct, x, cost_s, cost_t):
    p_re, s_re0, s_more, t_re0, t_more, p_other, s_debt, t_debt = x
    s_own, t_own = s_pct / 100, s_pct * t_pct / 10000
    s_net, t_net = 100 + s_re0 + s_more, 100 + t_re0 + t_more
    goodwill = cost_s - s_own * (100 + s_re0), s_own * cost_t - t_own * (100 + t_re0)
    s_debt += cost_t
    entity = lambda other, debt, re, cap=100, **inv: dict(
        assets={**inv, "Other": other}, liabilities={"Loans": debt}, equity=dict(share_capital=cap, retained_earnings=re)
    )
    parent = entity(p_other, 0, p_re, **{"Investment in S": cost_s})
    parent["equity"]["share_capital"] = p_other + cost_s - p_re
    out = run(
        "group.consolidate_many",
        "ifrs",
        parent=parent,
        subsidiaries=[
            dict(
                name="S",
                **entity(s_net + s_debt - cost_t, s_debt, s_re0 + s_more, **{"Investment in T": cost_t}),
                equity_at_acquisition=dict(share_capital=100, retained_earnings=s_re0),
                holdings=[dict(owner="parent", percent=s_pct, cost=cost_s, investment_line="Investment in S")],
                nci_method="proportionate",
            ),
            dict(
                name="T",
                **entity(t_net + t_debt, t_debt, t_re0 + t_more),
                equity_at_acquisition=dict(share_capital=100, retained_earnings=t_re0),
                holdings=[dict(owner="S", percent=t_pct, cost=cost_t, investment_line="Investment in T")],
                nci_method="proportionate",
            ),
        ],
    )
    assert near(out["goodwill"], sum(goodwill), 0.03)
    assert near(out["retained_earnings"], p_re + s_own * s_more + t_own * t_more, 0.03)
    assert near(out["non_controlling_interest"], (1 - s_own) * (s_net - cost_t) + (1 - t_own) * t_net, 0.03)
    assert near(out["total_assets"], p_other + s_net + s_debt - cost_t + t_net + t_debt + sum(goodwill), 0.03)


@given(whole(100, 900), whole(-200, 400), *(whole(50, 200) for _ in range(3)), whole(0, 50), whole(51, 100), whole(0, 200))
def test_foreign_subsidiary_differences(opening, profit, a, b, c, dividend, own, goodwill):
    a, b, c = a / 100, b / 100, c / 100
    out = run(
        "fx.foreign_subsidiary",
        opening_net_assets=opening,
        profit=profit,
        opening_rate=a,
        average_rate=b,
        closing_rate=c,
        dividends=dividend,
        dividend_rate=b,
        ownership_percent=own,
        goodwill_foreign=goodwill,
    )
    left = (opening + profit - dividend) * c - opening * a - profit * b + dividend * b
    assert near(out["exchange_difference"], left + goodwill * (c - a), 0.03)
    assert near(out["translation_reserve_of_owners"], left * own / 100 + goodwill * (c - a), 0.03)


@given(many(st.tuples(whole(-200, 200), whole(-200, 200)), 1, 6))
def test_cash_flow_hedge_keeps_the_smaller_change(rows):
    out = run("hedge_accounting.cash_flow", "ifrs", periods=[dict(change_in_instrument=a, change_in_item=b) for a, b in rows])
    a = b = reserve = 0
    for (da, db), got in zip(rows, out["periods"]):
        a, b = a + da, b + db
        new = 0 if a * b >= 0 else math.copysign(min(abs(a), abs(b)), a)
        assert near(got["reserve"], new) and near(got["ineffective_in_profit"], da - (new - reserve))
        reserve = new


@given(whole(10000, 90000), whole(0, 8), whole(1, 5), whole(1, 30), whole(0, 12))
def test_pension_unit_credit(salary, growth, percent, n, r):
    out = run(
        "employee.projected_unit_credit",
        salary_now=salary,
        salary_growth_percent=growth,
        benefit_percent_of_final_salary=percent,
        years_of_service=n,
        discount_rate_percent=r,
    )
    each = salary * (1 + growth / 100) ** (n - 1) * percent / 100
    for k, row in enumerate(out["schedule"], 1):
        assert near(row["closing"], each * k / (1 + r / 100) ** (n - k), 0.02 * n)


@given(whole(100, 3000), many(whole(50, 400), 1, 8), whole(0, 12), whole(0, 100))
def test_insurance_margin_is_fully_released(premium, claims, r, risk):
    out = run("insurance.general_model", "ifrs", premiums=[premium], claims_and_costs=claims, discount_rate_percent=r, risk_adjustment=risk)
    margin = premium - risk - sum(c / (1 + r / 100) ** t for t, c in enumerate(claims, 1))
    assert near(out["contractual_service_margin"], max(margin, 0), 0.02) and near(out["loss_at_start"], max(-margin, 0), 0.02)
    if margin > 1:
        assert near(sum(x["released_to_revenue"] for x in out["schedule"]), margin + sum(x["interest"] for x in out["schedule"]), 0.02)
        assert near(out["schedule"][-1]["contractual_service_margin"], 0, 0.011)


@given(many(whole(10, 400), 1, 6), whole(1, 15), whole(200, 1500))
def test_changed_loan(payments, r, carrying):
    out = run(
        "instruments.debt_change",
        "ifrs",
        carrying_amount=carrying,
        effective_rate_percent=r,
        new_payments=payments,
        market_rate_percent=r + 2,
    )
    at = lambda r: sum(p / (1 + r / 100) ** t for t, p in enumerate(payments, 1))
    change = abs(at(r) - carrying) / carrying * 100
    assume(abs(change - 10) > 0.01)
    assert near(out["change_percent"], change, 1e-2)
    assert (out["treatment"] == "old_debt_ends") == (change > 10)
    assert near(out["gain"], carrying - at(r + 2 if change > 10 else r), 0.02)


# --- Law and tax -----------------------------------------------------------------------------------


@given(many(st.tuples(st.sampled_from(["buy", "sell"]), whole(0, 500), whole(1, 50), whole(5, 30)), 2, 7))
def test_short_swing_profit_is_the_highest_possible(trades):
    buys, sells = ([t for t in trades if t[0] == side] for side in ("buy", "sell"))
    pairs = [(i, j) for i, b in enumerate(buys) for j, s in enumerate(sells) if abs(b[1] - s[1]) < 178]
    assume(all(not 178 <= abs(b[1] - s[1]) <= 186 for b in buys for s in sells))
    out = run(
        "securities.short_swing",
        trades=[dict(type=a, date=str(date(2025, 1, 1) + timedelta(d)), shares=n, price=p) for a, d, n, p in trades],
    )
    want = 0
    if pairs:
        rows = [[int(i == k) for i, _ in pairs] for k in range(len(buys))] + [[int(j == k) for _, j in pairs] for k in range(len(sells))]
        want = -optimize.linprog(
            [buys[i][3] - sells[j][3] for i, j in pairs], A_ub=rows, b_ub=[b[2] for b in buys] + [s[2] for s in sells]
        ).fun
    assert near(out["profit_to_company"], want)


@given(whole(1000, 10**6), whole(0, 700), whole(1, 400))
def test_tax_interest_day_by_day(amount, start, days):
    begin = date(2024, 2, 1) + timedelta(start)
    total = float(amount)
    for k in range(1, days + 1):
        day = begin + timedelta(k)
        rate = float(UNDERPAYMENT_RATES[day.year][(day.month - 1) // 3])
        total *= 1 + rate / 100 / (366 if calendar.isleap(day.year) else 365)
    out = run("us_tax.interest", amount=amount, from_date=str(begin), to_date=str(begin + timedelta(days)))
    assert out["days"] == days and near(out["total"], total, 0.03)


@given(*(whole(0, 1000) for _ in range(4)))
def test_corporate_distribution_goes_through_the_three_layers(cash, current, earlier, basis):
    assume(cash)
    out = run("us_tax.distribution", current_profit=current, accumulated_profit=earlier, stock_basis=basis, cash=cash)
    dividend = min(cash, current + earlier)
    back = min(cash - dividend, basis)
    assert (out["dividend"], out["return_of_basis"], out["capital_gain"], out["stock_basis_after"]) == (
        dividend,
        back,
        cash - dividend - back,
        basis - back,
    )


@given(whole(100, 1000), whole(50, 1000), whole(-300, 300), whole(0, 300), whole(0, 300))
def test_like_kind_exchange(basis, value, cash, debt_given, debt_taken):
    cash_in, cash_out = max(cash, 0), max(-cash, 0)
    out = run(
        "us_tax.like_kind_exchange",
        basis_given=basis,
        value_received=value,
        cash_received=cash_in,
        cash_paid=cash_out,
        debt_given_up=debt_given,
        debt_taken_on=debt_taken,
    )
    gain = value + cash_in + debt_given - cash_out - debt_taken - basis
    boot = cash_in + max(debt_given - debt_taken - cash_out, 0)
    taxed = min(max(gain, 0), boot)
    assert near(out["gain"], gain) and near(out["taxed_now"], taxed) and near(out["basis_of_new_property"], value - (gain - taxed))


@given(whole(1000, 9000), whole(100, 9000), many(whole(100, 3000), 1, 5))
def test_instalment_gain_adds_up(price, basis, parts):
    price += basis + sum(parts)
    parts = parts + [price - sum(parts)]
    out = run(
        "us_tax.instalment_sale", selling_price=price, basis=basis, payments=[dict(year=2025 + i, principal=p) for i, p in enumerate(parts)]
    )
    assert near(sum(y["instalment_gain"] for y in out["years"]), price - basis, 0.011)


@given(whole(0, 5000), many(whole(0, 900), 1, 6), whole(1000, 9000), whole(1, 5))
def test_losses_after_a_change_of_owners(loss, incomes, company, rate):
    out = run("us_tax.loss_after_change", company_value=company, long_term_rate_percent=rate, before_2018=loss, yearly_income=incomes)
    unused, left = 0.0, float(loss)
    for income, row in zip(incomes, out["years"]):
        room = company * rate / 100 + unused
        used = min(income, room, left)
        unused, left = room - used, left - used
        assert near(row["loss_used"], used, 0.011)


@given(whole(500, 10**6), whole(500, 10**6), st.booleans())
def test_corporate_instalments_add_up(tax, prior, large):
    out = run("us_tax.corporate_instalments", expected_tax=tax, prior_year_tax=prior, large_corporation=large, year_start="2026-01-01")
    paid = [float(x["amount"]) for x in out["instalments"]]
    assert near(sum(paid), tax if large else min(tax, prior), 0.05)
    assert near(paid[0], min(tax, prior) / 4, 0.011)


# --- Audit and forensic ----------------------------------------------------------------------------


@given(whole(2, 4), whole(2, 4), st.data())
def test_chi_square(rows, columns, data):
    table = [[data.draw(whole(1, 60)) for _ in range(columns)] for _ in range(rows)]
    want = stats.chi2_contingency(table, correction=False)
    out = run("stats.chi_square", table=table)
    assert (
        near(out["chi_square"], want.statistic)
        and near(out["p_value_percent"], want.pvalue * 100)
        and out["degrees_of_freedom"] == want.dof
    )
    assert near(out["critical_value"], stats.chi2.ppf(0.95, want.dof)) and out["reject"] == (want.pvalue < 0.05)


@given(many(st.tuples(whole(1, 50), whole(10, 900)), 4, 12), whole(1, 60), st.sampled_from([90, 95, 99]))
def test_expected_amount_and_its_range(history, driver, confidence):
    x, y = (np.array(v, float) for v in zip(*history))
    assume(len(set(x)) > 1 and len(set(y)) > 1)
    fit, n = stats.linregress(x, y), len(x)
    want = fit.intercept + fit.slope * driver
    spread = math.sqrt(
        ((y - fit.intercept - fit.slope * x) ** 2).sum() / (n - 2) * (1 + 1 / n + (driver - x.mean()) ** 2 / ((x - x.mean()) ** 2).sum())
    )
    half = stats.t.ppf(0.5 + confidence / 200, n - 2) * spread
    out = run(
        "audit.analytic_test",
        recorded=500,
        history=[dict(driver=a, amount=b) for a, b in history],
        driver=driver,
        confidence_percent=confidence,
    )
    assert near(out["expected"], want, 1e-3) and near(out["range_low"], want - half, 1e-3) and near(out["range_high"], want + half, 1e-3)


@given(whole(0, 500), many(st.tuples(whole(1, 300), whole(0, 300)), 1, 12), whole(0, 200))
def test_cash_forecast_breaks_at_the_stated_fall(opening, months, line):
    inputs = dict(opening_cash=opening, credit_line=line, months=[dict(receipts=a, payments=b) for a, b in months])
    out = run("audit.cash_headroom", **inputs)
    cash, low = opening, []
    for a, b in months:
        cash += a - b
        low.append(cash + line)
    assert near(out["lowest_headroom"], min(low)) and out["enough"] == (min(low) >= 0)
    fall = float(out["receipts_can_fall_percent"] or 0)
    if out["enough"] and 0.01 < fall < 99.9:
        assert run("audit.cash_headroom", receipts_fall_percent=round(fall - 0.001, 6), **inputs)["enough"]
        assert not run("audit.cash_headroom", receipts_fall_percent=round(fall + 0.001, 6), **inputs)["enough"]


@given(many(st.tuples(whole(1, 9000000), st.booleans(), st.booleans()), 2, 9), st.booleans())
def test_single_audit_covers_enough(rows, low_risk):
    total = sum(r[0] for r in rows)
    assume(total >= 1000000)
    out = run(
        "audit.single_audit",
        programs=[dict(name=str(i), spent=s, low_risk=a, high_risk=b) for i, (s, a, b) in enumerate(rows)],
        low_risk_auditee=low_risk,
    )
    chosen = {int(n) for n in out["major_programs"]}
    assert sum(rows[i][0] for i in chosen) >= total * (0.2 if low_risk else 0.4) - 0.01
    assert all(i in chosen for i, (s, low, _) in enumerate(rows) if str(i) in out["type_a"] and not low)
