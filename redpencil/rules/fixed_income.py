"""Day counts, money market, bonds between coupon dates, spreads, embedded options, mortgage pools and credit derivatives."""

from calendar import isleap, monthrange
from datetime import date
from decimal import Decimal
from math import exp, log, sqrt
from statistics import NormalDist

from redpencil.engine import Stop, check_equal, invalid, need
from redpencil.rules.bookkeeping import _date

ZERO, ONE, HUNDRED = Decimal(0), Decimal(1), Decimal(100)
NORMAL = NormalDist()


def _sum(xs):
    return sum(xs, ZERO)


def _cdf(x):
    return Decimal(repr(NORMAL.cdf(float(x))))


def _root(f, low, high, what):
    """The point where f crosses zero between low and high. Asks nothing of f except one crossing."""
    a, b = f(low), f(high)
    if a == 0:
        return low
    if b == 0:
        return high
    if (a > 0) == (b > 0):
        raise Stop("no_solution", f"No {what} between {low} and {high} fits these figures.")
    for _ in range(110):
        middle = (low + high) / 2
        c = f(middle)
        if (c > 0) == (a > 0):
            low = middle
        else:
            high = middle
    return (low + high) / 2


# --- Day counts ------------------------------------------------------------------------------------------------------


def _thirty(a, b, european):
    d1, d2 = min(a.day, 30), b.day
    if european:
        d2 = min(d2, 30)
    else:  # US: the end of February counts as the 30th
        last = lambda d: d.month == 2 and d.day == monthrange(d.year, 2)[1]  # noqa: E731
        if last(a):
            if last(b):
                d2 = 30
            d1 = 30
        if d2 == 31 and d1 == 30:
            d2 = 30
    return (b.year - a.year) * 360 + (b.month - a.month) * 30 + d2 - d1


def _fraction(a, b, basis):
    """(days, part of a year) between two dates."""
    actual = (b - a).days
    if basis in ("30/360", "30E/360"):
        days = _thirty(a, b, basis == "30E/360")
        return days, Decimal(days) / 360
    if basis == "actual/360":
        return actual, Decimal(actual) / 360
    if basis == "actual/365":
        return actual, Decimal(actual) / 365
    total, day = ZERO, a  # actual/actual ISDA: each day by the length of its own year
    while day < b:
        end = min(b, date(day.year + 1, 1, 1))
        total += Decimal((end - day).days) / (366 if isleap(day.year) else 365)
        day = end
    return actual, total


def day_count(start, end, basis=None, amount=None, rate_percent=None):
    a, b = _date(start, "start"), _date(end, "end")
    if b < a:
        raise invalid("end is before start.")
    names = ("30/360", "30E/360", "actual/360", "actual/365", "actual/actual")
    rows = [{"basis": n, "days": d, "years": f} for n in names for d, f in [_fraction(a, b, n)]]
    if (amount is None) != (rate_percent is None):
        raise need("Interest needs both the amount and the rate.", "amount" if amount is None else "rate_percent")
    if amount is None and basis is None:
        return {"result": {"all": rows}, "steps": [f"{r['basis']}: {r['days']} days = {r['years']} years" for r in rows]}
    if basis is None:
        raise need("Which day count does the contract use? The interest depends on it.", "basis")
    days, years = _fraction(a, b, basis)
    out, steps = {"days": days, "years": years, "all": rows}, [f"{basis}: {days} days = {years} years"]
    if amount is not None:
        out["interest"] = amount * rate_percent / HUNDRED * years
        steps.append(f"Interest = {amount} x {rate_percent}% x {years} = {out['interest']}")
    return {"result": out, "steps": steps}


# --- Money market ----------------------------------------------------------------------------------------------------


def money_market(face, days, price=None, discount_yield_percent=None):
    if (price is None) == (discount_yield_percent is None):
        raise need("Give either the price or the discount yield.", "price")
    if price is None:
        price = face * (1 - discount_yield_percent / HUNDRED * days / 360)
        if price <= 0:
            raise invalid("This discount yield leaves no price.")
    gain = face - price
    hold = gain / price
    return {
        "result": {
            "price": price,
            "discount": gain,
            "discount_yield_percent": gain / face * 360 / days * HUNDRED,
            "holding_period_yield_percent": hold * HUNDRED,
            "money_market_yield_percent": hold * 360 / days * HUNDRED,
            "bond_equivalent_yield_percent": hold * 365 / days * HUNDRED,
            "effective_yearly_yield_percent": ((1 + hold) ** (Decimal(365) / days) - 1) * HUNDRED,
        },
        "steps": [
            f"Discount = {face} - {price} = {gain}",
            f"Discount yield = discount / face x 360/{days}",
            f"Return over the {days} days = discount / price = {hold * HUNDRED}%",
            "Money market yield uses 360 days, bond equivalent yield 365",
        ],
        "assumptions": ["For more than 182 days US bills use a different bond equivalent formula, with half-yearly compounding."]
        if days > 182
        else [],
    }


