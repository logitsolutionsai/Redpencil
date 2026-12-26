"""Start-ups, subscription business, insurance reserves and life cover, financial strength and forecasting."""

from decimal import Decimal

from redpencil.engine import check_equal, invalid, need
from redpencil.rules.fixed_income import _sum

ZERO, ONE, HUNDRED = Decimal(0), Decimal(1), Decimal(100)


# --- Start-ups -------------------------------------------------------------------------------------------------------


def funding_round(holders, investment, pre_money, option_pool_percent=None, notes=()):
    """Price per share when safes and notes convert and an option pool is topped up before the new money comes in."""
    issued = _sum(h["shares"] for h in holders)
    pool = _sum(h["shares"] for h in holders if h.get("option_pool"))
    share_new = investment / (pre_money + investment)
    # Post-money safes own amount / cap (or their discount value) of the company just before the new money.
    fixed = [(n, n["amount"] + n.get("interest", ZERO)) for n in notes]

    def split(price):
        """Shares of each note at this price."""
        out = []
        for n, owed in fixed:
            by_discount = price * (1 - n.get("discount_percent", ZERO) / HUNDRED)
            offers = [by_discount]
            if "cap" in n and n["cap_type"] == "pre_money":
                offers.append(n["cap"] / issued)
            out.append((owed, offers))
        return out

    before = None
    price = pre_money / issued
    for _ in range(500):
        parts = split(price)
        shares = [ZERO] * len(parts)
        for i, (owed, offers) in enumerate(parts):
            shares[i] = owed / min(offers)
        posts = [(i, owed / n["cap"]) for i, (n, owed) in enumerate(fixed) if "cap" in n and n["cap_type"] == "post_money"]
        # Safes with a post-money cap share the company as it stands with all notes converted.
        chosen = {}
        for i, part in posts:
            chosen[i] = part
        while True:
            taken = _sum(chosen.values())
            if taken >= 1:
                raise invalid("The safes take the whole company.")
            base = issued + _sum(s for i, s in enumerate(shares) if i not in chosen)
            company = base / (1 - taken)
            worse = [i for i, part in chosen.items() if part * company < fixed[i][1] / min(parts[i][1])]
            if not worse:
                break
            for i in worse:  # the discount gives this holder more
                del chosen[i]
        for i, part in chosen.items():
            shares[i] = part * company
        existing = issued + _sum(shares)
        if option_pool_percent is None:
            added = ZERO
        else:  # pool as a share of the company after the round
            p = option_pool_percent / HUNDRED
            if p + share_new >= 1:
                raise invalid("The pool and the new investor take the whole company.")
            total = (existing - pool) / (1 - p - share_new)
            added = max(p * total - pool, ZERO)
        full = existing + added
        new_price = pre_money / full
        if before is not None and abs(new_price - price) <= price * Decimal("1e-18"):
            break
        before, price = price, new_price
    bought = investment / price
    total = full + bought
    rows = [{"name": h["name"], "shares": h["shares"], "percent": h["shares"] / total * HUNDRED} for h in holders]
    rows += [{"name": n["name"], "shares": s, "percent": s / total * HUNDRED} for (n, _), s in zip(fixed, shares)]
    if added:
        rows.append({"name": "New options", "shares": added, "percent": added / total * HUNDRED})
    rows.append({"name": "New investor", "shares": bought, "percent": bought / total * HUNDRED})
    return {
        "result": {"price_per_share": price, "post_money": pre_money + investment, "total_shares": total, "holders": rows},
        "steps": [
            f"Shares before the new money, with notes and pool = {full}",
            f"Price = {pre_money} / {full} = {price}",
            f"New investor gets {investment} / {price} = {bought} shares",
        ],
        "checks": [check_equal("The holdings add up to 100%", _sum(r["percent"] for r in rows), HUNDRED)],
        "assumptions": ["Notes and the larger pool come out of the pre-money value, so existing holders bear them. Shares are not rounded."]
        + (["Each note takes the better of its cap and its discount, not both."] if notes else []),
    }


