"""Group accounts, associates, earnings per share and segments (CAF-6)."""

from datetime import timedelta
from decimal import Decimal

from redpencil.engine import Stop, check_equal, invalid, money, need
from redpencil.rules.bookkeeping import _date
from redpencil.rules.reporting import _span, total

ZERO, ONE, HUNDRED = Decimal(0), Decimal(1), Decimal(100)


def _nci_method(framework, method):
    if framework == "us_gaap":
        if method == "proportionate":
            raise Stop("not_permitted", "US GAAP measures non-controlling interest at fair value (ASC 805-20-30-1).")
        return "fair_value"
    if method is None:
        raise need("Is non-controlling interest measured at fair value or at its share of net assets? IFRS 3 allows both.", "nci_method")
    return method


def goodwill(
    framework,
    net_assets_fair_value,
    ownership_percent,
    cash_paid=ZERO,
    shares_issued_value=ZERO,
    deferred_payment=ZERO,
    deferred_years=ZERO,
    discount_rate_percent=None,
    contingent_payment_fair_value=ZERO,
    earlier_holding_fair_value=ZERO,
    earlier_holding_carrying_amount=None,
    nci_method=None,
    nci_fair_value=None,
    acquisition_costs=ZERO,
):
    steps, deferred = [], ZERO
    if deferred_payment:
        if deferred_years and discount_rate_percent is None:
            raise need("What rate discounts the deferred payment?", "discount_rate_percent")
        deferred = money(deferred_payment / (1 + (discount_rate_percent or ZERO) / HUNDRED) ** deferred_years)
        steps.append(f"Deferred payment {deferred_payment} is worth {deferred} today")
    paid = cash_paid + shares_issued_value + deferred + contingent_payment_fair_value
    minority = 1 - ownership_percent / HUNDRED
    if not minority:
        nci = ZERO
    elif _nci_method(framework, nci_method) == "fair_value":
        if nci_fair_value is None:
            raise need("What is the fair value of the non-controlling interest?", "nci_fair_value")
        nci = nci_fair_value
    else:
        nci = net_assets_fair_value * minority
    value = paid + earlier_holding_fair_value + nci - net_assets_fair_value
    steps += [
        f"Consideration = {cash_paid} + shares {shares_issued_value} + deferred {deferred} + contingent {contingent_payment_fair_value} = {paid}",
        f"Goodwill = {paid} + earlier holding {earlier_holding_fair_value} + non-controlling interest {nci} - net assets {net_assets_fair_value} = {value}",
    ]
    result = {
        "consideration": paid,
        "non_controlling_interest": nci,
        "goodwill": max(value, ZERO),
        "bargain_purchase_gain": max(-value, ZERO),
        "acquisition_costs_expensed": acquisition_costs,
    }
    if earlier_holding_carrying_amount is not None:
        result["gain_on_earlier_holding"] = earlier_holding_fair_value - earlier_holding_carrying_amount
    notes = ["Net assets are at fair value, including intangibles such as brands that can be identified."]
    if value < 0:
        notes.append("Before booking a bargain purchase gain in profit, check all the fair values again.")
    return {"result": result, "steps": steps, "assumptions": notes}


def _balanced(company, name):
    a, le = total(company["assets"]), total(company.get("liabilities")) + total(company["equity"])
    if a != le:
        raise invalid(f"The {name}'s balance sheet does not balance: assets {a}, equity and liabilities {le}.")


