"""Private equity and hedge funds, loss tranches, bank balance-sheet risk, factor models and cross rates."""

import math
from decimal import Decimal

from redpencil.engine import Stop, check_equal, invalid
from redpencil.rules.fixed_income import _cdf, _root, _sum
from redpencil.rules.trading import dated_cash_flows

ZERO, ONE, HUNDRED = Decimal(0), Decimal(1), Decimal(100)


# --- Funds -----------------------------------------------------------------------------------------------------------


def private_equity_multiples(flows, remaining_value, valuation_date, committed=None):
    called, paid = _sum(f.get("called", ZERO) for f in flows), _sum(f.get("distributed", ZERO) for f in flows)
    if not called:
        raise invalid("No capital was called, so there is nothing to measure.")
    if any(f["date"] > valuation_date for f in flows):
        raise invalid("A flow is dated after the valuation.")
    out = {
        "called": called,
        "distributed": paid,
        "distributed_to_paid_in": paid / called,
        "remaining_to_paid_in": remaining_value / called,
        "total_to_paid_in": (paid + remaining_value) / called,
    }
    if committed is not None:
        if called > committed:
            raise invalid("More was called than committed.")
        out |= {"called_percent": called / committed * HUNDRED, "still_to_call": committed - called}
    rows = [{"date": f["date"], "amount": f.get("distributed", ZERO) - f.get("called", ZERO)} for f in flows]
    rate = dated_cash_flows([*rows, {"date": valuation_date, "amount": remaining_value}])["result"].get("irr_percent")
    if rate is not None:
        out["irr_percent"] = rate
    return {
        "result": out,
        "steps": [
            f"DPI = {paid} / {called}",
            f"RVPI = {remaining_value} / {called}",
            f"TVPI = ({paid} + {remaining_value}) / {called} = {out['total_to_paid_in']}",
        ],
        "assumptions": ["The remaining value is the fund's own estimate. Until it is paid out, only the distributed multiple is certain."],
    }


def carried_interest(invested, proceeds, years, hurdle_percent=ZERO, carry_percent=Decimal(20), catch_up_percent=HUNDRED):
    """Whole-fund waterfall: capital, preferred return, catch-up, then the split."""
    carry, catch = carry_percent / HUNDRED, catch_up_percent / HUNDRED
    left, back = proceeds, min(proceeds, invested)
    left -= back
    wanted = invested * ((1 + hurdle_percent / HUNDRED) ** years - 1)
    preferred = min(left, wanted)
    left -= preferred
    # In the catch-up the manager gets `catch` of each amount until it holds `carry` of all profit.
    tier = min(left, carry * preferred / (catch - carry)) if catch > carry else ZERO
    left -= tier
    manager = tier * catch + left * carry
    investors = proceeds - manager
    profit = proceeds - invested
    return {
        "result": {
            "capital_returned": back,
            "preferred_return": preferred,
            "catch_up_to_manager": tier * catch,
            "split_after_catch_up": left,
            "carried_interest": manager,
            "investors_receive": investors,
            "carry_percent_of_profit": manager / profit * HUNDRED if profit > 0 else ZERO,
            "investors_multiple": investors / invested,
        },
        "steps": [
            f"Capital back: {back}",
            f"Preferred return: {invested} x ((1 + {hurdle_percent}%)^{years} - 1) = {wanted}, paid {preferred}",
            f"Catch-up: {tier}, of which {catch_up_percent}% to the manager",
            f"The rest, {left}, is split {HUNDRED - carry_percent}/{carry_percent}",
        ],
        "assumptions": [
            "One investment and one payment out, and carry on the whole fund (European). The preferred return compounds yearly."
        ]
        + (["Without a catch-up the manager shares only in profit above the preferred return."] if catch <= carry else []),
    }