def forward_agreement(
    notional, contract_rate_percent, days, start_days=None, settlement_rate_percent=None, spot_rates_percent=None, basis_days=360
):
    out, steps = {}, []
    if spot_rates_percent:
        if start_days is None:
            raise need("In how many days does the loan start?", "start_days")
        near, far = (spot_rates_percent[k] / HUNDRED for k in ("to_start", "to_end"))
        a, b = 1 + near * start_days / basis_days, 1 + far * (start_days + days) / basis_days
        fair = (b / a - 1) * basis_days / days
        out |= {
            "fair_rate_percent": fair * HUNDRED,
            "value_to_payer_now": notional * (fair - contract_rate_percent / HUNDRED) * days / basis_days / b,
        }
        steps.append(f"Fair rate = ({b} / {a} - 1) x {basis_days}/{days} = {fair * HUNDRED}%")
    if settlement_rate_percent is not None:
        r = settlement_rate_percent / HUNDRED
        gap = notional * (r - contract_rate_percent / HUNDRED) * days / basis_days
        out["paid_to_buyer"] = gap / (1 + r * days / basis_days)
        steps.append(f"Interest difference {gap}, paid at the start, so discounted at {settlement_rate_percent}% = {out['paid_to_buyer']}")
    if not out:
        raise need("Give the settlement rate, the spot rates or both.", "settlement_rate_percent")
    return {"result": out, "steps": steps, "assumptions": ["The buyer pays the contract rate and gains when rates rise. Simple interest."]}


# --- Bonds -----------------------------------------------------------------------------------------------------------


def _back(d, months, day):
    """The date some months earlier, keeping the coupon day where the month has it."""
    n = d.year * 12 + d.month - 1 - months
    y, m = divmod(n, 12)
    return date(y, m + 1, min(day, monthrange(y, m + 1)[1]))


def bond_on_date(
    settlement, maturity, coupon_percent, payments_per_year=2, basis="30/360", yield_percent=None, clean_price=None, face=HUNDRED
):
    if (yield_percent is None) == (clean_price is None):
        raise need("Give either the yield or the clean price.", "yield_percent")
    at, end = _date(settlement, "settlement"), _date(maturity, "maturity")
    if at >= end:
        raise invalid("The bond has already been repaid on the settlement date.")
    months = 12 // int(payments_per_year)
    # A bond that ends on the last day of a month pays on the last day of each month.
    day = 31 if end.day == monthrange(end.year, end.month)[1] else end.day
    n = 1
    while _back(end, months * n, day) > at:
        n += 1
        if n > 1200:
            raise invalid("The bond runs too long.")
    previous, following = _back(end, months * n, day), _back(end, months * (n - 1), day)
    if basis in ("30/360", "30E/360"):
        gone, whole = _fraction(previous, at, basis)[0], Decimal(360) / payments_per_year
    else:
        gone, whole = (at - previous).days, Decimal((following - previous).days)
    part = Decimal(gone) / whole
    c = face * coupon_percent / HUNDRED / payments_per_year
    accrued = c * part

    def dirty(y):
        v = 1 / (1 + y / payments_per_year)
        return _sum(c * v ** (k - part) for k in range(1, n + 1)) + face * v ** (n - part)

    if yield_percent is None:
        y = _root(lambda r: dirty(r) - clean_price - accrued, Decimal("-0.5"), Decimal(10), "yield")
    else:
        y = yield_percent / HUNDRED
    full = dirty(y)
    v = 1 / (1 + y / payments_per_year)
    macaulay = (
        (_sum((k - part) * c * v ** (k - part) for k in range(1, n + 1)) + (n - part) * face * v ** (n - part)) / full / payments_per_year
    )
    return {
        "result": {
            "clean_price": full - accrued,
            "accrued_interest": accrued,
            "dirty_price": full,
            "yield_percent": y * HUNDRED,
            "coupons_left": n,
            "previous_coupon": previous,
            "next_coupon": following,
            "days_accrued": gone,
            "duration_years": macaulay,
            "modified_duration": macaulay * v,
        },
        "steps": [
            f"Last coupon {previous}, next {following}: {gone} of {whole} days have passed",
            f"Accrued interest = {c} x {gone}/{whole} = {accrued}",
            f"Dirty price = present value of {n} coupons and the face value = {full}",
            f"Clean price = {full} - {accrued}",
        ],
        "assumptions": ["Coupons fall on the maturity day. Weekends, holidays and a long or short first coupon are not adjusted for."]
        + (["In the last coupon period US bonds use simple interest, so the market price can differ slightly."] if n == 1 else []),
    }


