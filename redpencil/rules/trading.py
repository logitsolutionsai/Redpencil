"""Volatility, risk model tests, position size, further options, and fund returns between dates."""

import math
from decimal import Decimal
from statistics import NormalDist

from redpencil.engine import check_equal, invalid, need
from redpencil.rules.bookkeeping import _date
from redpencil.rules.fixed_income import _cdf, _root, _sum

ZERO, ONE, HUNDRED = Decimal(0), Decimal(1), Decimal(100)
NORMAL = NormalDist()


def volatility(
    returns_percent, method, decay=None, omega=None, alpha=None, beta=None, start_variance=None, periods_in_year=Decimal(252), horizon=ONE
):
    xs = [r / HUNDRED for r in returns_percent]
    n, steps, out = len(xs), [], {}
    if method == "sample":
        if n < 2:
            raise need("A sample needs at least two returns.", "returns_percent")
        mean = _sum(xs) / n
        var = _sum((x - mean) ** 2 for x in xs) / (n - 1)
        steps.append(f"Mean {mean}, variance {var} with n - 1 = {n - 1}")
        ahead = var * horizon
    elif method == "ewma":
        lam = decay if decay is not None else Decimal("0.94")
        var = start_variance if start_variance is not None else xs[0] ** 2
        for x in xs if start_variance is not None else xs[1:]:
            var = lam * var + (1 - lam) * x * x
        steps.append(f"Each day: variance = {lam} x yesterday's variance + {1 - lam} x return^2. Latest {var}")
        ahead = var * horizon
    else:
        if None in (omega, alpha, beta):
            raise need("GARCH(1,1) needs omega, alpha and beta.", "omega")
        if alpha + beta >= 1:
            raise invalid("alpha + beta must be below 1, or the variance never settles.")
        settled = omega / (1 - alpha - beta)
        var = start_variance if start_variance is not None else settled
        for x in xs:
            var = omega + alpha * x * x + beta * var
        out["long_run_volatility_percent"] = settled.sqrt() * HUNDRED
        steps += [
            f"Each day: variance = {omega} + {alpha} x return^2 + {beta} x yesterday's variance. Next day {var}",
            f"Long-run variance = {omega} / (1 - {alpha} - {beta}) = {settled}",
        ]
        ahead = _sum(settled + (alpha + beta) ** k * (var - settled) for k in range(int(horizon)))
    return {
        "result": {
            "variance": var,
            "volatility_percent": var.sqrt() * HUNDRED,
            "yearly_volatility_percent": (var * periods_in_year).sqrt() * HUNDRED,
            "volatility_over_horizon_percent": ahead.sqrt() * HUNDRED,
            **out,
        },
        "steps": steps,
        "assumptions": [] if method == "sample" else ["The mean daily return is taken as zero."],
    }


def risk_model_test(observations, exceptions, confidence_percent):
    n, x, p = int(observations), int(exceptions), 1 - float(confidence_percent) / 100
    if x > n:
        raise invalid("There cannot be more exceptions than observations.")
    log_like = lambda q: (x * math.log(q) if x else 0) + ((n - x) * math.log(1 - q) if n - x else 0)  # noqa: E731
    stat = max(0.0, -2 * (log_like(p) - log_like(x / n)))
    chance = math.erfc(math.sqrt(stat / 2))  # chi-square with 1 degree of freedom
    out = {
        "expected_exceptions": Decimal(repr(n * p)),
        "statistic": Decimal(repr(stat)),
        "p_value": Decimal(repr(chance)),
        "model_rejected_at_5_percent": stat > 3.841459,
    }
    steps = [f"Expected {n * p:.6g} exceptions, found {x}", f"Kupiec statistic {stat:.6f} against 3.841"]
    if n == 250 and confidence_percent == 99:
        zone, add = (
            ("green", "0")
            if x <= 4
            else ("yellow", {5: "0.40", 6: "0.50", 7: "0.65", 8: "0.75", 9: "0.85"}[x])
            if x <= 9
            else ("red", "1.00")
        )
        out |= {"basel_zone": zone, "increase_in_multiplier": Decimal(add)}
        steps.append(f"Basel traffic light: {zone}, multiplier 3 + {add}")
    return {
        "result": out,
        "steps": steps,
        "assumptions": ["Exceptions are independent of each other. The test does not notice that they come in groups."],
    }


