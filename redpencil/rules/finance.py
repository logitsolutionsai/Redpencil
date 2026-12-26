"""Cost of capital, projects, working capital, budgets and hedging (CAF-7)."""

from decimal import ROUND_HALF_UP, Decimal
from itertools import combinations

from redpencil.engine import Stop, invalid, money, need
from redpencil.rules import quant

ZERO, ONE, HUNDRED = Decimal(0), Decimal(1), Decimal(100)


def _sum(xs):
    return sum(xs, ZERO)


# --- Cost of capital -------------------------------------------------------------------------------


def cost_of_equity(
    method,
    share_price=None,
    last_dividend=None,
    next_dividend=None,
    growth_percent=None,
    past_dividends=None,
    retention_percent=None,
    return_on_reinvestment_percent=None,
    price_includes_dividend=False,
    risk_free_percent=None,
    beta=None,
    market_return_percent=None,
    market_premium_percent=None,
):
    steps = []
    if method == "capm":
        if risk_free_percent is None or beta is None or (market_return_percent is None) == (market_premium_percent is None):
            raise need(
                "CAPM needs the risk-free rate, beta, and either the market return or the market premium.",
                "risk_free_percent",
                "beta",
                "market_return_percent or market_premium_percent",
            )
        premium = market_premium_percent if market_premium_percent is not None else market_return_percent - risk_free_percent
        cost = risk_free_percent + beta * premium
        return {"result": {"cost_of_equity_percent": cost}, "steps": [f"{risk_free_percent}% + {beta} x {premium}% = {cost}%"]}
    if share_price is None or (last_dividend is None and next_dividend is None):
        raise need("The dividend method needs the share price and a dividend.", "share_price", "last_dividend")
    if growth_percent is None:
        if past_dividends:
            if len(past_dividends) < 2 or min(past_dividends) <= 0:
                raise invalid("Give at least two positive past dividends, oldest first.")
            years = len(past_dividends) - 1
            growth_percent = ((past_dividends[-1] / past_dividends[0]) ** (ONE / years) - 1) * 100
            steps.append(f"Growth = ({past_dividends[-1]} / {past_dividends[0]})^(1/{years}) - 1 = {growth_percent}%")
        elif None not in (retention_percent, return_on_reinvestment_percent):
            growth_percent = retention_percent * return_on_reinvestment_percent / HUNDRED
            steps.append(f"Growth = {retention_percent}% x {return_on_reinvestment_percent}% = {growth_percent}%")
        else:
            raise need("How fast do dividends grow? Give a rate (0 if none), past dividends, or retention and return.", "growth_percent")
    g = growth_percent / HUNDRED
    if price_includes_dividend:
        if last_dividend is None:
            raise need("What dividend is about to be paid?", "last_dividend")
        share_price -= last_dividend
        steps.append(f"Price without the dividend = {share_price}")
    if share_price <= 0:
        raise invalid("The share price must be above zero.")
    coming = next_dividend if next_dividend is not None else last_dividend * (1 + g)
    cost = (coming / share_price + g) * 100
    return {
        "result": {"cost_of_equity_percent": cost, "growth_percent": growth_percent},
        "steps": [*steps, f"{coming} / {share_price} + {growth_percent}% = {cost}%"],
        "assumptions": ["Dividends grow at one rate for ever."],
    }


def cost_of_debt(
    kind,
    interest_percent,
    tax_rate_percent=ZERO,
    market_price=None,
    nominal_value=HUNDRED,
    years=None,
    redemption_value=None,
    payments_per_year=ONE,
):
    keep = 1 - tax_rate_percent / HUNDRED
    if kind == "bank_loan":
        return {
            "result": {"before_tax_percent": interest_percent, "after_tax_percent": interest_percent * keep},
            "steps": [f"{interest_percent}% x (1 - {tax_rate_percent}%)"],
        }
    if market_price is None:
        raise need("What is the market price?", "market_price")
    yearly = nominal_value * interest_percent / HUNDRED
    if kind == "preference_shares":
        cost = yearly / market_price * 100
        return {
            "result": {"before_tax_percent": cost, "after_tax_percent": cost},
            "steps": [f"{yearly} / {market_price} = {cost}%"],
            "assumptions": ["Preference dividends are not deductible for tax. The shares are never redeemed."],
        }
    if kind == "irredeemable":
        cost = yearly / market_price * 100
        return {
            "result": {"before_tax_percent": cost, "after_tax_percent": cost * keep},
            "steps": [f"{yearly} / {market_price} = {cost}%, after tax {cost * keep}%"],
        }
    if years is None:
        raise need("In how many years is the debt redeemed?", "years")
    n, coupon, back = years * payments_per_year, yearly / payments_per_year, nominal_value if redemption_value is None else redemption_value
    if n != n.to_integral_value():
        raise invalid("The time to redemption must be a whole number of interest periods.")

    def rate(c):
        r = quant.irr([-market_price, *[c] * (int(n) - 1), c + back])["result"]["irr_percent"]
        return ((1 + r / HUNDRED) ** payments_per_year - 1) * 100, r * payments_per_year

    if market_price > coupon * n + back:
        raise invalid("The price is above everything the holder will receive.")
    before, quoted = rate(coupon)
    after = rate(coupon * keep)[0]
    return {
        "result": {"before_tax_percent": before, "after_tax_percent": after, "quoted_yield_percent": quoted},
        "steps": [
            f"Rate that makes {coupon} for {n} periods plus {back} worth {market_price} = {before}% a year before tax",
            f"With interest after tax, {coupon * keep}: {after}%",
        ],
        "assumptions": ["Tax is saved when interest is paid. The gain at redemption has no tax effect."],
    }