def bond_spread(price, coupon_percent, years, spot_rates_percent, face=HUNDRED, benchmark_yield_percent=None):
    n = int(years)
    if len(spot_rates_percent) < n:
        raise need(f"The curve needs a rate for each of the {n} years.", "spot_rates_percent")
    c, spots = face * coupon_percent / HUNDRED, [s / HUNDRED for s in spot_rates_percent[:n]]
    flows = [c] * (n - 1) + [c + face]
    if any(1 + s <= Decimal("0.5") for s in spots):
        raise invalid("A spot rate is too low.")
    value = lambda z: _sum(f / (1 + s + z) ** t for t, (f, s) in enumerate(zip(flows, spots), 1))  # noqa: E731
    z = _root(lambda x: value(x) - price, Decimal("-0.4"), Decimal(5), "spread")
    y = _root(lambda x: _sum(f / (1 + x) ** t for t, f in enumerate(flows, 1)) - price, Decimal("-0.4"), Decimal(5), "yield")
    out = {"z_spread_points": z * 10_000, "yield_percent": y * HUNDRED, "value_without_spread": value(ZERO)}
    steps = [
        f"Value at the spot rates alone = {out['value_without_spread']}",
        f"Adding {z * 10_000} basis points to every spot rate gives {price}",
    ]
    if benchmark_yield_percent is not None:
        out["yield_spread_points"] = (y * HUNDRED - benchmark_yield_percent) * HUNDRED
        steps.append(f"Yield spread = {y * HUNDRED}% - {benchmark_yield_percent}%")
    return {"result": out, "steps": steps, "assumptions": ["Yearly coupons and yearly compounding."]}


def convertible_bond(
    price,
    share_price,
    conversion_ratio=None,
    conversion_price=None,
    face=Decimal(1000),
    straight_value=None,
    coupon_percent=None,
    dividend_per_share=None,
):
    if (conversion_ratio is None) == (conversion_price is None):
        raise need("Give either the conversion ratio or the conversion price.", "conversion_ratio")
    ratio = conversion_ratio if conversion_ratio is not None else face / conversion_price
    parity = ratio * share_price
    market = price / ratio
    floor = max(parity, straight_value) if straight_value is not None else parity
    out = {
        "conversion_ratio": ratio,
        "conversion_value": parity,
        "market_conversion_price": market,
        "premium_per_share": market - share_price,
        "premium_percent": (market / share_price - 1) * HUNDRED,
        "minimum_value": floor,
    }
    steps = [
        f"Conversion value = {ratio} x {share_price} = {parity}",
        f"Price paid per share through the bond = {price} / {ratio} = {market}",
    ]
    if straight_value is not None:
        out["downside_risk_percent"] = (price / straight_value - 1) * HUNDRED
        steps.append(f"Minimum value = higher of {parity} and {straight_value} = {floor}")
    if coupon_percent is not None and dividend_per_share is not None:
        extra = face * coupon_percent / HUNDRED - ratio * dividend_per_share
        out["extra_income_per_share"] = extra / ratio
        if extra > 0 and market > share_price:
            out["years_to_recover_premium"] = (market - share_price) * ratio / extra
            steps.append(
                f"The bond earns {extra} more a year than the shares, so the premium comes back in {out['years_to_recover_premium']} years"
            )
    return {"result": out, "steps": steps}