def performance_fee(
    start_value,
    returns_percent,
    management_fee_percent=ZERO,
    performance_fee_percent=Decimal(20),
    hurdle_percent=ZERO,
    high_water_mark=True,
    hurdle_kind="hard",
    fee_base="start",
):
    """Yearly management and performance fees of a hedge fund."""
    value = mark = start_value
    rows, total = [], ZERO
    for n, r in enumerate(returns_percent, 1):
        opening, gross = value, value * (1 + r / HUNDRED)
        fixed = (opening if fee_base == "start" else gross) * management_fee_percent / HUNDRED
        net = gross - fixed
        base = max(mark, opening) if high_water_mark else opening
        bar = base * (1 + hurdle_percent / HUNDRED)
        over = max(net - (bar if hurdle_kind == "hard" else base), ZERO) if net > bar else ZERO
        fee = over * performance_fee_percent / HUNDRED
        value = net - fee
        mark = max(mark, value)
        total += fixed + fee
        rows.append({"year": n, "before_fees": gross, "management_fee": fixed, "performance_fee": fee, "value": value})
        if value <= 0:
            raise invalid(f"The fund has lost everything in year {n}.")
    years = len(rows)
    return {
        "result": {
            "years": rows,
            "end_value": value,
            "total_fees": total,
            "high_water_mark": mark,
            "investor_return_percent": (value / start_value - 1) * HUNDRED,
            "investor_yearly_return_percent": ((value / start_value) ** (ONE / years) - 1) * HUNDRED,
        },
        "steps": [f"Year {x['year']}: {x['before_fees']} - {x['management_fee']} - {x['performance_fee']} = {x['value']}" for x in rows],
        "assumptions": [
            "Fees are taken at the end of each year, and the performance fee is worked out after the management fee.",
            "Hard hurdle: the fee is on the gain above the hurdle."
            if hurdle_kind == "hard"
            else "Soft hurdle: once it is passed, the fee is on the whole gain.",
        ],
    }


# --- Credit ----------------------------------------------------------------------------------------------------------


def tranche_losses(pool, loss, tranches):
    """Losses go to the lowest tranche first."""
    if loss > pool:
        raise invalid("The loss is larger than the pool.")
    rows, below = [], ZERO
    for t in tranches:  # lowest first
        size = t["size"]
        hit = min(max(loss - below, ZERO), size)
        rows.append(
            {
                "name": t["name"],
                "starts_to_lose_at_percent": below / pool * HUNDRED,
                "wiped_out_at_percent": (below + size) / pool * HUNDRED,
                "loss": hit,
                "loss_percent": hit / size * HUNDRED,
                "left": size - hit,
            }
        )
        below += size
    if below != pool:
        raise invalid(f"The tranches add up to {below}, not to the pool of {pool}.")
    return {
        "result": {"tranches": rows, "pool_loss_percent": loss / pool * HUNDRED},
        "steps": [f"{r['name']}: loses {r['loss']} of {r['loss'] + r['left']}" for r in rows],
        "checks": [check_equal("The tranches bear the whole loss", _sum(r["loss"] for r in rows), loss)],
        "assumptions": ["Losses reach the most junior tranche first. Interest and early repayment are left out."],
    }


def rating_migration(ratings, matrix_percent, years):
    """Powers of a yearly rating table. The last rating is default."""
    n = len(ratings)
    if len(set(ratings)) != n or len(matrix_percent) != n or any(len(r) != n for r in matrix_percent):
        raise invalid("Give one row and one column for each rating, each with its own name.")
    if any(abs(_sum(r) - HUNDRED) > Decimal("0.1") for r in matrix_percent):
        raise invalid("Each row must add up to 100%.")
    if matrix_percent[-1][-1] != HUNDRED or any(matrix_percent[-1][:-1]):
        raise invalid("The last rating must be default, and its row must stay in default.")
    one = [[x / _sum(r) for x in r] for r in matrix_percent]
    now, path = one, [[r[-1] for r in one]]
    for _ in range(int(years) - 1):
        now = [[_sum(row[k] * one[k][j] for k in range(n)) for j in range(n)] for row in now]
        path.append([r[-1] for r in now])
    return {
        "result": {
            "default_percent": {name: now[i][-1] * HUNDRED for i, name in enumerate(ratings[:-1])},
            "matrix_percent": {name: {to: now[i][j] * HUNDRED for j, to in enumerate(ratings)} for i, name in enumerate(ratings)},
            "default_by_year_percent": {name: [p[i] * HUNDRED for p in path] for i, name in enumerate(ratings[:-1])},
        },
        "steps": [f"Yearly table multiplied by itself, {int(years)} years"],
        "assumptions": ["Each year's changes depend only on the present rating. In fact a recent downgrade makes another more likely."],
    }