def wacc(sources):
    value = _sum(s["market_value"] for s in sources)
    if not value:
        raise invalid("The total value is zero.")
    cost = _sum(s["market_value"] * s["cost_percent_after_tax"] for s in sources) / value
    return {
        "result": {
            "wacc_percent": cost,
            "total_value": value,
            "weights_percent": {s["name"]: s["market_value"] / value * 100 for s in sources},
        },
        "steps": [f"{s['name']}: {s['market_value']} / {value} x {s['cost_percent_after_tax']}%" for s in sources] + [f"WACC = {cost}%"],
        "assumptions": ["Use it only for projects with the same risk and financing as the company."],
    }


def beta_analysis(
    risk_free_percent=None,
    market_return_percent=None,
    covariance_with_market=None,
    market_variance=None,
    correlation=None,
    share_deviation=None,
    market_deviation=None,
    returns=None,
    beta=None,
    portfolio=None,
    forecast_return_percent=None,
    ungear=None,
    regear=None,
):
    steps, result = [], {}
    if returns:
        n = len(returns)
        if n < 2:
            raise need("At least two pairs of returns are needed.", "returns")
        mean = lambda k: _sum(r[k] for r in returns) / n  # noqa: E731
        ms, mm = mean("share"), mean("market")
        covariance_with_market, market_variance = (
            _sum((r["share"] - ms) * (r["market"] - mm) for r in returns),
            _sum((r["market"] - mm) ** 2 for r in returns),
        )
    if beta is None and None not in (covariance_with_market, market_variance):
        if not market_variance:
            raise invalid("The market does not vary, so there is no beta.")
        beta = covariance_with_market / market_variance
        steps.append(f"Beta = covariance / market variance = {beta}")
    if beta is None and None not in (correlation, share_deviation, market_deviation):
        beta = correlation * share_deviation / market_deviation
        steps.append(f"Beta = {correlation} x {share_deviation} / {market_deviation} = {beta}")
    if portfolio:
        whole = _sum(p["value"] for p in portfolio)
        beta = _sum(p["value"] * p["beta"] for p in portfolio) / whole
        steps.append(f"Portfolio beta = {beta}")
    if beta is None:
        raise need("Give a beta, or the figures to find it.", "beta")
    result["beta"] = beta
    for name, g in (("asset_beta", ungear), ("geared_beta", regear)):
        if g:
            factor = 1 + g["debt"] * (1 - g.get("tax_rate_percent", ZERO) / HUNDRED) / g["equity"]
            beta = beta / factor if name == "asset_beta" else beta * factor
            result[name] = beta
            steps.append(f"{name.replace('_', ' ').capitalize()} = {beta} (factor {factor})")
    if None not in (risk_free_percent, market_return_percent):
        fair = risk_free_percent + beta * (market_return_percent - risk_free_percent)
        result["required_return_percent"] = fair
        steps.append(f"Required return = {risk_free_percent}% + {beta} x ({market_return_percent}% - {risk_free_percent}%) = {fair}%")
        if forecast_return_percent is not None:
            alpha = forecast_return_percent - fair
            result |= {
                "alpha_percent": alpha,
                "view": "underpriced: buy" if alpha > 0 else "overpriced: sell" if alpha < 0 else "fairly priced",
            }
    return {
        "result": result,
        "steps": steps,
        "assumptions": ["Beta measures only market risk. Risk of one company alone can be removed by spreading investments."]
        + (["Debt is taken to have a beta of zero."] if ungear or regear else []),
    }


# --- Projects --------------------------------------------------------------------------------------