def position_size(
    win_percent=None,
    gain_per_unit=None,
    loss_per_unit=ONE,
    expected_excess_return_percent=None,
    deviation_percent=None,
    fraction_percent=HUNDRED,
    capital=None,
):
    if win_percent is not None and gain_per_unit is not None:
        p = win_percent / HUNDRED
        f = p / loss_per_unit - (1 - p) / gain_per_unit
        steps = [f"Kelly share = {p}/{loss_per_unit} - {1 - p}/{gain_per_unit} = {f}"]
        edge = p * gain_per_unit - (1 - p) * loss_per_unit
        out = {"expected_gain_per_unit": edge}
    elif expected_excess_return_percent is not None and deviation_percent is not None:
        f = expected_excess_return_percent / HUNDRED / (deviation_percent / HUNDRED) ** 2
        steps, out = [f"Kelly share = expected excess return / variance = {f}"], {}
    else:
        raise need("Give the chance and size of a win, or the expected excess return and its deviation.", "win_percent")
    use = max(f, ZERO) * fraction_percent / HUNDRED
    out |= {"kelly_percent": f * HUNDRED, "stake_percent": use * HUNDRED}
    if capital is not None:
        out["stake"] = use * capital
    if f <= 0:
        steps.append("The share is not positive: do not take this position")
    return {
        "result": out,
        "steps": steps,
        "assumptions": ["The odds are known. In practice they are estimated, so many use half of this share or less."],
    }


def risk_adjusted_return(
    revenue,
    costs,
    expected_loss,
    economic_capital,
    tax_rate_percent=ZERO,
    capital_income=ZERO,
    hurdle_percent=None,
    beta=None,
    risk_free_percent=None,
    market_return_percent=None,
):
    profit = (revenue - costs - expected_loss + capital_income) * (1 - tax_rate_percent / HUNDRED)
    raroc = profit / economic_capital * HUNDRED
    out = {"profit_after_tax": profit, "raroc_percent": raroc}
    steps = [
        f"Risk-adjusted profit = ({revenue} - {costs} - {expected_loss} + {capital_income}) x (1 - {tax_rate_percent}%) = {profit}",
        f"RAROC = {profit} / {economic_capital} = {raroc}%",
    ]
    if hurdle_percent is not None:
        out |= {"economic_profit": profit - economic_capital * hurdle_percent / HUNDRED, "creates_value": raroc > hurdle_percent}
    if None not in (beta, risk_free_percent, market_return_percent):
        if not beta:
            raise invalid("The adjusted measure divides by beta, which is zero.")
        adjusted = (raroc - risk_free_percent) / beta
        out |= {"adjusted_raroc_percent": adjusted, "beats_market": adjusted > market_return_percent - risk_free_percent}
        steps.append(
            f"Adjusted RAROC = ({raroc} - {risk_free_percent}) / {beta} = {adjusted}%, against the market premium of {market_return_percent - risk_free_percent}%"
        )
    return {"result": out, "steps": steps}


# --- Options ---------------------------------------------------------------------------------------------------------