# --- Banks and liabilities -------------------------------------------------------------------------------------------


def duration_gap(assets, liabilities, rate_change_percent, yield_percent=ZERO):
    """What a change in rates does to the value of equity and to a year's interest margin."""
    total = [_sum(x["amount"] for x in side) for side in (assets, liabilities)]
    if total[0] <= 0:
        raise invalid("There are no assets.")
    long = [_sum(x["amount"] * x.get("duration", ZERO) for x in side) / t if t else ZERO for side, t in zip((assets, liabilities), total)]
    gap = long[0] - long[1] * total[1] / total[0]
    move = rate_change_percent / HUNDRED
    equity = total[0] - total[1]
    change = -gap * total[0] * move / (1 + yield_percent / HUNDRED)
    out = {
        "asset_duration": long[0],
        "liability_duration": long[1],
        "duration_gap": gap,
        "change_in_equity": change,
        "equity": equity,
    }
    if equity > 0:
        out["change_in_equity_percent"] = change / equity * HUNDRED
    soon = [_sum(x["amount"] for x in side if x.get("reprices_within_a_year")) for side in (assets, liabilities)]
    out |= {"repricing_gap": soon[0] - soon[1], "change_in_yearly_interest": (soon[0] - soon[1]) * move}
    return {
        "result": out,
        "steps": [
            f"Duration gap = {long[0]} - {long[1]} x {total[1]} / {total[0]} = {gap}",
            f"Change in equity = -{gap} x {total[0]} x {rate_change_percent}% / (1 + {yield_percent}%) = {change}",
            f"Repricing gap = {soon[0]} - {soon[1]}; a year's interest changes by {out['change_in_yearly_interest']}",
        ],
        "assumptions": ["All rates move by the same amount, and the change is small. Durations are Macaulay durations in years."],
    }


def bank_liquidity(
    level_1=ZERO, level_2a=ZERO, level_2b=ZERO, outflows=None, inflows=ZERO, available_stable_funding=None, required_stable_funding=None
):
    """Liquidity coverage ratio and net stable funding ratio. The amounts of assets are before haircuts."""
    out, steps = {}, []
    if outflows is not None:
        a, b, c = level_1, level_2a * Decimal("0.85"), level_2b * Decimal("0.5")
        over_b = max(c - (a + b) * 15 / 85, c - a * 15 / 60, ZERO)
        over = max(b + c - over_b - a * 2 / 3, ZERO)
        stock = a + b + c - over_b - over
        net = outflows - min(inflows, outflows * Decimal("0.75"))
        if net <= 0:
            raise invalid("There are no net outflows to cover.")
        out |= {
            "liquid_assets": stock,
            "left_out_by_limits": over_b + over,
            "net_outflows": net,
            "liquidity_coverage_percent": stock / net * HUNDRED,
            "coverage_is_enough": stock >= net,
        }
        steps += [
            f"After haircuts: {a} + {b} + {c}, less {over_b + over} above the limits = {stock}",
            f"Net outflows = {outflows} - inflows of at most 75% = {net}",
        ]
    if required_stable_funding is not None and available_stable_funding is not None:
        ratio = available_stable_funding / required_stable_funding * HUNDRED
        out |= {"net_stable_funding_percent": ratio, "stable_funding_is_enough": ratio >= HUNDRED}
        steps.append(f"Net stable funding = {available_stable_funding} / {required_stable_funding} = {ratio}%")
    if not out:
        raise Stop(
            "needs_input",
            "Give the 30-day outflows, or both amounts of stable funding.",
            missing=["outflows", "available_stable_funding", "required_stable_funding"],
        )
    return {
        "result": out,
        "steps": steps,
        "assumptions": [
            "Basel III: 15% haircut on level 2A, 50% on 2B; level 2 at most 40% and 2B at most 15% of the stock; both ratios at least 100%."
        ],
    }