def exit_waterfall(proceeds, classes, common_shares):
    """Who gets what when a company is sold: preferences by rank, then conversion where that pays more."""
    names = [c["name"] for c in classes]
    if len(set(names)) != len(names):
        raise invalid("Give each class its own name.")

    def pay(converted):
        left, out = proceeds, {}
        ranks = sorted({c["rank"] for c in classes}, reverse=False)
        for rank in ranks:
            group = [c for c in classes if c["rank"] == rank and c["name"] not in converted]
            claims = {c["name"]: c["invested"] * c.get("multiple", ONE) for c in group}
            due = _sum(claims.values())
            part = min(left / due, ONE) if due else ZERO
            for name, x in claims.items():
                out[name] = x * part
            left -= due * part
        capped, sharing = {}, {c["name"]: c for c in classes if c["name"] in converted or c.get("participating")}
        while True:
            shares = common_shares + _sum(c["shares"] for n, c in sharing.items() if n not in capped)
            rest = left - _sum(capped.values())
            each = rest / shares
            over = [
                n
                for n, c in sharing.items()
                if n not in capped
                and n not in converted
                and "cap_multiple" in c
                and out.get(n, ZERO) + each * c["shares"] > c["invested"] * c["cap_multiple"]
            ]
            if not over:
                break
            for n in over:
                capped[n] = max(sharing[n]["invested"] * sharing[n]["cap_multiple"] - out[n], ZERO)
        for n, c in sharing.items():
            out[n] = out.get(n, ZERO) + capped.get(n, each * c["shares"])
        out["common"] = each * common_shares
        return out

    converted = set()
    order = sorted(
        (c for c in classes if not c.get("participating") or "cap_multiple" in c),
        key=lambda c: c["invested"] * c.get("cap_multiple" if c.get("participating") else "multiple", ONE) / c["shares"],
    )
    for c in order:  # the class that gives up least per share converts first
        trial = converted | {c["name"]}
        if pay(trial)[c["name"]] > pay(converted)[c["name"]]:
            converted = trial
    paid = pay(converted)
    rows = [
        {"name": c["name"], "gets": paid[c["name"]], "converts": c["name"] in converted, "times_invested": paid[c["name"]] / c["invested"]}
        for c in classes
    ]
    return {
        "result": {"classes": rows, "common": paid["common"], "common_per_share": paid["common"] / common_shares},
        "steps": [f"{r['name']}: {'converts to common' if r['converts'] else 'keeps its preference'} and gets {r['gets']}" for r in rows]
        + [f"Common shares get {paid['common']}"],
        "checks": [check_equal("All proceeds are paid out", _sum(paid.values()), proceeds)],
        "assumptions": ["Debt, fees and unpaid dividends are already taken off the proceeds. Rank 1 is paid first."],
    }


def venture_value(exit_value, years, target_return_percent, investment, later_dilution_percent=ZERO):
    post = exit_value * (1 - later_dilution_percent / HUNDRED) / (1 + target_return_percent / HUNDRED) ** years
    if post <= investment:
        raise invalid("At this return the company is worth less than the investment.")
    return {
        "result": {
            "post_money": post,
            "pre_money": post - investment,
            "stake_now_percent": investment / post * HUNDRED,
            "stake_at_exit_percent": investment / post * (HUNDRED - later_dilution_percent),
            "multiple_needed": (1 + target_return_percent / HUNDRED) ** years,
        },
        "steps": [
            f"Post-money = {exit_value} x (1 - {later_dilution_percent}%) / (1 + {target_return_percent}%)^{years} = {post}",
            f"Pre-money = {post} - {investment} = {post - investment}",
        ],
    }


