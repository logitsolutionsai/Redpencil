"""Options, portfolios, swaps, futures and risk measures (CFAP-4)."""

from decimal import Decimal
from itertools import combinations
from statistics import NormalDist

from redpencil.engine import Stop, check_equal, invalid, money, need

ZERO, ONE, HUNDRED = Decimal(0), Decimal(1), Decimal(100)
NORMAL = NormalDist()


def _sum(xs):
    return sum(xs, ZERO)


def _cdf(x):
    return Decimal(repr(NORMAL.cdf(float(x))))


def _pdf(x):
    return Decimal(repr(NORMAL.pdf(float(x))))


# --- Options ---------------------------------------------------------------------------------------


def _black_scholes(kind, s, x, t, r, q, v):
    """European option on something that pays a steady yield q. Rates and volatility as fractions."""
    root = v * t.sqrt()
    d1 = ((s / x).ln() + (r - q + v * v / 2) * t) / root
    d2 = d1 - root
    a, b = s * (-q * t).exp(), x * (-r * t).exp()
    if kind == "call":
        return a * _cdf(d1) - b * _cdf(d2), d1, d2
    return b * _cdf(-d2) - a * _cdf(-d1), d1, d2


def black_scholes(
    kind,
    spot,
    strike,
    years,
    risk_free_percent,
    volatility_percent=None,
    yield_percent=ZERO,
    dividends=(),
    on_future=False,
    market_price=None,
    contract_size=None,
):
    r, q, steps = risk_free_percent / HUNDRED, yield_percent / HUNDRED, []
    s = spot
    for d in dividends:
        if d["years"] < years:
            s -= d["amount"] * (-r * d["years"]).exp()
    if dividends:
        steps.append(f"Price less present value of dividends = {s}")
    if on_future:
        q = r
    if s <= 0:
        raise invalid("The dividends are worth more than the share.")
    if volatility_percent is None:
        if market_price is None:
            raise need("How much does the price swing in a year (volatility in percent)?", "volatility_percent")
        a, b = s * (-q * years).exp(), strike * (-r * years).exp()
        floor, top = max(a - b, ZERO) if kind == "call" else max(b - a, ZERO), a if kind == "call" else b
        if not floor < market_price < top:
            raise Stop("no_solution", f"No volatility gives this price. It must lie between {floor} and {top}.")
        low, high = Decimal("0.0001"), Decimal(10)
        for _ in range(60):
            mid = (low + high) / 2
            low, high = (mid, high) if _black_scholes(kind, s, strike, years, r, q, mid)[0] < market_price else (low, mid)
        v = (low + high) / 2
        steps.append(f"The volatility that gives a price of {market_price} is {v * 100}%")
    else:
        v = volatility_percent / HUNDRED
    price, d1, d2 = _black_scholes(kind, s, strike, years, r, q, v)
    other = _black_scholes("put" if kind == "call" else "call", s, strike, years, r, q, v)[0]
    call, put = (price, other) if kind == "call" else (other, price)
    grow = (-q * years).exp()
    delta = grow * (_cdf(d1) if kind == "call" else _cdf(d1) - 1)
    gamma = grow * _pdf(d1) / (s * v * years.sqrt())
    vega = s * grow * _pdf(d1) * years.sqrt() / 100
    base = -s * grow * _pdf(d1) * v / (2 * years.sqrt())
    b = strike * (-r * years).exp()
    theta = (
        base - r * b * _cdf(d2) + q * s * grow * _cdf(d1) if kind == "call" else base + r * b * _cdf(-d2) - q * s * grow * _cdf(-d1)
    ) / 365
    rho = (years * b * _cdf(d2) if kind == "call" else -years * b * _cdf(-d2)) / 100
    result = {
        "price": price, "call": call, "put": put, "d1": d1, "d2": d2, "n_d1": _cdf(d1), "n_d2": _cdf(d2), "volatility_percent": v * 100,
        "value_if_used_now": max(spot - strike, ZERO) if kind == "call" else max(strike - spot, ZERO),
        "greeks": {"delta": delta, "gamma": gamma, "vega_per_point": vega, "theta_per_day": theta, "rho_per_point": rho},
    }  # fmt: skip
    if contract_size is not None:
        result["options_to_hedge_the_shares"] = contract_size / abs(delta)
        steps.append(f"To hedge {contract_size} shares: {contract_size} / {abs(delta)} options")
    return {
        "result": result,
        "steps": [*steps, f"d1 = {d1}, d2 = {d2}, N(d1) = {_cdf(d1)}, N(d2) = {_cdf(d2)}", f"Call = {call}, put = {put}"],
        "assumptions": [
            "European option: used only at the end. Rates are continuous, volatility and rates stay the same.",
            "An American call without dividends is worth the same. An American put is worth more: use options.binomial.",
        ],
        "checks": [check_equal("Put-call parity", money(call - put), money(s * grow - b))],
    }