def immunise(liability, due_in_years, yield_percent, bonds):
    """Amounts of two bonds whose value and duration match one future payment."""
    y = yield_percent / HUNDRED
    owed = liability / (1 + y) ** due_in_years
    facts = []
    for b in bonds:
        n = int(b["years"])
        flows = [(t, b["coupon_percent"] + (HUNDRED if t == n else ZERO)) for t in range(1, n + 1)]
        price = _sum(c / (1 + y) ** t for t, c in flows)
        facts.append((flows, price, _sum(t * c / (1 + y) ** t for t, c in flows) / price))
    (f1, p1, d1), (f2, p2, d2) = facts
    if d1 == d2:
        raise invalid("Both bonds have the same duration.")
    first = (due_in_years - d2) / (d1 - d2)
    if not 0 <= first <= 1:
        raise Stop(
            "no_solution", f"The due date of {due_in_years} years is not between the durations {d1:.4f} and {d2:.4f}. Choose other bonds."
        )
    held = [owed * first, owed * (1 - first)]

    def surplus(move):
        r = 1 + y + move / HUNDRED
        bought = _sum(h / p * _sum(c / r**t for t, c in f) for h, p, f in ((held[0], p1, f1), (held[1], p2, f2)))
        return bought - liability / r**due_in_years

    moves = [m for m in (Decimal(-1), ONE) if 1 + y + m / HUNDRED > 0]
    return {
        "result": {
            "value_of_liability": owed,
            "bonds": [
                {"name": b["name"], "duration": d, "invest": h, "face_value": h / p * HUNDRED}
                for b, d, h, p in zip(bonds, (d1, d2), held, (p1, p2))
            ],
            "surplus_if_rates_move": [{"change_percent": m, "surplus": surplus(m)} for m in moves],
        },
        "steps": [
            f"Owed today = {liability} / (1 + {yield_percent}%)^{due_in_years} = {owed}",
            f"Durations {d1} and {d2}; share of the first = ({due_in_years} - {d2}) / ({d1} - {d2}) = {first}",
        ],
        "checks": [check_equal("Duration matches the due date", first * d1 + (1 - first) * d2, due_in_years)],
        "assumptions": [
            "One flat rate for all terms, yearly coupons. It protects against one small parallel move, so rebalance as time passes."
        ],
    }


# --- Factor models ---------------------------------------------------------------------------------------------------


def _inverse(m):
    """Gauss-Jordan with the largest pivot."""
    n = len(m)
    rows = [[*r, *(ONE if i == j else ZERO for j in range(n))] for i, r in enumerate(m)]
    size = max((abs(x) for r in m for x in r), default=ZERO)
    for k in range(n):
        p = max(range(k, n), key=lambda i, k=k: abs(rows[i][k]))
        if abs(rows[p][k]) <= size * Decimal("1e-18"):
            raise invalid("Some of these series are exact combinations of others, so their effects cannot be told apart.")
        rows[k], rows[p] = rows[p], rows[k]
        rows[k] = [x / rows[k][k] for x in rows[k]]
        for i in range(n):
            if i != k and rows[i][k]:
                rows[i] = [x - rows[i][k] * z for x, z in zip(rows[i], rows[k])]
    return [r[n:] for r in rows]


def _mul(a, b):
    return [[_sum(x * y for x, y in zip(r, c)) for c in zip(*b)] for r in a]


def _tail(t, free):
    """Chance of a t statistic at least this far from zero, by Simpson's rule over the angle."""
    t = float(abs(t))
    top, n = math.atan(t / math.sqrt(free)), 2000
    f = lambda a: math.cos(a) ** (free - 1)  # noqa: E731
    area = lambda x: (
        x / n / 3 * (f(0) + f(x) + 4 * sum(f(x * i / n) for i in range(1, n, 2)) + 2 * sum(f(x * i / n) for i in range(2, n, 2)))
    )  # noqa: E731
    return Decimal(repr(max(0.0, 1 - area(top) / area(math.pi / 2))))


