"""The finance rules worked out again by other methods: simulation month by month, numerical integration, brute force, scipy."""

import itertools
import math
import random
from datetime import date, timedelta

import numpy as np
import pytest
from scipy import integrate, optimize, stats

from redpencil import engine

SEEDS = range(12)


def run(rule, **inputs):
    out = engine.calculate(rule, inputs)
    assert out["status"] == "ok", (rule, inputs, out)
    return out["result"]


def near(a, b, rel=1e-6, tol=2e-6):
    assert a == pytest.approx(b, rel=rel, abs=tol)


def pmt(balance, rate_percent, n):
    r = rate_percent / 1200
    return balance / sum((1 + r) ** -k for k in range(1, n + 1))


@pytest.fixture(params=SEEDS)
def rng(request):
    return random.Random(request.param)


def some_day(rng):
    return date(2018, 1, 1) + timedelta(rng.randrange(3000))


# --- Money market and loans ---


def test_day_counts(rng):
    a = some_day(rng)
    b = a + timedelta(rng.randrange(1, 1500))
    days = [a + timedelta(i) for i in range((b - a).days)]
    rows = {x["basis"]: x for x in run("interest.day_count", start=str(a), end=str(b), basis="actual/actual")["all"]}
    near(rows["actual/365"]["years"], len(days) / 365)
    near(rows["actual/360"]["years"], len(days) / 360)
    leap = lambda y: y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)  # noqa: E731
    near(rows["actual/actual"]["years"], sum(1 / (366 if leap(d.year) else 365) for d in days))
    d1 = min(a.day, 30)
    d2 = 30 if b.day == 31 and d1 == 30 else b.day
    if not (a.month == 2 and (a + timedelta(1)).day == 1):  # the end of February has a rule of its own
        assert rows["30/360"]["days"] == 360 * (b.year - a.year) + 30 * (b.month - a.month) + d2 - d1
    assert rows["30E/360"]["days"] == 360 * (b.year - a.year) + 30 * (b.month - a.month) + min(b.day, 30) - d1


def test_bills_and_forward_agreements(rng):
    face, days = 1000 * rng.randint(1, 100), rng.randint(5, 360)
    price = face * rng.uniform(0.9, 0.999)
    out = run("interest.money_market", face=face, days=days, price=price)
    near(face * (1 - out["discount_yield_percent"] / 100 * days / 360), price, 1e-5)
    near(price * (1 + out["bond_equivalent_yield_percent"] / 100 * days / 365), face, 1e-5)
    near(price * (1 + out["effective_yearly_yield_percent"] / 100) ** (days / 365), face, 1e-5)
    back = run("interest.money_market", face=face, days=days, discount_yield_percent=out["discount_yield_percent"])
    near(back["price"], price, 1e-5)
    n, k, s, d = 1e6, rng.uniform(1, 9), rng.uniform(1, 9), rng.choice((30, 90, 180))
    out = run("rates.forward_agreement", notional=n, contract_rate_percent=k, days=d, settlement_rate_percent=s)
    # Investing the settlement at the market rate must give the interest difference at the end.
    near(out["paid_to_buyer"] * (1 + s / 100 * d / 360), n * (s - k) / 100 * d / 360)


def test_time_value(rng):
    n, rate, growth = rng.randint(2, 200), rng.uniform(0.1, 9), rng.choice((0, rng.uniform(-3, 8)))
    timing = rng.choice(("end", "start"))
    known = {"periods": n, "rate_percent": rate, "present_value": rng.uniform(-9e4, 9e4), "payment": rng.uniform(-900, 900)}
    extra = {"timing": timing, "growth_percent": growth}
    fv = run("tvm.solve", find="future_value", **known, **extra)["future_value"]
    balance = known["present_value"]
    for k in range(n):
        p = known["payment"] * (1 + growth / 100) ** k
        balance = (balance + p) * (1 + rate / 100) if timing == "start" else balance * (1 + rate / 100) + p
    near(fv, -balance, 1e-6, 1e-3)
    for find in ("present_value", "payment"):
        given = {k: v for k, v in known.items() if k != find}
        near(run("tvm.solve", find=find, future_value=fv, **given, **extra)[find], known[find], 1e-4, 1e-2)


def test_loan_rate_with_charges(rng):
    amount, rate, n = rng.uniform(1e3, 5e5), rng.uniform(0, 25), rng.randint(6, 360)
    fee = amount * rng.uniform(0, 0.08)
    out = run("loan.apr", amount=amount, rate_percent=rate, months=n, finance_charges=fee)
    pay = pmt(amount, rate, n)
    apr = optimize.brentq(lambda x: sum(pay / (1 + x) ** k for k in range(1, n + 1)) - (amount - fee), 0, 1, xtol=1e-14) * 1200
    near(out["apr_percent"], apr, 1e-5, 1e-5)


def test_refinance(rng):
    bal, r, n, r2, n2 = rng.uniform(5e4, 5e5), rng.uniform(5, 9), rng.randint(60, 340), rng.uniform(2, 6), rng.choice((180, 360))
    costs, added, stay = rng.uniform(500, 9000), rng.random() < 0.5, rng.randint(12, 400)

    def total(start, rate, months, upto):
        left, paid, p = start, 0, pmt(start, rate, months)
        for _ in range(min(months, upto)):
            left, paid = left * (1 + rate / 1200) - p, paid + p
        return paid + left

    new = lambda m: total(bal + costs * added, r2, n2, m) + costs * (not added)  # noqa: E731
    out = run(
        "loan.refinance",
        balance=bal,
        rate_percent=r,
        months_left=n,
        new_rate_percent=r2,
        new_months=n2,
        costs=costs,
        costs_added_to_loan=added,
        months_until_sale=stay,
    )
    near(out["total_saving"], total(bal, r, n, stay) - new(stay), 1e-5, 1e-2)
    if added:
        even = next((m for m in range(1, max(n, n2) + 1) if new(m) < total(bal, r, n, m)), None)
        assert out.get("months_to_break_even") == even