def rate_risk(holdings=(), price_now=None, price_if_down=None, price_if_up=None, change_percent=None, yield_change_percent=None):
    out, steps = {}, []
    if holdings:
        total = _sum(h["value"] for h in holdings)
        if total <= 0:
            raise invalid("The portfolio must have a positive value.")
        duration = _sum(h["value"] * h["modified_duration"] for h in holdings) / total
        convexity = _sum(h["value"] * h.get("convexity", ZERO) for h in holdings) / total
        steps.append(f"Duration weighted by value = {duration}")
    elif None not in (price_now, price_if_down, price_if_up, change_percent):
        d = change_percent / HUNDRED
        total = price_now
        duration = (price_if_down - price_if_up) / (2 * price_now * d)
        convexity = (price_if_down + price_if_up - 2 * price_now) / (price_now * d * d)
        steps.append(f"Effective duration = ({price_if_down} - {price_if_up}) / (2 x {price_now} x {d}) = {duration}")
        steps.append(f"Effective convexity = ({price_if_down} + {price_if_up} - 2 x {price_now}) / ({price_now} x {d}^2) = {convexity}")
    else:
        raise need("Give holdings, or the price now and after rates move down and up.", "holdings")
    out |= {"value": total, "duration": duration, "convexity": convexity, "value_of_one_basis_point": total * duration / 10_000}
    if yield_change_percent is not None:
        y = yield_change_percent / HUNDRED
        move = -duration * y + convexity * y * y / 2
        out |= {"price_change_percent": move * HUNDRED, "price_change": total * move}
        steps.append(f"Change = -{duration} x {y} + {convexity} x {y}^2 / 2 = {move * HUNDRED}%")
    return {"result": out, "steps": steps, "assumptions": ["All yields move by the same amount."]}


def embedded_option(
    par_rates_percent, volatility_percent, coupon_percent, kind, face=HUNDRED, exercise_price=HUNDRED, first_year=ONE, market_price=None
):
    """Lognormal rate tree fitted to the par curve, then the bond valued backwards."""
    n, sigma = len(par_rates_percent), volatility_percent / HUNDRED
    step = (2 * sigma).exp()
    factors = []
    for t, p in enumerate(par_rates_percent, 1):
        f = (1 - p / HUNDRED * _sum(factors)) / (1 + p / HUNDRED)
        if f <= 0 or (factors and f >= factors[-1]):
            raise invalid(f"The par rate of year {t} does not fit the earlier ones.")
        factors.append(f)
    tree, reach = [], [ONE]  # reach: value today of 1 paid at each node
    for t in range(n):
        gap = lambda low, reach=reach, t=t: _sum(q / (1 + low * step**i) for i, q in enumerate(reach)) - factors[t]  # noqa: E731
        low = _root(gap, ZERO, Decimal(5), "yearly rate")
        rates = [low * step**i for i in range(t + 1)]
        tree.append(rates)
        paid = [q / (1 + r) / 2 for q, r in zip(reach, rates)]
        reach = [(paid[i] if i < len(paid) else ZERO) + (paid[i - 1] if i else ZERO) for i in range(t + 2)]
    c = face * coupon_percent / HUNDRED

    def price(option, spread=ZERO):
        values = [face] * (n + 1)
        for t in range(n - 1, -1, -1):
            values = [((values[i] + values[i + 1]) / 2 + c) / (1 + tree[t][i] + spread) for i in range(t + 1)]
            if option and t >= first_year:
                values = [min(v, exercise_price) if kind == "callable" else max(v, exercise_price) for v in values]
        return values[0]

    straight, full = price(False), price(True)
    out = {
        "straight_value": straight,
        "value": full,
        "option_value": abs(straight - full),
        "rate_tree_percent": [[r * HUNDRED for r in row] for row in tree],
    }
    steps = [
        "Yearly rates fitted so that every par bond is worth its face value",
        f"Bond without the option = {straight}",
        f"Working back and {'capping' if kind == 'callable' else 'lifting'} the value at {exercise_price} from year {first_year} = {full}",
    ]
    if market_price is not None:
        spread = _root(lambda s: price(True, s) - market_price, Decimal("-0.05"), Decimal(2), "spread")
        out["option_adjusted_spread_points"] = spread * 10_000
        steps.append(f"Adding {spread * 10_000} basis points to every rate gives the market price")
    whole = _sum(c * f for f in factors) + face * factors[-1]
    return {
        "result": out,
        "steps": steps,
        "checks": [check_equal("The tree prices the straight bond as the curve does", straight, whole)],
        "assumptions": ["Yearly steps, yearly coupons, each rate move equally likely, and the option used as soon as it pays."],
    }