def multiple_regression(y, factors, factor_values=None):
    """Least squares with an intercept, for instance fund returns on market, size and value."""
    names, n = [f["name"] for f in factors], len(y)
    if len(set(names)) != len(names) or any(len(f["values"]) != n for f in factors):
        raise invalid("Each factor needs its own name and as many values as y.")
    free = n - len(names) - 1
    if free < 1:
        raise invalid(f"{n} observations are too few for {len(names)} factors.")
    x = [[ONE, *(f["values"][i] for f in factors)] for i in range(n)]
    inverse = _inverse(_mul(list(zip(*x)), x))
    slopes = [r[0] for r in _mul(inverse, _mul(list(zip(*x)), [[v] for v in y]))]
    left = [v - _sum(a * b for a, b in zip(slopes, r)) for v, r in zip(y, x)]
    mean = _sum(y) / n
    unexplained, total = _sum(e * e for e in left), _sum((v - mean) ** 2 for v in y)
    if not total:
        raise invalid("All values of y are the same.")
    if unexplained < total * Decimal("1e-20"):
        unexplained = ZERO  # a perfect fit, but for rounding in the last digits
    rows = []
    for i, (name, b) in enumerate(zip(["intercept", *names], slopes)):
        error = (unexplained / free * inverse[i][i]).sqrt()
        row = {"name": name, "coefficient": b, "standard_error": error}
        if error:
            row |= {"t_statistic": b / error, "p_value": _tail(b / error, free)}
        rows.append(row)
    fit = 1 - unexplained / total
    out = {
        "coefficients": rows,
        "r_squared": fit,
        "adjusted_r_squared": 1 - (1 - fit) * (n - 1) / free,
        "standard_error": (unexplained / free).sqrt(),
        "degrees_of_freedom": free,
    }
    if fit < 1:
        out["f_statistic"] = fit / len(names) / ((1 - fit) / free)
    if factor_values:
        if set(factor_values) != set(names):
            raise invalid(f"Give a value for each of {', '.join(names)}.")
        out["predicted"] = slopes[0] + _sum(b * factor_values[name] for b, name in zip(slopes[1:], names))
    return {
        "result": out,
        "steps": [
            "y = " + " + ".join(str(b) if name == "intercept" else f"{b} x {name}" for name, b in zip(["intercept", *names], slopes))
        ],
        "assumptions": ["Ordinary least squares. The p-values hold if the errors are normal, independent and equally spread."],
    }


def black_litterman(assets, correlations, risk_aversion, views=(), tau=Decimal("0.05")):
    """Market-implied returns, moved towards the investor's own views."""
    n, names = len(assets), [a["name"] for a in assets]
    if len(set(names)) != n or len(correlations) != n or any(len(r) != n for r in correlations):
        raise invalid("Give each asset its own name, and one row and column of correlations for each.")
    if any(correlations[i][i] != 1 or correlations[i][j] != correlations[j][i] for i in range(n) for j in range(n)):
        raise invalid("Correlations must have 1 on the diagonal and be the same both ways.")
    if abs(_sum(a["market_weight_percent"] for a in assets) - HUNDRED) > Decimal("0.01"):
        raise invalid("The market weights must add up to 100%.")
    sd = [a["deviation_percent"] / HUNDRED for a in assets]
    cov = [[correlations[i][j] * sd[i] * sd[j] for j in range(n)] for i in range(n)]
    implied = [risk_aversion * r[0] for r in _mul(cov, [[a["market_weight_percent"] / HUNDRED] for a in assets])]
    post, steps = implied, [f"Implied return of {name} = {x * HUNDRED}%" for name, x in zip(names, implied)]
    if views:
        unknown = {k for v in views for k in v["weights"]} - set(names)
        if unknown:
            raise invalid(f"Unknown assets in the views: {', '.join(sorted(unknown))}.")
        p = [[v["weights"].get(name, ZERO) for name in names] for v in views]
        spread = [[tau * x for x in r] for r in cov]
        move = _mul(spread, list(zip(*p)))  # tau S P'
        inner = _mul(p, move)
        for i, v in enumerate(views):  # how sure each view is: He and Litterman, unless a deviation is given
            inner[i][i] += (v["deviation_percent"] / HUNDRED) ** 2 if "deviation_percent" in v else inner[i][i]
        gap = [[v["return_percent"] / HUNDRED - _sum(a * b for a, b in zip(r, implied))] for v, r in zip(views, p)]
        shift = _mul(move, _mul(_inverse(inner), gap))
        post = [a + s[0] for a, s in zip(implied, shift)]
        steps += [f"With the views, {name} = {x * HUNDRED}%" for name, x in zip(names, post)]
    weights = [r[0] / risk_aversion for r in _mul(_inverse(cov), [[x] for x in post])]
    return {
        "result": {
            "assets": [
                {"name": name, "implied_return_percent": a * HUNDRED, "return_percent": b * HUNDRED, "best_weight_percent": w * HUNDRED}
                for name, a, b, w in zip(names, implied, post, weights)
            ],
            "in_cash_percent": (1 - _sum(weights)) * HUNDRED,
        },
        "steps": steps,
        "assumptions": [
            "Returns are above the risk-free rate. Weights use the asset risk alone, without the added doubt about the mean, and may be negative."
        ],
    }