def consolidate(
    framework,
    parent,
    subsidiary,
    ownership_percent,
    equity_at_acquisition,
    investment_line="Investment in subsidiary",
    consideration=None,
    nci_method=None,
    nci_fair_value=None,
    fair_value_adjustments=(),
    goodwill_impairment=ZERO,
    unrealised_profits=(),
    intercompany_balances=(),
    associate=None,
):
    _balanced(parent, "parent")
    _balanced(subsidiary, "subsidiary")
    if investment_line not in parent["assets"]:
        raise need(f"{investment_line!r} is not among the parent's assets. Which line holds the investment?", "investment_line")
    p = ownership_percent / HUNDRED
    q = 1 - p
    cost = parent["assets"][investment_line] if consideration is None else consideration
    s_now, s_then = subsidiary["equity"], equity_at_acquisition
    for k in ("share_capital", "share_premium"):
        if s_now.get(k, ZERO) != s_then.get(k, ZERO):
            raise Stop("not_covered", f"The subsidiary's {k} changed after it was bought. That is not covered.")
    fair_then = total(s_then) + sum((x["amount"] for x in fair_value_adjustments), ZERO)
    used = sum((x.get("used_since", ZERO) for x in fair_value_adjustments), ZERO)
    by = lambda who: sum((x["amount"] for x in unrealised_profits if x["seller"] == who), ZERO)  # noqa: E731
    base = goodwill(framework, fair_then, ownership_percent, cash_paid=cost, nci_method=nci_method, nci_fair_value=nci_fair_value)["result"]
    full = bool(q) and _nci_method(framework, nci_method) == "fair_value"
    if goodwill_impairment > base["goodwill"]:
        raise invalid("The impairment is larger than the goodwill.")

    earned = s_now.get("retained_earnings", ZERO) - s_then.get("retained_earnings", ZERO) - used - by("subsidiary")
    nci_loss = goodwill_impairment * q if full else ZERO
    nci = base["non_controlling_interest"] + q * earned - nci_loss
    equity = {k: v for k, v in parent["equity"].items()}
    equity["retained_earnings"] = (
        equity.get("retained_earnings", ZERO) + p * earned - by("parent") - (goodwill_impairment - nci_loss) + base["bargain_purchase_gain"]
    )
    for k, v in s_now.items():
        if k not in ("share_capital", "share_premium", "retained_earnings"):
            change = v - s_then.get(k, ZERO)
            equity[k] = equity.get(k, ZERO) + p * change
            nci += q * change
    assets, liabilities = {}, {}
    for side, target in (("assets", assets), ("liabilities", liabilities)):
        for c in (parent, subsidiary):
            for k, v in (c.get(side) or {}).items():
                target[k] = target.get(k, ZERO) + v
    assets[investment_line] -= parent["assets"][investment_line]
    if consideration is not None and consideration != parent["assets"][investment_line]:
        gap = consideration - parent["assets"][investment_line]  # part of the price not yet recorded by the parent
        liabilities["Consideration payable"] = liabilities.get("Consideration payable", ZERO) + gap
    if base["goodwill"]:
        assets["Goodwill"] = assets.get("Goodwill", ZERO) + base["goodwill"] - goodwill_impairment

    def change(book, line, amount, why):
        if line not in book:
            raise invalid(f"{line!r} ({why}) is not a line in either balance sheet.")
        book[line] += amount

    for x in fair_value_adjustments:
        left = x["amount"] - x.get("used_since", ZERO)
        if x["line"] in liabilities:
            liabilities[x["line"]] -= left
        else:
            assets[x["line"]] = assets.get(x["line"], ZERO) + left
    for x in unrealised_profits:
        change(assets, x["line"], -x["amount"], "unrealised profit")
    for x in intercompany_balances:
        owed, due = x["receivable_amount"], x.get("payable_amount", x["receivable_amount"])
        change(assets, x["receivable_line"], -owed, "intercompany receivable")
        change(liabilities, x["payable_line"], -due, "intercompany payable")
        if owed != due:
            if "in_transit_line" not in x:
                raise need(f"The two intercompany balances differ by {owed - due}. Is cash or stock in transit?", "in_transit_line")
            change(assets, x["in_transit_line"], owed - due, "in transit")
    if associate:
        change(assets, associate["investment_line"], associate["share_of_retained_profit"], "associate")
        equity["retained_earnings"] += associate["share_of_retained_profit"]
    assets, liabilities = ({k: v for k, v in d.items() if v} for d in (assets, liabilities))
    return {
        "result": {
            "goodwill": base["goodwill"] - goodwill_impairment,
            "goodwill_at_acquisition": base["goodwill"],
            "bargain_purchase_gain": base["bargain_purchase_gain"],
            "non_controlling_interest": nci,
            "retained_earnings": equity["retained_earnings"],
            "assets": assets,
            "liabilities": liabilities,
            "equity": equity,
            "total_assets": total(assets),
            "total_equity": total(equity) + nci,
            "total_equity_and_liabilities": total(equity) + nci + total(liabilities),
        },
        "steps": [
            f"Net assets at acquisition = equity {total(s_then)} + fair value adjustments {fair_then - total(s_then)} = {fair_then}",
            f"Goodwill = {cost} + non-controlling interest {base['non_controlling_interest']} - {fair_then} = {base['goodwill'] - base['bargain_purchase_gain']}",
            f"Subsidiary's profit since acquisition = {s_now.get('retained_earnings', ZERO)} - {s_then.get('retained_earnings', ZERO)} - fair value adjustments used {used} "
            f"- unrealised profit {by('subsidiary')} = {earned}",
            f"Non-controlling interest = {base['non_controlling_interest']} + {q * HUNDRED}% x {earned} - impairment {nci_loss} = {nci}",
            f"Group retained earnings = {parent['equity'].get('retained_earnings', ZERO)} + {ownership_percent}% x {earned} - parent's unrealised profit {by('parent')} "
            f"- impairment {goodwill_impairment - nci_loss} = {equity['retained_earnings']}",
        ],
        "assumptions": [
            "Control exists. Tax on the adjustments is ignored.",
            "The dividend from the subsidiary is already recorded by both companies.",
        ],
        "checks": [check_equal("Assets equal equity plus liabilities", total(assets), total(equity) + nci + total(liabilities))],
    }