def inflation_bond(principal, real_coupon_percent, index_at_issue, index_levels, payments_per_year=2):
    rows, steps = [], []
    for n, level in enumerate(index_levels, 1):
        adjusted = principal * level / index_at_issue
        rows.append({"period": n, "adjusted_principal": adjusted, "coupon": adjusted * real_coupon_percent / HUNDRED / payments_per_year})
        steps.append(f"Period {n}: {principal} x {level}/{index_at_issue} = {adjusted}, coupon {rows[-1]['coupon']}")
    last = rows[-1]["adjusted_principal"]
    return {
        "result": {
            "periods": rows,
            "coupons": _sum(r["coupon"] for r in rows),
            "repaid_at_end": max(last, principal),
            "protected_by_floor": last < principal,
        },
        "steps": [*steps, f"At maturity the holder gets the higher of {last} and {principal}"],
        "assumptions": ["As for US Treasury inflation-protected securities: the floor covers the final repayment only."],
    }


def mortgage_pool(balance, mortgage_rate_percent, months_left, pass_through_rate_percent, prepayment, age_months=ZERO):
    r, passed = mortgage_rate_percent / 1200, pass_through_rate_percent / 1200
    if passed > r:
        raise invalid("Investors cannot get more than the borrowers pay.")
    rows, left, n = [], balance, int(months_left)
    for k in range(1, n + 1):
        age = age_months + k
        cpr = prepayment["percent"] / HUNDRED
        if prepayment["kind"] == "psa":
            cpr = min(cpr * Decimal("0.06") * min(age, Decimal(30)) / 30, ONE)
        smm = 1 - (1 - cpr) ** (ONE / 12) if cpr < 1 else ONE
        rest = n - k + 1
        pay = left * r / (1 - (1 + r) ** -rest) if r else left / rest
        scheduled = pay - left * r
        early = (left - scheduled) * smm
        rows.append(
            {
                "month": k,
                "interest_to_investors": left * passed,
                "scheduled_principal": scheduled,
                "prepaid": early,
                "balance": left - scheduled - early,
            }
        )
        left -= scheduled + early
    principal = _sum(x["scheduled_principal"] + x["prepaid"] for x in rows)
    life = _sum(x["month"] * (x["scheduled_principal"] + x["prepaid"]) for x in rows) / principal / 12
    return {
        "result": {
            "average_life_years": life,
            "interest_to_investors": _sum(x["interest_to_investors"] for x in rows),
            "prepaid": _sum(x["prepaid"] for x in rows),
            "first_months": rows[:12],
        },
        "steps": [
            "Monthly prepayment rate = 1 - (1 - yearly rate)^(1/12)",
            f"Average life = sum of month x principal / {balance} / 12 = {life} years",
        ],
        "checks": [check_equal("All principal is repaid", principal, balance)],
        "assumptions": ["100% PSA means 0.2% a year in month 1, rising by 0.2 a month to 6% from month 30."]
        if prepayment["kind"] == "psa"
        else [],
    }


# --- Credit ----------------------------------------------------------------------------------------------------------


def default_swap(
    notional,
    years,
    risk_free_percent,
    recovery_percent,
    hazard_percent=None,
    spread_points=None,
    contract_spread_points=None,
    payments_per_year=4,
):
    if (hazard_percent is None) == (spread_points is None):
        raise need("Give either the default intensity or the market spread.", "spread_points")
    n, dt, r, loss = int(years * payments_per_year), ONE / payments_per_year, risk_free_percent / HUNDRED, 1 - recovery_percent / HUNDRED
    if n < 1 or n != years * payments_per_year:
        raise invalid("The term must be a whole number of payment periods.")
    if not loss:
        raise invalid("With full recovery there is nothing to insure.")

    def legs(h):
        premium = protection = ZERO
        for k in range(1, n + 1):
            alive, before = (-h * dt * k).exp(), (-h * dt * (k - 1)).exp()
            died = before - alive
            premium += dt * (-r * dt * k).exp() * alive + dt / 2 * (-r * dt * (k - Decimal("0.5"))).exp() * died
            protection += loss * (-r * dt * (k - Decimal("0.5"))).exp() * died
        return premium, protection

    if hazard_percent is None:
        target = spread_points / 10_000
        h = _root(lambda x: legs(x)[1] - target * legs(x)[0], ZERO, Decimal(5), "default intensity")
    else:
        h = hazard_percent / HUNDRED
    premium, protection = legs(h)
    fair = protection / premium
    out = {
        "fair_spread_points": fair * 10_000,
        "default_intensity_percent": h * HUNDRED,
        "chance_of_default_percent": (1 - (-h * years).exp()) * HUNDRED,
        "protection_leg": protection * notional,
        "value_of_one_basis_point": premium * notional / 10_000,
    }
    steps = [
        f"Present value of losses = {protection * notional}",
        f"Present value of paying 1 a year while there is no default = {premium}",
        f"Fair spread = {fair * 10_000} basis points",
    ]
    if contract_spread_points is not None:
        out["value_to_buyer"] = (fair - contract_spread_points / 10_000) * premium * notional
        steps.append(f"Value to the buyer = ({fair * 10_000} - {contract_spread_points}) basis points x {premium} x {notional}")
    return {
        "result": out,
        "steps": steps,
        "assumptions": [
            "Constant default intensity and interest rate (continuous). A default falls in the middle of a period, and the premium up to it is paid."
        ],
    }