def binomial(
    kind,
    spot,
    strike,
    years,
    risk_free_percent,
    steps_count,
    volatility_percent=None,
    up_factor=None,
    down_factor=None,
    american=False,
    yield_percent=ZERO,
    simple_rate=False,
):
    n, dt = int(steps_count), years / steps_count
    r, q = risk_free_percent / HUNDRED, yield_percent / HUNDRED
    if up_factor is not None:
        u, d = up_factor, down_factor if down_factor is not None else 1 / up_factor
    elif volatility_percent is not None:
        u = (volatility_percent / HUNDRED * dt.sqrt()).exp()
        d = 1 / u
    else:
        raise need("Give the volatility, or the up and down factors.", "volatility_percent", "up_factor")
    grow = (1 + r) ** dt if simple_rate else (r * dt).exp()
    p = (grow * (-q * dt).exp() - d) / (u - d)
    if not 0 < p < 1:
        raise invalid("The risk-free growth must lie between the down and the up move. Otherwise there is a free profit.")
    value = lambda s: max(s - strike, ZERO) if kind == "call" else max(strike - s, ZERO)  # noqa: E731
    prices = [spot * u**j * d ** (n - j) for j in range(n + 1)]
    worth, early, first = [value(s) for s in prices], False, None
    for i in range(n - 1, -1, -1):
        if i == 0:
            first = list(worth)
        worth = [(p * worth[j + 1] + (1 - p) * worth[j]) / grow for j in range(i + 1)]
        if american:
            for j in range(i + 1):
                now = value(spot * u**j * d ** (i - j))
                if now > worth[j]:
                    worth[j], early = now, True
    delta = (first[1] - first[0]) / (spot * u - spot * d)
    return {
        "result": {
            "price": worth[0],
            "up_factor": u,
            "down_factor": d,
            "risk_neutral_chance_up": p,
            "delta": delta,
            "early_use_can_pay": early,
        },
        "steps": [
            f"Up {u}, down {d}, growth in one step {grow}",
            f"Risk-neutral chance of up = ({grow} - {d}) / ({u} - {d}) = {p}",
            f"Working back over {n} steps gives {worth[0]}",
            f"Shares to hold for one option sold = {delta}",
        ],
        "assumptions": ["Prices move up or down once in each step. More steps come closer to Black-Scholes."],
    }


def option_strategy(legs, prices=()):
    def profit(s):
        total = ZERO
        for g in legs:
            sign, k = (1 if g["side"] == "buy" else -1), g.get("strike", ZERO)
            pay = max(s - k, ZERO) if g["type"] == "call" else max(k - s, ZERO) if g["type"] == "put" else s
            total += sign * g.get("quantity", ONE) * (pay - g["price"])
        return total

    if any(g["type"] != "share" and "strike" not in g for g in legs):
        raise need("Every option needs its strike price.", "strike")
    knots = sorted({ZERO, *(g["strike"] for g in legs if g["type"] != "share")})
    slope = _sum((1 if g["side"] == "buy" else -1) * g.get("quantity", ONE) for g in legs if g["type"] != "put")
    values = [profit(k) for k in knots]
    even = [k for k, v in zip(knots, values, strict=True) if v == 0]
    for (a, va), (b, vb) in zip(zip(knots, values, strict=True), list(zip(knots, values, strict=True))[1:], strict=False):
        if va * vb < 0:
            even.append(a + (b - a) * va / (va - vb))
    if slope and -values[-1] / slope > 0:
        even.append(knots[-1] - values[-1] / slope)
    cost = _sum((1 if g["side"] == "buy" else -1) * g.get("quantity", ONE) * g["price"] for g in legs)
    result = {
        "net_cost": cost, "break_even_prices": sorted(set(even)), "highest_profit": None if slope > 0 else max(values), "largest_loss": None if slope < 0 else max(-min(values), ZERO),
        "profit_unlimited": slope > 0, "loss_unlimited": slope < 0, "at_prices": [{"price": s, "profit": profit(s)} for s in [*prices, *knots]],
    }  # fmt: skip
    return {
        "result": result,
        "steps": [f"At {k}: {v}" for k, v in zip(knots, values, strict=True)]
        + [f"Above {knots[-1]} the profit changes by {slope} for each 1 of price"],
        "assumptions": [
            "All options end on the same day. Interest on the premium and trading costs are left out.",
            "null means without limit.",
        ],
    }


def real_option(
    kind, project_value, investment, years, risk_free_percent, volatility_percent, value_lost_each_year_percent=ZERO, npv_now=None
):
    """delay and expand are calls, abandon is a put on the project."""
    side = "put" if kind == "abandon" else "call"
    price, d1, d2 = _black_scholes(
        side,
        project_value,
        investment,
        years,
        risk_free_percent / HUNDRED,
        value_lost_each_year_percent / HUNDRED,
        volatility_percent / HUNDRED,
    )
    static = npv_now if npv_now is not None else project_value - investment if kind == "delay" else ZERO
    whole = price if kind == "delay" else static + price
    advice = {
        "delay": "wait" if price > static else "invest now",
        "expand": "count the option in the decision",
        "abandon": "count the way out in the decision",
    }[kind]
    return {
        "result": {
            "option_value": price,
            "npv_without_option": static,
            "npv_with_option": whole,
            "worth_of_flexibility": whole - static,
            "advice": advice,
            "d1": d1,
            "d2": d2,
        },
        "steps": [
            f"Seen as a {side}: value of the project {project_value}, {'money received' if kind == 'abandon' else 'investment'} {investment}, {years} years",
            f"d1 = {d1}, d2 = {d2}, option value = {price}",
            f"With the option: {whole}, without: {static}",
        ],
        "assumptions": [
            "Black-Scholes assumes that a traded twin of the project exists and that the choice is made at the end. Take the result as a guide.",
            "project_value is the present value of the cash flows that the choice would give or give up, without the investment.",
        ],
    }


# --- Portfolios ------------------------------------------------------------------------------------


def _solve(matrix, right):
    n = len(matrix)
    a = [[*row, right[i]] for i, row in enumerate(matrix)]
    for i in range(n):
        k = max(range(i, n), key=lambda j: abs(a[j][i]))
        if abs(a[k][i]) < Decimal("1e-18"):
            return None
        a[i], a[k] = a[k], a[i]
        for j in range(n):
            if j != i:
                f = a[j][i] / a[i][i]
                a[j] = [x - f * y for x, y in zip(a[j], a[i], strict=True)]
    return [a[i][n] / a[i][i] for i in range(n)]


