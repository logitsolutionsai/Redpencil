"""Algebra, finance maths, statistics and probability (PRC-2)."""

import math
from collections import Counter
from decimal import ROUND_CEILING, Decimal
from fractions import Fraction
from itertools import combinations
from statistics import NormalDist

from redpencil.engine import Stop, check_equal, invalid, money, need

ZERO, ONE, HUNDRED = Decimal(0), Decimal(1), Decimal(100)


def no_solution(message):
    return Stop("no_solution", message)


def _dec(x):
    if isinstance(x, Fraction):
        return Decimal(x.numerator) / Decimal(x.denominator)
    return Decimal(repr(x))


def _exactly_one_missing(**facts):
    missing = [k for k, v in facts.items() if v is None]
    if len(missing) != 1:
        raise need(f"Give all but one of: {', '.join(facts)}. The missing one is worked out.", *(missing or facts))
    return missing[0]


# --- Algebra -----------------------------------------------------------------------------------


def linear_system(equations):
    (a, b, c), (d, e, f) = [(q["x"], q["y"], q["equals"]) for q in equations]
    if (a, b) == (0, 0) or (d, e) == (0, 0):
        raise invalid("An equation has no x or y in it.")
    det = a * e - d * b
    if det == 0:
        same = a * f == d * c and b * f == e * c
        raise no_solution(
            "The equations are the same line, so there are endless solutions."
            if same
            else "The lines are parallel, so there is no solution."
        )
    x, y = (c * e - f * b) / det, (a * f - d * c) / det
    return {"result": {"x": x, "y": y}, "steps": [f"Determinant = {a}x{e} - {d}x{b} = {det}", f"x = {x}, y = {y}"]}


def line_through_points(x1, y1, x2, y2):
    if (x1, y1) == (x2, y2):
        raise invalid("The two points are the same.")
    if x1 == x2:
        return {
            "result": {"vertical": True, "slope": None, "y_intercept": None, "x_intercept": x1},
            "steps": [f"Both points have x = {x1}, so the line is vertical."],
        }
    slope = (y2 - y1) / (x2 - x1)
    intercept = y1 - slope * x1
    return {
        "result": {"vertical": False, "slope": slope, "y_intercept": intercept, "x_intercept": -intercept / slope if slope else None},
        "steps": [f"Slope = ({y2} - {y1}) / ({x2} - {x1}) = {slope}", f"y = {intercept} + {slope}x"],
    }


def quadratic(a, b, c):
    if a == 0:
        raise invalid("a is zero, so this is a linear equation.")
    disc = b * b - 4 * a * c
    roots = sorted({(-b - disc.sqrt()) / (2 * a), (-b + disc.sqrt()) / (2 * a)}) if disc >= 0 else []
    turning_x = -b / (2 * a)
    return {
        "result": {
            "real_roots": roots,
            "discriminant": disc,
            "turning_point": {"x": turning_x, "y": c - b * b / (4 * a), "type": "minimum" if a > 0 else "maximum"},
        },
        "steps": [
            f"Discriminant = {b}^2 - 4 x {a} x {c} = {disc}",
            "Real roots: " + (", ".join(map(str, roots)) or "none, as the discriminant is negative"),
        ],
    }


def breakeven(price, variable_cost, fixed_costs, target_profit=None, units=None):
    contribution = price - variable_cost
    if contribution <= 0:
        raise no_solution(f"Contribution per unit is {contribution}, so sales can never cover fixed costs.")
    even = fixed_costs / contribution
    result = {
        "contribution_per_unit": contribution,
        "contribution_ratio_percent": contribution / price * 100,
        "breakeven_units": even,
        "breakeven_whole_units": even.to_integral_value(ROUND_CEILING),
        "breakeven_revenue": money(even * price),
    }
    steps = [f"Contribution = {price} - {variable_cost} = {contribution}", f"Break-even = {fixed_costs} / {contribution} = {even} units"]
    if target_profit is not None:
        result["units_for_target_profit"] = (fixed_costs + target_profit) / contribution
        steps.append(f"Target = ({fixed_costs} + {target_profit}) / {contribution} = {result['units_for_target_profit']}")
    if units is not None:
        result["profit"] = money(units * contribution - fixed_costs)
        result["margin_of_safety_units"] = units - even
        result["margin_of_safety_percent"] = (units - even) / units * 100 if units else None
        steps.append(f"Profit at {units} units = {result['profit']}")
    return {
        "result": result,
        "steps": steps,
        "assumptions": ["Price and variable cost per unit are constant, and everything made is sold."],
    }


def maximise_profit(demand_intercept, demand_slope, variable_cost, fixed_costs=ZERO, cost_squared=ZERO):
    """Demand P = intercept - slope x Q. Cost = fixed + variable x Q + cost_squared x Q^2."""
    curve = demand_slope + cost_squared
    if curve <= 0:
        raise no_solution("Profit has no maximum: demand slope plus the squared cost term must be above zero.")
    q = max((demand_intercept - variable_cost) / (2 * curve), ZERO)
    price = demand_intercept - demand_slope * q
    revenue, cost = price * q, fixed_costs + variable_cost * q + cost_squared * q * q
    return {
        "result": {
            "quantity": q,
            "price": price,
            "revenue": revenue,
            "total_cost": cost,
            "profit": revenue - cost,
            "marginal_revenue": demand_intercept - 2 * demand_slope * q,
            "marginal_cost": variable_cost + 2 * cost_squared * q,
        },
        "steps": [
            f"MR = {demand_intercept} - {2 * demand_slope}Q; MC = {variable_cost} + {2 * cost_squared}Q",
            f"MR = MC at Q = {q}",
            f"Price = {price}, profit = {revenue - cost}",
        ],
        "assumptions": [
            "Quantity can be a fraction. A loss at this output is still the smallest loss, given that fixed costs must be paid."
        ],
    }