def test_early_payoff(rng):
    bal, rate, n = rng.uniform(1e4, 4e5), rng.uniform(1, 15), rng.randint(24, 360)
    extra, lump = rng.uniform(10, 900), rng.uniform(0, bal / 3)
    out = run("loan.early_payoff", balance=bal, rate_percent=rate, months_left=n, extra_each_month=extra, lump_sum=lump)
    left, interest, months, pay = bal - lump, 0, 0, pmt(bal, rate, n) + extra
    while left > 0.005:
        i = left * rate / 1200
        interest, months, left = interest + i, months + 1, left + i - min(pay, left + i)
    assert out["months_after"] == months
    near(out["interest_after"], interest, 1e-6, 0.02)


def test_affordable_home(rng):
    income, rate, n, debts, tax, down = (
        rng.uniform(4e3, 3e4),
        rng.uniform(1, 12),
        360,
        rng.uniform(0, 900),
        rng.uniform(0, 600),
        rng.uniform(0, 1e5),
    )
    out = run(
        "loan.affordability",
        monthly_income=income,
        rate_percent=rate,
        months=n,
        monthly_debts=debts,
        tax_and_insurance=tax,
        down_payment=down,
    )
    pay = pmt(out["highest_loan"], rate, n)
    near(max((pay + tax) / (income * 0.28), (pay + tax + debts) / (income * 0.36)), 1, 1e-6)
    near(out["highest_price"], out["highest_loan"] + down)


def test_debts_and_retirement(rng):
    debts = [
        {"name": str(i), "balance": rng.uniform(200, 9000), "rate_percent": rng.uniform(0, 30), "minimum_payment": rng.uniform(20, 90)}
        for i in range(4)
    ]
    budget = sum(d["minimum_payment"] for d in debts) + rng.uniform(200, 900)
    out = run("personal.debt_payoff", debts=debts, monthly_budget=budget)
    left, interest, months = [d["balance"] for d in debts], 0, 0
    while max(left) > 0.005:
        months += 1
        grow = [x * d["rate_percent"] / 1200 for x, d in zip(left, debts)]
        interest, left, money = interest + sum(grow), [x + g for x, g in zip(left, grow)], budget
        for cap, order in ((True, range(4)), (False, sorted(range(4), key=lambda i: -debts[i]["rate_percent"]))):
            for i in order:
                p = min(left[i], money, debts[i]["minimum_payment"] if cap else money)
                left[i], money = left[i] - p, money - p
    assert out["highest_rate_first"]["months"] == months
    near(out["highest_rate_first"]["interest"], interest, 1e-5, 0.05)
    assert out["interest_saved_by_highest_rate_first"] >= -0.01

    n, m, spend, before, after, inf, saved = (
        rng.randint(1, 40),
        rng.randint(1, 40),
        5e4,
        rng.uniform(1, 9),
        rng.uniform(1, 7),
        rng.uniform(0, 5),
        rng.uniform(0, 1e5),
    )
    out = run(
        "personal.retirement",
        years_to_retirement=n,
        years_in_retirement=m,
        yearly_spending_today=spend,
        return_before_percent=before,
        return_after_percent=after,
        inflation_percent=inf,
        saved_now=saved,
    )
    pot = saved
    for _ in range(n):
        pot = pot * (1 + before / 100) + out["first_yearly_saving_needed"]
    if out["first_yearly_saving_needed"] > 0:
        for k in range(m):
            pot = (pot - spend * (1 + inf / 100) ** (n + k)) * (1 + after / 100)
        near(pot, 0, tol=5)


def test_lease_or_buy(rng):
    n, price, t, rate = rng.randint(2, 8), 1e5, rng.uniform(0, 40), rng.uniform(1, 12)
    rent, dep, end, own = rng.uniform(1e4, 5e4), 1e5 / n * 0.8, rng.uniform(0, 3e4), rng.uniform(0, 2e3)
    out = run(
        "appraisal.lease_or_buy",
        price=price,
        lease_payments=[rent] * n,
        borrowing_rate_percent=rate,
        tax_rate_percent=t,
        tax_depreciation=[dep] * n,
        residual_value=end,
        yearly_owner_costs=own,
    )
    k, u = rate / 100 * (1 - t / 100), 1 - t / 100
    pv = sum((rent * u) / (1 + k) ** y for y in range(1, n + 1))
    near(out["cost_of_leasing"], pv)
    buy = (
        price
        + sum((own * u - dep * t / 100) / (1 + k) ** y for y in range(1, n + 1))
        - (end - (end - (price - dep * n)) * t / 100) / (1 + k) ** n
    )
    near(out["cost_of_buying"], buy)


# --- Bonds and credit ---