def project_appraisal(
    initial_cost,
    years,
    lines,
    discount_rate_percent,
    inflation_percent=None,
    rate_is_real=False,
    tax_rate_percent=ZERO,
    tax_delay_years=0,
    tax_depreciation=None,
    residual_value=ZERO,
    working_capital=None,
):
    n, delay = int(years), int(tax_delay_years)
    if rate_is_real:
        if inflation_percent is None:
            raise need("A real rate needs the general inflation rate.", "inflation_percent")
        discount_rate_percent = ((1 + discount_rate_percent / HUNDRED) * (1 + inflation_percent / HUNDRED) - 1) * 100
    end = n + (delay if tax_rate_percent else 0)
    table, taxable = {"Initial cost": [-initial_cost] + [ZERO] * end}, [ZERO] * (n + 1)
    for x in lines:
        if "amounts" in x:
            if len(x["amounts"]) != n:
                raise invalid(f"{x['name']}: give one amount for each of the {n} years.")
            flows = list(x["amounts"])
        elif "yearly_amount" in x:
            g = 1 + x.get("growth_percent", ZERO) / HUNDRED
            flows = [x["yearly_amount"] * g ** (t if x.get("in_todays_prices") else t - 1) for t in range(1, n + 1)]
        else:
            raise need(f"{x['name']}: give amounts for each year or one yearly amount.", "amounts or yearly_amount")
        table[x["name"]] = [ZERO, *flows] + [ZERO] * (end - n)
        if x.get("taxable", True):
            for t, v in enumerate(flows, 1):
                taxable[t] += v
    if residual_value:
        table["Residual value"] = [residual_value if t == n else ZERO for t in range(end + 1)]
    notes = []
    if tax_rate_percent:
        method = tax_depreciation or {"method": "none"}
        if method["method"] == "straight_line":
            allow = [(initial_cost - residual_value) / n] * n
        elif method["method"] == "reducing_balance":
            if "rate_percent" not in method:
                raise need("What is the yearly tax depreciation rate?", "tax_depreciation.rate_percent")
            left, allow = initial_cost, []
            for _ in range(n):
                allow.append(left * method["rate_percent"] / HUNDRED)
                left -= allow[-1]
        elif method["method"] == "amounts":
            allow = [*method.get("amounts", [])][:n]
            allow += [ZERO] * (n - len(allow))
        else:
            allow = [ZERO] * n
            notes.append("No tax depreciation was given, so none is deducted.")
        if method["method"] != "none":
            allow[-1] += initial_cost - _sum(allow) - residual_value  # balancing figure on disposal
            if allow[-1] < 0:
                notes.append("The asset sells for more than its tax value, so the last year has a taxable gain.")
        tax = [ZERO] * (end + 1)
        for t in range(1, n + 1):
            tax[t + delay] -= (taxable[t] - allow[t - 1]) * tax_rate_percent / HUNDRED
        table["Tax"] = tax
        table_allow = allow
        notes.append("Tax losses are used at once against other profits.")
    if working_capital:
        if len(working_capital) > n:
            raise invalid("Give the level of working capital at time 0, 1, 2 ... up to the year before the last.")
        level = [*working_capital, *[working_capital[-1]] * (n - len(working_capital)), ZERO]
        table["Working capital"] = [-(level[t] - (level[t - 1] if t else ZERO)) if t <= n else ZERO for t in range(end + 1)]
    net = [_sum(row[t] for row in table.values()) for t in range(end + 1)]
    worth = quant.npv(discount_rate_percent, net)["result"]
    result = {
        "npv": worth["npv"],
        "decision": "accept" if worth["npv"] > 0 else "reject" if worth["npv"] < 0 else "break even",
        "discount_rate_percent": discount_rate_percent,
        "net_cash_flows": [money(x) for x in net],
        "present_values": [r["present_value"] for r in worth["table"]],
        "table": {k: [money(x) for x in v] for k, v in table.items()},
    }
    if tax_rate_percent:
        result["tax_depreciation"] = [money(x) for x in table_allow]
    try:
        rates = quant.irr(net)["result"]
        result["irr_percent"] = rates["irr_percent"]
    except Stop:
        result["irr_percent"] = None
    return {
        "result": result,
        "steps": [f"{k}: {', '.join(str(money(x)) for x in v)}" for k, v in table.items()]
        + [f"Net: {', '.join(str(money(x)) for x in net)}", f"NPV at {discount_rate_percent}% = {worth['npv']}"],
        "assumptions": [
            "Cash flows fall at the end of each year and include price rises.",
            "Leave out interest, sunk costs and shared overheads.",
            *notes,
        ],
    }