def marginal_table(rows):
    if any(b["quantity"] <= a["quantity"] for a, b in zip(rows, rows[1:])):
        raise invalid("List the rows in rising order of quantity.")
    out = []
    for i, r in enumerate(rows):
        row = {**r, "profit": r["total_revenue"] - r["total_cost"]}
        if i:
            p = rows[i - 1]
            step = r["quantity"] - p["quantity"]
            row["marginal_revenue"] = (r["total_revenue"] - p["total_revenue"]) / step
            row["marginal_cost"] = (r["total_cost"] - p["total_cost"]) / step
        out.append(row)
    best = max(r["profit"] for r in out)
    return {
        "result": {"rows": out, "best_quantities": [r["quantity"] for r in out if r["profit"] == best], "maximum_profit": best},
        "steps": [f"Q {r['quantity']}: profit {r['profit']}" for r in out],
        "assumptions": ["Only the quantities listed are compared."],
    }


def arithmetic_sequence(first, difference, terms):
    last = first + (terms - 1) * difference
    total = terms * (first + last) / 2
    return {
        "result": {"nth_term": last, "sum": total},
        "steps": [f"Term {terms} = {first} + {terms - 1} x {difference} = {last}", f"Sum = {terms} / 2 x ({first} + {last}) = {total}"],
    }


def geometric_sequence(first, ratio, terms=None):
    result, steps = {}, []
    if terms is not None:
        result["nth_term"] = first if terms == 1 else first * ratio ** (terms - 1)
        result["sum"] = first * terms if ratio == 1 else first * (1 - ratio**terms) / (1 - ratio)
        steps += [f"Term {terms} = {first} x {ratio}^{terms - 1} = {result['nth_term']}", f"Sum = {result['sum']}"]
    result["sum_to_infinity"] = first / (1 - ratio) if abs(ratio) < 1 else None
    steps.append(
        f"Sum to infinity = {result['sum_to_infinity']}"
        if abs(ratio) < 1
        else "There is no sum to infinity, as the ratio is not between -1 and 1."
    )
    return {"result": result, "steps": steps}


def linear_programme(objective, goal, constraints):
    frac = Fraction
    cx, cy = frac(objective["x"]), frac(objective["y"])
    sign = 1 if goal == "maximise" else -1
    rows = [
        (frac(c["x"]), frac(c["y"]), c["sense"], frac(c["limit"]), c.get("name", f"Constraint {i}")) for i, c in enumerate(constraints, 1)
    ]
    if any(a == b == 0 for a, b, *_ in rows):
        raise invalid("A constraint has no x or y in it.")
    full = rows + [(frac(1), frac(0), ">=", frac(0), "x >= 0"), (frac(0), frac(1), ">=", frac(0), "y >= 0")]
    holds = {"<=": lambda l, r: l <= r, ">=": lambda l, r: l >= r, "=": lambda l, r: l == r}
    feasible = lambda x, y: all(holds[s](a * x + b * y, lim) for a, b, s, lim, _ in full)  # noqa: E731
    corners = set()
    for (a, b, _, c, _), (d, e, _, f, _) in combinations(full, 2):
        det = a * e - d * b
        if det:
            x, y = (c * e - f * b) / det, (a * f - d * c) / det
            if feasible(x, y):
                corners.add((x, y))
    if not corners:
        raise no_solution("No point satisfies every constraint, so there is no feasible solution.")
    value = lambda p: cx * p[0] + cy * p[1]  # noqa: E731
    # Directions the region runs off to for ever; the objective must not keep improving along one.
    rays = [r for a, b, *_ in full for r in ((b, -a), (-b, a)) if all(holds[s](a2 * r[0] + b2 * r[1], 0) for a2, b2, s, _, _ in full)]
    if any(sign * value(r) > 0 for r in rays):
        raise no_solution("The feasible region is open and the objective improves without limit (unbounded).")
    best = max(sign * value(p) for p in corners) * sign
    winners = sorted(p for p in corners if value(p) == best)
    point = lambda p: {"x": _dec(p[0]), "y": _dec(p[1]), "objective": _dec(value(p))}  # noqa: E731
    x, y = winners[0]
    return {
        "result": {
            "x": _dec(x),
            "y": _dec(y),
            "objective": _dec(best),
            "multiple_solutions": len(winners) > 1 or any(value(r) == 0 for r in rays),
            "optimal_corners": [point(p) for p in winners],
            "corner_points": [point(p) for p in sorted(corners)],
            "constraints": [
                {
                    "name": n,
                    "used": _dec(a * x + b * y),
                    "limit": _dec(c),
                    "slack": _dec(abs(c - a * x - b * y)),
                    "binding": a * x + b * y == c,
                    "x_intercept": _dec(c / a) if a else None,
                    "y_intercept": _dec(c / b) if b else None,
                }
                for a, b, _, c, n in rows
            ],
        },
        "steps": [f"Corner ({_dec(p[0])}, {_dec(p[1])}): objective {_dec(value(p))}" for p in sorted(corners)],
        "assumptions": [
            "x and y cannot be negative.",
            "Fractions are allowed. If only whole units make sense, "
            "check the whole-number points near the answer: rounding can break a constraint.",
        ],
    }


# --- Interest and time value of money ----------------------------------------------------------