def _assets(assets, correlations, scenarios):
    """Expected returns and the covariance table, in percent."""
    names = [x["name"] for x in assets]
    if len(set(names)) != len(names):
        raise invalid("Two assets have the same name.")
    if scenarios:
        p = [s["probability_percent"] / HUNDRED for s in scenarios]
        if _sum(p) != 1:
            raise invalid("The probabilities must add up to 100%.")
        if any(len(s["returns_percent"]) != len(names) for s in scenarios):
            raise invalid("Each scenario needs one return for every asset, in the same order.")
        mean = [_sum(w * s["returns_percent"][i] for w, s in zip(p, scenarios, strict=True)) for i in range(len(names))]
        cov = [
            [
                _sum(
                    w * (s["returns_percent"][i] - mean[i]) * (s["returns_percent"][j] - mean[j]) for w, s in zip(p, scenarios, strict=True)
                )
                for j in range(len(names))
            ]
            for i in range(len(names))
        ]
        return names, mean, cov
    if any("return_percent" not in x or "deviation_percent" not in x for x in assets):
        raise need(
            "Give the expected return and standard deviation of every asset, or scenarios.",
            "return_percent",
            "deviation_percent",
            "scenarios",
        )
    pairs = {}
    for c in correlations:
        if c["first"] not in names or c["second"] not in names or c["first"] == c["second"]:
            raise invalid("A correlation names an asset that is not listed.")
        pairs[frozenset((c["first"], c["second"]))] = c
    cov = []
    for x in assets:
        row = []
        for y in assets:
            if x is y:
                row.append(x["deviation_percent"] ** 2)
                continue
            c = pairs.get(frozenset((x["name"], y["name"])))
            if c is None and (not x["deviation_percent"] or not y["deviation_percent"]):
                row.append(ZERO)
            elif c is None:
                raise need(f"What is the correlation of {x['name']} and {y['name']}?", "correlations")
            else:
                row.append(c["covariance"] if "covariance" in c else c["correlation"] * x["deviation_percent"] * y["deviation_percent"])
        cov.append(row)
    return names, [x["return_percent"] for x in assets], cov


def _risk(w, cov):
    v = _sum(a * b * cov[i][j] for i, a in enumerate(w) for j, b in enumerate(w))
    if v < Decimal("-1e-9"):
        raise invalid("These correlations cannot all be true at once, because the risk would be negative.")
    return max(v, ZERO).sqrt()


def portfolio_risk(assets, correlations=(), scenarios=None):
    names, mean, cov = _assets(assets, correlations, scenarios)
    whole = _sum(x["weight"] for x in assets)
    if whole <= 0:
        raise invalid("The weights must add up to more than zero.")
    w = [x["weight"] / whole for x in assets]
    back, sd = _sum(a * m for a, m in zip(w, mean, strict=True)), _risk(w, cov)
    alone = [max(cov[i][i], ZERO).sqrt() for i in range(len(names))]
    average = _sum(a * s for a, s in zip(w, alone, strict=True))
    part = [a * _sum(cov[i][j] * w[j] for j in range(len(w))) / sd**2 * 100 if sd else ZERO for i, a in enumerate(w)]
    links = {
        f"{names[i]} and {names[j]}": {
            "covariance": cov[i][j],
            "correlation": cov[i][j] / alone[i] / alone[j] if alone[i] and alone[j] else None,
        }
        for i, j in combinations(range(len(names)), 2)
    }
    return {
        "result": {
            "expected_return_percent": back,
            "deviation_percent": sd,
            "variance": sd**2,
            "risk_removed_by_mixing": average - sd,
            "share_of_risk_percent": dict(zip(names, part, strict=True)),
            "assets": {n: {"return_percent": m, "deviation_percent": s} for n, m, s in zip(names, mean, alone, strict=True)},
            "pairs": links,
        },
        "steps": [
            f"Return = {' + '.join(f'{a} x {m}' for a, m in zip(w, mean, strict=True))} = {back}%",
            f"Variance = sum of weight x weight x covariance = {sd**2}",
            f"Standard deviation = {sd}%, the weighted average alone would be {average}%",
        ],
        "assumptions": ["Weights are scaled to 100%. Negative weights are short sales."],
    }


def best_portfolio(
    assets, correlations=(), scenarios=None, risk_free_percent=None, short_sales=False, risk_aversion=None, target_return_percent=None
):
    names, mean, cov = _assets(assets, correlations, scenarios)
    n = len(names)
    if n > 12 and not short_sales:
        raise Stop("not_covered", "Up to 12 assets are covered without short sales.")
    sets = [tuple(range(n))] if short_sales else [c for k in range(1, n + 1) for c in combinations(range(n), k)]

    def fill(c, x):
        w = [ZERO] * n
        for i, v in zip(c, x, strict=True):
            w[i] = v
        return w

    def search(right, score):
        best = None
        for c in sets:
            x = _solve([[cov[i][j] for j in c] for i in c], [right[i] for i in c])
            if x is None or not _sum(x):
                continue
            x = [v / _sum(x) for v in x]
            if not short_sales and min(x) < 0:
                continue
            w = fill(c, x)
            s = score(w)
            if best is None or s < best[0]:
                best = (s, w)
        return best[1] if best else None

    def show(w):
        back, sd = _sum(a * m for a, m in zip(w, mean, strict=True)), _risk(w, cov)
        row = {
            "weights_percent": {k: v * 100 for k, v in zip(names, w, strict=True)},
            "expected_return_percent": back,
            "deviation_percent": sd,
        }
        if risk_free_percent is not None and sd:
            row["reward_for_risk"] = (back - risk_free_percent) / sd
        return row

    if not short_sales and any(cov[i][i] == 0 for i in range(n)):
        raise invalid("Leave out assets without risk and give their return as risk_free_percent.")
    low = search([ONE] * n, lambda w: _risk(w, cov))
    if low is None:
        raise Stop("no_solution", "The covariance table cannot be inverted: some assets move in full step. Leave one of them out.")
    result, steps = {"lowest_risk": show(low)}, [f"Lowest risk: {show(low)['weights_percent']}"]
    if risk_free_percent is not None:
        extra = [m - risk_free_percent for m in mean]
        if max(extra) <= 0:
            steps.append("No asset earns more than the risk-free rate")
        else:
            best = search(extra, lambda w: -(_sum(a * e for a, e in zip(w, extra, strict=True)) / _risk(w, cov)) if _risk(w, cov) else ZERO)
            result["best_mix"] = show(best)
            steps.append(f"Best mix with the risk-free asset (highest reward for risk): {result['best_mix']['weights_percent']}")
            m, sd = result["best_mix"]["expected_return_percent"], result["best_mix"]["deviation_percent"]
            y = None
            if risk_aversion is not None:
                y = (m - risk_free_percent) / HUNDRED / (risk_aversion * (sd / HUNDRED) ** 2)
            elif target_return_percent is not None:
                y = (target_return_percent - risk_free_percent) / (m - risk_free_percent)
            if y is not None:
                result["for_this_investor"] = {
                    "in_best_mix_percent": y * 100,
                    "risk_free_percent_of_money": (1 - y) * 100,
                    "expected_return_percent": risk_free_percent + y * (m - risk_free_percent),
                    "deviation_percent": abs(y) * sd,
                }
                steps.append(f"Put {y * 100}% in the best mix" + (" by borrowing" if y > 1 else ""))
    return {
        "result": result,
        "steps": steps,
        "assumptions": [
            "Short sales are " + ("allowed." if short_sales else "not allowed: every mix of assets was compared."),
            "Results are very sensitive to the expected returns, which are guesses.",
        ],
    }