def capital_rationing(projects, budget, divisible=True, exclusive=()):
    for g in exclusive:
        if any(x not in {p["name"] for p in projects} for x in g):
            raise invalid("exclusive names a project that is not listed.")
    good = [p for p in projects if p["npv"] > 0]
    if divisible:
        if exclusive:
            raise Stop(
                "not_covered", "Projects that can be split and also exclude each other are not covered. Compare the choices one by one."
            )
        ranked, left, plan = sorted(good, key=lambda p: -p["npv"] / p["investment"]), budget, []
        for p in ranked:
            part = min(left / p["investment"], ONE)
            if part:
                plan.append({"name": p["name"], "share_percent": part * 100, "investment": part * p["investment"], "npv": part * p["npv"]})
            left -= part * p["investment"]
        steps = [f"{p['name']}: NPV {p['npv']} / {p['investment']} = {p['npv'] / p['investment']}" for p in ranked]
    else:
        if len(good) > 18:
            raise Stop("not_covered", "Up to 18 projects can be compared when they cannot be split.")
        best = max(
            (
                c
                for k in range(len(good) + 1)
                for c in combinations(good, k)
                if _sum(p["investment"] for p in c) <= budget and all(len([p for p in c if p["name"] in g]) <= 1 for g in exclusive)
            ),
            key=lambda c: _sum(p["npv"] for p in c),
        )
        plan = [{"name": p["name"], "share_percent": HUNDRED, "investment": p["investment"], "npv": p["npv"]} for p in best]
        left, steps = budget - _sum(p["investment"] for p in best), ["Every combination within the budget was compared"]
    return {
        "result": {"plan": plan, "total_npv": _sum(p["npv"] for p in plan), "money_left": left},
        "steps": steps + [f"{p['name']}: {p['share_percent']}%, NPV {p['npv']}" for p in plan],
        "assumptions": [
            "Money is short in one period only.",
            "Projects can be done in part." if divisible else "Projects are all or nothing.",
        ],
    }


def replacement_cycle(cost, discount_rate_percent, running_costs, resale_values):
    if len(resale_values) != len(running_costs):
        raise invalid("Give one running cost and one resale value for each year.")
    r, rows, worth = discount_rate_percent / HUNDRED, [], cost
    for n, (run, sale) in enumerate(zip(running_costs, resale_values), 1):
        worth += run / (1 + r) ** n
        pv = worth - sale / (1 + r) ** n
        factor = (1 - (1 + r) ** -n) / r if r else Decimal(n)
        rows.append({"replace_every_years": n, "present_value_of_costs": money(pv), "equivalent_annual_cost": money(pv / factor)})
    best = min(rows, key=lambda x: x["equivalent_annual_cost"])
    return {
        "result": {
            "best_cycle_years": best["replace_every_years"],
            "equivalent_annual_cost": best["equivalent_annual_cost"],
            "options": rows,
        },
        "steps": [
            f"Every {x['replace_every_years']} years: {x['present_value_of_costs']} / annuity factor = {x['equivalent_annual_cost']} a year"
            for x in rows
        ],
        "assumptions": ["The asset is replaced by the same kind for ever, at the same prices."],
    }


# --- Working capital -------------------------------------------------------------------------------


def working_capital_need(revenue, items, cash_balance=ZERO, days_in_year=Decimal(365)):
    rows, sign = [], {"asset": 1, "liability": -1}
    for i in items:
        amount = revenue * i["percent_of_revenue"] / HUNDRED * i["days"] / days_in_year
        rows.append({"name": i["name"], "amount": money(amount), "kind": i["kind"]})
    whole = _sum(sign[r["kind"]] * r["amount"] for r in rows) + cash_balance
    cycle = _sum(sign[i["kind"]] * i["days"] for i in items)
    return {
        "result": {"working_capital_needed": whole, "cash_cycle_days": cycle, "items": rows},
        "steps": [f"{r['name']}: {r['amount']}" for r in rows] + [f"Needed = {whole}"],
        "assumptions": ["Sales and costs are even over the year."],
    }


def early_payment_discount(discount_percent, discount_days, full_days, borrowing_rate_percent=None, days_in_year=Decimal(365)):
    if full_days <= discount_days:
        raise invalid("The full period must be longer than the discount period.")
    each, times = discount_percent / (HUNDRED - discount_percent), days_in_year / (full_days - discount_days)
    simple, compound = each * times * 100, ((1 + each) ** times - 1) * 100
    result = {"annual_cost_percent": compound, "simple_annual_cost_percent": simple}
    if borrowing_rate_percent is not None:
        result["customer_should"] = "take the discount" if compound > borrowing_rate_percent else "pay on the last day"
    return {
        "result": result,
        "steps": [
            f"{discount_percent} / {HUNDRED - discount_percent} for {full_days - discount_days} days",
            f"{times} such periods a year: {simple}% simple, {compound}% compound",
        ],
        "assumptions": ["For the seller, the same percent is the cost of offering the discount."],
    }