def simple_interest(principal=None, rate_percent=None, years=None, amount=None):
    gap = _exactly_one_missing(principal=principal, rate_percent=rate_percent, years=years, amount=amount)
    if gap == "amount":
        amount = principal * (1 + rate_percent / 100 * years)
    elif gap == "principal":
        principal = amount / (1 + rate_percent / 100 * years)
    else:
        if amount < principal:
            raise no_solution("The final amount is below the principal, so interest would be negative.")
        growth = (amount / principal - 1) * 100
        if gap == "years":
            years = growth / rate_percent
        else:
            rate_percent = growth / years
    return {
        "result": {"principal": principal, "rate_percent": rate_percent, "years": years, "amount": amount, "interest": amount - principal},
        "steps": [f"{principal} x (1 + {rate_percent}% x {years}) = {amount}"],
        "assumptions": ["Interest is earned on the original principal only."],
    }


def single_sum(present_value=None, future_value=None, rate_percent=None, years=None, compounding_per_year=ONE):
    gap = _exactly_one_missing(present_value=present_value, future_value=future_value, rate_percent=rate_percent, years=years)
    m = compounding_per_year
    if gap in ("years", "rate_percent") and future_value < present_value:
        raise no_solution("The future value is below the present value, so the rate or time would be negative.")
    if gap == "future_value":
        future_value = present_value * (1 + rate_percent / 100 / m) ** (years * m)
    elif gap == "present_value":
        present_value = future_value / (1 + rate_percent / 100 / m) ** (years * m)
    elif gap == "years":
        years = (future_value / present_value).ln() / (1 + rate_percent / 100 / m).ln() / m
    else:
        rate_percent = ((future_value / present_value) ** (1 / (years * m)) - 1) * m * 100
    return {
        "result": {
            "present_value": present_value,
            "future_value": future_value,
            "rate_percent": rate_percent,
            "years": years,
            "interest": future_value - present_value,
            "effective_rate_percent": ((1 + rate_percent / 100 / m) ** m - 1) * 100,
        },
        "steps": [f"{present_value} x (1 + {rate_percent}% / {m})^({years} x {m}) = {future_value}"],
        "assumptions": [f"The rate is a nominal yearly rate, compounded {m} time(s) a year."],
    }


def effective_rate(nominal_rate_percent, compounding_per_year):
    rate = ((1 + nominal_rate_percent / 100 / compounding_per_year) ** compounding_per_year - 1) * 100
    return {
        "result": {"effective_rate_percent": rate},
        "steps": [f"(1 + {nominal_rate_percent}% / {compounding_per_year})^{compounding_per_year} - 1 = {rate}%"],
    }


def annuity(rate_percent_per_period, periods, timing, payment=None, present_value=None, future_value=None, deferred_periods=ZERO):
    if sum(v is not None for v in (payment, present_value, future_value)) != 1:
        raise need("Give exactly one of payment, present_value or future_value.", "payment, present_value or future_value")
    i, n = rate_percent_per_period / 100, periods
    due = 1 + i if timing == "start" else ONE
    fv_factor = ((1 + i) ** n - 1) / i * due if i else n
    pv_factor = (1 - (1 + i) ** -n) / i * due / (1 + i) ** deferred_periods if i else n
    if payment is None:
        payment = present_value / pv_factor if present_value is not None else future_value / fv_factor
    return {
        "result": {
            "payment": money(payment),
            "present_value": money(payment * pv_factor),
            "future_value": money(payment * fv_factor),
            "present_value_factor": pv_factor,
            "future_value_factor": fv_factor,
            "total_paid": money(payment * n),
        },
        "steps": [f"Present value factor = {pv_factor}", f"Future value factor = {fv_factor}", f"Payment = {money(payment)}"],
        "assumptions": [
            f"Payments fall at the {timing} of each period, and the rate is per payment period.",
            "The future value is measured at the end of the last payment period.",
        ],
    }


def perpetuity(payment, rate_percent, timing, growth_percent=ZERO):
    if rate_percent <= growth_percent:
        raise no_solution("The discount rate must be above the growth rate, or the value has no limit.")
    gap, growth = (rate_percent - growth_percent) / 100, 1 + growth_percent / 100
    value = payment / gap if timing == "end" else payment + payment * growth / gap
    return {
        "result": {"present_value": money(value)},
        "steps": [
            f"{payment} / ({rate_percent}% - {growth_percent}%) = {money(payment / gap)}"
            if timing == "end"
            else f"{payment} now + {payment} x {growth} / ({rate_percent}% - {growth_percent}%) = {money(value)}"
        ],
        "assumptions": ["'payment' is the first payment: one period from now for 'end', today for 'start'."],
    }


def loan_schedule(principal, rate_percent_per_period, periods):
    payment = annuity(rate_percent_per_period, periods, "end", present_value=principal)["result"]["payment"]
    balance, rows = money(principal), []
    for k in range(1, int(periods) + 1):
        interest = money(balance * rate_percent_per_period / 100)
        paid = balance + interest if k == periods else payment
        balance += interest - paid
        rows.append({"period": k, "payment": paid, "interest": interest, "principal": paid - interest, "balance": balance})
    return {
        "result": {"payment": payment, "total_interest": sum(r["interest"] for r in rows), "schedule": rows},
        "steps": [f"Level payment = {payment}"],
        "assumptions": ["Payments are at the end of each period. The last one absorbs rounding."],
        "checks": [check_equal("Principal repaid equals the loan", sum(r["principal"] for r in rows), money(principal))],
    }


# --- Investment appraisal ----------------------------------------------------------------------