def subscription(
    customers_at_start,
    revenue_at_start,
    new_customers=ZERO,
    lost_customers=ZERO,
    new_revenue=ZERO,
    expansion_revenue=ZERO,
    contraction_revenue=ZERO,
    lost_revenue=ZERO,
    gross_margin_percent=None,
    sales_and_marketing=None,
    cash=None,
    net_burn=None,
    profit_margin_percent=None,
    growth_percent=None,
):
    end = revenue_at_start + new_revenue + expansion_revenue - contraction_revenue - lost_revenue
    if lost_customers > customers_at_start or contraction_revenue + lost_revenue > revenue_at_start:
        raise invalid("More was lost than there was at the start.")
    churn, per = lost_customers / customers_at_start, revenue_at_start / customers_at_start
    out = {
        "monthly_revenue_at_end": end,
        "yearly_run_rate": end * 12,
        "customers_at_end": customers_at_start + new_customers - lost_customers,
        "customer_churn_percent": churn * HUNDRED,
        "revenue_churn_percent": (contraction_revenue + lost_revenue) / revenue_at_start * HUNDRED,
        "net_revenue_retention_percent": (revenue_at_start + expansion_revenue - contraction_revenue - lost_revenue)
        / revenue_at_start
        * HUNDRED,
        "gross_revenue_retention_percent": (revenue_at_start - contraction_revenue - lost_revenue) / revenue_at_start * HUNDRED,
        "revenue_per_customer": per,
    }
    steps, notes = [f"Revenue at the end = {end}", f"Churn = {lost_customers} / {customers_at_start}"], ["All figures are for one month."]
    if gross_margin_percent is not None and churn:
        out["lifetime_value"] = per * gross_margin_percent / HUNDRED / churn
        steps.append(f"Lifetime value = {per} x {gross_margin_percent}% / {churn} = {out['lifetime_value']}")
    if sales_and_marketing is not None:
        if new_customers:
            cac = sales_and_marketing / new_customers
            out["acquisition_cost"] = cac
            if "lifetime_value" in out and cac:
                out["lifetime_value_to_cost"] = out["lifetime_value"] / cac
            if gross_margin_percent:
                out["months_to_pay_back"] = cac / (per * gross_margin_percent / HUNDRED)
                notes.append("A new customer is taken to pay what an average one does.")
        if sales_and_marketing:
            out["magic_number"] = (end - revenue_at_start) * 12 / sales_and_marketing
            notes.append("Magic number = growth of yearly run rate for each 1 spent on sales and marketing in the month.")
    if cash is not None and net_burn is not None:
        if net_burn > 0:
            out["runway_months"] = cash / net_burn
        added = (end - revenue_at_start) * 12
        if added > 0 and net_burn > 0:
            out["burn_multiple"] = net_burn / added
    if growth_percent is not None and profit_margin_percent is not None:
        out["rule_of_40"] = growth_percent + profit_margin_percent
    return {"result": out, "steps": steps, "assumptions": notes}


# --- Insurance -------------------------------------------------------------------------------------------------------


def claims_reserve(cumulative_claims, tail_factor=ONE, expected_claims=()):
    """Chain ladder and, with expected claims, Bornhuetter-Ferguson."""
    rows, n = cumulative_claims, len(cumulative_claims)
    if [len(r) for r in rows] != list(range(n, 0, -1)):
        raise invalid("Give a full triangle: the oldest year first with n figures, then one fewer for each later year.")
    factors = []
    for j in range(n - 1):
        base = _sum(rows[i][j] for i in range(n - 1 - j))
        if base <= 0:
            raise invalid(f"The claims at development year {j + 1} add up to zero or less.")
        factors.append(_sum(rows[i][j + 1] for i in range(n - 1 - j)) / base)
    out, steps = [], [f"Factor {j + 1} to {j + 2} = {f}" for j, f in enumerate(factors)]
    if expected_claims and len(expected_claims) != n:
        raise invalid("Give expected claims for each year.")
    for i, r in enumerate(rows):
        grow = tail_factor
        for f in factors[len(r) - 1 :]:
            grow *= f
        line = {"year": i + 1, "paid_so_far": r[-1], "ultimate": r[-1] * grow, "reserve": r[-1] * grow - r[-1]}
        if expected_claims:
            line["reserve_with_expected_claims"] = expected_claims[i] * (1 - 1 / grow)
        out.append(line)
    result = {"factors": factors, "years": out, "reserve": _sum(x["reserve"] for x in out)}
    if expected_claims:
        result["reserve_with_expected_claims"] = _sum(x["reserve_with_expected_claims"] for x in out)
        steps.append("Bornhuetter-Ferguson: reserve = expected claims x share not yet reported")
    steps.append(f"Reserve by chain ladder = {result['reserve']}")
    return {"result": result, "steps": steps, "assumptions": ["Later years develop as earlier ones did. No discounting and no margin."]}