def credit_policy(
    current_sales,
    current_days,
    finance_rate_percent,
    new_days,
    new_sales=None,
    contribution_percent=ZERO,
    current_bad_debt_percent=ZERO,
    new_bad_debt_percent=ZERO,
    discount_percent=ZERO,
    sales_taking_discount_percent=ZERO,
    extra_yearly_costs=ZERO,
    value_receivables_at_variable_cost=False,
    days_in_year=Decimal(365),
):
    new_sales = current_sales if new_sales is None else new_sales
    scale = 1 - contribution_percent / HUNDRED if value_receivables_at_variable_cost else ONE
    old, new = current_sales * current_days / days_in_year, new_sales * new_days / days_in_year
    lines = {
        "Contribution on extra sales": (new_sales - current_sales) * contribution_percent / HUNDRED,
        "Finance cost of receivables": (old - new) * scale * finance_rate_percent / HUNDRED,
        "Bad debts": current_sales * current_bad_debt_percent / HUNDRED - new_sales * new_bad_debt_percent / HUNDRED,
        "Discounts given": -new_sales * sales_taking_discount_percent / HUNDRED * discount_percent / HUNDRED,
        "Other costs": -extra_yearly_costs,
    }
    lines = {k: money(v) for k, v in lines.items()}
    net = _sum(lines.values())
    return {
        "result": {
            "net_benefit": net,
            "worthwhile": net > 0,
            "receivables_before": money(old),
            "receivables_after": money(new),
            "effects": lines,
        },
        "steps": [f"{k}: {v}" for k, v in lines.items()] + [f"Net yearly benefit = {net}"],
        "assumptions": [
            "new_days is the average over all customers, with those who pay early.",
            "Receivables are valued at " + ("variable cost." if value_receivables_at_variable_cost else "selling price."),
        ],
    }


def factoring(
    credit_sales,
    current_days,
    factor_days,
    fee_percent,
    finance_rate_percent,
    advance_percent=ZERO,
    advance_rate_percent=ZERO,
    costs_saved=ZERO,
    bad_debts_saved=ZERO,
    days_in_year=Decimal(365),
):
    before, after = credit_sales * current_days / days_in_year, credit_sales * factor_days / days_in_year
    advance = after * advance_percent / HUNDRED
    lines = {
        "Fee": -credit_sales * fee_percent / HUNDRED,
        "Costs saved": costs_saved,
        "Bad debts saved": bad_debts_saved,
        "Finance cost before": before * finance_rate_percent / HUNDRED,
        "Interest on the advance": -advance * advance_rate_percent / HUNDRED,
        "Finance cost of the rest": -(after - advance) * finance_rate_percent / HUNDRED,
    }
    lines = {k: money(v) for k, v in lines.items()}
    net = _sum(lines.values())
    return {
        "result": {"net_benefit": net, "worthwhile": net > 0, "advance": money(advance), "effects": lines},
        "steps": [f"{k}: {v}" for k, v in lines.items()] + [f"Net yearly benefit = {net}"],
        "assumptions": ["Bad debts saved count only if the factor carries the risk (without recourse)."],
    }


def cash_model(
    model, transaction_cost, interest_rate_percent, yearly_cash_need=None, daily_variance=None, lower_limit=ZERO, days_in_year=Decimal(365)
):
    i = interest_rate_percent / HUNDRED
    if model == "baumol":
        if yearly_cash_need is None:
            raise need("How much cash is needed in the year?", "yearly_cash_need")
        q = (2 * transaction_cost * yearly_cash_need / i).sqrt()
        return {
            "result": {
                "transfer_amount": q,
                "transfers_per_year": yearly_cash_need / q,
                "average_cash": q / 2,
                "yearly_cost": yearly_cash_need / q * transaction_cost + q / 2 * i,
            },
            "steps": [f"Transfer = square root of (2 x {transaction_cost} x {yearly_cash_need} / {i}) = {q}"],
            "assumptions": ["Cash is used at a steady rate."],
        }
    if daily_variance is None:
        raise need("What is the variance of daily cash flows (standard deviation squared)?", "daily_variance")
    spread = 3 * (Decimal(3) / 4 * transaction_cost * daily_variance / (i / days_in_year)) ** (ONE / 3)
    return {
        "result": {"spread": spread, "upper_limit": lower_limit + spread, "return_point": lower_limit + spread / 3},
        "steps": [
            f"Spread = 3 x (3/4 x {transaction_cost} x {daily_variance} / daily interest)^(1/3) = {spread}",
            f"Return point = {lower_limit} + spread / 3",
        ],
        "assumptions": ["At the upper limit invest cash, and at the lower limit sell investments, each time back to the return point."],
    }


# --- Budgets ---------------------------------------------------------------------------------------