def npv(rate_percent, cash_flows):
    rows = [{"time": t, "cash_flow": c, "factor": (1 + rate_percent / 100) ** -t} for t, c in enumerate(cash_flows)]
    for r in rows:
        r["present_value"] = money(r["cash_flow"] * r["factor"])
    total = money(sum(r["cash_flow"] * r["factor"] for r in rows))
    later = sum((r["cash_flow"] * r["factor"] for r in rows[1:]), ZERO)
    return {
        "result": {"npv": total, "profitability_index": later / -cash_flows[0] if cash_flows[0] < 0 else None, "table": rows},
        "steps": [f"Time {r['time']}: {r['cash_flow']} -> {r['present_value']}" for r in rows]
        + [f"NPV = {total}: " + ("accept" if total > 0 else "reject" if total < 0 else "break even")],
        "assumptions": [
            "The first cash flow is today (time 0) and the others are one period apart.",
            "Leave out finance costs, depreciation and money already spent.",
        ],
    }


def payback(cash_flows, rate_percent=None):
    if cash_flows[0] >= 0:
        raise invalid("The first cash flow must be the investment, as a negative number.")

    def recover(flows):
        total, found = flows[0], None
        for t, c in enumerate(flows[1:], 1):
            if found is None and total + c >= 0:
                found = t - 1 + -total / c
            total += c
        return found

    simple = recover(cash_flows)
    result = {"payback_periods": simple, "recovered": simple is not None}
    if rate_percent is not None:
        result["discounted_payback_periods"] = recover([c * (1 + rate_percent / 100) ** -t for t, c in enumerate(cash_flows)])
    notes = ["Cash arrives evenly during each period.", "Payback ignores everything that happens after recovery."]
    if any(c < 0 for c in cash_flows[1:]):
        notes.append("There are later outflows, so the project may go back into deficit after payback.")
    return {
        "result": result,
        "assumptions": notes,
        "steps": [f"Payback = {simple} periods" if simple is not None else "The investment is never recovered."],
    }


def _sign_changes(values):
    signs = [v > 0 for v in values if v]
    return sum(a != b for a, b in zip(signs, signs[1:]))


def _poly(coeffs, x):
    total = 0
    for c in reversed(coeffs):
        total = total * x + c
    return total


def _all_positive_roots(coeffs):
    """Every distinct positive root of a polynomial (lowest power first), found with Sturm's theorem."""

    def tidy(p):
        while p and p[-1] == 0:
            p.pop()
        scale = max((abs(c) for c in p), default=1)
        return [c / scale for c in p]

    def remainder(a, b):
        a = a[:]
        while len(a) >= len(b):
            k = a[-1] / b[-1]
            for j in range(len(b)):
                a[len(a) - len(b) + j] -= k * b[j]
            a.pop()
        return a

    chain = [tidy([Fraction(c) for c in coeffs])]
    chain.append(tidy([k * c for k, c in enumerate(chain[0])][1:]))
    while len(chain[-1]) > 1:
        rest = tidy([-c for c in remainder(chain[-2], chain[-1])])
        if not rest:
            break
        chain.append(rest)
    variations = lambda x: _sign_changes([_poly(p, x) for p in chain])  # noqa: E731
    lead = abs(chain[0][-1])
    pending = [(Fraction(0), Fraction(math.ceil(1 + max(abs(c) for c in chain[0]) / lead)))]
    roots = []
    while pending:
        low, high = pending.pop()
        at_low, at_high = variations(low), variations(high)
        if at_low == at_high:
            continue
        if high - low < Fraction(1, 10**14) * max(high, Fraction(1, 10**6)):
            roots.append((low + high) / 2)
            continue
        middle = (low + high) / 2
        pending += [(low, middle), (middle, high)]
    return sorted(roots)


def irr(cash_flows, low_rate_percent=None, high_rate_percent=None):
    flows = list(cash_flows)
    while flows and flows[0] == 0:
        flows.pop(0)
    while flows and flows[-1] == 0:
        flows.pop()
    changes = _sign_changes(flows)
    if changes == 0:
        raise no_solution("The cash flows never change sign, so there is no internal rate of return.")
    if changes == 1:
        low, high = ZERO, ONE
        start = flows[0] > 0
        while (_poly(flows, high) > 0) == start:
            low, high = high, high * 2
        for _ in range(90):
            middle = (low + high) / 2
            low, high = (middle, high) if (_poly(flows, middle) > 0) == start else (low, middle)
        rates = [(1 / ((low + high) / 2) - 1) * 100]
    else:
        if len(flows) > 40:
            raise Stop("not_covered", "Cash flows that change sign more than once are supported up to 40 periods.")
        rates = sorted((1 / _dec(x) - 1) * 100 for x in _all_positive_roots(flows))
        if not rates:
            raise no_solution("No discount rate makes the NPV zero.")
    result = {"irr_percent": rates[0] if len(rates) == 1 else None, "all_rates_percent": rates}
    steps = ["NPV is zero at " + ", ".join(f"{r.quantize(Decimal('0.0001'))}%" for r in rates)]
    notes = []
    if len(rates) > 1:
        notes.append("There is more than one IRR, so none of them is a safe guide. Decide with NPV.")
    elif changes > 1:
        notes.append("The cash flows change sign more than once. Check the decision with NPV.")
    if (low_rate_percent is None) != (high_rate_percent is None):
        raise need("Interpolation needs both rates.", "low_rate_percent", "high_rate_percent")
    if low_rate_percent is not None:
        a, b = (sum(c * (1 + r / 100) ** -t for t, c in enumerate(cash_flows)) for r in (low_rate_percent, high_rate_percent))
        if a == b:
            raise invalid("The two rates give the same NPV, so interpolation is not possible.")
        result["interpolated_irr_percent"] = low_rate_percent + a / (a - b) * (high_rate_percent - low_rate_percent)
        steps.append(
            f"Interpolated: {low_rate_percent} + {money(a)} / ({money(a)} - {money(b)}) x "
            f"{high_rate_percent - low_rate_percent} = {result['interpolated_irr_percent']}"
        )
    return {"result": result, "steps": steps, "assumptions": notes}