INCOME, COST = (
    ("revenue", "other_income", "finance_income"),
    ("cost_of_sales", "distribution_costs", "administrative_expenses", "finance_costs", "income_tax"),
)


def consolidate_profit(
    parent,
    subsidiary,
    ownership_percent,
    months_owned=Decimal(12),
    sales_within_group=ZERO,
    unrealised_profits=(),
    extra_depreciation=ZERO,
    goodwill_impairment=ZERO,
    nci_shares_impairment=None,
    dividend_from_subsidiary=ZERO,
    interest_within_group=ZERO,
    share_of_associate_profit=ZERO,
    subsidiary_figures_are_after_acquisition=False,
):
    q = 1 - ownership_percent / HUNDRED
    part = ONE if subsidiary_figures_are_after_acquisition else months_owned / 12
    if goodwill_impairment and q and nci_shares_impairment is None:
        raise need("Is non-controlling interest at fair value? Then it shares the goodwill impairment.", "nci_shares_impairment")
    get = lambda c, k: c.get(k, ZERO)  # noqa: E731
    s = {k: get(subsidiary, k) * part for k in (*INCOME, *COST, "other_comprehensive_income")}
    g = {k: get(parent, k) + s[k] for k in (*INCOME, *COST)}
    held = {who: sum((x["increase"] for x in unrealised_profits if x["seller"] == who), ZERO) for who in ("parent", "subsidiary")}
    g["revenue"] -= sales_within_group
    g["cost_of_sales"] += sum(held.values()) - sales_within_group + extra_depreciation
    g["administrative_expenses"] += goodwill_impairment
    if get(parent, "other_income") + get(parent, "finance_income") < dividend_from_subsidiary:
        raise invalid("The dividend from the subsidiary is not in the parent's other or finance income.")
    line = "other_income" if get(parent, "other_income") >= dividend_from_subsidiary else "finance_income"
    g[line] -= dividend_from_subsidiary
    if interest_within_group:
        g["finance_income"] -= interest_within_group
        g["finance_costs"] -= interest_within_group
        if min(g["finance_income"], g["finance_costs"]) < 0:
            raise invalid("Interest within the group is larger than the finance income or cost of the two companies.")
    before = sum((g[k] for k in INCOME), ZERO) - sum((g[k] for k in COST if k != "income_tax"), ZERO) + share_of_associate_profit
    profit = before - g["income_tax"]
    s_profit = sum((s[k] for k in INCOME), ZERO) - sum((s[k] for k in COST), ZERO)
    minority = q * (s_profit - held["subsidiary"] - extra_depreciation) - (q * goodwill_impairment if nci_shares_impairment else ZERO)
    oci = get(parent, "other_comprehensive_income") + s["other_comprehensive_income"]
    minority_oci = q * s["other_comprehensive_income"]
    return {
        "result": {
            **{k: v for k, v in g.items()},
            "gross_profit": g["revenue"] - g["cost_of_sales"],
            "share_of_associate_profit": share_of_associate_profit,
            "profit_before_tax": before,
            "profit": profit,
            "profit_of_non_controlling_interest": minority,
            "profit_of_owners": profit - minority,
            "other_comprehensive_income": oci,
            "total_comprehensive_income": profit + oci,
            "total_comprehensive_income_of_non_controlling_interest": minority + minority_oci,
        },
        "steps": [
            f"Subsidiary's share of the year = {part}",
            f"Revenue less sales within the group {sales_within_group} = {g['revenue']}",
            f"Cost of sales less {sales_within_group}, plus unrealised profit {sum(held.values())} and extra depreciation {extra_depreciation} = {g['cost_of_sales']}",
            f"Non-controlling interest = {q * HUNDRED}% x ({s_profit} - unrealised {held['subsidiary']} - extra depreciation {extra_depreciation}) = {minority}",
        ],
        "assumptions": [
            "Extra depreciation is in cost of sales and goodwill impairment in administrative expenses.",
            "The subsidiary earned its profit evenly over the year."
            if part != 1
            else "The subsidiary's figures are all from after acquisition.",
        ],
    }