def cash_budget(periods, opening_balance, receipts=(), payments=(), minimum_balance=ZERO):
    n = len(periods)

    def spread(x):
        if "pattern_percent" not in x:
            if len(x["amounts"]) != n:
                raise invalid(f"{x['name']}: give one amount for each period.")
            return list(x["amounts"])
        before = x.get("amounts_before", [])
        if len(before) < len(x["pattern_percent"]) - 1:
            raise need(
                f"{x['name']}: the amounts of the {len(x['pattern_percent']) - 1} earlier periods are needed, oldest first.",
                "amounts_before",
            )
        if _sum(x["pattern_percent"]) > 100:
            raise invalid(f"{x['name']}: the pattern adds up to more than 100%.")
        if len(x["amounts"]) < n:
            raise invalid(f"{x['name']}: give one amount for each period.")
        series, k = [*before, *x["amounts"]], len(before)
        return [_sum(series[k + t - lag] * p / HUNDRED for lag, p in enumerate(x["pattern_percent"])) for t in range(n)]

    money_in, money_out = {x["name"]: spread(x) for x in receipts}, {x["name"]: spread(x) for x in payments}
    balance, rows = opening_balance, []
    for t, name in enumerate(periods):
        a, b = _sum(v[t] for v in money_in.values()), _sum(v[t] for v in money_out.values())
        opening, balance = balance, balance + a - b
        rows.append(
            {
                "period": name,
                "opening": opening,
                "receipts": a,
                "payments": b,
                "net": a - b,
                "closing": balance,
                "short_of_minimum": max(minimum_balance - balance, ZERO),
            }
        )
    lowest = min(rows, key=lambda r: r["closing"])
    return {
        "result": {
            "periods": rows,
            "receipts": money_in,
            "payments": money_out,
            "closing_balance": balance,
            "lowest_balance": lowest["closing"],
            "lowest_in": lowest["period"],
            "finance_needed": max(r["short_of_minimum"] for r in rows),
        },
        "steps": [f"{r['period']}: {r['opening']} + {r['receipts']} - {r['payments']} = {r['closing']}" for r in rows],
        "assumptions": ["Leave out depreciation, bad debts and other items without cash."],
    }


def production_budget(
    sales_units,
    opening_finished_goods,
    closing_finished_goods=None,
    closing_percent_of_next_sales=None,
    materials=(),
    labour_hours_per_unit=ZERO,
    labour_rate=ZERO,
    variable_overhead_per_hour=ZERO,
):
    if (closing_finished_goods is None) == (closing_percent_of_next_sales is None):
        raise need(
            "Give the closing stock of each period, or its percent of next period's sales.",
            "closing_finished_goods or closing_percent_of_next_sales",
        )
    n = len(closing_finished_goods) if closing_finished_goods is not None else len(sales_units) - 1
    if not 0 < n <= len(sales_units):
        raise need("Sales of one period more are needed to find the last closing stock.", "sales_units")
    stock, made, rows = opening_finished_goods, [], []
    for t in range(n):
        close = (
            closing_finished_goods[t]
            if closing_finished_goods is not None
            else sales_units[t + 1] * closing_percent_of_next_sales / HUNDRED
        )
        units = sales_units[t] + close - stock
        if units < 0:
            raise invalid(f"Period {t + 1}: stock is more than enough, so production would be negative.")
        made.append(units)
        hours = units * labour_hours_per_unit
        rows.append(
            {
                "period": t + 1,
                "sales": sales_units[t],
                "opening": stock,
                "closing": close,
                "production": units,
                "labour_hours": hours,
                "labour_cost": hours * labour_rate,
                "variable_overhead": hours * variable_overhead_per_hour,
            }
        )
        stock = close
    buys = []
    for m in materials:
        held = m.get("opening_stock", ZERO)
        if "closing_stock" in m:
            ends = m["closing_stock"]
        elif "closing_percent_of_next_use" in m:
            ends = [made[t + 1] * m["quantity_per_unit"] * m["closing_percent_of_next_use"] / HUNDRED for t in range(n - 1)]
        else:
            ends = [ZERO] * n
        for t, end in enumerate(ends[:n]):
            use = made[t] * m["quantity_per_unit"]
            buys.append(
                {
                    "period": t + 1,
                    "material": m["name"],
                    "used": use,
                    "purchases": use + end - held,
                    "cost": (use + end - held) * m["price"],
                }
            )
            held = end
    return {
        "result": {"production": rows, "purchases": buys},
        "steps": [f"Period {r['period']}: make {r['sales']} + {r['closing']} - {r['opening']} = {r['production']}" for r in rows]
        + [f"Period {b['period']}, {b['material']}: buy {b['purchases']} for {b['cost']}" for b in buys],
        "assumptions": [
            "Purchases of the last period need the next period's production, so they are left out unless closing_stock is given."
        ]
        if any("closing_percent_of_next_use" in m for m in materials)
        else [],
    }


