"""Valuing companies, bonds and deals, advanced project appraisal and capital structure (CFAP-4)."""

from decimal import Decimal
from fractions import Fraction
from itertools import combinations

from redpencil.engine import Stop, check_equal, invalid, money, need
from redpencil.rules import quant

ZERO, ONE, HUNDRED = Decimal(0), Decimal(1), Decimal(100)


def _sum(xs):
    return sum(xs, ZERO)


def _pv(flows, rate, first=1):
    """Present value of end-of-year amounts, the first of them in year `first`."""
    return _sum(x / (1 + rate) ** t for t, x in enumerate(flows, first))


def _annuity(rate, n):
    return (1 - (1 + rate) ** -n) / rate if rate else Decimal(n)


def _rate_above_growth(rate, growth):
    if growth >= rate:
        raise invalid("The yearly growth for ever must be below the discount rate.")


# --- Company value ---------------------------------------------------------------------------------


def free_cash_flow_value(
    forecast,
    discount_rate_percent,
    value_of="company",
    terminal_growth_percent=None,
    exit_multiple=None,
    exit_earnings=None,
    tax_rate_percent=ZERO,
    debt=ZERO,
    cash=ZERO,
    other_assets=ZERO,
    preferred_and_minority=ZERO,
    shares=None,
    mid_year=False,
):
    r, tax, flows, steps = discount_rate_percent / HUNDRED, tax_rate_percent / HUNDRED, [], []
    for i, y in enumerate(forecast, 1):
        if "free_cash_flow" in y:
            f = y["free_cash_flow"]
        else:
            if "operating_profit" not in y:
                raise need(f"Year {i}: give the free cash flow or the operating profit.", "free_cash_flow", "operating_profit")
            f = (
                y["operating_profit"] * (1 - tax)
                + y.get("depreciation", ZERO)
                - y.get("capital_spending", ZERO)
                - y.get("working_capital_increase", ZERO)
            )
            if value_of == "equity":
                f += y.get("net_new_debt", ZERO) - y.get("interest", ZERO) * (1 - tax)
        flows.append(f)
        steps.append(f"Year {i}: free cash flow {f}")
    if terminal_growth_percent is not None:
        g = terminal_growth_percent / HUNDRED
        _rate_above_growth(r, g)
        last = flows[-1] * (1 + g) / (r - g)
        steps.append(
            f"Value at the end = {flows[-1]} x (1 + {terminal_growth_percent}%) / ({discount_rate_percent}% - {terminal_growth_percent}%) = {last}"
        )
    elif exit_multiple is not None:
        if exit_earnings is None:
            raise need("Which profit does the exit multiple apply to?", "exit_earnings")
        last = exit_multiple * exit_earnings
        steps.append(f"Value at the end = {exit_multiple} x {exit_earnings} = {last}")
    else:
        last = ZERO
        steps.append("No value after the forecast was given, so it is nil")
    lift = (1 + r).sqrt() if mid_year else ONE
    near = _pv(flows, r) * lift
    far = last / (1 + r) ** len(flows) * (lift if terminal_growth_percent is not None else ONE)
    core = near + far
    result = {"present_value_of_forecast": near, "present_value_of_end_value": far}
    if value_of == "company":
        equity = core + cash + other_assets - debt - preferred_and_minority
        result |= {"company_value": core, "equity_value": equity}
        steps.append(
            f"Company {core} + cash and other assets {cash + other_assets} - debt {debt} - preferred and minority {preferred_and_minority} = {equity}"
        )
    else:
        equity = core + other_assets
        result["equity_value"] = equity
    if shares:
        result["value_per_share"] = equity / shares
    if core:
        result["end_value_share_percent"] = far / core * 100
    return {
        "result": result,
        "steps": steps,
        "assumptions": [
            "Cash flows for the whole company go with the average cost of capital, those for owners with the cost of equity.",
            "Cash flows fall " + ("in the middle of each year." if mid_year else "at the end of each year."),
        ],
    }


def dividend_value(required_return_percent, last_dividend=None, stages=(), final_growth_percent=None, dividends=(), price=None):
    r, steps, paid = required_return_percent / HUNDRED, [], list(dividends)
    current = paid[-1] if paid else last_dividend
    if current is None:
        raise need("Give the last dividend paid, or the coming dividends.", "last_dividend", "dividends")
    for s in stages:
        for _ in range(int(s["years"])):
            current = current * (1 + s["growth_percent"] / HUNDRED)
            paid.append(current)
    value = _pv(paid, r)
    steps += [f"Year {i}: dividend {d}" for i, d in enumerate(paid, 1)]
    end = ZERO
    if final_growth_percent is not None:
        g = final_growth_percent / HUNDRED
        _rate_above_growth(r, g)
        end = current * (1 + g) / (r - g)
        steps.append(
            f"Price after year {len(paid)} = {current} x (1 + {final_growth_percent}%) / ({required_return_percent}% - {final_growth_percent}%) = {end}"
        )
    far = end / (1 + r) ** len(paid)
    result = {"value_per_share": value + far, "present_value_of_dividends": value, "present_value_of_end_price": far, "end_price": end}
    if price is not None:
        result["verdict"] = "undervalued" if value + far > price else "overvalued" if value + far < price else "fairly priced"
    return {
        "result": result,
        "steps": [*steps, f"Value = {value} + {far} = {value + far}"],
        "assumptions": ["Dividends are paid once a year, the next one in a year. The price is without the dividend just paid."],
    }


def multiples_value(
    figures, multiples, debt=ZERO, cash=ZERO, shares=None, private_discount_percent=ZERO, control_premium_percent=ZERO, weights=None
):
    pairs = {
        "price_earnings": "profit_after_tax",
        "price_to_book": "net_assets",
        "price_to_sales": "revenue",
        "dividend_yield_percent": "dividends",
        "earnings_yield_percent": "profit_after_tax",
        "ev_to_ebitda": "ebitda",
        "ev_to_ebit": "ebit",
        "ev_to_sales": "revenue",
    }
    adjust = (1 - private_discount_percent / HUNDRED) * (1 + control_premium_percent / HUNDRED)
    if not multiples:
        raise need("Which market multiples should be used?", "multiples")
    values, steps = {}, []
    for name, m in multiples.items():
        base = figures.get(pairs[name])
        if base is None:
            raise need(f"The multiple {name} needs {pairs[name]}.", f"figures.{pairs[name]}")
        if name.endswith("percent"):
            whole, text = base / (m / HUNDRED), f"{base} / {m}%"
        else:
            whole, text = base * m, f"{base} x {m}"
        if name.startswith("ev_"):
            whole, text = whole - debt + cash, f"{text} - debt {debt} + cash {cash}"
        values[name] = whole * adjust
        steps.append(f"{name.replace('_', ' ')}: {text} = {whole}" + (f", adjusted {values[name]}" if adjust != 1 else ""))
    result = {
        "equity_values": values,
        "lowest": min(values.values()),
        "highest": max(values.values()),
        "average": _sum(values.values()) / len(values),
    }
    if weights:
        if set(weights) != set(values) or _sum(weights.values()) != 100:
            raise invalid("Give a weight for every multiple used, adding up to 100.")
        result["weighted"] = _sum(values[k] * w / HUNDRED for k, w in weights.items())
    if shares:
        result["per_share"] = {k: v / shares for k, v in values.items()}
    return {
        "result": result,
        "steps": steps,
        "assumptions": [
            "Take multiples from companies like this one in business, growth, risk and debt, and clean one-off items from profit.",
            "A private company is often worth less because its shares are hard to sell.",
        ],
    }