def structural_default(equity_value, equity_volatility_percent, debt, years, risk_free_percent, asset_growth_percent=None):
    """Merton's model: equity as a call option on the assets."""
    t, r, sigma_e = float(years), float(risk_free_percent) / 100, float(equity_volatility_percent) / 100
    e, d = float(equity_value), float(debt)

    def parts(v, s):
        d1 = (log(v / d) + (r + s * s / 2) * t) / (s * sqrt(t))
        return d1, d1 - s * sqrt(t)

    def assets(s):
        """The asset value for which the option is worth the equity."""
        low, high = e, e + d * exp(-r * t) + e
        for _ in range(100):
            v = (low + high) / 2
            d1, d2 = parts(v, s)
            low, high = (v, high) if v * NORMAL.cdf(d1) - d * exp(-r * t) * NORMAL.cdf(d2) < e else (low, v)
        return v

    # Equity volatility rises with asset volatility, so halving finds it.
    low, high = 1e-4, sigma_e
    for _ in range(100):
        s = (low + high) / 2
        v = assets(s)
        low, high = (s, high) if NORMAL.cdf(parts(v, s)[0]) * v / e * s < sigma_e else (low, s)
    d1, d2 = parts(v, s)
    if abs(NORMAL.cdf(d1) * v / e * s - sigma_e) > 1e-6 * sigma_e:
        raise Stop("no_solution", "No asset value and volatility fit these figures.")
    drift = r if asset_growth_percent is None else float(asset_growth_percent) / 100
    distance = (log(v / d) + (drift - s * s / 2) * t) / (s * sqrt(t))
    owed = v - e
    spread = -log(owed / d) / t - r
    out = [
        ("asset_value", v),
        ("asset_volatility_percent", s * 100),
        ("distance_to_default", distance),
        ("chance_of_default_percent", NORMAL.cdf(-distance) * 100),
        ("debt_value", owed),
        ("credit_spread_points", spread * 10_000),
    ]
    return {
        "result": {k: Decimal(repr(x)) for k, x in out},
        "steps": [
            f"Asset value {v:.6f} and volatility {s * 100:.6f}% give both the equity value and its volatility",
            f"Distance to default = {distance:.6f} standard deviations",
        ],
        "assumptions": [
            "One class of debt, all due at the end. "
            + (
                "Assets grow at the risk-free rate, so this is the risk-neutral chance."
                if asset_growth_percent is None
                else "Assets grow at the rate given."
            )
        ],
    }


def counterparty_risk(periods, recovery_percent, own_recovery_percent=None):
    loss = 1 - recovery_percent / HUNDRED
    cva = loss * _sum(p["expected_exposure"] * p["default_percent"] / HUNDRED * p.get("discount_factor", ONE) for p in periods)
    out, steps = (
        {"credit_adjustment": cva},
        [f"Loss if the other side fails = {loss * HUNDRED}% x sum of exposure x chance x discount factor = {cva}"],
    )
    if _sum(p["default_percent"] for p in periods) > HUNDRED:
        raise invalid("The chances of default add up to more than 100%.")
    if any("expected_owed" in p for p in periods):
        if own_recovery_percent is None or any(k not in p for p in periods for k in ("expected_owed", "own_default_percent")):
            raise need(
                "The own-credit side needs expected_owed and own_default_percent in every period, and own_recovery_percent.",
                "own_recovery_percent",
            )
        dva = (1 - own_recovery_percent / HUNDRED) * _sum(
            p["expected_owed"] * p["own_default_percent"] / HUNDRED * p.get("discount_factor", ONE) for p in periods
        )
        out |= {"own_credit_adjustment": dva, "net_adjustment": cva - dva}
        steps.append(f"Own credit = {dva}, net {cva - dva}")
    return {
        "result": out,
        "steps": steps,
        "assumptions": ["Exposure and default are independent. The chances are those of failing within each period, seen from today."],
    }