def flexible_budget(budgeted_units, actual_units, lines):
    rows, sums = [], {"original": ZERO, "flexed": ZERO, "actual": ZERO}
    for x in lines:
        per, fixed, sign = x.get("per_unit", ZERO), x.get("fixed", ZERO), 1 if x["kind"] == "income" else -1
        row = {"name": x["name"], "original": budgeted_units * per + fixed, "flexed": actual_units * per + fixed, "actual": x["actual"]}
        row["variance"] = sign * (row["actual"] - row["flexed"])
        row["type"] = "favourable" if row["variance"] > 0 else "adverse" if row["variance"] < 0 else "none"
        rows.append(row)
        for k in sums:
            sums[k] += sign * row[k]
    return {
        "result": {
            "lines": rows,
            "original_profit": sums["original"],
            "flexed_profit": sums["flexed"],
            "actual_profit": sums["actual"],
            "volume_effect": sums["flexed"] - sums["original"],
            "price_and_cost_effect": sums["actual"] - sums["flexed"],
        },
        "steps": [f"{r['name']}: flexed {r['flexed']}, actual {r['actual']}, {abs(r['variance'])} {r['type']}" for r in rows],
    }


# --- Hedging ---------------------------------------------------------------------------------------


def _whole(x):
    return x.to_integral_value(ROUND_HALF_UP)


def currency_hedge(
    direction, amount, months, spot_rate, forward_rate=None, money_market=None, futures=None, option=None, spot_at_settlement=None
):
    """All rates are home currency for one unit of foreign currency."""
    pay, ways, steps, part = direction == "payment", {}, [], months / 12
    if forward_rate is not None:
        ways["forward"] = amount * forward_rate
        steps.append(f"Forward: {amount} x {forward_rate} = {money(ways['forward'])}")
    if money_market:
        names = (
            ("foreign_deposit_rate_percent", "home_borrowing_rate_percent")
            if pay
            else ("foreign_borrowing_rate_percent", "home_deposit_rate_percent")
        )
        gaps = [k for k in names if k not in money_market]
        if gaps:
            raise need(f"A money market hedge of a {direction} needs: {', '.join(gaps)}.", *gaps)
        now = amount / (1 + money_market[names[0]] / HUNDRED * part)
        home = now * spot_rate
        ways["money_market"] = home * (1 + money_market[names[1]] / HUNDRED * part)
        steps.append(
            f"Money market: {'deposit' if pay else 'borrow'} {money(now)} foreign, {money(home)} home today, worth {money(ways['money_market'])} in {months} months"
        )
    if futures:
        contracts = _whole(amount / futures["contract_size"])
        if spot_at_settlement is None:
            raise need("What is the spot rate when the futures are closed?", "spot_at_settlement")
        if "price_at_close" in futures:
            close = futures["price_at_close"]
        elif "months_to_expiry_now" in futures:
            left = futures["months_to_expiry_now"] - months
            if left < 0:
                raise invalid("The futures contract ends before the payment date.")
            close = spot_at_settlement - (spot_rate - futures["price_now"]) * left / futures["months_to_expiry_now"]
            steps.append(f"Futures price at close from the shrinking basis = {close}")
        else:
            raise need("Give the futures price at close, or the months to its expiry.", "futures.price_at_close")
        gain = (close - futures["price_now"]) * contracts * futures["contract_size"] * (1 if pay else -1)
        ways["futures"] = amount * spot_at_settlement - gain if pay else amount * spot_at_settlement + gain
        steps.append(
            f"Futures: {'buy' if pay else 'sell'} {contracts} contracts at {futures['price_now']}, close at {close}, gain {money(gain)}"
        )
    if option:
        cost = option.get("premium_per_unit", ZERO) * amount * (1 + option.get("premium_finance_rate_percent", ZERO) / HUNDRED * part)
        if spot_at_settlement is None:
            use, rate = True, option["strike_rate"]
            steps.append("No later spot rate was given, so the option shows its worst case")
        else:
            use = spot_at_settlement > option["strike_rate"] if pay else spot_at_settlement < option["strike_rate"]
            rate = option["strike_rate"] if use else spot_at_settlement
        ways["option"] = amount * rate + cost if pay else amount * rate - cost
        steps.append(
            f"Option to {'buy' if pay else 'sell'} at {option['strike_rate']}: {'used' if use else 'left to lapse'}, premium {money(cost)}"
        )
    if not ways and spot_at_settlement is None:
        raise need("Give the figures for at least one hedge.", "forward_rate", "money_market", "futures", "option")
    if spot_at_settlement is not None:
        ways["no_hedge"] = amount * spot_at_settlement
        steps.append(f"Without a hedge: {money(ways['no_hedge'])}")
    ways = {k: money(v) for k, v in ways.items()}
    hedges = {k: v for k, v in ways.items() if k != "no_hedge"}
    best = (min if pay else max)(hedges, key=hedges.get) if hedges else None
    return {
        "result": {"home_currency": ways, "effective_rates": {k: v / amount for k, v in ways.items()}, "best_hedge": best},
        "steps": steps,
        "assumptions": [
            "Rates are home currency for one unit of foreign currency. Buy at the bank's higher rate and sell at its lower one.",
            "Interest rates are yearly and simple. Margin payments and rounding of contracts are not hedged further.",
        ],
    }