def exotic_option(
    kind,
    spot,
    strike,
    years,
    risk_free_percent,
    volatility_percent,
    side="call",
    yield_percent=ZERO,
    payout=None,
    trigger=None,
    barrier=None,
    second_spot=None,
    second_volatility_percent=None,
    second_yield_percent=ZERO,
    correlation=None,
):
    s, k, t, r, q, v = spot, strike, years, risk_free_percent / HUNDRED, yield_percent / HUNDRED, volatility_percent / HUNDRED
    root, up = v * t.sqrt(), ONE if side == "call" else -ONE
    off, carry = (-r * t).exp(), (-q * t).exp()
    if root < Decimal("1e-6"):
        raise invalid("The volatility over the life of the option is too small.")
    d1 = lambda a, b: ((a / b).ln() + (r - q + v * v / 2) * t) / root  # noqa: E731
    out, notes = {}, []
    if kind in ("cash_or_nothing", "asset_or_nothing", "gap"):
        x = d1(s, trigger if kind == "gap" and trigger is not None else k)
        if kind == "cash_or_nothing":
            if payout is None:
                raise need("How much does the option pay?", "payout")
            price = payout * off * _cdf(up * (x - root))
        elif kind == "asset_or_nothing":
            price = s * carry * _cdf(up * x)
        else:
            if trigger is None:
                raise need("A gap option needs the price that triggers it.", "trigger")
            price = up * (s * carry * _cdf(up * x) - k * off * _cdf(up * (x - root)))
        steps = [f"d1 = {x}, d2 = {x - root}", f"Price = {price}"]
    elif kind == "asian_geometric":
        a, vol = (r - q - v * v / 6) / 2, v / Decimal(3).sqrt()
        m = vol * t.sqrt()
        x = ((s / k).ln() + (a + vol * vol / 2) * t) / m
        price = up * (s * ((a - r) * t).exp() * _cdf(up * x) - k * off * _cdf(up * (x - m)))
        steps = [f"The average has volatility {vol * HUNDRED}% and growth {a * HUNDRED}%", f"Price = {price}"]
        notes.append(
            "Geometric average of all prices over the life. An option on the arithmetic average is worth slightly more for a call."
        )
    elif kind == "exchange":
        if None in (second_spot, second_volatility_percent, correlation):
            raise need("An exchange option needs the second asset's price and volatility, and the correlation.", "second_spot")
        w = second_volatility_percent / HUNDRED
        vol = (v * v + w * w - 2 * correlation * v * w).sqrt()
        if vol * t.sqrt() < Decimal("1e-6"):
            raise invalid("The two assets move together, so there is nothing to choose.")
        b = (-second_yield_percent / HUNDRED * t).exp()
        x = ((s * carry / (second_spot * b)).ln() + vol * vol / 2 * t) / (vol * t.sqrt())
        price = s * carry * _cdf(x) - second_spot * b * _cdf(x - vol * t.sqrt())
        steps = [f"Volatility of the ratio = {vol * HUNDRED}%", f"Right to get the first asset for the second = {price}"]
        out["relative_volatility_percent"] = vol * HUNDRED
    else:  # barriers, by reflection (Reiner and Rubinstein), without rebate
        if barrier is None:
            raise need("At which price does the option start or end?", "barrier")
        h, down = barrier, kind.startswith("down")
        if (s <= h) if down else (s >= h):
            raise invalid("The price has already crossed the barrier.")
        eta, mu = ONE if down else -ONE, (r - q) / (v * v) - Decimal("0.5")
        big = lambda n: ((h / s).ln() * n).exp()  # noqa: E731
        shift = (1 + mu) * root
        x1, x2 = (s / k).ln() / root + shift, (s / h).ln() / root + shift
        y1, y2 = (h * h / (s * k)).ln() / root + shift, (h / s).ln() / root + shift
        plain = lambda x: up * (s * carry * _cdf(up * x) - k * off * _cdf(up * (x - root)))  # noqa: E731
        mirror = lambda y: up * (s * carry * big(2 * (mu + 1)) * _cdf(eta * y) - k * off * big(2 * mu) * _cdf(eta * (y - root)))  # noqa: E731
        a, b, c, d = plain(x1), plain(x2), mirror(y1), mirror(y2)
        if side == "call":
            inside = (c if k > h else a - b + d) if down else (a if k > h else b - c + d)
        else:
            inside = (b - c + d if k > h else a) if down else (a - b + d if k > h else c)
        price = inside if kind.endswith("in") else a - inside
        price = max(price, ZERO)
        out["same_option_without_barrier"] = a
        steps = [
            f"Without a barrier the option is worth {a}",
            f"The one that starts at the barrier is worth {inside}",
            f"In and out options together make a plain one, so this one is worth {price}",
        ]
        notes.append("The barrier is watched all the time. With daily checks an 'out' option is worth a little more.")
    return {
        "result": {"price": price, **out},
        "steps": steps,
        "assumptions": ["Constant volatility and interest (continuous), used only at the end.", *notes],
    }