def underwriting_ratios(
    earned_premium, incurred_losses, underwriting_expenses, written_premium=None, dividends=ZERO, investment_income=ZERO
):
    base = written_premium if written_premium is not None else earned_premium
    loss, cost, div = (
        incurred_losses / earned_premium * HUNDRED,
        underwriting_expenses / base * HUNDRED,
        dividends / earned_premium * HUNDRED,
    )
    both = loss + cost + div
    return {
        "result": {
            "loss_ratio_percent": loss,
            "expense_ratio_percent": cost,
            "combined_ratio_percent": both,
            "operating_ratio_percent": both - investment_income / earned_premium * HUNDRED,
            "underwriting_result": earned_premium - incurred_losses - underwriting_expenses - dividends,
        },
        "steps": [
            f"Loss ratio = {incurred_losses} / {earned_premium}",
            f"Expense ratio = {underwriting_expenses} / {base}",
            f"Combined ratio = {both}%: {'a loss' if both > HUNDRED else 'a profit' if both < HUNDRED else 'break-even'} on insurance alone",
        ],
        "assumptions": ["Expenses are measured on written premiums (trade basis)."]
        if written_premium is not None
        else ["Expenses are measured on earned premiums (financial basis)."],
    }


def life_cover(yearly_death_percent, interest_percent, kind, sum_insured=ZERO, yearly_income=ZERO, premium_years=None):
    """Net premiums from a mortality table that starts at the insured person's age."""
    v, alive, deaths, annuity = 1 / (1 + interest_percent / HUNDRED), ONE, ZERO, ZERO
    n = len(yearly_death_percent)
    pay_years = int(premium_years) if premium_years is not None else n
    if pay_years > n:
        raise invalid("Premiums cannot run longer than the table.")
    due = ZERO
    for t, q in enumerate(yearly_death_percent):
        q = q / HUNDRED
        if t < pay_years:
            due += alive * v**t
        deaths += alive * q * v ** (t + 1)
        alive *= 1 - q
        annuity += alive * v ** (t + 1)
    pure = alive * v**n
    if kind == "whole_life" and alive:
        raise invalid("For whole life the table must run to the end: the last chance of death must be 100%.")
    single = {
        "term": sum_insured * deaths,
        "whole_life": sum_insured * deaths,
        "pure_endowment": sum_insured * pure,
        "endowment": sum_insured * (deaths + pure),
        "annuity": yearly_income * annuity,
    }[kind]
    out = {"single_premium": single, "chance_to_survive_percent": alive * HUNDRED}
    steps = [f"Value today of 1 paid at death = {deaths}", f"Value today of 1 paid on survival = {pure}", f"Single premium = {single}"]
    if kind != "annuity":
        out["yearly_premium"] = single / due
        steps.append(f"Paid at the start of each of {pay_years} years while alive: {single} / {due} = {out['yearly_premium']}")
    return {
        "result": out,
        "steps": steps,
        "assumptions": ["Net premium: no expenses, profit or cancellations. Benefits are paid at the end of the year."],
    }


# --- Analysis and forecasting ----------------------------------------------------------------------------------------


def financial_strength(this_year, last_year):
    """Piotroski's nine tests."""
    a, b = this_year, last_year
    roa = lambda y: y["net_income"] / y["total_assets"]  # noqa: E731
    now, then = roa(a), roa(b)
    tests = {
        "profit": now > 0,
        "cash_from_operations": a["operating_cash_flow"] > 0,
        "return_on_assets_rises": now > then,
        "cash_above_profit": a["operating_cash_flow"] > a["net_income"],
        "long_term_debt_falls": a["long_term_debt"] / a["total_assets"] < b["long_term_debt"] / b["total_assets"]
        or (a["long_term_debt"] == 0 == b["long_term_debt"]),
        "current_ratio_rises": a["current_assets"] / a["current_liabilities"] > b["current_assets"] / b["current_liabilities"],
        "no_new_shares": a["shares"] <= b["shares"],
        "gross_margin_rises": a["gross_profit"] / a["revenue"] > b["gross_profit"] / b["revenue"],
        "asset_turnover_rises": a["revenue"] / a["total_assets"] > b["revenue"] / b["total_assets"],
    }
    score = sum(tests.values())
    return {
        "result": {"score": score, "reading": "strong" if score >= 8 else "weak" if score <= 2 else "in between", "tests": tests},
        "steps": [f"{k.replace('_', ' ')}: {'yes' if v else 'no'}" for k, v in tests.items()],
        "assumptions": [
            "Uses total assets at the year end. Piotroski used assets at the start of the year and average assets for debt, which can change a close test."
        ],
    }