def interest_hedge(
    direction, amount, loan_months, market_rate_at_start_percent, spread_percent=ZERO, fra_rate_percent=None, futures=None, option=None
):
    """What a borrower pays or a depositor earns, at one future market rate."""
    borrow, part = direction == "borrowing", loan_months / 12
    sign = 1 if borrow else -1
    actual = amount * (market_rate_at_start_percent + (spread_percent if borrow else -spread_percent)) / HUNDRED * part
    ways, steps = (
        {"no_hedge": actual},
        [
            f"Interest at {market_rate_at_start_percent}% {'+' if borrow else '-'} {spread_percent}% for {loan_months} months = {money(actual)}"
        ],
    )
    if fra_rate_percent is not None:
        gain = (market_rate_at_start_percent - fra_rate_percent) / HUNDRED * amount * part * sign
        ways["fra"] = actual - gain * sign
        steps.append(f"FRA at {fra_rate_percent}%: bank {'pays' if gain >= 0 else 'receives'} {money(abs(gain))}")
    if futures:
        length = futures.get("contract_months", Decimal(3))
        contracts = _whole(amount / futures["contract_size"] * loan_months / length)
        close = futures.get("price_at_close", HUNDRED - market_rate_at_start_percent)
        if "price_at_close" not in futures:
            steps.append("Futures price at close taken as 100 less the market rate (no basis left)")
        gain = (futures["price_now"] - close) / HUNDRED * futures["contract_size"] * length / 12 * contracts * sign
        ways["futures"] = actual - gain * sign
        steps.append(f"{'Sell' if borrow else 'Buy'} {contracts} futures at {futures['price_now']}, close at {close}: gain {money(gain)}")
    if option:
        better = max(sign * (market_rate_at_start_percent - option["strike_rate_percent"]), ZERO)
        cost = (
            option["premium_percent_a_year"] / HUNDRED * amount * part
            if "premium_percent_a_year" in option
            else option.get("premium", ZERO)
        )
        gain = better / HUNDRED * amount * part - cost
        ways["option"] = actual - gain * sign
        steps.append(
            f"{'Cap' if borrow else 'Floor'} at {option['strike_rate_percent']}%: {'used' if better else 'left to lapse'}, premium {money(cost)}, net {money(gain)}"
        )
    ways = {k: money(v) for k, v in ways.items()}
    return {
        "result": {
            "interest": ways,
            "effective_rates_percent": {k: v / amount / part * 100 for k, v in ways.items()},
            "best": (min if borrow else max)(ways, key=ways.get),
        },
        "steps": steps,
        "assumptions": [
            "Run it again for each possible future rate.",
            "An FRA is settled at the start of the loan at a discounted amount, which is worth the figure shown at the end.",
        ],
    }


# --- Strategy --------------------------------------------------------------------------------------


def growth_share_matrix(products, growth_cut_percent=Decimal(10), share_cut=ONE):
    rows = []
    for p in products:
        if not p["largest_rival_share"]:
            raise invalid(f"{p['name']}: the largest rival's share must be above zero.")
        share = p["market_share"] / p["largest_rival_share"]
        fast, strong = p["market_growth_percent"] >= growth_cut_percent, share >= share_cut
        place = {(True, True): "star", (True, False): "question mark", (False, True): "cash cow", (False, False): "dog"}[fast, strong]
        rows.append(
            {
                "name": p["name"],
                "relative_market_share": share,
                "place": place,
                "usual_strategy": {
                    "star": "invest to keep the lead",
                    "question mark": "build share or leave",
                    "cash cow": "hold and take cash",
                    "dog": "harvest or sell",
                }[place],
            }
        )
    return {
        "result": {"products": rows},
        "steps": [f"{r['name']}: relative share {r['relative_market_share']}, {r['place']}" for r in rows],
        "assumptions": [f"Limits: market growth of {growth_cut_percent}% and relative share of {share_cut}."],
    }