def test_bond_between_coupons(rng):
    end = date(rng.randint(2027, 2045), rng.randint(1, 12), rng.randint(1, 28))
    settle, f = date(2025, 1, 1) + timedelta(rng.randrange(500)), rng.choice((1, 2, 4))
    c, y = rng.uniform(0, 10), rng.uniform(0.5, 12)
    out = run(
        "bonds.on_date", settlement=str(settle), maturity=str(end), coupon_percent=c, payments_per_year=f, basis="30/360", yield_percent=y
    )
    d360 = lambda a, b: 360 * (b.year - a.year) + 30 * (b.month - a.month) + b.day - min(a.day, 30)  # noqa: E731
    dates, k = [], 0
    while True:
        m = end.year * 12 + end.month - 1 - k * 12 // f
        d = date(m // 12, m % 12 + 1, end.day)
        if d <= settle:
            break
        dates.append(d)
        k += 1
    first = min(dates)
    accrued_days = d360(d, settle) if settle.day < 31 else d360(d, settle.replace(day=30)) + (min(d.day, 30) != 30)
    w = 1 - accrued_days / (360 / f)
    pv = sum(((c / f) + (100 if x == end else 0)) / (1 + y / 100 / f) ** (w + i) for i, x in enumerate(sorted(dates)))
    if len(dates) > 1:  # the last period uses simple interest
        near(out["dirty_price"], pv, 1e-6, 1e-5)
        near(out["accrued_interest"], c / f * (1 - w), 1e-6, 1e-5)
        assert out["next_coupon"] == str(first) and out["coupons_left"] == len(dates)
    back = run(
        "bonds.on_date",
        settlement=str(settle),
        maturity=str(end),
        coupon_percent=c,
        payments_per_year=f,
        basis="30/360",
        clean_price=out["clean_price"],
    )
    near(back["yield_percent"], y, 1e-4, 1e-4)


def test_spread_and_rate_risk(rng):
    n, c = rng.randint(1, 15), rng.uniform(0, 9)
    spots = [rng.uniform(1, 7) for _ in range(n)]
    price = rng.uniform(80, 110)
    z = run("bonds.spread", price=price, coupon_percent=c, years=n, spot_rates_percent=spots)["z_spread_points"]
    near(sum((c + 100 * (k == n)) / (1 + spots[k - 1] / 100 + z / 1e4) ** k for k in range(1, n + 1)), price, 1e-5)


def tree_price(pars, vol, coupon, spread, kind, strike, first):
    """A separate lognormal tree: rates half as likely up or down, fitted year by year to par bonds."""
    lows = []

    def value(c, n, oas=0.0, option=None):
        v = np.full(n + 1, 100.0 + c)
        for t in range(n - 1, -1, -1):
            r = lows[t] * np.exp(2 * vol * np.arange(t + 1)) + oas
            v = (v[1 : t + 2] + v[: t + 1]) / 2 / (1 + r)
            if option and first <= t:
                v = np.minimum(v, strike) if option == "callable" else np.maximum(v, strike)
            if t:
                v = v + c
        return float(v[0])

    for n, p in enumerate(pars, 1):

        def gap(x, n=n, p=p):
            lows.append(x)
            out = value(p, n) - 100
            lows.pop()
            return out

        lows.append(optimize.brentq(gap, 1e-6, 1, xtol=1e-15))
    return value(coupon, len(pars), spread), value(coupon, len(pars), spread, kind)


def test_callable_and_putable_bonds(rng):
    n = rng.randint(2, 7)
    pars = list(np.linspace(rng.uniform(2, 5), rng.uniform(3, 7), n))
    vol, c, kind = rng.uniform(5, 25), rng.uniform(2, 9), rng.choice(("callable", "putable"))
    out = run("bonds.embedded_option", par_rates_percent=pars, volatility_percent=vol, coupon_percent=c, kind=kind)
    plain, whole = tree_price(pars, vol / 100, c, 0, kind, 100, 1)
    near(out["straight_value"], plain, 1e-6, 1e-4)
    near(out["value"], whole, 1e-6, 1e-4)
    out = run(
        "bonds.embedded_option", par_rates_percent=pars, volatility_percent=vol, coupon_percent=c, kind=kind, market_price=whole * 0.99
    )
    oas = next(v for k, v in out.items() if "adjusted_spread" in k)
    near(tree_price(pars, vol / 100, c, oas / 1e4, kind, 100, 1)[1], whole * 0.99, 1e-5)


def test_mortgage_pool(rng):
    n, r, psa, age = rng.randint(24, 360), rng.uniform(3, 9), rng.uniform(0, 400), rng.randint(0, 60)
    out = run(
        "mortgage_pool.cash_flows",
        balance=1e6,
        mortgage_rate_percent=r,
        months_left=n,
        pass_through_rate_percent=r - 0.5,
        prepayment={"kind": "psa", "percent": psa},
        age_months=age,
    )
    left, weighted, prepaid, interest = 1e6, 0, 0, 0
    for k in range(1, n + 1):
        cpr = psa / 100 * 0.06 * min((age + k) / 30, 1)
        interest += left * (r - 0.5) / 1200
        due = pmt(left, r, n - k + 1) - left * r / 1200
        early = (left - due) * (1 - (1 - cpr) ** (1 / 12))
        prepaid, weighted, left = prepaid + early, weighted + k * (due + early), left - due - early
    near(out["average_life_years"], weighted / 1e6 / 12)
    near(out["prepaid"], prepaid, tol=0.01)
    near(out["interest_to_investors"], interest, tol=0.01)


def test_default_swap_and_exposure(rng):
    h, r, rec, years = rng.uniform(0.2, 9), rng.uniform(0, 8), rng.uniform(0, 80), rng.randint(1, 10)
    out = run(
        "credit.default_swap", notional=1, years=years, risk_free_percent=r, recovery_percent=rec, hazard_percent=h, payments_per_year=12
    )
    a = (h + r) / 100  # with constant rates the exact continuous answer is intensity x loss
    near(out["fair_spread_points"], h * (100 - rec) * math.exp(r / 2400), 1e-3)  # premiums come half a month late on average
    near(out["protection_leg"], (1 - rec / 100) * h / 100 * (1 - math.exp(-a * years)) / a, 1e-3)
    back = run(
        "credit.default_swap",
        notional=1,
        years=years,
        risk_free_percent=r,
        recovery_percent=rec,
        spread_points=out["fair_spread_points"],
        payments_per_year=12,
    )
    near(back["default_intensity_percent"], h, 1e-5)
    rows = [
        {"expected_exposure": rng.uniform(0, 99), "default_percent": rng.uniform(0, 9), "discount_factor": rng.uniform(0.5, 1)}
        for _ in range(5)
    ]
    cva = run("credit.counterparty", periods=rows, recovery_percent=rec)["credit_adjustment"]
    near(cva, (1 - rec / 100) * sum(x["expected_exposure"] * x["default_percent"] / 100 * x["discount_factor"] for x in rows))


def test_structural_default(rng):
    v, vol, debt, t, r = 100, rng.uniform(0.1, 0.5), rng.uniform(30, 95), rng.uniform(0.5, 5), rng.uniform(0, 0.08)
    d1 = (math.log(v / debt) + (r + vol**2 / 2) * t) / vol / math.sqrt(t)
    equity = v * stats.norm.cdf(d1) - debt * math.exp(-r * t) * stats.norm.cdf(d1 - vol * math.sqrt(t))
    out = run(
        "credit.structural_model",
        equity_value=equity,
        equity_volatility_percent=100 * stats.norm.cdf(d1) * vol * v / equity,
        debt=debt,
        years=t,
        risk_free_percent=100 * r,
    )
    near(out["asset_value"], v, 1e-4)
    near(out["asset_volatility_percent"], 100 * vol, 1e-3)
    near(out["chance_of_default_percent"], 100 * stats.norm.cdf(vol * math.sqrt(t) - d1), 1e-3, 1e-4)


# --- Risk and options ---


def test_volatility_and_backtest(rng):
    x = [round(rng.gauss(0, 2), 3) for _ in range(rng.randint(5, 40))]
    near(run("risk.volatility", returns_percent=x, method="sample")["volatility_percent"], np.std(x, ddof=1))
    n, k, c = rng.choice((250, 500, 1000)), rng.randint(0, 20), rng.choice((95, 99))
    p = 1 - c / 100
    lr = 2 * (stats.binom.logpmf(k, n, k / n) - stats.binom.logpmf(k, n, p))
    out = run("risk.model_test", observations=n, exceptions=k, confidence_percent=c)
    near(out["statistic"], lr, 1e-5, 1e-5)
    near(out["p_value"], stats.chi2.sf(lr, 1), 1e-4, 1e-5)


def test_position_size(rng):
    p, gain, loss = rng.uniform(0.45, 0.8), rng.uniform(1, 3), rng.uniform(0.3, 1)
    best = optimize.minimize_scalar(
        lambda f: -(p * math.log(1 + f * gain) + (1 - p) * math.log(1 - f * loss)),
        bounds=(0, 0.999 / loss),
        method="bounded",
        options={"xatol": 1e-10},
    )
    out = run("risk.position_size", win_percent=100 * p, gain_per_unit=gain, loss_per_unit=loss)
    near(out["kelly_percent"], 100 * best.x, 1e-3, 1e-2)


def expected(f, s, r, q, v, t, h=None, down=True):
    """Discounted average of f(price at the end), over paths that never touch h."""
    m, sd = (r - q - v * v / 2) * t, v * math.sqrt(t)
    b = math.log(h / s) if h else 0
    low, high = m - 10 * sd, m + 10 * sd
    if h:
        low, high = (b, high) if down else (low, b)

    def g(x):
        density = stats.norm.pdf(x, m, sd)
        if h:
            density -= math.exp(2 * m * b / sd**2) * stats.norm.pdf(x, m + 2 * b, sd)
        return f(s * math.exp(x)) * density

    grid = np.linspace(low, high, 41)
    return math.exp(-r * t) * sum(integrate.quad(g, a, z, epsabs=1e-10)[0] for a, z in itertools.pairwise(grid))


@pytest.mark.parametrize("kind", ["down_and_out", "up_and_out", "down_and_in", "up_and_in"])
@pytest.mark.parametrize("side", ["call", "put"])
@pytest.mark.parametrize("seed", range(5))
def test_barrier_options(kind, side, seed):
    rng = random.Random(seed)
    s, k, t, r, q, v = 100, rng.uniform(80, 120), rng.uniform(0.3, 2), rng.uniform(0, 0.08), rng.uniform(0, 0.05), rng.uniform(0.12, 0.4)
    h = rng.uniform(75, 97) if kind.startswith("down") else rng.uniform(103, 130)
    pay = (lambda x: max(x - k, 0)) if side == "call" else (lambda x: max(k - x, 0))
    alive = expected(pay, s, r, q, v, t, h, kind.startswith("down"))
    want = alive if kind.endswith("out") else expected(pay, s, r, q, v, t) - alive
    out = run(
        "options.exotic",
        kind=kind,
        side=side,
        spot=s,
        strike=k,
        years=t,
        risk_free_percent=100 * r,
        yield_percent=100 * q,
        volatility_percent=100 * v,
        barrier=h,
    )
    near(out["price"], want, 1e-3, 2e-3)


def test_other_exotic_options(rng):
    s, k, t, r, q, v = 100, rng.uniform(80, 120), rng.uniform(0.3, 2), rng.uniform(0, 0.08), rng.uniform(0, 0.05), rng.uniform(0.12, 0.4)
    base = {"spot": s, "strike": k, "years": t, "risk_free_percent": 100 * r, "yield_percent": 100 * q, "volatility_percent": 100 * v}
    side = rng.choice(("call", "put"))
    hit = lambda x, level: x > level if side == "call" else x < level  # noqa: E731
    near(
        run("options.exotic", kind="cash_or_nothing", side=side, payout=10, **base)["price"],
        expected(lambda x: 10 * hit(x, k), s, r, q, v, t),
        2e-2,
        2e-2,
    )
    near(
        run("options.exotic", kind="asset_or_nothing", side=side, **base)["price"],
        expected(lambda x: x * hit(x, k), s, r, q, v, t),
        2e-2,
        2e-2,
    )
    up = 1 if side == "call" else -1
    near(
        run("options.exotic", kind="gap", side=side, trigger=105, **base)["price"],
        expected(lambda x: up * (x - k) * hit(x, 105), s, r, q, v, t),
        2e-2,
        0.2,
    )
    # The log of a continuous geometric average is normal, with a third of the variance and half the drift.
    m, sd = (r - q - v * v / 2) * t / 2, v * math.sqrt(t / 3)
    want = (
        math.exp(-r * t)
        * integrate.quad(
            lambda z: max(up * (s * math.exp(m + sd * z) - k), 0) * stats.norm.pdf(z), -9, 9, points=[(math.log(k / s) - m) / sd], limit=200
        )[0]
    )
    near(run("options.exotic", kind="asian_geometric", side=side, **base)["price"], want, 1e-5, 1e-5)
    s2, v2, rho = rng.uniform(80, 120), rng.uniform(0.1, 0.4), rng.uniform(-0.8, 0.8)
    nodes, weights = np.polynomial.hermite_e.hermegauss(150)
    a, b = np.meshgrid(nodes, nodes)
    one = s * np.exp((r - q - v * v / 2) * t + v * math.sqrt(t) * a)
    two = s2 * np.exp((r - v2 * v2 / 2) * t + v2 * math.sqrt(t) * (rho * a + math.sqrt(1 - rho**2) * b))
    want = math.exp(-r * t) * float((np.outer(weights, weights) * np.maximum(one - two, 0)).sum()) / (2 * math.pi)
    near(
        run("options.exotic", kind="exchange", second_spot=s2, second_volatility_percent=100 * v2, correlation=rho, **base)["price"],
        want,
        1e-2,
        5e-2,
    )


def test_caps_and_swaptions(rng):
    k, vol = rng.uniform(2, 7), rng.uniform(0.1, 0.5)
    rows = [
        {"starts_in_years": 0.25 * i, "forward_percent": rng.uniform(2, 7), "discount_factor": math.exp(-0.05 * 0.25 * (i + 1))}
        for i in range(1, 6)
    ]

    def leg(f, t, up):
        sd = vol * math.sqrt(t)
        return integrate.quad(
            lambda z: max(up * (f * math.exp(sd * z - sd * sd / 2) - k), 0) * stats.norm.pdf(z),
            -9,
            9,
            points=[(math.log(k / f) + sd * sd / 2) / sd],
            limit=200,
        )[0]

    for kind, up in (("cap", 1), ("floor", -1)):
        out = run(
            "options.rate_cap", kind=kind, notional=1000, strike_percent=k, volatility_percent=100 * vol, periods=rows, payments_per_year=4
        )
        near(
            out["value"],
            sum(1000 * 0.25 * x["discount_factor"] * leg(x["forward_percent"], x["starts_in_years"], up) / 100 for x in rows),
            1e-5,
            1e-5,
        )
    t, rate = 2, rng.uniform(2, 7)
    rows = [{"starts_in_years": t, "forward_percent": rate, "discount_factor": math.exp(-0.05 * (t + 0.5 * i))} for i in range(1, 7)]
    out = run(
        "options.rate_cap",
        kind="receiver_swaption",
        notional=1000,
        strike_percent=k,
        volatility_percent=100 * vol,
        periods=rows,
        payments_per_year=2,
    )
    near(out["value"], 1000 * 0.5 * sum(x["discount_factor"] for x in rows) * leg(rate, t, -1) / 100, 1e-5, 1e-5)


def test_swaption_from_hulls_book():
    """Flat 6% continuous curve, five years into a three-year swap: published value 2.07."""
    r = 2 * (math.exp(0.03) - 1) * 100
    rows = [{"starts_in_years": 5, "forward_percent": r, "discount_factor": math.exp(-0.06 * (5 + 0.5 * i))} for i in range(1, 7)]
    out = run(
        "options.rate_cap",
        kind="payer_swaption",
        notional=100,
        strike_percent=6.2,
        volatility_percent=20,
        periods=rows,
        payments_per_year=2,
    )
    assert round(out["value"], 2) == 2.07


# --- Portfolios and property ---


def test_dated_flows_and_fund_returns(rng):
    a = some_day(rng)
    days = sorted(rng.sample(range(1, 2000), 5))
    flows = [(0, -1000.0)] + [(d, rng.uniform(100, 500)) for d in days]
    out = run("appraisal.dated_cash_flows", cash_flows=[{"date": str(a + timedelta(d)), "amount": x} for d, x in flows], rate_percent=7)
    npv = lambda r: sum(x / (1 + r) ** (d / 365) for d, x in flows)  # noqa: E731
    near(out["net_present_value"], npv(0.07), tol=1e-4)
    near(out["irr_percent"], 100 * optimize.brentq(npv, -0.99, 50, xtol=1e-14), 1e-5, 1e-4)
    # A fund with known returns between flows: the time-weighted return must give them back.
    value, growth, moves = 1000.0, 1.0, []
    for d in (100, 300):
        g = rng.uniform(0.8, 1.3)
        value, growth, x = value * g, growth * g, rng.uniform(-200, 500)
        moves.append({"date": str(a + timedelta(d)), "amount": x, "value_before": value})
        value += x
    g = rng.uniform(0.8, 1.3)
    out = run(
        "portfolio.fund_return", start_date=str(a), start_value=1000, end_date=str(a + timedelta(400)), end_value=value * g, flows=moves
    )
    near(out["time_weighted_percent"], 100 * (growth * g - 1), 1e-5, 1e-4)
    r = out["money_weighted_yearly_percent"] / 100
    near(
        1000 * (1 + r) ** (400 / 365) + moves[0]["amount"] * (1 + r) ** (300 / 365) + moves[1]["amount"] * (1 + r) ** (100 / 365),
        value * g,
        1e-5,
    )


def test_portfolio_measures(rng):
    x = [round(rng.gauss(0.5, 4), 3) for _ in range(rng.randint(6, 60))]
    out, wealth = run("portfolio.downside", returns_percent=x, target_percent=0.2), np.cumprod([1] + [1 + v / 100 for v in x])
    near(out["largest_drawdown_percent"], 100 * max(1 - w / max(wealth[: i + 1]) for i, w in enumerate(wealth)))
    down = math.sqrt(np.mean(np.minimum(np.array(x) - 0.2, 0) ** 2))
    near(out["downside_deviation_percent"], down)
    near(out["sortino_ratio"], (np.mean(x) - 0.2) / down, 1e-5)
    names, w, b = "abcd", np.array([rng.random() for _ in range(4)]), np.array([rng.random() for _ in range(4)])
    w, b = np.round(100 * w / w.sum(), 4), np.round(100 * b / b.sum(), 4)
    w[-1], b[-1] = 100 - w[:-1].sum(), 100 - b[:-1].sum()
    rows = [
        {
            "name": n,
            "portfolio_weight_percent": round(p, 4),
            "benchmark_weight_percent": round(q, 4),
            "portfolio_return_percent": rng.uniform(-9, 15),
            "benchmark_return_percent": rng.uniform(-9, 15),
        }
        for n, p, q in zip(names, w.tolist(), b.tolist())
    ]
    out = run("portfolio.attribution", sectors=rows)
    near(
        out["excess_percent"],
        sum(
            r["portfolio_weight_percent"] * r["portfolio_return_percent"] - r["benchmark_weight_percent"] * r["benchmark_return_percent"]
            for r in rows
        )
        / 100,
    )
    near(out["allocation"] + out["selection"] + out["interaction"], out["excess_percent"], tol=1e-5)


def test_rebalance_after_costs(rng):
    values, cost = [rng.uniform(10, 900) for _ in range(4)], rng.uniform(0, 2)
    targets = [10, 20, 30, 40]
    out = run(
        "portfolio.rebalance",
        holdings=[{"name": str(i), "value": v, "target_percent": t} for i, (v, t) in enumerate(zip(values, targets))],
        cost_percent=cost,
    )
    trades = [x["trade"] for x in out["trades"]]
    after = [v + t for v, t in zip(values, trades)]
    near(sum(after), sum(values) - cost / 100 * sum(map(abs, trades)), 1e-4)
    for a, t in zip(after, targets):
        near(100 * a / sum(after), t, 1e-4)


def test_property_and_project_debt(rng):
    flows, rate, cover = [rng.uniform(50, 200) for _ in range(rng.randint(2, 15))], rng.uniform(1, 12), rng.uniform(1.05, 2)
    out = run("project_finance.debt_size", cash_flows_available=flows, rate_percent=rate, cover_required=cover)
    left = out["debt"]
    for f in flows:
        left = left * (1 + rate / 100) - f / cover
    near(left, 0, tol=1e-3)
    loan, r = rng.uniform(1e5, 9e5), rng.uniform(1, 9)
    out = run(
        "property.rental", price=1e6, gross_rent=1.5e5, operating_costs=4e4, vacancy_percent=5, loan=loan, rate_percent=r, loan_months=300
    )
    near(out["net_operating_income"], 1.5e5 * 0.95 - 4e4)
    near(out["debt_service_cover"], (1.5e5 * 0.95 - 4e4) / (12 * pmt(loan, r, 300)))


# --- Start-ups, insurance, forecasting ---


def test_funding_round_promises(rng):
    pre, new = rng.uniform(5e6, 5e7), rng.uniform(1e6, 1e7)
    notes = [
        {
            "name": f"n{i}",
            "amount": rng.uniform(1e5, 9e5),
            "cap": rng.uniform(3e6, 6e7),
            "cap_type": rng.choice(("pre_money", "post_money")),
            "discount_percent": rng.choice((0, 15, 20)),
        }
        for i in range(rng.randint(1, 3))
    ]
    pool = rng.choice((None, 8, 15))
    holders = [{"name": "F", "shares": 8e6}, {"name": "Pool", "shares": 5e5, "option_pool": True}]
    out = run(
        "venture.funding_round",
        holders=holders,
        investment=new,
        pre_money=pre,
        notes=notes,
        **({"option_pool_percent": pool} if pool else {}),
    )
    rows, price = {h["name"]: h for h in out["holders"]}, pre / sum(h["shares"] for h in out["holders"] if h["name"] != "New investor")
    near(out["price_per_share"], price, 1e-5)
    near(rows["New investor"]["percent"], 100 * new / (pre + new))
    company = 8.5e6 + sum(rows[n["name"]]["shares"] for n in notes)
    for n in notes:  # each note gets the better of its two promises
        cap = n["amount"] / n["cap"] * company if n["cap_type"] == "post_money" else n["amount"] / (n["cap"] / 8.5e6)
        near(rows[n["name"]]["shares"], max(cap, n["amount"] / (price * (1 - n["discount_percent"] / 100))), 1e-5)
    if pool:
        options = rows["Pool"]["percent"] + rows.get("New options", {"percent": 0})["percent"]
        near(options, pool, 1e-5) if "New options" in rows else None
        assert options > pool - 1e-4


def waterfall(proceeds, classes, common, converted):
    """Pays out cent by cent in thought: preferences by rank, then equal amounts per share with caps, by bisection."""
    left, got = proceeds, {}
    for rank in sorted({c["rank"] for c in classes}):
        group = [c for c in classes if c["rank"] == rank and c["name"] not in converted]
        due = sum(c["invested"] * c.get("multiple", 1) for c in group)
        for c in group:
            got[c["name"]] = c["invested"] * c.get("multiple", 1) * min(1, left / due)
        left -= min(due, left)

    def share(each):
        out = {}
        for c in classes:
            if c["name"] in converted:
                out[c["name"]] = each * c["shares"]
            elif c.get("participating"):
                room = c["invested"] * c["cap_multiple"] - got[c["name"]] if "cap_multiple" in c else math.inf
                out[c["name"]] = min(each * c["shares"], max(room, 0))
        return out

    low, high = 0.0, left / common
    for _ in range(200):
        mid = (low + high) / 2
        low, high = (mid, high) if sum(share(mid).values()) + mid * common < left else (low, mid)
    extra = share(low)
    return {c["name"]: got.get(c["name"], 0) + extra.get(c["name"], 0) for c in classes}


@pytest.mark.parametrize("seed", range(80))
def test_exit_waterfall_is_stable(seed):
    """No class may be better off by changing its mind about converting."""
    rng = random.Random(seed)
    classes = []
    for i in range(rng.randint(1, 4)):
        c = {
            "name": f"c{i}",
            "invested": rng.randint(1, 30),
            "shares": rng.randint(1, 20),
            "rank": rng.randint(1, 3),
            "multiple": rng.choice((1, 1, 1.5, 2)),
        }
        if rng.random() < 0.5:
            c["participating"] = True
            if rng.random() < 0.6:
                c["cap_multiple"] = c["multiple"] + rng.choice((0.5, 1, 2))
        classes.append(c)
    common, proceeds = rng.randint(5, 40), rng.randint(1, 300)
    out = run("venture.exit_waterfall", proceeds=proceeds, classes=classes, common_shares=common)
    converted = {r["name"] for r in out["classes"] if r["converts"]}
    paid = waterfall(proceeds, classes, common, converted)
    for r in out["classes"]:
        near(r["gets"], paid[r["name"]], 1e-5, 1e-5)
        other = waterfall(proceeds, classes, common, converted ^ {r["name"]})
        assert other[r["name"]] <= paid[r["name"]] + 1e-5, (r, other, classes, proceeds, common)


def test_claims_and_life_cover(rng):
    n = rng.randint(3, 7)
    full = np.cumsum([[rng.uniform(5, 100) for _ in range(n)] for _ in range(n)], axis=1)
    out = run("insurance.claims_reserve", cumulative_claims=[list(full[i, : n - i]) for i in range(n)])
    guess = full.copy()
    for j in range(1, n):
        f = guess[: n - j, j].sum() / guess[: n - j, j - 1].sum()
        guess[n - j :, j] = guess[n - j :, j - 1] * f
    near(out["reserve"], sum(guess[i, -1] - full[i, n - 1 - i] for i in range(n)), 1e-5)
    q, v = [rng.uniform(0.1, 20) for _ in range(rng.randint(1, 20))], 1 / 1.04
    alive = [1.0]
    for x in q:
        alive.append(alive[-1] * (1 - x / 100))
    premium = run("insurance.life_premium", yearly_death_percent=q, interest_percent=4, kind="endowment", sum_insured=1000)
    fund = premium["single_premium"]  # a pool of insured people: the fund must end at nothing
    for t in range(len(q)):
        fund = fund / v - 1000 * (alive[t] - alive[t + 1])
    near(fund, 1000 * alive[-1], tol=1e-3)
    near(premium["yearly_premium"] * sum(alive[t] * v**t for t in range(len(q))), premium["single_premium"], 1e-5)


def test_forecasts(rng):
    x = [rng.uniform(10, 50) for _ in range(12)]
    level, a = x[0], 0.3
    for v in x:
        level += a * (v - level)
    near(run("forecast.smoothing", values=x, method="exponential", smoothing=a)["forecast"][0], level)
    near(run("forecast.smoothing", values=x, method="moving_average", periods=4)["forecast"][0], np.mean(x[-4:]))
    # Data built from a line and a season must be taken apart exactly.
    m = rng.choice((4, 5, 12))
    season = np.array([rng.uniform(-3, 3) for _ in range(m)])
    season -= season.mean()
    series = [20 + 0.7 * i + season[i % m] for i in range(4 * m)]
    out = run("forecast.seasonal", values=series, season_length=m, model="additive", ahead=3)
    for i in range(3):
        near(out["forecast"][i]["forecast"], 20 + 0.7 * (4 * m + i) + season[i], 1e-5)


# --- Funds, banks and factor models ---


def test_carry_and_fund_fees(rng):
    invested, proceeds, years, hurdle, carry, catch = (
        100,
        rng.uniform(50, 400),
        rng.uniform(1, 9),
        rng.uniform(0, 12),
        rng.uniform(5, 30),
        rng.choice((0, 50, 80, 100)),
    )
    out = run(
        "funds.carried_interest",
        invested=invested,
        proceeds=proceeds,
        years=years,
        hurdle_percent=hurdle,
        carry_percent=carry,
        catch_up_percent=catch,
    )
    # Hand the money out in small coins and ask each time who is next.
    coin, manager, given, pref = proceeds / 100_000, 0.0, 0.0, invested * (1 + hurdle / 100) ** years
    for _ in range(100_000):
        if given >= pref:
            behind = manager < carry / 100 * (given - invested) - 1e-9
            manager += coin * (catch if behind and catch > carry else carry) / 100
        given += coin
    near(out["carried_interest"], manager, 1e-3, 0.02)
    flows = [rng.uniform(-30, 40) for _ in range(6)]
    fees = run(
        "funds.performance_fee",
        start_value=100,
        returns_percent=flows,
        management_fee_percent=1.5,
        performance_fee_percent=20,
        hurdle_percent=3,
    )
    value = mark = 100.0
    for r in flows:
        net = value * (1 + r / 100) - value * 0.015
        value = net - 0.2 * max(net - mark * 1.03, 0)
        mark = max(mark, value)
    near(fees["end_value"], value)


def test_bank_ratios(rng):
    a, b, c = (rng.uniform(0, 100) for _ in range(3))
    out = run("banking.liquidity", level_1=a, level_2a=b, level_2b=c, outflows=100, inflows=rng.uniform(0, 200))
    # The most that may be counted: level 2 up to 40% and level 2B up to 15% of the total.
    best = optimize.linprog(
        [-1, -1, -1], A_ub=[[-0.4, 0.6, 0.6], [-0.15, -0.15, 0.85]], b_ub=[0, 0], bounds=[(0, a), (0, 0.85 * b), (0, 0.5 * c)]
    )
    near(out["liquid_assets"], -best.fun, 1e-6, 1e-5)
    y, duration, debt = rng.uniform(1, 9), rng.randint(1, 10), rng.randint(1, 10)
    out = run(
        "banking.rate_gap",
        assets=[{"amount": 100, "duration": duration}],
        liabilities=[{"amount": 80, "duration": debt}],
        rate_change_percent=0.001,
        yield_percent=y,
    )
    moved = 100 * ((1 + y / 100) / (1 + y / 100 + 1e-5)) ** duration - 80 * ((1 + y / 100) / (1 + y / 100 + 1e-5)) ** debt
    near(out["change_in_equity"], moved - 20, 1e-3, 1e-5)


def test_migration_and_immunisation(rng):
    m = np.array([[rng.random() + 3 * (i == j) for j in range(4)] for i in range(4)])
    m[-1] = [0, 0, 0, 1]
    m = 100 * m / m.sum(axis=1, keepdims=True)
    out = run("credit.rating_migration", ratings=list("ABCD"), matrix_percent=m.tolist(), years=7)
    near(out["default_percent"]["B"], 100 * np.linalg.matrix_power(m / 100, 7)[1, 3])
    y, due = rng.uniform(1, 9), rng.uniform(3, 6)
    bonds = [
        {"name": "s", "coupon_percent": rng.uniform(0, 8), "years": 2},
        {"name": "l", "coupon_percent": rng.uniform(0, 5), "years": 12},
    ]
    out = run("bonds.immunise", liability=1000, due_in_years=due, yield_percent=y, bonds=bonds)

    def surplus(r):
        value = sum(
            h["face_value"] * (b["coupon_percent"] / 100 * sum((1 + r) ** -t for t in range(1, b["years"] + 1)) + (1 + r) ** -b["years"])
            for h, b in zip(out["bonds"], bonds)
        )
        return value - 1000 * (1 + r) ** -due

    near(surplus(y / 100), 0, tol=1e-4)
    near((surplus(y / 100 + 1e-4) - surplus(y / 100 - 1e-4)) / 2e-4, 0, tol=1e-2)
    assert surplus(y / 100 + 0.01) > 0 and surplus(y / 100 - 0.01) > 0


def test_regression_and_views(rng):
    gen = np.random.default_rng(rng.randrange(10**6))
    n, k = rng.randint(8, 60), rng.randint(1, 4)
    x, y = gen.normal(size=(n, k)), gen.normal(size=n)
    out = run("stats.multiple_regression", y=y.tolist(), factors=[{"name": f"f{i}", "values": x[:, i].tolist()} for i in range(k)])
    full = np.column_stack([np.ones(n), x])
    beta, rss, *_ = np.linalg.lstsq(full, y, rcond=None)
    error = np.sqrt(rss[0] / (n - k - 1) * np.diag(np.linalg.inv(full.T @ full)))
    for row, b, s in zip(out["coefficients"], beta, error):
        near(row["coefficient"], b)
        near(row["standard_error"], s)
        near(row["p_value"], 2 * stats.t.sf(abs(b / s), n - k - 1), 1e-5, 2e-6)
    near(out["r_squared"], 1 - rss[0] / ((y - y.mean()) ** 2).sum())
    sd, w = gen.uniform(5, 40, 3), np.array([50.0, 30.0, 20.0])
    r = gen.uniform(-0.3, 0.8)
    corr = np.full((3, 3), r) + np.eye(3) * (1 - r)
    cov, delta, tau = corr * np.outer(sd, sd) / 1e4, 2.5, 0.05
    p, q = np.array([[1.0, -1, 0], [0, 0, 1]]), np.array([0.02, 0.05])
    omega = np.diag(np.diag(tau * p @ cov @ p.T))
    pi, inv = delta * cov @ w / 100, np.linalg.inv
    post = inv(inv(tau * cov) + p.T @ inv(omega) @ p) @ (inv(tau * cov) @ pi + p.T @ inv(omega) @ q)
    out = run(
        "portfolio.black_litterman",
        assets=[{"name": c, "market_weight_percent": float(a), "deviation_percent": float(d)} for c, a, d in zip("ABC", w, sd)],
        correlations=[[float(corr[min(i, j), max(i, j)]) if i != j else 1 for j in range(3)] for i in range(3)],
        risk_aversion=delta,
        views=[{"weights": {"A": 1, "B": -1}, "return_percent": 2}, {"weights": {"C": 1}, "return_percent": 5}],
    )
    for row, a, b in zip(out["assets"], post, inv(cov) @ post / delta):
        near(row["return_percent"], 100 * a)
        near(row["best_weight_percent"], 100 * b, 1e-5, 1e-4)


def test_warrants(rng):
    s, k, t, r, v, n, m = (
        50,
        rng.uniform(30, 70),
        rng.uniform(0.5, 6),
        rng.uniform(0, 0.07),
        rng.uniform(0.15, 0.6),
        1000,
        rng.uniform(10, 900),
    )
    out = run(
        "options.warrant",
        share_price=s,
        exercise_price=k,
        years=t,
        risk_free_percent=100 * r,
        volatility_percent=100 * v,
        shares=n,
        warrants=m,
    )
    firm = (n * s + m * out["value"]) / n  # at the end the warrant holder gets a diluted share of the firm
    near(out["value"], expected(lambda x: max((n * x + m * k) / (n + m) - k, 0), firm, r, 0, v, t), 1e-4, 1e-4)