def rate_cap(kind, notional, strike_percent, volatility_percent, periods, payments_per_year=4):
    """Black's model for caps, floors and swaptions."""
    x, v, dt = strike_percent / HUNDRED, volatility_percent / HUNDRED, ONE / payments_per_year

    def black(f, t, up):
        root = v * t.sqrt()
        d1 = ((f / x).ln() + root * root / 2) / root
        return up * (f * _cdf(up * d1) - x * _cdf(up * (d1 - root)))

    if kind in ("cap", "floor"):
        up, rows = ONE if kind == "cap" else -ONE, []
        for p in periods:
            f = p["forward_percent"] / HUNDRED
            each = black(f, p["starts_in_years"], up) if p["starts_in_years"] else max(up * (f - x), ZERO)
            rows.append(notional * dt * p["discount_factor"] * each)
        return {
            "result": {"value": _sum(rows), "parts": rows},
            "steps": [f"Period {i}: {r}" for i, r in enumerate(rows, 1)],
            "assumptions": [
                "Black's model: each forward rate is lognormal. discount_factor is for the payment, at the end of each period."
            ],
        }
    start = periods[0]["starts_in_years"]
    if not start:
        raise need("When does the swap start?", "starts_in_years")
    annuity = _sum(p["discount_factor"] for p in periods) * dt
    rate = _sum(p["forward_percent"] / HUNDRED * p["discount_factor"] for p in periods) * dt / annuity
    value = notional * annuity * black(rate, start, ONE if kind == "payer_swaption" else -ONE)
    return {
        "result": {"value": value, "forward_swap_rate_percent": rate * HUNDRED, "annuity": annuity},
        "steps": [f"Forward swap rate = {rate * HUNDRED}%", f"Value = {notional} x {annuity} x Black's formula = {value}"],
        "assumptions": ["Black's model: the forward swap rate is lognormal. The option ends when the swap starts."],
    }


# --- Funds and portfolios --------------------------------------------------------------------------------------------


def dated_cash_flows(cash_flows, rate_percent=None):
    """XNPV and XIRR."""
    rows = sorted(((_date(f["date"], "date"), f["amount"]) for f in cash_flows), key=lambda x: x[0])
    first = rows[0][0]
    points = [(Decimal((d - first).days) / 365, a) for d, a in rows]
    value = lambda r: _sum(a / (1 + r) ** t for t, a in points)  # noqa: E731
    out, steps, notes = {}, [f"Years counted from {first} as days / 365"], []
    if rate_percent is not None:
        out["net_present_value"] = value(rate_percent / HUNDRED)
        steps.append(f"Value at {rate_percent}% = {out['net_present_value']}")
    if any(a > 0 for _, a in points) and any(a < 0 for _, a in points) and points[-1][0] > 0:
        grid = [
            Decimal(x) / 100
            for x in (
                -99,
                -95,
                -90,
                -80,
                -70,
                -60,
                -50,
                -40,
                -30,
                -20,
                -10,
                -5,
                0,
                5,
                10,
                15,
                20,
                30,
                40,
                50,
                75,
                100,
                150,
                200,
                300,
                500,
                1000,
                3000,
                10000,
                100000,
            )
        ]
        seen = [value(g) for g in grid]
        found = [_root(value, a, b, "rate") for a, b, x, y in zip(grid, grid[1:], seen, seen[1:]) if (x > 0) != (y > 0)]
        if len(found) == 1:
            out["irr_percent"] = found[0] * HUNDRED
            steps.append(f"The value is zero at {out['irr_percent']}% a year")
        elif found:
            out["all_irr_percent"] = [x * HUNDRED for x in found]
            notes.append("More than one rate gives zero, so none of them is a reliable return. Use the net present value.")
        else:
            notes.append("No yearly rate from -99% up gives zero.")
    else:
        notes.append("A rate of return needs money both in and out, on different dates.")
    return {"result": out, "steps": steps, "assumptions": notes}