def portfolio_performance(
    return_percent,
    risk_free_percent,
    deviation_percent=None,
    beta=None,
    market_return_percent=None,
    market_deviation_percent=None,
    benchmark_return_percent=None,
    tracking_error_percent=None,
    periods=None,
):
    extra, result, steps = return_percent - risk_free_percent, {}, []

    def put(name, value, text):
        result[name] = value
        steps.append(f"{text} = {value}")

    if deviation_percent:
        put("sharpe_ratio", extra / deviation_percent, f"Sharpe = ({return_percent} - {risk_free_percent}) / {deviation_percent}")
        if market_deviation_percent and market_return_percent is not None:
            put(
                "m2_percent",
                risk_free_percent + result["sharpe_ratio"] * market_deviation_percent - market_return_percent,
                "M2, return at market risk less market return",
            )
    if beta:
        put("treynor_ratio", extra / beta, f"Treynor = {extra} / {beta}")
        if market_return_percent is not None:
            put(
                "jensen_alpha_percent",
                extra - beta * (market_return_percent - risk_free_percent),
                f"Alpha = {extra} - {beta} x ({market_return_percent} - {risk_free_percent})",
            )
    if tracking_error_percent:
        if benchmark_return_percent is None:
            raise need("What did the benchmark return?", "benchmark_return_percent")
        put("information_ratio", (return_percent - benchmark_return_percent) / tracking_error_percent, "Information ratio")
    if periods:
        grown = ONE
        for x in periods:
            start = x["opening_value"] + x.get("added_at_start", ZERO)
            grown *= x["closing_value"] / start
        put("time_weighted_return_percent", (grown - 1) * 100, "Time-weighted return, the parts multiplied")
    if not result:
        raise need("Give at least the standard deviation or the beta of the portfolio.", "deviation_percent", "beta")
    return {
        "result": result,
        "steps": steps,
        "assumptions": ["Use Sharpe if this is all the person's money, Treynor or alpha if it is one part of a wide portfolio."],
    }


def arbitrage_pricing(risk_free_percent=None, factors=(), sensitivities=None, forecast_return_percent=None, portfolios=()):
    premiums, steps, names = {}, [], []
    if portfolios:
        names = list(portfolios[0]["sensitivities"])
        want = len(names) + (risk_free_percent is None)
        if len(portfolios) != want:
            raise need(f"{want} well-spread portfolios are needed to find {len(names)} factor rewards.", "portfolios")
        rows = [([ONE] if risk_free_percent is None else []) + [p["sensitivities"].get(k, ZERO) for k in names] for p in portfolios]
        x = _solve(rows, [p["return_percent"] - (risk_free_percent or ZERO) for p in portfolios])
        if x is None:
            raise Stop("no_solution", "These portfolios carry the same mix of risks, so the rewards cannot be told apart.")
        if risk_free_percent is None:
            risk_free_percent, x = x[0], x[1:]
        premiums = dict(zip(names, x, strict=True))
        steps.append(
            f"Rewards solved from the portfolios: base {risk_free_percent}%, " + ", ".join(f"{k} {v}%" for k, v in premiums.items())
        )
    for f in factors:
        if "premium_percent" in f:
            premiums[f["name"]] = f["premium_percent"]
        elif "return_percent" in f and risk_free_percent is not None:
            premiums[f["name"]] = f["return_percent"] - risk_free_percent
        else:
            raise need(f"Give the reward of factor {f['name']}, or the return of its portfolio.", "premium_percent", "return_percent")
    if risk_free_percent is None:
        raise need("What is the risk-free rate?", "risk_free_percent")
    result = {"risk_free_percent": risk_free_percent, "factor_premiums_percent": premiums}
    if sensitivities:
        missing = [k for k in sensitivities if k not in premiums]
        if missing:
            raise need(f"No reward is given for: {', '.join(missing)}.", "factors")
        fair = risk_free_percent + _sum(b * premiums[k] for k, b in sensitivities.items())
        result["required_return_percent"] = fair
        steps.append(f"{risk_free_percent} + " + " + ".join(f"{b} x {premiums[k]}" for k, b in sensitivities.items()) + f" = {fair}%")
        if forecast_return_percent is not None:
            gap = forecast_return_percent - fair
            result |= {
                "alpha_percent": gap,
                "verdict": "undervalued: buy" if gap > 0 else "overvalued: sell" if gap < 0 else "fairly priced",
            }
            steps.append(f"Forecast {forecast_return_percent}% less {fair}% = {gap}%")
    return {
        "result": result,
        "steps": steps,
        "assumptions": [
            "Returns follow a straight line in the factors, and a wide portfolio has no own risk. The theory does not say which factors to use."
        ],
    }