# --- Currencies and warrants -----------------------------------------------------------------------------------------


def cross_rate(first, second, quoted=None, amount=None):
    """first: A in B. second: B in C. Gives A in C, and the profit of a round trip against a quoted rate."""
    for name, q in (("first", first), ("second", second), ("quoted", quoted)):
        if q and q["bid"] > q["ask"]:
            raise invalid(f"{name}: the bid is above the ask.")
    bid, ask = first["bid"] * second["bid"], first["ask"] * second["ask"]
    out = {"bid": bid, "ask": ask}
    steps = [f"Bid = {first['bid']} x {second['bid']} = {bid}", f"Ask = {first['ask']} x {second['ask']} = {ask}"]
    if quoted:
        through, direct = bid / quoted["ask"] - 1, quoted["bid"] / ask - 1
        best = max(through, direct)
        out |= {"arbitrage": best > 0, "gain_percent": max(best, ZERO) * HUNDRED}
        if best > 0:
            out["route"] = (
                "Sell A for B, B for C, then buy A back with C" if through >= direct else "Sell A for C, C for B, then buy A back with B"
            )
            if amount is not None:
                out["gain"] = amount * best
            steps.append(f"{out['route']}: gain {best * HUNDRED}% of the A sold")
    return {
        "result": out,
        "steps": steps,
        "assumptions": ["Rates are the price of one A in B, and of one B in C. The bank buys at the bid and sells at the ask."],
    }


def warrant(
    share_price, exercise_price, years, risk_free_percent, volatility_percent, shares, warrants, yield_percent=ZERO, shares_per_warrant=ONE
):
    """A call on new shares: exercising it dilutes everybody, so its own value is part of the equation."""
    r, q, v = risk_free_percent / HUNDRED, yield_percent / HUNDRED, volatility_percent / HUNDRED
    root = v * years.sqrt()
    if root < Decimal("1e-6"):
        raise invalid("The volatility over the life of the warrant is too small.")

    def call(s):
        d = ((s / exercise_price).ln() + (r - q + v * v / 2) * years) / root
        return s * (-q * years).exp() * _cdf(d) - exercise_price * (-r * years).exp() * _cdf(d - root)

    share = shares / (shares + warrants * shares_per_warrant)
    worth = lambda w: share * shares_per_warrant * call(share_price + w * warrants / shares)  # noqa: E731
    price = _root(lambda w: worth(w) - w, ZERO, share_price * shares_per_warrant, "warrant value")
    plain = call(share_price) * shares_per_warrant
    return {
        "result": {"value": price, "value_as_plain_call": plain, "dilution_factor": share, "total_value": price * warrants},
        "steps": [
            f"Dilution factor = {shares} / ({shares} + {warrants} x {shares_per_warrant}) = {share}",
            f"Equity per share with the warrants = {share_price} + {price} x {warrants} / {shares}",
            f"Warrant = {share} x call on that = {price}",
        ],
        "assumptions": ["The share price does not yet include the warrants. Use the plain call value if the market already knows of them."],
    }