# --- Statistics --------------------------------------------------------------------------------


def frequency_table(data, class_width, start=None):
    low = min(data)
    if start is None:
        start = (low // class_width) * class_width
        if start > low:
            start -= class_width
    if start > low:
        raise invalid("start is above the smallest value.")
    count = int((max(data) - start) // class_width) + 1
    if count > 200:
        raise invalid("That gives more than 200 classes. Use a wider class.")
    rows, running = [], 0
    for k in range(count):
        a, b = start + k * class_width, start + (k + 1) * class_width
        f = sum(a <= x < b for x in data)
        running += f
        rows.append(
            {
                "lower": a,
                "upper": b,
                "midpoint": (a + b) / 2,
                "frequency": f,
                "cumulative": running,
                "relative_percent": Decimal(f) / len(data) * 100,
            }
        )
    return {
        "result": {"classes": rows, "count": len(data)},
        "steps": [f"{len(rows)} classes of width {class_width}"],
        "assumptions": ["Each class includes its lower limit but not its upper limit."],
        "checks": [check_equal("Frequencies add up to the count", running, len(data))],
    }


def stem_and_leaf(data, leaf_unit=ONE):
    stems = {}
    for x in sorted(data):
        whole = int(x / leaf_unit)
        stems.setdefault(whole // 10, []).append(whole % 10)
    if max(stems) - min(stems) > 1000:
        raise invalid("The values lie too far apart for a stem and leaf plot. Use a larger leaf_unit.")
    return {
        "result": {"rows": [{"stem": s, "leaves": stems.get(s, [])} for s in range(min(stems), max(stems) + 1)], "leaf_unit": leaf_unit},
        "assumptions": ["Digits smaller than the leaf unit are dropped, not rounded."],
    }


def _quantile(ordered, q, method):
    n = len(ordered)
    position = q * (n + 1) if method == "exclusive" else 1 + q * (n - 1)
    position = min(max(position, ONE), Decimal(n))
    k = int(position)
    above = ordered[min(k, n - 1)]
    return ordered[k - 1] + (position - k) * (above - ordered[k - 1])


def describe(data, quartile_method=None):
    xs, n = sorted(data), len(data)
    mean = sum(xs) / n
    squares = sum((x - mean) ** 2 for x in xs)
    sd = (squares / n).sqrt()
    median = (xs[(n - 1) // 2] + xs[n // 2]) / 2
    counts = Counter(xs)
    top = max(counts.values())
    method = quartile_method or "exclusive"
    q1, q3 = _quantile(xs, Decimal("0.25"), method), _quantile(xs, Decimal("0.75"), method)
    positive = xs[0] > 0
    result = {
        "count": n,
        "sum": sum(xs),
        "mean": mean,
        "median": median,
        "modes": [x for x, c in counts.items() if c == top] if top > 1 else [],
        "geometric_mean": (sum(x.ln() for x in xs) / n).exp() if positive else None,
        "harmonic_mean": n / sum(1 / x for x in xs) if positive else None,
        "minimum": xs[0],
        "lower_quartile": q1,
        "upper_quartile": q3,
        "maximum": xs[-1],
        "range": xs[-1] - xs[0],
        "interquartile_range": q3 - q1,
        "quartile_deviation": (q3 - q1) / 2,
        "mean_absolute_deviation": sum(abs(x - mean) for x in xs) / n,
        "population_variance": squares / n,
        "population_sd": sd,
        "sample_variance": squares / (n - 1) if n > 1 else None,
        "sample_sd": (squares / (n - 1)).sqrt() if n > 1 else None,
        "coefficient_of_variation_percent": sd / abs(mean) * 100 if mean else None,
        "pearson_skewness": 3 * (mean - median) / sd if sd else None,
    }
    notes = [
        "Use the population figures if the data is the whole group, and the sample figures if it is a sample.",
        "The coefficient of variation and skewness use the population standard deviation.",
    ]
    if quartile_method is None:
        notes.append("Quartiles are at position (n + 1) x 1/4 and 3/4. Other methods can give slightly different values.")
    if not positive:
        notes.append("Geometric and harmonic means need all values above zero.")
    return {"result": result, "steps": [f"Mean = {sum(xs)} / {n} = {mean}", f"Sum of squared deviations = {squares}"], "assumptions": notes}


def describe_grouped(classes):
    rows = sorted(classes, key=lambda c: c["lower"])
    if any(c["upper"] <= c["lower"] for c in rows):
        raise invalid("Each class needs an upper limit above its lower limit.")
    gaps = {b["lower"] - a["upper"] for a, b in zip(rows, rows[1:])}
    if len(gaps) > 1 or any(g < 0 for g in gaps):
        raise invalid("The classes overlap or have uneven gaps.")
    half = (gaps.pop() if gaps else ZERO) / 2
    bounds = [(c["lower"] - half, c["upper"] + half, c["frequency"]) for c in rows]
    n = sum(f for *_, f in bounds)
    if n == 0:
        raise invalid("All the frequencies are zero.")
    mean = sum((a + b) / 2 * f for a, b, f in bounds) / n
    variance = sum(((a + b) / 2 - mean) ** 2 * f for a, b, f in bounds) / n

    def at(position):
        running = ZERO
        for a, b, f in bounds:
            if f and running + f >= position:
                return a + (position - running) / f * (b - a)
            running += f

    density = [f / (b - a) for a, b, f in bounds]
    k = density.index(max(density))
    mode = None
    if density.count(density[k]) == 1:
        before = density[k] - (density[k - 1] if k else ZERO)
        after = density[k] - (density[k + 1] if k + 1 < len(density) else ZERO)
        mode = bounds[k][0] + before / (before + after) * (bounds[k][1] - bounds[k][0])
    median, sd = at(n / 2), variance.sqrt()
    notes = ["Values are taken as spread evenly in each class, so these are estimates.", "Variance is for a population (divided by n)."]
    if half:
        notes.append(f"Class limits were widened by {half} on each side to close the gaps.")
    if mode is None:
        notes.append("Two or more classes tie for the highest frequency, so there is no single mode.")
    return {
        "result": {
            "count": n,
            "mean": mean,
            "median": median,
            "mode": mode,
            "lower_quartile": at(n / 4),
            "upper_quartile": at(3 * n / 4),
            "variance": variance,
            "standard_deviation": sd,
            "coefficient_of_variation_percent": sd / abs(mean) * 100 if mean else None,
            "pearson_skewness": 3 * (mean - median) / sd if sd else None,
        },
        "steps": [f"Mean = sum of midpoint x frequency / {n} = {mean}", f"Median is at position {n / 2}"],
        "assumptions": notes,
    }


def weighted_mean(items):
    weights = sum(i["weight"] for i in items)
    if not weights:
        raise invalid("The weights add up to zero.")
    total = sum(i["value"] * i["weight"] for i in items)
    return {"result": {"weighted_mean": total / weights}, "steps": [f"{total} / {weights} = {total / weights}"]}


def price_quantity_index(items):
    p0, p1 = [i["base_price"] for i in items], [i["current_price"] for i in items]
    q0, q1 = ([i.get(k) for i in items] for k in ("base_quantity", "current_quantity"))
    dot = lambda a, b: sum(x * y for x, y in zip(a, b))  # noqa: E731
    result = {
        "simple_aggregate_price": sum(p1) / sum(p0) * 100,
        "average_of_price_relatives": sum(b / a for a, b in zip(p0, p1)) / len(items) * 100,
    }
    has0, has1 = None not in q0, None not in q1
    if has0:
        result["laspeyres_price"] = dot(p1, q0) / dot(p0, q0) * 100
    if has1:
        result["paasche_price"] = dot(p1, q1) / dot(p0, q1) * 100
    if has0 and has1:
        result["fisher_price"] = (result["laspeyres_price"] * result["paasche_price"]).sqrt()
        result["laspeyres_quantity"] = dot(p0, q1) / dot(p0, q0) * 100
        result["paasche_quantity"] = dot(p1, q1) / dot(p1, q0) * 100
        result["fisher_quantity"] = (result["laspeyres_quantity"] * result["paasche_quantity"]).sqrt()
        result["value_index"] = dot(p1, q1) / dot(p0, q0) * 100
    notes = ["Laspeyres weights by base-year amounts and Paasche by current-year amounts."]
    if not (has0 and has1):
        notes.append("Some quantities are missing, so not every weighted index could be worked out.")
    return {"result": result, "steps": [f"{k} = {v.quantize(Decimal('0.0001'))}" for k, v in result.items()], "assumptions": notes}


def index_series(values, base_position=ONE):
    if base_position > len(values):
        raise invalid("base_position is past the end of the list.")
    base = values[int(base_position) - 1]
    rows = [
        {
            "position": k,
            "value": v,
            "index": v / base * 100,
            "chain_index": v / values[k - 2] * 100 if k > 1 else None,
            "change_percent": (v / values[k - 2] - 1) * 100 if k > 1 else None,
        }
        for k, v in enumerate(values, 1)
    ]
    return {
        "result": {"rows": rows},
        "steps": [f"Base value = {base} = 100"],
        "assumptions": ["Pass an index series with a new base_position to rebase it."],
    }


def real_values(periods, base_index=HUNDRED):
    rows = []
    for k, p in enumerate(periods):
        row = {**p, "real_value": p["nominal"] * base_index / p["price_index"], "purchasing_power": base_index / p["price_index"]}
        if k:
            before = rows[-1]
            row["inflation_percent"] = (p["price_index"] / before["price_index"] - 1) * 100
            row["nominal_change_percent"] = (p["nominal"] / before["nominal"] - 1) * 100 if before["nominal"] else None
            row["real_change_percent"] = (row["real_value"] / before["real_value"] - 1) * 100 if before["real_value"] else None
        rows.append(row)
    return {
        "result": {"rows": rows},
        "steps": [f"{r['nominal']} x {base_index} / {r['price_index']} = {r['real_value']}" for r in rows],
        "assumptions": [f"Real values are in the prices of the period whose index is {base_index}."],
    }


def _sums(points):
    n = len(points)
    mx, my = sum(p["x"] for p in points) / n, sum(p["y"] for p in points) / n
    sxx = sum((p["x"] - mx) ** 2 for p in points)
    syy = sum((p["y"] - my) ** 2 for p in points)
    sxy = sum((p["x"] - mx) * (p["y"] - my) for p in points)
    return mx, my, sxx, syy, sxy


def regression(points, predict_x=()):
    mx, my, sxx, syy, sxy = _sums(points)
    if sxx == 0:
        raise no_solution("Every x is the same, so no line can be fitted.")
    slope = sxy / sxx
    intercept = my - slope * mx
    r = sxy / (sxx * syy).sqrt() if syy else None
    low, high = min(p["x"] for p in points), max(p["x"] for p in points)
    return {
        "result": {
            "slope": slope,
            "intercept": intercept,
            "correlation": r,
            "r_squared": sxy**2 / (sxx * syy) if syy else None,
            "predictions": [{"x": x, "y": intercept + slope * x, "outside_data": not low <= x <= high} for x in predict_x],
        },
        "steps": [f"b = {sxy} / {sxx} = {slope}", f"a = {my} - {slope} x {mx} = {intercept}"],
        "assumptions": [
            "Correlation does not prove that x causes y.",
            "Predictions marked outside_data go beyond the range observed and are less reliable.",
        ],
    }


def rank_correlation(points):
    def ranks(values):
        order = sorted(values, reverse=True)
        return [order.index(v) + 1 + Decimal(order.count(v) - 1) / 2 for v in values]

    rx, ry = ranks([p["x"] for p in points]), ranks([p["y"] for p in points])
    n, d2 = len(points), sum((a - b) ** 2 for a, b in zip(rx, ry))
    _, _, sxx, syy, sxy = _sums([{"x": a, "y": b} for a, b in zip(rx, ry)])
    if not sxx or not syy:
        raise no_solution("All the values on one side are tied, so ranks cannot be compared.")
    ties = len(set(rx)) < n or len(set(ry)) < n
    notes = ["Rank 1 is the highest value. Tied values share the average rank."]
    if ties:
        notes.append("With ties, rank_correlation includes the correction. simple_formula is 1 - 6 x sum of d^2 / n(n^2 - 1).")
    return {
        "result": {
            "rank_correlation": sxy / (sxx * syy).sqrt(),
            "simple_formula": 1 - 6 * d2 / (n * (n * n - 1)),
            "sum_of_squared_differences": d2,
            "ranks": [{"x_rank": a, "y_rank": b} for a, b in zip(rx, ry)],
        },
        "steps": [f"Sum of d^2 = {d2}, n = {n}"],
        "assumptions": notes,
    }


# --- Counting and probability ------------------------------------------------------------------


def counting(kind, n=None, r=None, choices=None, groups=None):
    wants = {"multiplication": ("choices",), "identical_items": ("groups",), "factorial": ("n",), "circular": ("n",)}
    given = {"n": n, "r": r, "choices": choices, "groups": groups}
    missing = [k for k in wants.get(kind, ("n", "r")) if given[k] is None]
    if missing:
        raise need(f"{kind} needs {', '.join(missing)}.", *missing)
    n, r = int(n) if n is not None else None, int(r) if r is not None else None
    if kind in ("permutation", "combination") and r > n:
        raise invalid("You cannot choose more items than there are without repeating them.")
    if kind == "identical_items":
        sizes = [int(g) for g in groups]
        if sum(sizes) > 170:
            raise invalid("This supports up to 170 items.")
        ways = math.factorial(sum(sizes))
        for g in sizes:
            ways //= math.factorial(g)
    else:
        ways = {
            "multiplication": lambda: math.prod(int(c) for c in choices),
            "factorial": lambda: math.factorial(n),
            "circular": lambda: math.factorial(max(n - 1, 0)),
            "permutation": lambda: math.perm(n, r),
            "combination": lambda: math.comb(n, r),
            "permutation_with_repetition": lambda: n**r,
            "combination_with_repetition": lambda: math.comb(n + r - 1, r) if n else int(r == 0),
        }[kind]()
    return {"result": {"ways": ways}, "steps": [f"{kind.replace('_', ' ')}: {ways}"]}


def combine_probabilities(p_a, p_b, relation=None, p_both=None, p_b_given_a=None):
    if sum(v is not None for v in (relation, p_both, p_b_given_a)) != 1:
        raise need(
            "Give exactly one of: relation (independent or mutually_exclusive), p_both, or p_b_given_a.", "relation, p_both or p_b_given_a"
        )
    if relation:
        both = p_a * p_b if relation == "independent" else ZERO
    else:
        both = p_both if p_both is not None else p_a * p_b_given_a
    if not max(ZERO, p_a + p_b - 1) <= both <= min(p_a, p_b):
        raise invalid(f"These probabilities contradict each other: P(A and B) would be {both}.")
    return {
        "result": {
            "both": both,
            "either": p_a + p_b - both,
            "neither": 1 - p_a - p_b + both,
            "only_a": p_a - both,
            "only_b": p_b - both,
            "exactly_one": p_a + p_b - 2 * both,
            "a_given_b": both / p_b if p_b else None,
            "b_given_a": both / p_a if p_a else None,
            "not_a": 1 - p_a,
            "not_b": 1 - p_b,
            "independent": both == p_a * p_b,
        },
        "steps": [f"P(A and B) = {both}", f"P(A or B) = {p_a} + {p_b} - {both} = {p_a + p_b - both}"],
    }


def _sums_to_one(values, label):
    total = sum(values)
    if abs(total - 1) > Decimal("0.001"):
        raise invalid(f"{label} add up to {total}, not 1.")
    return [] if total == 1 else [f"{label} add up to {total} because of rounding."]


def bayes(causes):
    notes = _sums_to_one([c["prior"] for c in causes], "The prior probabilities")
    joint = [c["prior"] * c["likelihood"] for c in causes]
    total = sum(joint)
    if not total:
        raise no_solution("The event has zero probability, so nothing can be concluded from it.")
    return {
        "result": {
            "probability_of_event": total,
            "posteriors": [{"name": c["name"], "joint": j, "posterior": j / total} for c, j in zip(causes, joint)],
        },
        "steps": [f"{c['name']}: {c['prior']} x {c['likelihood']} = {j}" for c, j in zip(causes, joint)],
        "assumptions": notes,
    }


def _discrete(pmf, top, x, x_from, x_to, mean, variance):
    """top is the largest possible value, or None if there is no limit."""
    if (x is None) == (x_from is None and x_to is None):
        raise need("Give x, or a range with x_from and/or x_to.", "x or x_from/x_to")
    result = {"mean": mean, "variance": variance, "standard_deviation": variance.sqrt()}
    cumulative = lambda k: sum((pmf(j) for j in range(0, k + 1)), Fraction(0) if top is not None else ZERO)  # noqa: E731
    as_dec = lambda v: _dec(v) if isinstance(v, Fraction) else v  # noqa: E731
    if x is not None:
        x = int(x)
        here, upto = as_dec(pmf(x)), as_dec(cumulative(x))
        result.update(exactly=here, at_most=upto, less_than=upto - here, more_than=1 - upto, at_least=1 - upto + here)
        return result, [f"P(X = {x}) = {here}", f"P(X <= {x}) = {upto}"]
    low, high = int(x_from or 0), int(x_to) if x_to is not None else None
    if high is not None and low > high:
        raise invalid("x_from is above x_to.")
    upper = as_dec(cumulative(high)) if high is not None else ONE
    result["in_range"] = upper - (as_dec(cumulative(low - 1)) if low else ZERO)
    return result, [f"P({low} <= X{'' if high is None else f' <= {high}'}) = {result['in_range']}"]


def binomial(trials, success_probability, x=None, x_from=None, x_to=None):
    n, p = int(trials), Fraction(success_probability)
    pmf = lambda k: math.comb(n, k) * p**k * (1 - p) ** (n - k) if k <= n else Fraction(0)  # noqa: E731
    result, steps = _discrete(
        pmf, n, x, x_from, x_to, trials * success_probability, trials * success_probability * (1 - success_probability)
    )
    return {"result": result, "steps": steps, "assumptions": ["Trials are independent and have the same chance of success."]}


def hypergeometric(population, successes, draws, x=None, x_from=None, x_to=None):
    big, good, n = int(population), int(successes), int(draws)
    if good > big or n > big:
        raise invalid("Successes and draws cannot be more than the population.")
    pmf = lambda k: Fraction(math.comb(good, k) * math.comb(big - good, n - k), math.comb(big, n)) if k <= n else Fraction(0)  # noqa: E731
    share = successes / population
    variance = draws * share * (1 - share) * (population - draws) / (population - 1) if big > 1 else ZERO
    result, steps = _discrete(pmf, n, x, x_from, x_to, draws * share, variance)
    return {"result": result, "steps": steps, "assumptions": ["Items are drawn without being put back."]}


def poisson(mean, x=None, x_from=None, x_to=None):
    terms = [(-mean).exp()]

    def pmf(k):
        while len(terms) <= k:
            terms.append(terms[-1] * mean / len(terms))
        return terms[k]

    result, steps = _discrete(pmf, None, x, x_from, x_to, mean, mean)
    return {
        "result": result,
        "steps": steps,
        "assumptions": ["The mean is for the same length of time or space as the question. Scale it first if not."],
    }


def normal(mean, standard_deviation, x_from=None, x_to=None, probability_below=None):
    std, result, steps = NormalDist(), {}, []
    if x_from is None and x_to is None and probability_below is None:
        raise need("Give x_from, x_to or probability_below.", "x_from, x_to or probability_below")
    z = lambda x: (x - mean) / standard_deviation  # noqa: E731
    if x_from is not None or x_to is not None:
        if x_from is not None and x_to is not None and x_from > x_to:
            raise invalid("x_from is above x_to.")
        a, b = (z(x) if x is not None else None for x in (x_from, x_to))

        def area(low, high):
            if low is not None and low > 0:  # use the upper tail, where rounding loses nothing
                low, high = (-high if high is not None else None), -low
            return (std.cdf(float(high)) if high is not None else 1.0) - (std.cdf(float(low)) if low is not None else 0.0)

        near = lambda v: v.quantize(Decimal("0.01")) if v is not None else None  # noqa: E731
        result = {
            "z_from": a,
            "z_to": b,
            "probability": _dec(area(a, b)),
            "probability_from_tables": _dec(round(area(near(a), near(b)), 4)),
        }
        steps.append(f"z from {near(a)} to {near(b)}: probability {result['probability_from_tables']}")
    if probability_below is not None:
        score = _dec(std.inv_cdf(float(probability_below)))
        result.update(z_for_probability=score, value_for_probability=mean + score * standard_deviation)
        steps.append(f"Value = {mean} + {score.quantize(Decimal('0.0001'))} x {standard_deviation}")
    return {"result": result, "steps": steps, "assumptions": ["probability_from_tables rounds z to 2 decimals, as printed tables do."]}


def expected_value(options, goal="maximise"):
    rows, notes = [], []
    for o in options:
        notes += _sums_to_one([x["probability"] for x in o["outcomes"]], f"Probabilities for {o['name']}")
        mean = sum(x["value"] * x["probability"] for x in o["outcomes"])
        variance = sum((x["value"] - mean) ** 2 * x["probability"] for x in o["outcomes"])
        rows.append(
            {
                "name": o["name"],
                "expected_value": mean,
                "standard_deviation": variance.sqrt(),
                "coefficient_of_variation_percent": variance.sqrt() / abs(mean) * 100 if mean else None,
            }
        )
    pick = max if goal == "maximise" else min
    best = pick(r["expected_value"] for r in rows)
    result = {"options": rows, "best_expected_value": best, "best_options": [r["name"] for r in rows if r["expected_value"] == best]}
    states = [{x.get("state"): x for x in o["outcomes"]} for o in options]
    same = all(
        None not in s
        and len(s) == len(o["outcomes"])
        and s.keys() == states[0].keys()
        and all(s[k]["probability"] == states[0][k]["probability"] for k in s)
        for s, o in zip(states, options)
    )
    if len(options) > 1 and same:
        perfect = sum(states[0][k]["probability"] * pick(s[k]["value"] for s in states) for k in states[0])
        result["value_of_perfect_information"] = abs(perfect - best)
    notes.append("Expected value is a long-run average. It ignores attitude to risk.")
    return {"result": result, "steps": [f"{r['name']}: expected value {r['expected_value']}" for r in rows], "assumptions": notes}