def asset_value(
    assets,
    liabilities,
    basis="replacement",
    shares=None,
    average_profit=None,
    normal_return_percent=None,
    profit_years=None,
    capitalisation_percent=None,
):
    total, steps = ZERO, []
    for a in assets:
        x = a.get(basis, a["book"])
        total += x
        steps.append(f"{a['name']}: {x}" + ("" if basis in a else " (book value, no other figure given)"))
    net = total - liabilities
    result = {"net_assets": net}
    steps.append(f"Net assets = {total} - {liabilities} = {net}")
    if average_profit is not None:
        if normal_return_percent is None:
            raise need("What is the normal return on capital in this business, in percent?", "normal_return_percent")
        extra = average_profit - net * normal_return_percent / HUNDRED
        steps.append(f"Extra profit = {average_profit} - {normal_return_percent}% x {net} = {extra}")
        if profit_years is not None:
            goodwill = extra * (
                _annuity(capitalisation_percent / HUNDRED, profit_years) if capitalisation_percent is not None else profit_years
            )
        elif capitalisation_percent:
            goodwill = extra / (capitalisation_percent / HUNDRED)
        else:
            raise need(
                "For how many years do the extra profits last, or at what rate are they capitalised?",
                "profit_years",
                "capitalisation_percent",
            )
        result |= {"extra_profit": extra, "goodwill": goodwill, "value_with_goodwill": net + goodwill}
        steps.append(f"Goodwill = {goodwill}")
    if shares:
        result["per_share"] = result.get("value_with_goodwill", net) / shares
    return {
        "result": result,
        "steps": steps,
        "assumptions": [
            "Replacement value: what a buyer would pay to build the same. Realisable value: the least an owner should accept.",
            "Staff, brands and customers are missing unless goodwill is added.",
        ],
    }


def economic_profit(years, capital_cost_percent, opening_capital, terminal_growth_percent=None, market_value=None):
    r, capital, rows, steps = capital_cost_percent / HUNDRED, opening_capital, [], []
    for i, y in enumerate(years, 1):
        charge = capital * r
        extra = y["profit"] - charge
        rows.append({"year": i, "opening_capital": capital, "charge": charge, "economic_profit": extra})
        steps.append(f"Year {i}: {y['profit']} - {capital_cost_percent}% x {capital} = {extra}")
        capital = y.get("closing_capital", capital + y["profit"] - y.get("paid_out", y["profit"]))
    value = _pv([x["economic_profit"] for x in rows], r)
    end = ZERO
    if terminal_growth_percent is not None:
        g = terminal_growth_percent / HUNDRED
        _rate_above_growth(r, g)
        end = rows[-1]["economic_profit"] * (1 + g) / (r - g) / (1 + r) ** len(rows)
    result = {"years": rows, "present_value_of_economic_profit": value + end, "value": opening_capital + value + end}
    if market_value is not None:
        result["market_value_added"] = market_value - opening_capital
    return {
        "result": result,
        "steps": [*steps, f"Value = capital {opening_capital} + present value {value + end} = {result['value']}"],
        "assumptions": [
            "For the company: profit after tax before interest, all capital and the average cost of capital (EVA). For owners: net profit, equity and the cost of equity (residual income).",
            "Without a stated payout all profit is paid out, so capital stays the same.",
        ],
    }


def sum_of_parts(
    parts, group_net_debt=ZERO, head_office_cost=ZERO, head_office_multiple=None, one_off_costs=ZERO, market_value=None, shares=None
):
    total, rows, steps = ZERO, [], []
    for p in parts:
        if "value" in p:
            v = p["value"]
        elif "profit" in p and "multiple" in p:
            v = p["profit"] * p["multiple"]
        else:
            raise need(f"{p['name']}: give its value, or its profit and a multiple.", "value", "profit", "multiple")
        own = (v - p.get("net_debt", ZERO)) * p.get("owned_percent", HUNDRED) / HUNDRED
        rows.append({"name": p["name"], "value": v, "to_group": own})
        steps.append(f"{p['name']}: ({v} - debt {p.get('net_debt', ZERO)}) x {p.get('owned_percent', HUNDRED)}% = {own}")
        total += own
    if head_office_cost and head_office_multiple is None:
        raise need("Which multiple turns the yearly head office cost into a value?", "head_office_multiple")
    office = head_office_cost * (head_office_multiple or ZERO)
    net = total - office - group_net_debt - one_off_costs
    result = {"parts": rows, "value_of_parts": net}
    steps.append(f"{total} - head office {office} - group debt {group_net_debt} - one-off costs {one_off_costs} = {net}")
    if market_value is not None:
        result |= {
            "gain_from_splitting": net - market_value,
            "group_discount_percent": (net - market_value) / net * 100,
            "split": net > market_value,
        }
        steps.append(f"Against the market value {market_value}: {net - market_value}")
    if shares:
        result["per_share"] = net / shares
    return {
        "result": result,
        "steps": steps,
        "assumptions": [
            "Lost shared benefits and tax on the split must be in the one-off costs. A US spin-off is tax free only under strict tests (tax code s.355)."
        ],
    }


# --- Deals -----------------------------------------------------------------------------------------


def merger(
    buyer,
    target,
    synergy_value=ZERO,
    cash_paid=ZERO,
    new_shares=ZERO,
    synergy_profit=ZERO,
    finance_cost_after_tax=ZERO,
    combined_price_earnings=None,
):
    vb, vt = buyer["shares"] * buyer["share_price"], target["shares"] * target["share_price"]
    joint = vb + vt + synergy_value - cash_paid
    count = buyer["shares"] + new_shares
    if not cash_paid and not new_shares:
        raise need("What does the buyer pay: cash, new shares or both?", "cash_paid", "new_shares")
    price = joint / count
    to_target = cash_paid + new_shares * price
    gain_target, gain_buyer = to_target - vt, buyer["shares"] * price - vb
    result = {
        "value_before": {"buyer": vb, "target": vt}, "value_after": joint, "share_price_after": price, "paid_to_target": to_target, "premium_percent": gain_target / vt * 100,
        "gain": {"buyer": gain_buyer, "target": gain_target}, "target_owners_percent": new_shares / count * 100, "good_for_buyer": gain_buyer > 0,
    }  # fmt: skip
    steps = [
        f"Value after = {vb} + {vt} + synergy {synergy_value} - cash {cash_paid} = {joint}",
        f"Share price after = {joint} / {count} = {price}",
        f"Owners of the target get {cash_paid} + {new_shares} x {price} = {to_target}, a gain of {gain_target}",
        f"Owners of the buyer gain {gain_buyer}",
    ]
    if not cash_paid:
        # exchange ratio r: target owners need r*Nt/(Nb+r*Nt) of the joint value to be at least vt, buyers at least vb
        whole = vb + vt + synergy_value
        low = vt * buyer["shares"] / (target["shares"] * (whole - vt))
        high = (whole - vb) * buyer["shares"] / (target["shares"] * vb)
        result |= {"exchange_ratio": new_shares / target["shares"], "lowest_ratio_for_target": low, "highest_ratio_for_buyer": high}
        steps.append(f"The exchange ratio must lie between {low} and {high}")
    if "profit" in buyer and "profit" in target:
        profit = buyer["profit"] + target["profit"] + synergy_profit - finance_cost_after_tax
        eps0, eps1 = buyer["profit"] / buyer["shares"], profit / count
        result |= {"eps_before": eps0, "eps_after": eps1, "eps_change_percent": (eps1 - eps0) / eps0 * 100 if eps0 else None}
        steps.append(f"Earnings per share: before {eps0}, after {profit} / {count} = {eps1}")
        if combined_price_earnings is not None:
            result["price_at_combined_multiple"] = eps1 * combined_price_earnings
    return {
        "result": result,
        "steps": steps,
        "assumptions": [
            "Market prices before the deal are fair and hold no bid hopes. The synergy value is after its costs.",
            "Higher earnings per share alone do not mean more value.",
        ],
        "checks": [check_equal("Gains add up to the synergy", money(gain_buyer + gain_target), money(synergy_value))],
    }