# --- Swaps and rate options ------------------------------------------------------------------------


def swap_gain(first, second, bank_fee_percent=ZERO, first_gets_percent_of_gain=Decimal(50), amount=None):
    """Two companies with fixed and floating offers. first wants floating or fixed as stated."""
    if first["wants"] == second["wants"]:
        raise invalid("Both want the same kind of rate, so there is nothing to swap.")
    fix, flo = (first, second) if first["wants"] == "fixed" else (second, first)
    direct = fix["fixed_percent"] + flo["floating_margin_percent"]
    swapped = fix["floating_margin_percent"] + flo["fixed_percent"]
    gain = direct - swapped - bank_fee_percent
    steps = [
        f"Without a swap: {fix['name']} fixed {fix['fixed_percent']}% + {flo['name']} base rate + {flo['floating_margin_percent']}%",
        f"With a swap: {fix['name']} borrows floating at + {fix['floating_margin_percent']}%, {flo['name']} fixed at {flo['fixed_percent']}%",
        f"Gain to share = {direct} - {swapped} - bank {bank_fee_percent} = {gain}%",
    ]
    if gain <= 0:
        return {"result": {"worth_doing": False, "gain_percent": gain}, "steps": steps}
    part = {first["name"]: gain * first_gets_percent_of_gain / HUNDRED}
    part[second["name"]] = gain - part[first["name"]]
    fix_cost, flo_cost = fix["fixed_percent"] - part[fix["name"]], flo["floating_margin_percent"] - part[flo["name"]]
    pays, gets = fix_cost - fix["floating_margin_percent"], flo["fixed_percent"] - flo_cost
    result = {
        "worth_doing": True, "gain_percent": gain, "gain_each_percent": part, "cost_after_swap": {fix["name"]: {"fixed_percent": fix_cost}, flo["name"]: {"floating_margin_percent": flo_cost}},
        "swap_terms": {"pays_fixed": fix["name"], "fixed_rate_paid_percent": pays, "fixed_rate_received_percent": gets, "floating_leg": "base rate without margin", "bank_keeps_percent": pays - gets},
    }  # fmt: skip
    if amount is not None:
        result["yearly_saving"] = {k: amount * v / HUNDRED for k, v in part.items()}
    steps += [
        f"{fix['name']} pays {pays}% fixed into the swap and gets the base rate: total {fix_cost}%",
        f"{flo['name']} pays the base rate and gets {gets}% fixed: total base rate + {flo_cost}%",
    ]
    return {
        "result": result,
        "steps": steps,
        "assumptions": [
            "Each borrows where its relative advantage is. The other side may fail to pay, so a bank or clearing house often stands between."
        ],
        "checks": [check_equal("The bank keeps its fee", pays - gets, bank_fee_percent)],
    }


def swap_value(
    notional,
    zero_rates_percent,
    payments_per_year=ONE,
    fixed_rate_percent=None,
    side="pay_fixed",
    next_floating_rate_percent=None,
    foreign=None,
    spot_rate=None,
):
    """Discount factors come from yearly compounded zero rates for each payment date."""
    m = payments_per_year
    factors = [(1 + z / HUNDRED) ** (-Decimal(i) / m) for i, z in enumerate(zero_rates_percent, 1)]
    par = (1 - factors[-1]) / _sum(factors) * m * 100
    result, steps = (
        {"fair_fixed_rate_percent": par, "discount_factors": factors},
        [f"Fair fixed rate = (1 - {factors[-1]}) / {_sum(factors)} x {m} = {par}%"],
    )
    if foreign:
        if spot_rate is None or fixed_rate_percent is None:
            raise need(
                "A currency swap needs the spot rate (home for one foreign) and the home fixed rate.", "spot_rate", "fixed_rate_percent"
            )
        abroad = [(1 + z / HUNDRED) ** (-Decimal(i) / m) for i, z in enumerate(foreign["zero_rates_percent"], 1)]
        if len(abroad) != len(factors):
            raise invalid("Both currencies need the same number of zero rates.")
        home_leg = notional * (fixed_rate_percent / HUNDRED / m * _sum(factors) + factors[-1])
        far = foreign["notional"] * (foreign["fixed_rate_percent"] / HUNDRED / m * _sum(abroad) + abroad[-1])
        value = far * spot_rate - home_leg
        result |= {
            "home_leg": home_leg,
            "foreign_leg": far,
            "foreign_leg_home": far * spot_rate,
            "value": value if side == "pay_fixed" else -value,
        }
        steps.append(f"Foreign bond {far} x {spot_rate} - home bond {home_leg} = {value} for the side that pays home currency")
    elif fixed_rate_percent is not None:
        fixed = notional * (fixed_rate_percent / HUNDRED / m * _sum(factors) + factors[-1])
        floating = (
            notional if next_floating_rate_percent is None else notional * (1 + next_floating_rate_percent / HUNDRED / m) * factors[0]
        )
        value = (floating - fixed) * (1 if side == "pay_fixed" else -1)
        result |= {"fixed_leg": fixed, "floating_leg": floating, "value": value}
        steps.append(
            f"Floating side {floating}, fixed side {fixed}: value for the side that {'pays' if side == 'pay_fixed' else 'receives'} fixed = {value}"
        )
    return {
        "result": result,
        "steps": steps,
        "assumptions": ["Zero rates are yearly rates for each payment date in order. The risk that the other side fails is not priced."],
    }