def fund_return(start_date, start_value, end_date, end_value, flows=()):
    """Money-weighted, Modified Dietz and, with values before each flow, time-weighted return."""
    a, b = _date(start_date, "start_date"), _date(end_date, "end_date")
    span = (b - a).days
    moves = sorted(((_date(f["date"], "date"), f["amount"], f.get("value_before")) for f in flows), key=lambda x: x[0])
    if span <= 0 or any(not a <= d <= b for d, _, _ in moves):
        raise invalid("The flows must fall between the two dates.")
    net = _sum(x for _, x, _ in moves)
    average = start_value + _sum(x * Decimal((b - d).days) / span for d, x, _ in moves)
    if average <= 0:
        raise invalid("The average amount invested is not positive, so a return means nothing.")
    gain = end_value - start_value - net
    dietz, years = gain / average, Decimal(span) / 365
    out = {"gain": gain, "modified_dietz_percent": dietz * HUNDRED}
    steps = [f"Gain = {end_value} - {start_value} - {net} = {gain}", f"Average invested = {average}, Modified Dietz = {dietz * HUNDRED}%"]
    money = dated_cash_flows(
        [
            {"date": a.isoformat(), "amount": -start_value},
            *({"date": d.isoformat(), "amount": -x} for d, x, _ in moves),
            {"date": b.isoformat(), "amount": end_value},
        ]
    )
    if "irr_percent" in money["result"]:
        out["money_weighted_yearly_percent"] = money["result"]["irr_percent"]
        steps.append(f"Money-weighted return = {out['money_weighted_yearly_percent']}% a year")
    if all(v is not None for _, _, v in moves):
        growth, base = ONE, start_value
        for _, x, before in moves:
            if base <= 0:
                raise invalid("The fund is empty at some point, so the time-weighted return cannot be linked.")
            growth *= before / base
            base = before + x
        if base <= 0:
            raise invalid("The fund is empty at some point, so the time-weighted return cannot be linked.")
        growth *= end_value / base
        out["time_weighted_percent"] = (growth - 1) * HUNDRED
        steps.append(f"Time-weighted return = product of the returns between flows - 1 = {(growth - 1) * HUNDRED}%")
        if growth > 0 and years >= 1:
            out["time_weighted_yearly_percent"] = (growth ** (1 / years) - 1) * HUNDRED
    return {
        "result": out,
        "steps": steps,
        "assumptions": [
            "Flows are positive when money comes in and count from the end of their day. Returns under a year are not turned into yearly ones, except the money-weighted one."
        ],
    }


def attribution(sectors, combine_interaction=False):
    for side in ("portfolio_weight_percent", "benchmark_weight_percent"):
        if abs(_sum(s[side] for s in sectors) - HUNDRED) > Decimal("0.01"):
            raise invalid(f"The figures in {side} must add up to 100.")
    rows = []
    bench = _sum(s["benchmark_weight_percent"] * s["benchmark_return_percent"] for s in sectors) / HUNDRED
    mine = _sum(s["portfolio_weight_percent"] * s["portfolio_return_percent"] for s in sectors) / HUNDRED
    for s in sectors:
        w, b, r, m = (
            s[k] for k in ("portfolio_weight_percent", "benchmark_weight_percent", "portfolio_return_percent", "benchmark_return_percent")
        )
        rows.append(
            {
                "name": s["name"],
                "allocation": (w - b) * (m - bench) / HUNDRED,
                "selection": b * (r - m) / HUNDRED,
                "interaction": (w - b) * (r - m) / HUNDRED,
            }
        )
    if combine_interaction:
        for x in rows:
            x["selection"] += x.pop("interaction")
    keys = [k for k in rows[0] if k != "name"]
    total = {k: _sum(x[k] for x in rows) for k in keys}
    return {
        "result": {
            "portfolio_return_percent": mine,
            "benchmark_return_percent": bench,
            "excess_percent": mine - bench,
            **total,
            "sectors": rows,
        },
        "steps": [
            "Allocation = (own weight - benchmark weight) x (sector's benchmark return - whole benchmark return)",
            "Selection = benchmark weight x (own return - benchmark return)"
            if not combine_interaction
            else "Selection = own weight x (own return - benchmark return)",
            *([] if combine_interaction else ["Interaction = difference in weight x difference in return"]),
            f"Together {_sum(total.values())} points",
        ],
        "checks": [check_equal("The effects add up to the excess return", _sum(total.values()), mine - bench)],
    }