def leveraged_buyout(
    price,
    debt,
    yearly_cash_before_interest,
    interest_rate_percent,
    exit_value,
    fees=ZERO,
    tax_rate_percent=ZERO,
    sweep_percent=HUNDRED,
    management_percent=ZERO,
):
    own, balance, pot, rows, steps = price + fees - debt, debt, ZERO, [], []
    if own <= 0:
        raise invalid("The debt covers the whole price, so there is no equity to earn a return on.")
    for i, c in enumerate(yearly_cash_before_interest, 1):
        interest = balance * interest_rate_percent / HUNDRED
        free = c - interest * (1 - tax_rate_percent / HUNDRED)
        repay = min(balance, max(free, ZERO) * sweep_percent / HUNDRED)
        balance -= repay
        pot += free - repay
        rows.append({"year": i, "interest": interest, "cash_after_interest": free, "debt_repaid": repay, "debt_left": balance})
        steps.append(f"Year {i}: interest {interest}, repaid {repay}, debt left {balance}")
    end = exit_value - balance + pot
    n = len(rows)
    if end <= 0:
        raise Stop("no_solution", "Nothing is left for the owners at exit, so there is no positive return.")
    multiple = end / own
    rate = (multiple ** (ONE / n) - 1) * 100
    return {
        "result": {
            "equity_invested": own,
            "equity_at_exit": end,
            "money_multiple": multiple,
            "yearly_return_percent": rate,
            "sponsor_part_at_exit": end * (1 - management_percent / HUNDRED),
            "years": rows,
        },
        "steps": [
            *steps,
            f"At exit: {exit_value} - debt {balance} + cash {pot} = {end}",
            f"{end} / {own} = {multiple} times, {rate}% a year",
        ],
        "assumptions": [
            "No dividends before the exit. Cash left after repayments earns nothing. A negative year uses the cash pot.",
            "The cash given is after tax as if there were no debt.",
        ],
    }


# --- Bonds -----------------------------------------------------------------------------------------


def _bond_price(face, coupon, n, y, end=None):
    """Price for a yield y per period. The slope for Newton steps comes with it."""
    v = 1 / (1 + y)
    end = face if end is None else end
    price = slope = ZERO
    power = ONE
    for t in range(1, n + 1):
        power *= v
        cash = coupon + (end if t == n else ZERO)
        price += cash * power
        slope -= t * cash * power * v
    return price, slope


def _solve_yield(price, face, coupon, n, end=None):
    if price >= coupon * n + (face if end is None else end):
        raise Stop("no_solution", "The price is above all future payments, so the yield is not positive.")
    low, high = ZERO, ONE
    while _bond_price(face, coupon, n, high, end)[0] > price:
        low, high = high, high * 2
    for _ in range(90):
        mid = (low + high) / 2
        low, high = (mid, high) if _bond_price(face, coupon, n, mid, end)[0] > price else (low, mid)
    return (low + high) / 2


def bond(
    coupon_percent,
    years,
    face=HUNDRED,
    payments_per_year=ONE,
    yield_percent=None,
    price=None,
    call_price=None,
    call_years=None,
    issue_costs=ZERO,
    redemption_value=None,
    yield_change_percent=None,
    tax_rate_percent=None,
):
    n = years * payments_per_year
    if n != int(n) or n < 1:
        raise Stop("not_covered", "Only bonds with a whole number of payments left are covered. Add accrued interest for dates in between.")
    n, end = int(n), face if redemption_value is None else redemption_value
    c = face * coupon_percent / HUNDRED / payments_per_year
    if (yield_percent is None) == (price is None):
        raise need("Give either the yield or the price, and the other one is worked out.", "yield_percent", "price")
    if price is None:
        y = yield_percent / HUNDRED / payments_per_year
        price = _bond_price(face, c, n, y, end)[0]
        steps = [f"Price = {n} payments of {c} and {end} at the end, discounted at {y * 100}% a period = {price}"]
    else:
        net = price - issue_costs
        y = _solve_yield(net, face, c, n, end)
        steps = [f"The rate that makes the payments worth {net} is {y * 100}% a period, {y * payments_per_year * 100}% a year"]
    weights = [(t, (c + (end if t == n else ZERO)) / (1 + y) ** t) for t in range(1, n + 1)]
    worth = _sum(w for _, w in weights)
    macaulay = _sum(t * w for t, w in weights) / worth / payments_per_year
    modified = macaulay / (1 + y)
    convexity = _sum(t * (t + 1) * w for t, w in weights) / worth / (1 + y) ** 2 / payments_per_year**2
    result = {
        "price": price, "yield_to_maturity_percent": y * payments_per_year * 100, "effective_yearly_yield_percent": ((1 + y) ** int(payments_per_year) - 1) * 100, "current_yield_percent": c * payments_per_year / price * 100,
        "duration_years": macaulay, "modified_duration": modified, "convexity": convexity, "trades_at": "a premium" if price > face else "a discount" if price < face else "par",
    }  # fmt: skip
    steps.append(f"Duration {macaulay} years, modified {modified}, convexity {convexity}")
    if tax_rate_percent is not None:
        result["after_tax_cost_percent"] = result["yield_to_maturity_percent"] * (1 - tax_rate_percent / HUNDRED)
    if call_price is not None:
        if call_years is None or call_years * payments_per_year != int(call_years * payments_per_year):
            raise need("After how many years can the bond be called (a whole number of payments)?", "call_years")
        yc = _solve_yield(price - issue_costs, face, c, int(call_years * payments_per_year), call_price) * payments_per_year * 100
        result |= {"yield_to_call_percent": yc, "yield_to_worst_percent": min(yc, result["yield_to_maturity_percent"])}
        steps.append(f"Yield if called after {call_years} years at {call_price} = {yc}%")
    if yield_change_percent is not None:
        d = yield_change_percent / HUNDRED
        change = -modified * d + convexity * d * d / 2
        exact = _bond_price(face, c, n, y + d / payments_per_year, end)[0]
        result |= {"estimated_price_change_percent": change * 100, "estimated_new_price": worth * (1 + change), "exact_new_price": exact}
        steps.append(f"Yield moves by {yield_change_percent} points: estimate {worth * (1 + change)}, exact {exact}")
    return {
        "result": result,
        "steps": steps,
        "assumptions": ["The next payment is one full period away. Payments are reinvested at the same yield."],
    }