def rate_option(
    kind, notional, market_rates_percent, strike_percent=None, floor_percent=None, premium=ZERO, payments_per_year=ONE, margin_percent=ZERO
):
    """Cap, floor, collar or swaption against the market rate of each period."""
    if strike_percent is None:
        raise need("What is the strike rate?", "strike_percent")
    if kind == "collar" and floor_percent is None:
        raise need("A collar needs a floor rate as well.", "floor_percent")
    if kind == "collar" and floor_percent > strike_percent:
        raise invalid("The floor of a collar must not be above its cap.")
    rows, steps, unit = [], [], notional / HUNDRED / payments_per_year
    used = None
    if kind == "payer_swaption":
        used = market_rates_percent[0] > strike_percent
    for i, m in enumerate(market_rates_percent, 1):
        got = ZERO
        if kind in ("cap", "collar"):
            got = max(m - strike_percent, ZERO)
        if kind == "collar":
            got -= max(floor_percent - m, ZERO)
        if kind == "floor":
            got = max(strike_percent - m, ZERO)
        if kind == "payer_swaption" and used:
            got = m - strike_percent
        net = m + margin_percent - got if kind != "floor" else m - margin_percent + got
        rows.append({"period": i, "market_percent": m, "received": got * unit, "net_rate_percent": net, "net_interest": net * unit})
        steps.append(f"Period {i}: market {m}%, option gives {got}%, net {net}%")
    total = _sum(r["net_interest"] for r in rows)
    whole = total + premium if kind != "floor" else total - premium
    result = {"periods": rows, "total_interest": total, "with_premium": whole, "average_rate_percent": whole / len(rows) / unit}
    if used is not None:
        result["swaption_used"] = used
    return {
        "result": result,
        "steps": steps,
        "assumptions": [
            "For cap, collar and swaption the company borrows at the market rate plus margin. For a floor it lends.",
            *(["The swaption is decided on the first market rate, taken as the swap rate of that day."] if used is not None else []),
            "The premium is not spread with interest.",
        ],
    }


# --- Forwards, futures and currencies ---------------------------------------------------------------


def forward_price(
    kind,
    spot,
    years,
    home_rate_percent,
    foreign_rate_percent=None,
    yield_percent=ZERO,
    storage_percent=ZERO,
    convenience_percent=ZERO,
    income=(),
    storage_cost=(),
    market_forward=None,
    amount=ONE,
    compounding="yearly",
):
    r = home_rate_percent / HUNDRED
    steps, notes = [], []

    def grow(rate, t):
        x = rate / HUNDRED
        return (x * t).exp() if compounding == "continuous" else 1 + x * t if compounding == "simple" else (1 + x) ** t

    if kind == "currency":
        if foreign_rate_percent is None:
            raise need("What is the interest rate abroad?", "foreign_rate_percent")
        fair = spot * grow(home_rate_percent, years) / grow(foreign_rate_percent, years)
        steps.append(f"{spot} x {grow(home_rate_percent, years)} / {grow(foreign_rate_percent, years)} = {fair}")
        notes.append("The spot rate is home currency for one unit of foreign currency (interest rate parity).")
    else:
        base = spot
        for x in income:
            base -= x["amount"] / grow(home_rate_percent, x["years"])
        for x in storage_cost:
            base += x["amount"] / grow(home_rate_percent, x["years"])
        fair = (
            base
            * grow(home_rate_percent, years)
            * grow(storage_percent, years)
            / grow(yield_percent, years)
            / grow(convenience_percent, years)
        )
        steps.append(f"{spot} less income and plus storage = {base}, carried for {years} years at {home_rate_percent}% = {fair}")
        notes.append("Cost of carry: money tied up plus storage, less income and the benefit of having the goods.")
    result = {"fair_forward": fair, "difference_to_spot_percent": (fair - spot) / spot * 100}
    if market_forward is not None:
        gap = market_forward - fair
        result |= {
            "market_forward": market_forward,
            "free_profit": abs(gap) * amount,
            "action": "none" if not gap else "borrow, buy now and sell forward" if gap > 0 else "sell now, lend the money and buy forward",
        }
        steps.append(f"Market {market_forward} against fair {fair}: {result['action']}, {abs(gap) * amount} at the end")
    return {"result": result, "steps": steps, "assumptions": [*notes, f"Compounding: {compounding}. No trading costs. Rate r = {r}."]}


def currency_forecast(
    spot_rate,
    years,
    home_inflation_percent=None,
    foreign_inflation_percent=None,
    home_interest_percent=None,
    foreign_interest_percent=None,
    actual_rate=None,
):
    """Home currency for one unit of foreign currency."""
    result, steps = {}, []
    if None not in (home_inflation_percent, foreign_inflation_percent):
        x = (1 + home_inflation_percent / HUNDRED) / (1 + foreign_inflation_percent / HUNDRED)
        rates = [spot_rate * x**t for t in range(1, int(years) + 1)]
        result["by_inflation"] = rates
        steps.append(f"Purchasing power parity: {spot_rate} x {x} each year, after {years} years {rates[-1]}")
        if actual_rate is not None:
            result["real_exchange_rate_change_percent"] = (actual_rate / rates[-1] - 1) * 100
            steps.append(f"The actual rate {actual_rate} is {result['real_exchange_rate_change_percent']}% above that, a real change")
    if None not in (home_interest_percent, foreign_interest_percent):
        x = (1 + home_interest_percent / HUNDRED) / (1 + foreign_interest_percent / HUNDRED)
        rates = [spot_rate * x**t for t in range(1, int(years) + 1)]
        result["by_interest"] = rates
        steps.append(f"International Fisher effect: {spot_rate} x {x} each year, after {years} years {rates[-1]}")
    if None not in (home_interest_percent, home_inflation_percent):
        result["real_home_interest_percent"] = ((1 + home_interest_percent / HUNDRED) / (1 + home_inflation_percent / HUNDRED) - 1) * 100
    if not result:
        raise need("Give inflation or interest rates of both countries.", "home_inflation_percent", "home_interest_percent")
    return {"result": result, "steps": steps, "assumptions": ["Parity is a long-run tendency. Rates can stay away from it for years."]}