def downside(returns_percent, target_percent=ZERO, periods_in_year=Decimal(12), benchmark_returns_percent=()):
    xs, n = returns_percent, len(returns_percent)
    if any(x <= -HUNDRED for x in xs):
        raise invalid("A return of -100% or less leaves nothing to follow.")
    value = peak = ONE
    worst, since, longest = ZERO, 0, 0
    for x in xs:
        value *= 1 + x / HUNDRED
        since = 0 if value >= peak else since + 1
        peak, longest = max(peak, value), max(longest, since)
        worst = max(worst, 1 - value / peak)
    mean = _sum(xs) / n
    below = (_sum(min(x - target_percent, ZERO) ** 2 for x in xs) / n).sqrt()
    yearly = (value ** (periods_in_year / n) - 1) * HUNDRED
    out = {
        "yearly_return_percent": yearly,
        "total_return_percent": (value - 1) * HUNDRED,
        "largest_drawdown_percent": worst * HUNDRED,
        "longest_time_below_peak": longest,
        "downside_deviation_percent": below,
    }
    steps = [f"Average {mean}% a period, deviation below {target_percent}% = {below}", f"Largest fall from a peak = {worst * HUNDRED}%"]
    if below:
        out |= {
            "sortino_ratio": (mean - target_percent) / below,
            "sortino_ratio_yearly": (mean - target_percent) / below * periods_in_year.sqrt(),
        }
        losses = _sum(max(target_percent - x, ZERO) for x in xs)
        out["omega_ratio"] = _sum(max(x - target_percent, ZERO) for x in xs) / losses
    if worst:
        out["calmar_ratio"] = yearly / (worst * HUNDRED)
    if benchmark_returns_percent:
        if len(benchmark_returns_percent) != n:
            raise invalid("Give as many benchmark returns as portfolio returns.")
        for name, keep in (("up", lambda b: b > 0), ("down", lambda b: b < 0)):
            pairs = [(x, b) for x, b in zip(xs, benchmark_returns_percent) if keep(b)]
            if pairs:
                out[f"{name}_capture_percent"] = _sum(x for x, _ in pairs) / _sum(b for _, b in pairs) * HUNDRED
    return {
        "result": out,
        "steps": steps,
        "assumptions": ["The downside deviation divides by all periods, not only the bad ones. Capture ratios compare average returns."],
    }


def rebalance(holdings, cash=ZERO, tolerance_percent=ZERO, cost_percent=ZERO):
    if abs(_sum(h["target_percent"] for h in holdings) - HUNDRED) > Decimal("0.01"):
        raise invalid("The targets must add up to 100%.")
    total = _sum(h["value"] for h in holdings) + cash
    if total <= 0:
        raise invalid("There is nothing to spread.")
    drift = [h["value"] / total * HUNDRED - h["target_percent"] for h in holdings]
    needed = cash != 0 or max(map(abs, drift)) > tolerance_percent
    after, c = total, cost_percent / HUNDRED
    if needed and c:  # what is left after the cost of the trades themselves
        after = _root(
            lambda t: total - c * _sum(abs(t * h["target_percent"] / HUNDRED - h["value"]) for h in holdings) - t,
            ZERO,
            total,
            "value after costs",
        )
    rows = [
        {
            "name": h["name"],
            "weight_now_percent": h["value"] / total * HUNDRED,
            "drift_percent": d,
            "trade": after * h["target_percent"] / HUNDRED - h["value"] if needed else ZERO,
        }
        for h, d in zip(holdings, drift)
    ]
    traded = _sum(abs(r["trade"]) for r in rows)
    return {
        "result": {"rebalance": needed, "trades": rows, "traded": traded, "costs": traded * c, "value_after": after},
        "steps": [
            f"Total {total}, largest drift {max(map(abs, drift))} points against a limit of {tolerance_percent}",
            *(f"{r['name']}: {'buy' if r['trade'] >= 0 else 'sell'} {abs(r['trade'])}" for r in rows if r["trade"]),
        ],
        "assumptions": ["Tax on gains is not counted."],
    }