def yield_curve(bonds=(), spot_rates_percent=(), value_bond=None):
    spots, steps = [r / HUNDRED for r in spot_rates_percent], []
    if bool(bonds) == bool(spots):
        raise need("Give either bonds of one, two, three ... years, or the spot rates.", "bonds", "spot_rates_percent")
    for i, b in enumerate(sorted(bonds, key=lambda b: b["years"]), 1):
        if b["years"] != i:
            raise invalid("Give one bond with yearly coupons for each year from 1 on, without gaps.")
        face = b.get("face", HUNDRED)
        c = face * b["coupon_percent"] / HUNDRED
        left = b["price"] - _sum(c / (1 + s) ** t for t, s in enumerate(spots, 1))
        if left <= 0:
            raise invalid(f"The price of the {i}-year bond is too low for the earlier bonds.")
        spots.append(((face + c) / left) ** (ONE / i) - 1)
        steps.append(f"Year {i}: {left} today for {face + c}, so the spot rate is {spots[-1] * 100}%")
    forwards = [spots[0]] + [(1 + spots[i]) ** (i + 1) / (1 + spots[i - 1]) ** i - 1 for i in range(1, len(spots))]
    factors = [(1 + s) ** -t for t, s in enumerate(spots, 1)]
    pars = [(1 - factors[i]) / _sum(factors[: i + 1]) for i in range(len(spots))]
    result = {
        "spot_rates_percent": [s * 100 for s in spots], "forward_rates_percent": [f * 100 for f in forwards], "par_yields_percent": [p * 100 for p in pars], "discount_factors": factors,
        "shape": "rising" if spots[-1] > spots[0] else "falling" if spots[-1] < spots[0] else "flat",
    }  # fmt: skip
    steps.append("Forward rate of year n = (1 + spot n)^n / (1 + spot n-1)^(n-1) - 1")
    if value_bond:
        n = int(value_bond["years"])
        if n > len(spots):
            raise need(f"The curve ends after {len(spots)} years, but the bond runs {n}.", "spot_rates_percent")
        face = value_bond.get("face", HUNDRED)
        c = face * value_bond["coupon_percent"] / HUNDRED
        result["bond_value"] = _sum(c * f for f in factors[:n]) + face * factors[n - 1]
        steps.append(f"Bond value at spot rates = {result['bond_value']}")
    return {
        "result": result,
        "steps": steps,
        "assumptions": ["Yearly coupons and yearly compounding. For risky bonds add the credit spread to each spot rate."],
    }


# --- Projects --------------------------------------------------------------------------------------


def _loan_flows(loan):
    """Interest and repayment of each year."""
    n, rate, left, rows = int(loan["years"]), loan["rate_percent"] / HUNDRED, loan["amount"], []
    pay = loan["amount"] / _annuity(rate, n)
    for t in range(1, n + 1):
        interest = left * rate
        back = {"at_end": left if t == n else ZERO, "equal_parts": loan["amount"] / n, "level_payment": pay - interest}[
            loan.get("repayment", "at_end")
        ]
        rows.append((interest, back))
        left -= back
    return rows


def adjusted_present_value(
    cash_flows,
    ungeared_cost_percent,
    tax_rate_percent,
    loans=(),
    equity_issued=ZERO,
    equity_cost_percent=ZERO,
    cost_taxed=False,
    shield_rate_percent=None,
):
    t = tax_rate_percent / HUNDRED
    base = _pv(cash_flows, ungeared_cost_percent / HUNDRED, 0)
    steps, extra = [f"NPV as if all equity, at {ungeared_cost_percent}% = {base}"], []

    def add(name, amount):
        extra.append({"name": name, "amount": amount})
        steps.append(f"{name} = {amount}")

    for x in loans:
        market = x.get("market_rate_percent", x["rate_percent"]) / HUNDRED
        shield = shield_rate_percent / HUNDRED if shield_rate_percent is not None else market
        rows = _loan_flows(x)
        add(f"Tax saved on interest of {x['name']}", _pv([i * t for i, _ in rows], shield))
        if "market_rate_percent" in x and x["market_rate_percent"] != x["rate_percent"]:
            add(f"Cheap loan {x['name']}: amount less payments at the market rate", x["amount"] - _pv([i + b for i, b in rows], market))
        if x.get("issue_cost_percent"):
            cost = x["amount"] * x["issue_cost_percent"] / HUNDRED
            add(f"Issue cost of {x['name']}", -cost * (1 - t if cost_taxed else 1))
    if equity_issued:
        add("Issue cost of shares", -equity_issued * equity_cost_percent / HUNDRED * (1 - t if cost_taxed else 1))
    total = base + _sum(e["amount"] for e in extra)
    return {
        "result": {"base_npv": base, "finance_effects": extra, "adjusted_present_value": total, "accept": total > 0},
        "steps": [*steps, f"Adjusted present value = {total}"],
        "assumptions": [
            "Tax savings come in the same year as the interest and are discounted at the market cost of debt unless another rate is given.",
            "Give the cash flows after tax, before any interest. The first one is today.",
        ],
    }


def equity_return(
    cash_flows_after_tax,
    debt,
    interest_rate_percent,
    debt_years,
    tax_rate_percent=ZERO,
    repayment="equal_parts",
    required_return_percent=None,
):
    rows = _loan_flows({"years": debt_years, "rate_percent": interest_rate_percent, "amount": debt, "repayment": repayment})
    if len(rows) > len(cash_flows_after_tax) - 1:
        raise invalid("The loan lasts longer than the project.")
    if not any(interest + back for interest, back in rows):
        raise invalid("There is no loan. Use appraisal.irr for a project without debt.")
    own, cover, steps = [cash_flows_after_tax[0] + debt], [], []
    for i, c in enumerate(cash_flows_after_tax[1:], 1):
        interest, back = rows[i - 1] if i <= len(rows) else (ZERO, ZERO)
        shield = interest * tax_rate_percent / HUNDRED
        own.append(c + shield - interest - back)
        if interest + back:
            cover.append((c + shield) / (interest + back))
        steps.append(f"Year {i}: {c} + tax saved {shield} - interest {interest} - repayment {back} = {own[-1]}")
    rate = quant.irr(own)["result"]["irr_percent"]
    result = {
        "equity_cash_flows": own,
        "equity_irr_percent": rate,
        "project_irr_percent": quant.irr(list(cash_flows_after_tax))["result"]["irr_percent"],
        "lowest_debt_service_cover": min(cover),
        "average_debt_service_cover": _sum(cover) / len(cover),
    }
    if required_return_percent is not None:
        result["equity_npv"] = _pv(own, required_return_percent / HUNDRED, 0)
    return {
        "result": result,
        "steps": [f"Today: {cash_flows_after_tax[0]} + loan {debt} = {own[0]}", *steps, f"Return for owners = {rate}%"],
        "assumptions": [
            "Loan drawn today. Interest is paid each year and saves tax at once. Lenders often ask for a cover of at least 1.2 to 1.4."
        ],
    }