def futures_hedge(
    position_value,
    futures_price,
    contract_size,
    position="own",
    beta=None,
    target_beta=ZERO,
    correlation=None,
    spot_deviation=None,
    futures_deviation=None,
    hedge_ratio=None,
    duration=None,
    futures_duration=None,
    target_duration=ZERO,
    spot_at_end_value=None,
    futures_price_at_end=None,
):
    steps = []
    if beta is not None:
        ratio = beta - target_beta
        steps.append(f"Beta to remove = {beta} - {target_beta} = {ratio}")
    elif duration is not None:
        if not futures_duration:
            raise need("Give the duration of the bond behind the futures contract.", "futures_duration")
        ratio = (duration - target_duration) / futures_duration
        steps.append(f"Duration to remove = ({duration} - {target_duration}) / {futures_duration} = {ratio}")
    elif None not in (correlation, spot_deviation, futures_deviation):
        ratio = correlation * spot_deviation / futures_deviation
        steps.append(f"Best hedge ratio = {correlation} x {spot_deviation} / {futures_deviation} = {ratio}")
    else:
        ratio = hedge_ratio if hedge_ratio is not None else ONE
    exact = ratio * position_value / (futures_price * contract_size)
    count = abs(exact).to_integral_value(rounding="ROUND_HALF_UP")
    sell = (exact > 0) == (position == "own")
    result = {
        "hedge_ratio": ratio,
        "contracts_exact": abs(exact),
        "contracts": count,
        "action": "none" if not count else "sell futures" if sell else "buy futures",
    }
    steps.append(f"Contracts = {ratio} x {position_value} / ({futures_price} x {contract_size}) = {abs(exact)}, so {count}")
    if spot_at_end_value is not None or futures_price_at_end is not None:
        if None in (spot_at_end_value, futures_price_at_end):
            raise need("Give both the value of the position and the futures price at the end.", "spot_at_end_value", "futures_price_at_end")
        gain = (futures_price - futures_price_at_end) * contract_size * count * (1 if sell else -1)
        moved = (spot_at_end_value - position_value) * (1 if position == "own" else -1)
        result |= {"futures_gain": gain, "position_gain": moved, "net_gain": gain + moved}
        steps.append(f"Futures {gain}, position {moved}, together {gain + moved}")
    if correlation is not None:
        result["risk_removed_percent"] = correlation**2 * 100
    return {
        "result": result,
        "steps": steps,
        "assumptions": [
            "position: own = you hold it and fear a fall, need = you will buy it and fear a rise.",
            "What is left is basis risk, rounding, and risk that the market does not explain.",
        ],
    }


def margin_account(side, contracts, contract_size, price_at_start, settlement_prices, initial_margin, maintenance_margin):
    if maintenance_margin > initial_margin:
        raise invalid("The maintenance margin cannot be above the initial margin.")
    sign = 1 if side == "buy" else -1
    start, low = initial_margin * contracts, maintenance_margin * contracts
    balance, last, rows, calls, total = start, price_at_start, [], ZERO, ZERO
    for i, p in enumerate(settlement_prices, 1):
        gain = (p - last) * contract_size * contracts * sign
        balance += gain
        total += gain
        call = start - balance if balance < low else ZERO
        balance += call
        calls += call
        rows.append({"day": i, "price": p, "gain": gain, "margin_call": call, "balance": balance})
        last = p
    return {
        "result": {
            "days": rows,
            "total_gain": total,
            "margin_calls": calls,
            "closing_balance": balance,
            "price_at_first_call": price_at_start - sign * (start - low) / (contract_size * contracts),
        },
        "steps": [
            f"Day {r['day']}: price {r['price']}, gain {r['gain']}"
            + (f", margin call {r['margin_call']}" if r["margin_call"] else "")
            + f", balance {r['balance']}"
            for r in rows
        ],
        "assumptions": ["Margins are for one contract. A call brings the balance back to the initial margin. Nothing is taken out."],
        "checks": [check_equal("Balance = first margin + gains + calls", balance, start + total + calls)],
    }


def netting(payments, home_currency, rates=None):
    rates, net, gross, steps = rates or {}, {}, ZERO, []
    for p in payments:
        if p["payer"] == p["receiver"]:
            raise invalid("A company cannot pay itself.")
        rate = ONE if p["currency"] == home_currency else rates.get(p["currency"])
        if rate is None:
            raise need(f"What is one {p['currency']} worth in {home_currency}?", "rates")
        x = p["amount"] * rate
        gross += x
        net[p["payer"]] = net.get(p["payer"], ZERO) - x
        net[p["receiver"]] = net.get(p["receiver"], ZERO) + x
        steps.append(f"{p['payer']} to {p['receiver']}: {p['amount']} {p['currency']} = {x}")
    owe, get = (
        sorted([[k, -v] for k, v in net.items() if v < 0], key=lambda x: -x[1]),
        sorted([[k, v] for k, v in net.items() if v > 0], key=lambda x: -x[1]),
    )
    moves = []
    while owe and get:
        x = min(owe[0][1], get[0][1])
        moves.append({"from": owe[0][0], "to": get[0][0], "amount": x})
        owe[0][1] -= x
        get[0][1] -= x
        owe, get = [o for o in owe if o[1] > 0], [g for g in get if g[1] > 0]
    after = _sum(m["amount"] for m in moves)
    return {
        "result": {
            "net_positions": net,
            "payments": moves,
            "gross": gross,
            "after_netting": after,
            "saved_percent": (gross - after) / gross * 100 if gross else ZERO,
        },
        "steps": steps + [f"{m['from']} pays {m['to']} {m['amount']}" for m in moves],
        "assumptions": [f"All amounts in {home_currency}. Some countries forbid or limit netting."],
        "checks": [check_equal("Net positions add up to nil", money(_sum(net.values())), ZERO)],
    }