def return_breakdown(net_income, revenue, total_assets, equity, profit_before_tax=None, operating_profit=None, dividends=None):
    roe, margin, turn, lever = net_income / equity, net_income / revenue, revenue / total_assets, total_assets / equity
    out = {
        "return_on_equity_percent": roe * HUNDRED,
        "net_margin_percent": margin * HUNDRED,
        "asset_turnover": turn,
        "equity_multiplier": lever,
    }
    steps = [f"Return on equity = {margin} x {turn} x {lever} = {roe * HUNDRED}%"]
    if profit_before_tax and operating_profit:
        out |= {
            "tax_burden": net_income / profit_before_tax,
            "interest_burden": profit_before_tax / operating_profit,
            "operating_margin_percent": operating_profit / revenue * HUNDRED,
        }
        steps.append("Net margin = share kept after tax x share kept after interest x operating margin")
    if dividends is not None:
        if not net_income:
            raise invalid("Without profit there is no payout ratio.")
        keep = 1 - dividends / net_income
        out |= {"retention_percent": keep * HUNDRED, "sustainable_growth_percent": roe * keep * HUNDRED}
        steps.append(f"Sustainable growth = {roe * HUNDRED}% x {keep}")
        if 1 - net_income / total_assets * keep:
            out["internal_growth_percent"] = net_income / total_assets * keep / (1 - net_income / total_assets * keep) * HUNDRED
    return {
        "result": out,
        "steps": steps,
        "checks": [check_equal("The three parts give the return on equity", margin * turn * lever * HUNDRED, roe * HUNDRED)],
        "assumptions": ["Year-end balances."],
    }


def common_size(items, base, previous=()):
    names = [i["name"] for i in items]
    if base not in names or len(set(names)) != len(names):
        raise invalid("base must be the name of one item, and every name must be used once.")
    whole = next(i["amount"] for i in items if i["name"] == base)
    if not whole:
        raise invalid("The base amount is zero.")
    old = {i["name"]: i["amount"] for i in previous}
    rows = []
    for i in items:
        row = {"name": i["name"], "percent_of_base": i["amount"] / whole * HUNDRED}
        if i["name"] in old:
            row["change"] = i["amount"] - old[i["name"]]
            if old[i["name"]]:
                row["change_percent"] = row["change"] / abs(old[i["name"]]) * HUNDRED
            if old.get(base):
                row["percent_of_base_before"] = old[i["name"]] / old[base] * HUNDRED
        rows.append(row)
    return {
        "result": {"items": rows},
        "steps": [f"Each amount / {base} ({whole})"] + (["Change against last year / last year's amount"] if old else []),
    }