def investment_measures(projects, discount_rate_percent, reinvestment_rate_percent=None, finance_rate_percent=None):
    r = discount_rate_percent / HUNDRED
    back = r if reinvestment_rate_percent is None else reinvestment_rate_percent / HUNDRED
    fund = r if finance_rate_percent is None else finance_rate_percent / HUNDRED
    rows, steps = [], []
    for p in projects:
        flows = p["cash_flows"]
        n = len(flows) - 1
        value = _pv(flows, r, 0)
        out, gain = (
            -_sum(min(c, ZERO) / (1 + fund) ** t for t, c in enumerate(flows)),
            _sum(max(c, ZERO) * (1 + back) ** (n - t) for t, c in enumerate(flows)),
        )
        if not out or not gain:
            raise invalid(f"{p['name']} needs both money paid out and money coming in.")
        row = {
            "name": p["name"],
            "npv": value,
            "mirr_percent": ((gain / out) ** (ONE / n) - 1) * 100,
            "profitability_index": 1 + value / out,
            "equal_yearly_value": value / _annuity(r, n),
        }
        for label, rate in (("payback_years", ZERO), ("discounted_payback_years", r)):
            run, when = ZERO, None
            for t, c in enumerate(flows):
                now = c / (1 + rate) ** t
                if run < 0 <= run + now:
                    when = t - 1 + -run / now
                run += now
            row[label] = when if run >= 0 else None
        rows.append(row)
        steps.append(
            f"{p['name']}: NPV {value}; costs today {out}, income at the end {gain}, so MIRR = ({gain} / {out})^(1/{n}) - 1 = {row['mirr_percent']}%"
        )
    best = max(rows, key=lambda x: x["npv"])
    result = {"projects": rows, "highest_npv": best["name"]}
    if len({len(p["cash_flows"]) for p in projects}) > 1:
        result["highest_equal_yearly_value"] = max(rows, key=lambda x: x["equal_yearly_value"])["name"]
    return {
        "result": result,
        "steps": steps,
        "assumptions": [
            "Payback counts even income within a year. Several outlays are brought to today for MIRR and the index.",
            "Projects with different lives that will be repeated: compare the equal yearly value.",
        ],
    }


def sensitivity(lines, discount_rate_percent, tax_rate_percent=ZERO):
    """lines: {name, yearly amounts from today on, taxed}. Income positive, costs negative."""
    r, t = discount_rate_percent / HUNDRED, tax_rate_percent / HUNDRED
    rows, steps = [], []
    n = max(len(x["amounts"]) for x in lines)
    flows = [
        _sum((x["amounts"][i] if i < len(x["amounts"]) else ZERO) * (1 - t if x.get("taxed", True) else 1) for x in lines) for i in range(n)
    ]
    value = _pv(flows, r, 0)
    for x in lines:
        worth = _pv(x["amounts"], r, 0) * (1 - t if x.get("taxed", True) else 1)
        change = -value / worth * 100 if worth else None
        rows.append({"name": x["name"], "present_value": worth, "change_to_break_even_percent": change})
        steps.append(f"{x['name']}: present value {worth}, a change of {change}% makes the NPV zero")
    result = {
        "npv": value,
        "lines": rows,
        "most_sensitive": min(
            (x for x in rows if x["change_to_break_even_percent"] is not None), key=lambda x: abs(x["change_to_break_even_percent"])
        )["name"],
    }
    groups = {}
    for x in lines:
        for g in x.get("depends_on", ()):
            groups[g] = groups.get(g, ZERO) + _pv(x["amounts"], r, 0) * (1 - t if x.get("taxed", True) else 1)
    if groups:
        result["drivers"] = {g: (-value / w * 100 if w else None) for g, w in groups.items()}
        steps += [f"{g}: moves lines worth {w} together, break-even change {result['drivers'][g]}%" for g, w in groups.items()]
    rate = None
    try:
        rate = quant.irr(flows)["result"]["irr_percent"]
    except Stop:
        steps.append("The cash flows have no internal rate of return")
    if rate is not None:
        result |= {"irr_percent": rate, "rate_can_rise_by_points": rate - discount_rate_percent}
        steps.append(f"The cost of capital can go from {discount_rate_percent}% to {rate}%")
    return {
        "result": result,
        "steps": [f"NPV = {value}", *steps],
        "assumptions": [
            "One factor changes at a time. A negative figure means that the line may shrink by that much.",
            "Sales volume moves both sales and variable costs: tag the lines with depends_on.",
        ],
    }


def project_risk(
    discount_rate_percent,
    initial_cost=None,
    years=None,
    scenarios=None,
    certainty_equivalents=None,
    risk_free_percent=None,
    years_linked=False,
):
    result, steps, r = {}, [], discount_rate_percent / HUNDRED
    if scenarios:
        if _sum(s["probability_percent"] for s in scenarios) != 100:
            raise invalid("The probabilities must add up to 100%.")
        values = [_pv(s["cash_flows"], r, 0) if "cash_flows" in s else s["npv"] for s in scenarios]
        mean = _sum(v * s["probability_percent"] / HUNDRED for v, s in zip(values, scenarios, strict=True))
        sd = _sum((v - mean) ** 2 * s["probability_percent"] / HUNDRED for v, s in zip(values, scenarios, strict=True)).sqrt()
        result = {
            "scenario_npvs": {s["name"]: v for s, v in zip(scenarios, values, strict=True)},
            "expected_npv": mean,
            "standard_deviation": sd,
            "chance_of_loss_percent": _sum(s["probability_percent"] for s, v in zip(scenarios, values, strict=True) if v < 0),
        }
        steps += [f"{s['name']}: NPV {v}, chance {s['probability_percent']}%" for s, v in zip(scenarios, values, strict=True)]
    elif years:
        if initial_cost is None:
            raise need("What does the project cost today?", "initial_cost")
        means, spreads = [], []
        for i, y in enumerate(years, 1):
            if "outcomes" in y:
                if _sum(o["probability_percent"] for o in y["outcomes"]) != 100:
                    raise invalid(f"Year {i}: the probabilities must add up to 100%.")
                m = _sum(o["cash"] * o["probability_percent"] / HUNDRED for o in y["outcomes"])
                s = _sum((o["cash"] - m) ** 2 * o["probability_percent"] / HUNDRED for o in y["outcomes"]).sqrt()
            elif "mean" in y:
                m, s = y["mean"], y.get("standard_deviation", ZERO)
            else:
                raise need(f"Year {i}: give the outcomes with their chances, or the mean.", "outcomes", "mean")
            means.append(m)
            spreads.append(s)
            steps.append(f"Year {i}: mean {m}, standard deviation {s}")
        if certainty_equivalents:
            if len(certainty_equivalents) != len(means) or risk_free_percent is None:
                raise need(
                    "Certainty equivalents need one factor for each year and the risk-free rate.",
                    "certainty_equivalents",
                    "risk_free_percent",
                )
            safe = [m * a for m, a in zip(means, certainty_equivalents, strict=True)]
            result["certainty_equivalent_npv"] = _pv(safe, risk_free_percent / HUNDRED) - initial_cost
            steps.append(
                f"Safe amounts {', '.join(str(x) for x in safe)} at {risk_free_percent}%: NPV {result['certainty_equivalent_npv']}"
            )
        mean = _pv(means, r) - initial_cost
        sd = _pv(spreads, r) if years_linked else _sum(s * s / (1 + r) ** (2 * t) for t, s in enumerate(spreads, 1)).sqrt()
        result |= {"expected_npv": mean, "standard_deviation": sd}
        if sd:
            result["chance_of_loss_percent"] = quant.normal(mean, sd, x_to=ZERO)["result"]["probability"] * 100
    else:
        raise need("Give scenarios, or the cash flows of each year with their chances.", "scenarios", "years")
    if result["expected_npv"]:
        result["variation_coefficient"] = result["standard_deviation"] / abs(result["expected_npv"])
    steps.append(f"Expected NPV {result['expected_npv']}, standard deviation {result['standard_deviation']}")
    return {
        "result": result,
        "steps": steps,
        "assumptions": [
            "Years are " + ("fully linked: a bad year is followed by bad years." if years_linked else "independent of each other.")
        ]
        if years
        else ["Scenarios cover all that can happen."],
    }