# --- Risk measures ---------------------------------------------------------------------------------


def value_at_risk(
    confidence_percent,
    value=None,
    mean_percent=ZERO,
    deviation_percent=None,
    days=ONE,
    returns_percent=None,
    positions=None,
    correlations=(),
    days_in_year=None,
):
    z = Decimal(repr(NORMAL.inv_cdf(float(confidence_percent / HUNDRED))))
    steps, tail = [], 1 - confidence_percent / HUNDRED
    if returns_percent:
        if value is None:
            raise need("What is the portfolio worth?", "value")
        ordered = sorted(returns_percent)
        k = int((tail * len(ordered)).to_integral_value(rounding="ROUND_CEILING")) or 1
        cut = -ordered[k - 1] / HUNDRED * value
        worst = -_sum(ordered[:k]) / k / HUNDRED * value
        return {
            "result": {
                "value_at_risk": max(cut, ZERO),
                "expected_shortfall": max(worst, ZERO),
                "observations": len(ordered),
                "used_observation": k,
            },
            "steps": [
                f"The {k}. worst of {len(ordered)} returns is {ordered[k - 1]}%",
                f"Loss = {cut}, average of the worst {k} = {worst}",
            ],
            "assumptions": ["Historical method: the past repeats itself. With few observations the result is rough."],
        }
    if positions:
        value = _sum(p["value"] for p in positions)
        names, _, cov = _assets(
            [{"name": p["name"], "return_percent": ZERO, "deviation_percent": p["deviation_percent"]} for p in positions],
            correlations,
            None,
        )
        money_risk = _risk([p["value"] for p in positions], cov) / HUNDRED
        alone = _sum(z * abs(p["value"]) * p["deviation_percent"] / HUNDRED for p in positions)
        steps.append(f"Standard deviation of the portfolio = {money_risk}")
    elif value is not None and deviation_percent is not None:
        money_risk, alone = value * deviation_percent / HUNDRED, None
    else:
        raise need("Give the value and standard deviation, the positions, or past returns.", "value", "deviation_percent")
    part = days / days_in_year if days_in_year else days
    risk = money_risk * part.sqrt()
    drift = value * mean_percent / HUNDRED * part
    var = z * risk - drift
    shortfall = _pdf(z) / tail * risk - drift
    result = {"value_at_risk": var, "expected_shortfall": shortfall, "z": z, "deviation_for_period": risk}
    if positions:
        result |= {"sum_of_single_risks": alone * part.sqrt(), "saved_by_mixing": alone * part.sqrt() - (var + drift)}
    return {
        "result": result,
        "steps": [*steps, f"Value at risk = {z} x {risk} - {drift} = {var}"],
        "assumptions": [
            "Normal returns, independent from day to day. Real markets have more extreme days.",
            "The deviation is " + ("yearly." if days_in_year else "for one day."),
            f"In {tail * 100}% of periods the loss is larger than this.",
        ],
    }


def credit_risk(exposures=(), altman=None):
    result, steps = {}, []
    if exposures:
        rows = []
        for e in exposures:
            loss = e["loss_if_default_percent"] if "loss_if_default_percent" in e else HUNDRED - e.get("recovery_percent", ZERO)
            p = e["default_percent"] / HUNDRED
            hit = e["amount"] * loss / HUNDRED
            rows.append(
                {
                    "name": e["name"],
                    "expected_loss": p * hit,
                    "unexpected_loss": hit * (p * (1 - p)).sqrt(),
                    "fair_spread_percent": p * loss / (1 - p * loss / HUNDRED),
                }
            )
            steps.append(f"{e['name']}: {p * 100}% x {loss}% x {e['amount']} = {p * hit}")
        result |= {"exposures": rows, "expected_loss": _sum(r["expected_loss"] for r in rows)}
    if altman:
        a, total = altman, altman["total_assets"]
        parts = [
            a["working_capital"] / total,
            a["retained_earnings"] / total,
            a["operating_profit"] / total,
            a["equity"] / a["total_liabilities"],
        ]
        kind = a.get("model", "listed_manufacturer")
        weights, limits = {
            "listed_manufacturer": (("1.2", "1.4", "3.3", "0.6", "1.0"), ("1.81", "2.99")),
            "private_manufacturer": (("0.717", "0.847", "3.107", "0.420", "0.998"), ("1.23", "2.90")),
            "other_company": (("6.56", "3.26", "6.72", "1.05"), ("1.10", "2.60")),
        }[kind]
        if kind != "other_company":
            if "sales" not in a:
                raise need("This version of the score needs sales.", "altman.sales")
            parts.append(a["sales"] / total)
        z = _sum(Decimal(w) * x for w, x in zip(weights, parts, strict=True))
        zone = "distress" if z < Decimal(limits[0]) else "safe" if z > Decimal(limits[1]) else "grey"
        result |= {"z_score": z, "zone": zone}
        steps.append(" + ".join(f"{w} x {x}" for w, x in zip(weights, parts, strict=True)) + f" = {z}: {zone}")
    if not result:
        raise need("Give exposures, or the figures for the Altman score.", "exposures", "altman")
    return {
        "result": result,
        "steps": steps,
        "assumptions": [
            "Losses of different borrowers are added, but they can come together in a bad year.",
            *(
                [
                    "Altman: equity at market value for the listed version, at book value for the others. The score is a warning sign, not proof, and is not made for banks."
                ]
                if altman
                else []
            ),
        ],
    }