def equity_method(
    cost,
    ownership_percent,
    profits_since_acquisition=ZERO,
    dividends_since_acquisition=ZERO,
    other_comprehensive_income_since_acquisition=ZERO,
    profit_this_year=ZERO,
    unrealised_profit=ZERO,
    extra_depreciation=ZERO,
    impairment=ZERO,
    share_of_net_assets_at_acquisition=None,
    owes_more_losses=False,
):
    p = ownership_percent / HUNDRED
    gain = max((share_of_net_assets_at_acquisition or ZERO) - cost, ZERO)
    share = p * (profits_since_acquisition - unrealised_profit - extra_depreciation)
    oci, cash = p * other_comprehensive_income_since_acquisition, p * dividends_since_acquisition
    amount = cost + gain + share + oci - cash - impairment
    lost = ZERO
    if amount < 0 and not owes_more_losses:
        amount, lost = ZERO, -amount
    notes = ["Significant influence exists, usually with 20% to 50% of the votes."]
    if lost:
        notes.append("Losses stop at zero. Later profits are recognised only after covering the losses left out.")
    this_year = p * (profit_this_year - unrealised_profit) if profit_this_year else None
    return {
        "result": {
            "carrying_amount": amount,
            "share_of_profit_since_acquisition": share,
            "share_of_retained_profit": amount - cost - oci,
            "share_of_other_comprehensive_income": oci,
            "dividends_received": cash,
            "losses_not_recognised": lost,
            "gain_on_bargain_purchase": gain,
            "share_of_profit_this_year": this_year,
        },
        "steps": [
            f"Share of profit = {ownership_percent}% x ({profits_since_acquisition} - unrealised {unrealised_profit} - extra depreciation {extra_depreciation}) = {share}",
            f"Carrying amount = {cost + gain} + {share} + {oci} - dividends {cash} - impairment {impairment} = {amount}",
        ],
        "assumptions": notes + (["The unrealised profit arose this year."] if profit_this_year and unrealised_profit else []),
    }


def earnings_per_share(
    profit,
    opening_shares,
    year_start,
    year_end,
    preference_dividends=ZERO,
    share_events=(),
    potential_shares=(),
    previous_eps=None,
    count="months",
    profit_from_continuing=None,
):
    def when(text):
        d = _date(text, "date")
        return d + timedelta(days=1) if count == "months" and (d + timedelta(days=1)).day == 1 else d

    begin, end = _date(year_start, "year_start"), _date(year_end, "year_end") + timedelta(days=1)
    if end <= begin:
        raise invalid("year_end must be after year_start.")
    length = _span(begin, end, "months" if count == "months" else "days")
    events = sorted(((when(e["date"]), i, e) for i, e in enumerate(share_events)), key=lambda x: x[:2])
    if any(not begin <= d <= end for d, *_ in events):
        raise invalid("Every share event must fall inside the year.")
    shares, periods, factors, last, steps = opening_shares, [], ONE, begin, []
    for d, _, e in events:
        periods.append([shares, _span(last, d, count) / length, ONE])
        last, kind, factor = d, e["type"], ONE
        if kind in ("issue", "buyback"):
            shares += e["shares"] if kind == "issue" else -e["shares"]
            if shares < 0:
                raise invalid("More shares were bought back than exist.")
        elif kind == "bonus":
            factor = (shares + e["shares"]) / shares
            shares += e["shares"]
        elif kind == "split":
            if "factor" not in e:
                raise need("How many new shares replace each old one?", "factor")
            factor = e["factor"]
            shares *= factor
        else:  # rights issue
            if "price" not in e or "market_price_before" not in e:
                raise need("A rights issue needs the rights price and the market price just before it.", "price", "market_price_before")
            ex_rights = (shares * e["market_price_before"] + e["shares"] * e["price"]) / (shares + e["shares"])
            factor = max(e["market_price_before"] / ex_rights, ONE)
            shares += e["shares"]
            steps.append(f"Theoretical ex-rights price = {ex_rights}, bonus factor = {factor}")
        if factor != 1:
            for x in periods:
                x[2] *= factor
            factors *= factor
    periods.append([shares, _span(last, end, count) / length, ONE])
    average = sum((a * b * c for a, b, c in periods), ZERO)
    if not average:
        raise invalid("There were no shares in issue.")
    earnings = profit - preference_dividends
    basic = earnings / average
    steps += [f"{a} shares x {b} of the year x factor {c}" for a, b, c in periods if b] + [
        f"Weighted average = {average}",
        f"Basic EPS = ({profit} - {preference_dividends}) / {average} = {basic}",
    ]
    result = {"basic_eps": basic, "weighted_average_shares": average, "earnings": earnings, "shares_at_year_end": shares}

    if potential_shares:
        control = (profit_from_continuing if profit_from_continuing is not None else profit) - preference_dividends
        rows = []
        for x in potential_shares:
            part = x.get("months_outstanding", Decimal(12)) / 12
            if x["kind"] == "options":
                if "exercise_price" not in x or "average_market_price" not in x:
                    raise need(
                        f"{x['name']}: options need the exercise price and the average market price.",
                        "exercise_price",
                        "average_market_price",
                    )
                extra, income = max(x["shares"] * (1 - x["exercise_price"] / x["average_market_price"]), ZERO), ZERO
            else:
                extra, income = x["shares"], x.get("income_saved_after_tax", ZERO)
            rows.append(
                {
                    "name": x["name"],
                    "extra_shares": extra * part,
                    "extra_income": income,
                    "per_share": income / (extra * part) if extra * part else None,
                }
            )
        top, bottom, included = control, average, []
        for r in sorted((r for r in rows if r["per_share"] is not None), key=lambda r: r["per_share"]):
            r["dilutive"] = control > 0 and r["per_share"] < top / bottom
            if r["dilutive"]:
                top, bottom = top + r["extra_income"], bottom + r["extra_shares"]
                included.append(r["name"])
            steps.append(
                f"{r['name']}: {r['extra_income']} / {r['extra_shares']} = {r['per_share']} a share, {'dilutive' if r['dilutive'] else 'not dilutive, left out'}"
            )
        diluted = (top - control + earnings) / bottom
        result |= {"diluted_eps": diluted, "diluted_shares": bottom, "dilutive_items": included}
        steps.append(f"Diluted EPS = {top - control + earnings} / {bottom} = {diluted}")
        if control <= 0:
            steps.append("There is a loss, so potential shares would not dilute it. Diluted equals basic.")
    if previous_eps is not None:
        result["previous_eps_restated"] = previous_eps / factors
        steps.append(f"Last year's EPS restated = {previous_eps} / {factors} = {previous_eps / factors}")
    return {
        "result": result,
        "steps": steps,
        "assumptions": [f"Time is counted in {'months' if count == 'months' else 'days'}. New shares count from the day the money is due."],
    }