def international_project(
    foreign_cash_flows,
    spot_rate,
    discount_rate_percent,
    home_inflation_percent=None,
    foreign_inflation_percent=None,
    yearly_rates=None,
    home_tax_percent=ZERO,
    foreign_tax_percent=ZERO,
    taxable_foreign_profits=None,
    withholding_tax_percent=ZERO,
    blocked_percent=ZERO,
    home_cash_flows=(),
    foreign_discount_rate_percent=None,
):
    """Rates are home currency for one unit of foreign currency. Cash flows start today and are after foreign tax."""
    n = len(foreign_cash_flows) - 1
    if yearly_rates:
        if len(yearly_rates) != n:
            raise invalid("Give one exchange rate for each year after today.")
        rates = [spot_rate, *yearly_rates]
    else:
        if home_inflation_percent is None or foreign_inflation_percent is None:
            raise need(
                "Give the exchange rates of each year, or the inflation of both countries.",
                "yearly_rates",
                "home_inflation_percent",
                "foreign_inflation_percent",
            )
        step = (1 + home_inflation_percent / HUNDRED) / (1 + foreign_inflation_percent / HUNDRED)
        rates = [spot_rate * step**t for t in range(n + 1)]
    home, steps, held = [], [], ZERO
    top_up = max(home_tax_percent - foreign_tax_percent, ZERO) / HUNDRED
    for t, f in enumerate(foreign_cash_flows):
        sent = f
        if t and f > 0:
            keep = f * blocked_percent / HUNDRED if t < n else ZERO
            held += keep
            sent = f - keep + (held if t == n else ZERO)
        tax_wh = max(sent, ZERO) * withholding_tax_percent / HUNDRED if t else ZERO
        x = (sent - tax_wh) * rates[t]
        extra = taxable_foreign_profits[t - 1] * top_up * rates[t] if t and taxable_foreign_profits else ZERO
        other = home_cash_flows[t] if t < len(home_cash_flows) else ZERO
        home.append(x - extra + other)
        steps.append(
            f"Year {t}: {sent} - withholding {tax_wh}, at {rates[t]} = {x}"
            + (f", more home tax {extra}" if extra else "")
            + (f", other home cash {other}" if other else "")
        )
    value = _pv(home, discount_rate_percent / HUNDRED, 0)
    result = {"exchange_rates": rates, "home_cash_flows": home, "npv_home": value, "accept": value > 0}
    if foreign_discount_rate_percent is not None:
        abroad = _pv(foreign_cash_flows, foreign_discount_rate_percent / HUNDRED, 0)
        result |= {"npv_foreign": abroad, "npv_foreign_at_spot": abroad * spot_rate}
        steps.append(f"In foreign currency at {foreign_discount_rate_percent}%: {abroad}, at spot {abroad * spot_rate}")
    return {
        "result": result,
        "steps": [*steps, f"NPV at {discount_rate_percent}% = {value}"],
        "assumptions": [
            "Without given rates the exchange rate follows the inflation gap (purchasing power parity).",
            "Home tax gives full credit for foreign tax, so only the difference is paid. Blocked money earns nothing and comes in the last year.",
        ],
    }


def _simplex(gain, rows, limits):
    """Largest gain.x with rows.x <= limits, x >= 0 and limits >= 0. Exact fractions, Bland's rule."""
    m, n = len(rows), len(gain)
    table = [[*r, *(Fraction(int(i == j)) for j in range(m)), limits[i]] for i, r in enumerate(rows)]
    cost = [-g for g in gain] + [Fraction(0)] * (m + 1)
    base = list(range(n, n + m))
    while True:
        enter = next((j for j in range(n + m) if cost[j] < 0), None)
        if enter is None:
            break
        choices = [(table[i][-1] / table[i][enter], base[i], i) for i in range(m) if table[i][enter] > 0]
        if not choices:
            raise Stop("no_solution", "The plan has no upper limit.")
        i = min(choices)[2]
        pivot = table[i][enter]
        table[i] = [v / pivot for v in table[i]]
        for k in range(m):
            if k != i and table[k][enter]:
                f = table[k][enter]
                table[k] = [a - f * b for a, b in zip(table[k], table[i], strict=True)]
        f = cost[enter]
        cost = [a - f * b for a, b in zip(cost, table[i], strict=True)]
        base[i] = enter
    x = [Fraction(0)] * n
    for i, b in enumerate(base):
        if b < n:
            x[b] = table[i][-1]
    return x, cost[n : n + m]


def capital_plan(projects, budgets, divisible=True):
    names, m = [p["name"] for p in projects], len(budgets)
    if any(len(p["outlays"]) != m for p in projects):
        raise invalid(f"Each project needs one outlay for each of the {m} budget years. Income in a year is negative.")
    dec = lambda f: Decimal(f.numerator) / Decimal(f.denominator)  # noqa: E731
    if divisible:
        fr = lambda d: Fraction(str(d))  # noqa: E731
        rows = [[fr(p["outlays"][t]) for p in projects] for t in range(m)] + [
            [Fraction(int(i == j)) for j in range(len(projects))] for i in range(len(projects))
        ]
        x, shadow = _simplex([fr(p["npv"]) for p in projects], rows, [fr(b) for b in budgets] + [Fraction(1)] * len(projects))
        share, worth = [dec(v) for v in x], [dec(v) for v in shadow[:m]]
    else:
        if len(projects) > 18:
            raise Stop("not_covered", "Up to 18 projects can be compared when they cannot be split.")
        best = max(
            (
                c
                for k in range(len(projects) + 1)
                for c in combinations(range(len(projects)), k)
                if all(_sum(projects[i]["outlays"][t] for i in c) <= budgets[t] for t in range(m))
            ),
            key=lambda c: _sum(projects[i]["npv"] for i in c),
        )
        share, worth = [ONE if i in best else ZERO for i in range(len(projects))], None
    used = [_sum(s * p["outlays"][t] for s, p in zip(share, projects, strict=True)) for t in range(m)]
    total = _sum(s * p["npv"] for s, p in zip(share, projects, strict=True))
    result = {
        "plan": {n: s * 100 for n, s in zip(names, share, strict=True)},
        "total_npv": total,
        "money_used": used,
        "money_left": [b - u for b, u in zip(budgets, used, strict=True)],
    }
    if worth is not None:
        result["value_of_one_more_in_budget"] = worth
    return {
        "result": result,
        "steps": [f"{n}: {s * 100}%" for n, s in zip(names, share, strict=True)]
        + [f"Budget {t + 1}: {used[t]} of {budgets[t]}" for t in range(m)]
        + [f"Total NPV = {total}"],
        "assumptions": [
            "Found by linear programming, exactly." if divisible else "Every combination was compared.",
            "Money left in one year is not carried to the next. NPV is on today's basis and each project can be done once.",
        ],
    }