def forecast(values, method, periods=None, weights=(), smoothing=None, trend_smoothing=None, start=None, ahead=ONE):
    n, xs, fitted, steps = len(values), values, [], []
    if method == "moving_average":
        k = int(periods or 0) or len(weights)
        if not k:
            raise need("Over how many periods is the average taken?", "periods")
        if weights and len(weights) != k:
            raise invalid("Give a weight for each period, oldest first.")
        if k > n:
            raise invalid("There are fewer values than periods.")
        ws = list(weights) or [ONE] * k
        if not _sum(ws):
            raise invalid("The weights add up to zero.")
        average = lambda end: _sum(w * x for w, x in zip(ws, xs[end - k : end])) / _sum(ws)  # noqa: E731
        fitted = [None] * k + [average(i) for i in range(k, n)]
        nexts = [average(n)] * int(ahead)
        steps.append(f"Average of the last {k} values = {nexts[0]}")
    elif method == "exponential":
        if smoothing is None:
            raise need("What is the smoothing constant?", "smoothing")
        level = start if start is not None else xs[0]
        for x in xs:
            fitted.append(level)
            level += smoothing * (x - level)
        if start is None:
            fitted[0] = None
        nexts = [level] * int(ahead)
        steps.append(f"New forecast = old + {smoothing} x (actual - old). Next: {level}")
    else:  # Holt: level and trend
        if smoothing is None or trend_smoothing is None:
            raise need("The trend method needs smoothing and trend_smoothing.", "smoothing")
        if n < 2:
            raise need("A trend needs at least two values.", "values")
        level, trend = xs[0], xs[1] - xs[0]
        fitted.append(None)
        for x in xs[1:]:
            guess = level + trend
            fitted.append(guess)
            new = smoothing * x + (1 - smoothing) * guess
            trend = trend_smoothing * (new - level) + (1 - trend_smoothing) * trend
            level = new
        fitted[1] = None  # the first trend was taken from this value
        nexts = [level + trend * h for h in range(1, int(ahead) + 1)]
        steps.append(f"Level {level}, trend {trend} a period")
    errors = [(x, x - f) for x, f in zip(xs, fitted) if f is not None]
    out = {"forecast": nexts, "fitted": fitted}
    if errors:
        out |= {
            "mean_absolute_error": _sum(abs(e) for _, e in errors) / len(errors),
            "mean_squared_error": _sum(e * e for _, e in errors) / len(errors),
            "bias": _sum(e for _, e in errors) / len(errors),
        }
        if all(x for x, _ in errors):
            out["mean_absolute_percent_error"] = _sum(abs(e / x) for x, e in errors) / len(errors) * HUNDRED
    return {
        "result": out,
        "steps": steps,
        "assumptions": ["The pattern of the past goes on."]
        + (["The first value starts the forecast and is not counted as an error."] if method == "exponential" and start is None else []),
    }


def seasonal(values, season_length, model="multiplicative", ahead=None):
    """Classical decomposition: centred moving average, season and straight-line trend."""
    n, m = len(values), int(season_length)
    if n < 2 * m:
        raise need("At least two full seasons of values are needed.", "values")
    if model == "multiplicative" and any(v <= 0 for v in values):
        raise invalid("The multiplicative model needs positive values.")
    half, middle = m // 2, {}
    for i in range(half, n - half):
        if m % 2:
            middle[i] = _sum(values[i - half : i + half + 1]) / m
        else:
            middle[i] = (values[i - half] / 2 + _sum(values[i - half + 1 : i + half]) + values[i + half] / 2) / m
    times = model == "multiplicative"
    raw = [[] for _ in range(m)]
    for i, t in middle.items():
        raw[i % m].append(values[i] / t if times else values[i] - t)
    if any(not r for r in raw):
        raise need("Some seasons have no value with a full average around them. Give more values.", "values")
    means = [_sum(r) / len(r) for r in raw]
    index = [x * m / _sum(means) for x in means] if times else [x - _sum(means) / m for x in means]
    plain = [v / index[i % m] if times else v - index[i % m] for i, v in enumerate(values)]
    mid, avg = Decimal(n - 1) / 2, _sum(plain) / n
    slope = _sum((i - mid) * p for i, p in enumerate(plain)) / _sum((i - mid) ** 2 for i in range(n))
    line = lambda i: avg + slope * (i - mid)  # noqa: E731
    future = []
    for i in range(n, n + int(ahead or m)):
        t = line(i)
        future.append({"period": i + 1, "trend": t, "forecast": t * index[i % m] if times else t + index[i % m]})
    return {
        "result": {
            "seasonal_index": index,
            "seasonally_adjusted": plain,
            "trend_at_start": line(0),
            "trend_per_period": slope,
            "forecast": future,
        },
        "steps": [
            f"Centred moving average over {m} periods",
            f"Average {'ratio to' if times else 'difference from'} it for each season, scaled to {'average 1' if times else 'add up to 0'}",
            f"Straight line through the adjusted values: {line(0)} + {slope} a period",
        ],
        "assumptions": ["The first value belongs to season 1. Season and trend stay as they were."],
    }