def reportable_segments(segments, total_external_revenue=None):
    revenue = sum((s.get("external_revenue", ZERO) + s.get("internal_revenue", ZERO) for s in segments), ZERO)
    profits = sum((max(s.get("profit", ZERO), ZERO) for s in segments), ZERO)
    losses = sum((max(-s.get("profit", ZERO), ZERO) for s in segments), ZERO)
    assets = sum((s.get("assets", ZERO) for s in segments), ZERO)
    limits = {"revenue": revenue / 10, "profit": max(profits, losses) / 10, "assets": assets / 10}
    rows = []
    for s in segments:
        size = {
            "revenue": s.get("external_revenue", ZERO) + s.get("internal_revenue", ZERO),
            "profit": abs(s.get("profit", ZERO)),
            "assets": s.get("assets", ZERO),
        }
        met = [k for k in size if limits[k] and size[k] >= limits[k]]
        rows.append({"name": s["name"], "tests_met": met, "reportable": bool(met), "external_revenue": s.get("external_revenue", ZERO)})
    external = sum((r["external_revenue"] for r in rows), ZERO) if total_external_revenue is None else total_external_revenue
    covered = lambda: sum((r["external_revenue"] for r in rows if r["reportable"]), ZERO)  # noqa: E731
    steps = [f"10% limits: revenue {limits['revenue']}, profit or loss {limits['profit']}, assets {limits['assets']}"]
    for r in sorted((r for r in rows if not r["reportable"]), key=lambda r: -r["external_revenue"]):
        if covered() >= external * 3 / 4:
            break
        r["reportable"], r["added_for_75_percent"] = True, True
        steps.append(f"{r['name']} is added to reach 75% of external revenue")
    share = covered() / external * 100 if external else ZERO
    if external and share < 75:
        steps.append("All listed segments together are below 75% of external revenue. Look for more segments.")
    return {
        "result": {
            "reportable": [r["name"] for r in rows if r["reportable"]],
            "all_other": [r["name"] for r in rows if not r["reportable"]],
            "external_revenue_covered_percent": share,
            "segments": rows,
            "limits": limits,
        },
        "steps": steps + [f"Reportable segments cover {share}% of external revenue"],
        "assumptions": [
            "Segments that are alike in their economics were already combined.",
            "Management may report a smaller segment too if that is useful.",
        ]
        + (["More than ten reportable segments may be too many."] if sum(r["reportable"] for r in rows) > 10 else []),
    }