# --- Capital structure and owners ------------------------------------------------------------------


def modigliani_miller(
    tax_rate_percent=ZERO,
    ungeared_value=None,
    ungeared_cost_percent=None,
    operating_profit=None,
    debt=ZERO,
    debt_cost_percent=None,
    geared_market_equity=None,
    holding_percent=None,
):
    t = tax_rate_percent / HUNDRED
    if ungeared_value is None:
        if operating_profit is None or ungeared_cost_percent is None:
            raise need(
                "Give the value without debt, or the yearly operating profit and the cost of equity without debt.",
                "ungeared_value",
                "operating_profit",
                "ungeared_cost_percent",
            )
        ungeared_value = operating_profit * (1 - t) / (ungeared_cost_percent / HUNDRED)
    value = ungeared_value + t * debt
    equity = value - debt
    if equity <= 0:
        raise invalid("The debt is larger than the value of the company.")
    result = {"ungeared_value": ungeared_value, "geared_value": value, "equity_value": equity, "tax_shield_value": t * debt}
    steps = [f"Value without debt = {ungeared_value}", f"Value with debt = {ungeared_value} + {tax_rate_percent}% x {debt} = {value}"]
    if ungeared_cost_percent is not None and debt_cost_percent is not None:
        ke = ungeared_cost_percent + (ungeared_cost_percent - debt_cost_percent) * (1 - t) * debt / equity
        average = ungeared_cost_percent * (1 - t * debt / value)
        result |= {"cost_of_equity_percent": ke, "average_cost_percent": average}
        steps += [
            f"Cost of equity = {ungeared_cost_percent} + ({ungeared_cost_percent} - {debt_cost_percent}) x (1 - {tax_rate_percent}%) x {debt} / {equity} = {ke}%",
            f"Average cost = {average}%",
        ]
    if geared_market_equity is not None:
        actual = geared_market_equity + debt
        gap = actual - value
        result |= {
            "geared_market_value": actual,
            "mispricing": gap,
            "sell": None if not gap else "geared company" if gap > 0 else "ungeared company",
        }
        steps.append(f"The market pays {actual} for the geared company, {gap} against its fair value")
        if gap and holding_percent is not None:
            a = holding_percent / HUNDRED
            gain = a * abs(gap)
            result["arbitrage_gain"] = gain
            if gap > 0:
                sold, loan = a * geared_market_equity, a * debt * (1 - t)
                result["trade"] = {"sell_geared_shares": sold, "borrow": loan, "buy_ungeared_shares": a * ungeared_value, "cash_left": gain}
                steps.append(
                    f"Sell {holding_percent}% of the geared shares for {sold}, borrow {loan}, buy {holding_percent}% of the ungeared company for {a * ungeared_value}. Same income and risk, {gain} left over"
                )
            else:
                sold = a * ungeared_value
                result["trade"] = {
                    "sell_ungeared_shares": sold,
                    "buy_geared_shares": a * geared_market_equity,
                    "lend": a * debt * (1 - t),
                    "cash_left": gain,
                }
                steps.append(
                    f"Sell {holding_percent}% of the ungeared company for {sold}, buy the geared shares for {a * geared_market_equity} and lend {a * debt * (1 - t)}. Same income, {gain} left over"
                )
    return {
        "result": result,
        "steps": steps,
        "assumptions": [
            "Modigliani and Miller: debt and profit for ever, no cost of failure, same borrowing rate for people and companies, all profit paid out.",
            "With real costs of distress the best debt level lies below the maximum.",
        ],
    }


def capital_structure(
    levels, tax_rate_percent=ZERO, operating_profit=None, risk_free_percent=None, market_premium_percent=None, asset_beta=None
):
    t, rows, steps = tax_rate_percent / HUNDRED, [], []
    for x in levels:
        w = x["debt_percent"] / HUNDRED
        if w >= 1:
            raise invalid("Debt must stay below 100% of the value.")
        if "equity_cost_percent" in x:
            ke = x["equity_cost_percent"]
        elif None not in (risk_free_percent, market_premium_percent, asset_beta):
            ke = risk_free_percent + asset_beta * (1 + (1 - t) * w / (1 - w)) * market_premium_percent
        else:
            raise need(
                "Give the cost of equity at each level, or the asset beta, risk-free rate and market premium.",
                "equity_cost_percent",
                "asset_beta",
            )
        kd = x.get("debt_cost_percent", ZERO)
        cost = (1 - w) * ke + w * kd * (1 - t)
        row = {"debt_percent": x["debt_percent"], "equity_cost_percent": ke, "average_cost_percent": cost}
        if operating_profit is not None:
            row["company_value"] = operating_profit * (1 - t) / (cost / HUNDRED)
        rows.append(row)
        steps.append(f"Debt {x['debt_percent']}%: {1 - w} x {ke}% + {w} x {kd}% x (1 - {tax_rate_percent}%) = {cost}%")
    best = min(rows, key=lambda x: x["average_cost_percent"])
    return {
        "result": {"levels": rows, "best_debt_percent": best["debt_percent"], "lowest_cost_percent": best["average_cost_percent"]},
        "steps": [*steps, f"The lowest cost is at {best['debt_percent']}% debt"],
        "assumptions": [
            "Market value weights. Profit stays level for ever when a company value is shown.",
            "Keep room below the best level for bad years, covenants and new projects.",
        ],
    }


def earnings_indifference(plan_a, plan_b, tax_rate_percent=ZERO, expected_operating_profit=None):
    t = tax_rate_percent / HUNDRED

    def eps(p, x):
        return ((x - p.get("interest", ZERO)) * (1 - t) - p.get("preferred_dividend", ZERO)) / p["shares"]

    na, nb = plan_a["shares"], plan_b["shares"]
    if na == nb:
        raise Stop(
            "no_solution",
            "Both plans have the same number of shares, so the lines never cross. The plan with the lower fixed cost is always better.",
        )
    fa, fb = (p.get("interest", ZERO) + p.get("preferred_dividend", ZERO) / (1 - t) for p in (plan_a, plan_b))
    point = (fa * nb - fb * na) / (nb - na)
    result = {
        "operating_profit_where_equal": point,
        "earnings_per_share_there": eps(plan_a, point),
        "better_above": "plan_a" if na < nb else "plan_b",
    }
    steps = [f"({point} - {fa}) / {na} = ({point} - {fb}) / {nb}, before tax"]
    if expected_operating_profit is not None:
        result["earnings_per_share"] = {"plan_a": eps(plan_a, expected_operating_profit), "plan_b": eps(plan_b, expected_operating_profit)}
        steps.append(
            f"At {expected_operating_profit}: {result['earnings_per_share']['plan_a']} against {result['earnings_per_share']['plan_b']}"
        )
    return {"result": result, "steps": steps, "assumptions": ["Earnings per share ignore risk: the plan with more debt swings more."]}


def rights_issue(
    price_before,
    held_for_rights,
    new_for_rights,
    issue_price,
    yield_on_new_money_percent=None,
    yield_now_percent=None,
    shares_held=None,
    shares_before=None,
    issue_costs=ZERO,
    sell_percent=None,
):
    if issue_price >= price_before:
        raise invalid("Rights are issued below the market price. Otherwise nobody would take them up.")
    ratio = ONE
    if yield_on_new_money_percent is not None:
        if not yield_now_percent:
            raise need("What does the company earn on its money today, in percent?", "yield_now_percent")
        ratio = yield_on_new_money_percent / yield_now_percent
    total = held_for_rights + new_for_rights
    plain = (held_for_rights * price_before + new_for_rights * issue_price) / total
    after = (held_for_rights * price_before + new_for_rights * issue_price * ratio) / total
    result, steps = (
        {"theoretical_price": plain},
        [f"({held_for_rights} x {price_before} + {new_for_rights} x {issue_price}) / {total} = {plain}"],
    )
    if ratio != 1:
        result["yield_adjusted_price"] = after
        steps.append(f"New money earns {ratio} times today's yield: adjusted price {after}")
    right = after - issue_price
    result |= {
        "value_of_right_per_new_share": right,
        "value_of_right_per_old_share": right * new_for_rights / held_for_rights,
        "discount_percent": (price_before - issue_price) / price_before * 100,
    }
    if shares_before:
        fresh = shares_before * new_for_rights / held_for_rights
        result |= {
            "new_shares": fresh,
            "money_raised": fresh * issue_price - issue_costs,
            "company_value_after": shares_before * price_before + fresh * issue_price * ratio - issue_costs,
        }
        steps.append(f"{fresh} new shares raise {fresh * issue_price} less costs {issue_costs}")
    if shares_held:
        offered = shares_held * new_for_rights / held_for_rights
        start = shares_held * price_before
        paid = max(right, ZERO)
        choices = {
            "take_up": (shares_held + offered) * after - offered * issue_price - start,
            "sell_rights": shares_held * after + offered * paid - start,
            "do_nothing": shares_held * after - start,
        }
        if sell_percent is not None:
            sold = offered * sell_percent / HUNDRED
            choices["sell_some"] = (shares_held + offered - sold) * after - (offered - sold) * issue_price + sold * paid - start
        result["change_in_wealth"] = choices
        result["ownership_kept_percent_if_not_taken_up"] = held_for_rights / total * 100
        steps += [f"{k.replace('_', ' ')}: wealth changes by {v}" for k, v in choices.items()]
    return {
        "result": result,
        "steps": steps,
        "assumptions": [
            "The market price before is fair and all rights are used in the end. Costs are not spread over the share price.",
            "In many offers the underwriter sells unused rights and pays the holders.",
        ],
    }


def payout_choice(
    cash,
    shares,
    share_price,
    profit_after_tax=None,
    shares_held=None,
    buyback_price=None,
    new_shares_for_each_100=None,
    dividend_tax_percent=ZERO,
    gains_tax_percent=ZERO,
    tax_cost_per_share=None,
):
    worth, steps = shares * share_price, []
    d = cash / shares
    ways = {"dividend": {"cash_per_share": d, "shares_after": shares, "share_price_after": (worth - cash) / shares}}
    steps.append(f"Dividend {d} a share, price falls to {ways['dividend']['share_price_after']}")
    pay = share_price if buyback_price is None else buyback_price
    bought = cash / pay
    if bought >= shares:
        raise invalid("The cash would buy back every share.")
    ways["buyback"] = {"shares_bought": bought, "shares_after": shares - bought, "share_price_after": (worth - cash) / (shares - bought)}
    steps.append(f"Buyback at {pay}: {bought} shares, price after {ways['buyback']['share_price_after']}")
    if new_shares_for_each_100 is not None:
        n = shares * (1 + new_shares_for_each_100 / HUNDRED)
        ways["shares_instead"] = {"shares_after": n, "share_price_after": worth / n}
        steps.append(f"Share dividend: {n} shares at {worth / n}, no cash leaves")
    if profit_after_tax is not None:
        for w in ways.values():
            w["earnings_per_share"] = profit_after_tax / w["shares_after"]
    result = {"ways": ways}
    if shares_held:
        result["holder_after_tax"] = {
            "dividend": shares_held * (ways["dividend"]["share_price_after"] + d * (1 - dividend_tax_percent / HUNDRED)),
            "sells_in_buyback_in_proportion": shares_held * (1 - bought / shares) * ways["buyback"]["share_price_after"]
            + shares_held
            * bought
            / shares
            * (pay - max(pay - (tax_cost_per_share if tax_cost_per_share is not None else pay), ZERO) * gains_tax_percent / HUNDRED),
        }
        steps += [f"Holder of {shares_held}, {k.replace('_', ' ')}: {v}" for k, v in result["holder_after_tax"].items()]
    return {
        "result": result,
        "steps": steps,
        "assumptions": [
            "The market is fair and the payout sends no signal. Without taxes and costs dividend and buyback leave owners equally rich.",
            "US listed companies also pay a 1% excise tax on net buybacks.",
        ],
    }


def dividend_theory(
    earnings_per_share,
    dividend_per_share,
    required_return_percent,
    return_on_investment_percent=None,
    model="walter",
    share_price=None,
    shares=None,
    new_investment=None,
    profit=None,
):
    k, d, e = required_return_percent / HUNDRED, dividend_per_share, earnings_per_share
    if model != "modigliani_miller" and return_on_investment_percent is None:
        raise need("What return does the company earn on kept profit, in percent?", "return_on_investment_percent")
    if model == "walter":
        r = return_on_investment_percent / HUNDRED
        value = (d + r / k * (e - d)) / k
        best = "pay nothing" if r > k else "pay everything" if r < k else "no difference"
        return {
            "result": {"value_per_share": value, "best_payout": best},
            "steps": [
                f"({d} + {r}/{k} x ({e} - {d})) / {k} = {value}",
                f"Return {return_on_investment_percent}% against {required_return_percent}%: {best}",
            ],
            "assumptions": ["Walter: growth is paid from kept profit only, and both returns stay the same."],
        }
    if model == "gordon":
        keep = 1 - d / e
        g = keep * return_on_investment_percent / HUNDRED
        _rate_above_growth(k, g)
        return {
            "result": {"value_per_share": d / (k - g), "growth_percent": g * 100},
            "steps": [f"Growth = {keep} x {return_on_investment_percent}% = {g * 100}%", f"{d} / ({k} - {g}) = {d / (k - g)}"],
            "assumptions": ["Gordon: a fixed part of profit is kept. The dividend given is the next one."],
        }
    if None in (share_price, shares, new_investment, profit):
        raise need(
            "Give the share price, number of shares, planned investment and total profit.",
            "share_price",
            "shares",
            "new_investment",
            "profit",
        )
    after = share_price * (1 + k) - d
    money_needed = max(new_investment - (profit - shares * d), ZERO)
    fresh = money_needed / after
    value = ((shares + fresh) * after - new_investment + profit) / (1 + k)
    return {
        "result": {"price_at_year_end": after, "new_shares": fresh, "company_value_today": value},
        "steps": [
            f"Price at year end = {share_price} x {1 + k} - {d} = {after}",
            f"Money needed from new shares = {money_needed}: {fresh} shares",
            f"Value today = {value}",
        ],
        "assumptions": ["Modigliani and Miller: in a perfect market the dividend does not change the value of the company."],
        "checks": [check_equal("The value does not depend on the dividend", money(value), money(shares * share_price))]
        if new_investment >= profit - shares * d
        else [],
    }
