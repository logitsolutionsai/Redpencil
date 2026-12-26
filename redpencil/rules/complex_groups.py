"""Step purchases, disposals, groups with several levels, foreign operations and hyperinflation (CFAP-1)."""

from decimal import Decimal

from redpencil.engine import Stop, check_equal, cr, dr, invalid, money, need, signed_line
from redpencil.rules.group import _balanced, _nci_method, goodwill
from redpencil.rules.reporting import total

ZERO, ONE, HUNDRED = Decimal(0), Decimal(1), Decimal(100)


def _sum(xs):
    return sum(xs, ZERO)


def _tidy(entries):
    return [e for e in entries if e["debit"] or e["credit"]]


# --- Changes in ownership --------------------------------------------------------------------------


def step_acquisition(
    framework,
    earlier_percent,
    earlier_kind,
    earlier_carrying_amount,
    earlier_fair_value,
    bought_percent,
    price_paid,
    net_assets_fair_value,
    earlier_gains_in_oci=ZERO,
    nci_method=None,
    nci_fair_value=None,
):
    owned = earlier_percent + bought_percent
    if owned > 100:
        raise invalid(f"The two holdings add up to {owned}%.")
    if framework == "us_gaap" and earlier_kind == "shares_through_oci":
        raise Stop(
            "not_permitted", "US GAAP measures shares at fair value through profit, not through other comprehensive income (ASC 321)."
        )
    base = goodwill(
        framework,
        net_assets_fair_value,
        owned,
        cash_paid=price_paid,
        earlier_holding_fair_value=earlier_fair_value,
        nci_method=nci_method,
        nci_fair_value=nci_fair_value,
    )["result"]
    change = earlier_fair_value - earlier_carrying_amount
    to_oci = earlier_kind == "shares_through_oci"
    recycled = earlier_gains_in_oci if earlier_kind == "associate" else ZERO
    gain = ZERO if to_oci else change + recycled
    notes = ["Control is gained with this purchase. Acquisition costs are an expense."]
    if owned <= 50:
        notes.append(f"The holding is only {owned}%. Control must come from something else, such as rights under a contract.")
    if to_oci:
        notes.append("Gains on these shares stay in OCI. They may be moved to retained earnings but never to profit.")
    if base["bargain_purchase_gain"]:
        notes.append("Before booking a bargain purchase gain in profit, check all the fair values again.")
    return {
        "result": {
            "goodwill": base["goodwill"],
            "bargain_purchase_gain": base["bargain_purchase_gain"],
            "non_controlling_interest": base["non_controlling_interest"],
            "gain_on_earlier_holding_in_profit": gain,
            "gain_on_earlier_holding_in_oci": change if to_oci else ZERO,
            "ownership_percent": owned,
        },
        "steps": [
            f"Earlier holding: fair value {earlier_fair_value} - carrying amount {earlier_carrying_amount} = {change}"
            + (f", plus {recycled} moved from OCI" if recycled else ""),
            f"Goodwill = {price_paid} + earlier holding {earlier_fair_value} + non-controlling interest {base['non_controlling_interest']} "
            f"- net assets {net_assets_fair_value} = {base['goodwill'] - base['bargain_purchase_gain']}",
        ],
        "entries": _tidy(
            [
                dr("Net assets of the subsidiary", net_assets_fair_value),
                dr("Goodwill", base["goodwill"]),
                signed_line("Gains held in OCI", recycled),
                cr("Cash or shares issued", price_paid),
                cr("Earlier holding", earlier_carrying_amount),
                cr("Non-controlling interest", base["non_controlling_interest"]),
                signed_line("OCI: gain on earlier holding" if to_oci else "Profit: gain on earlier holding", -(change if to_oci else gain)),
                cr("Profit: bargain purchase gain", base["bargain_purchase_gain"]),
            ]
        ),
        "assumptions": notes,
    }


def loss_of_control(
    proceeds,
    percent_before,
    percent_sold,
    net_assets,
    goodwill_left=ZERO,
    non_controlling_interest=ZERO,
    retained_fair_value=None,
    oci_moved_to_profit=ZERO,
    oci_moved_to_retained_earnings=ZERO,
    cost_of_investment=None,
    selling_costs=ZERO,
    tax=ZERO,
):
    left = percent_before - percent_sold
    if left < 0:
        raise invalid("More is sold than was held.")
    if left > 50:
        raise invalid(f"{left}% is still held, so control is probably kept. Use group.ownership_change.")
    if left and retained_fair_value is None:
        raise need(f"What is the fair value of the {left}% that is kept?", "retained_fair_value")
    kept = retained_fair_value or ZERO
    gain = proceeds - selling_costs + kept + non_controlling_interest - net_assets - goodwill_left + oci_moved_to_profit
    result = {"group_gain": gain, "group_gain_after_tax": gain - tax, "retained_investment": kept, "percent_retained": left}
    steps = [
        f"Received {proceeds} - selling costs {selling_costs} + fair value of the holding kept {kept} + non-controlling interest removed {non_controlling_interest}",
        f"Less net assets {net_assets} and goodwill {goodwill_left}, plus OCI moved to profit {oci_moved_to_profit}: gain {gain}",
    ]
    if cost_of_investment is not None:
        own = proceeds - selling_costs - cost_of_investment * percent_sold / percent_before
        result["parent_own_gain"] = own
        steps.append(
            f"In the parent's own accounts: {proceeds} - {selling_costs} - {cost_of_investment} x {percent_sold}/{percent_before} = {own}"
        )
    if left >= 20:
        note = "The holding kept gives significant influence: use the equity method from now on, with its fair value today as cost."
    else:
        note = "The holding kept is a financial asset from now on." if left else "Nothing is kept."
    return {
        "result": result,
        "steps": steps,
        "entries": _tidy(
            [
                dr("Cash", proceeds - selling_costs),
                dr("Investment kept, at fair value", kept),
                dr("Non-controlling interest", non_controlling_interest),
                signed_line("OCI reserve moved to profit", oci_moved_to_profit),
                signed_line("OCI reserve moved to retained earnings", oci_moved_to_retained_earnings),
                signed_line("Retained earnings", -oci_moved_to_retained_earnings),
                cr("Net assets of the subsidiary", net_assets),
                cr("Goodwill", goodwill_left),
                signed_line("Gain on disposal", -gain),
            ]
        ),
        "assumptions": [
            note,
            "Include the subsidiary's results up to the day control was lost. Net assets are the group's figures, with fair value adjustments.",
        ],
    }


def ownership_change(
    framework,
    direction,
    percent,
    price,
    net_assets,
    non_controlling_percent,
    non_controlling_interest=None,
    goodwill_left=ZERO,
    nci_method=None,
):
    method = _nci_method(framework, nci_method)
    if direction == "buy":
        if percent > non_controlling_percent:
            raise invalid("More is bought than the non-controlling interest holds.")
        if non_controlling_interest is None:
            raise need("What is the non-controlling interest in the books just before?", "non_controlling_interest")
        moved = money(non_controlling_interest * percent / non_controlling_percent)
        effect, why = moved - price, f"{non_controlling_interest} x {percent}/{non_controlling_percent}"
        entries = [dr("Non-controlling interest", moved), cr("Cash", price), signed_line("Equity of owners", -effect)]
    else:
        base = net_assets + (goodwill_left if method == "fair_value" else ZERO)
        moved = money(base * percent / HUNDRED)
        effect, why = price - moved, f"{percent}% x {base}"
        entries = [dr("Cash", price), cr("Non-controlling interest", moved), signed_line("Equity of owners", -effect)]
    after = non_controlling_percent - percent if direction == "buy" else non_controlling_percent + percent
    if after >= 50:
        raise invalid(f"Others would hold {after}%, so control is probably lost. Use group.loss_of_control.")
    return {
        "result": {
            "change_in_non_controlling_interest": -moved if direction == "buy" else moved,
            "change_in_equity_of_owners": effect,
            "gain_in_profit": ZERO,
            "non_controlling_percent_after": after,
        },
        "steps": [
            f"Non-controlling interest moves by {why} = {moved}",
            f"Equity of the owners changes by {effect}. Nothing goes to profit.",
        ],
        "entries": _tidy(entries),
        "assumptions": [
            "Control is kept, so this is a deal between owners. Goodwill does not change.",
            "Share the reserves in OCI, such as translation differences, again between owners and non-controlling interest.",
        ],
    }


# --- Groups with several companies or levels -------------------------------------------------------


def consolidate_many(framework, parent, subsidiaries, unrealised_profits=(), intercompany_balances=()):
    _balanced(parent, "parent")
    names = [s["name"] for s in subsidiaries]
    if len(set(names)) != len(names) or "parent" in names:
        raise invalid("Every subsidiary needs its own name, and none may be called 'parent'.")
    share, waiting, order = {"parent": ONE}, list(subsidiaries), []
    while waiting:
        ready = [s for s in waiting if all(h["owner"] in share for h in s["holdings"])]
        if not ready:
            raise invalid("Each holding's owner must be 'parent' or another subsidiary in the list, without circles.")
        for s in ready:
            held = _sum(h["percent"] for h in s["holdings"])
            if not 50 < held <= 100:
                raise invalid(f"The group's companies hold {held}% of {s['name']}. More than 50% and at most 100% is needed.")
            share[s["name"]] = _sum(share[h["owner"]] * h["percent"] / HUNDRED for h in s["holdings"])
            order.append(s)
            waiting.remove(s)
    books = {"parent": parent} | {s["name"]: s for s in subsidiaries}
    assets, liabilities, steps = {}, {}, []
    equity = dict(parent["equity"])
    for c in books.values():
        for side, target in (("assets", assets), ("liabilities", liabilities)):
            for k, v in (c.get(side) or {}).items():
                target[k] = target.get(k, ZERO) + v
    held_back = {n: ZERO for n in books}
    for x in unrealised_profits:
        if x["seller"] not in books or x["line"] not in assets:
            raise invalid(f"Unrealised profit: {x['seller']!r} or {x['line']!r} is not in the group's figures.")
        held_back[x["seller"]] += x["amount"]
        assets[x["line"]] -= x["amount"]
    equity["retained_earnings"] = equity.get("retained_earnings", ZERO) - held_back["parent"]
    minority = dict.fromkeys(names, ZERO)
    rows = []
    for s in order:
        name, p = s["name"], share[s["name"]]
        _balanced(s, name)
        now, then = s["equity"], s["equity_at_acquisition"]
        for k in ("share_capital", "share_premium"):
            if now.get(k, ZERO) != then.get(k, ZERO):
                raise Stop("not_covered", f"The {k} of {name} changed after it was bought. That is not covered.")
        cost = ZERO
        for h in s["holdings"]:
            line = h.get("investment_line", f"Investment in {name}")
            own = books[h["owner"]]["assets"]
            if line not in own:
                raise need(f"{line!r} is not among the assets of {h['owner']}. Which line holds the investment?", "investment_line")
            if own[line] != h["cost"]:
                raise invalid(f"{h['owner']} shows {line!r} at {own[line]}, not at its cost of {h['cost']}.")
            assets[line] -= h["cost"]
            cost += share[h["owner"]] * h["cost"]
            if h["owner"] != "parent":
                minority[h["owner"]] -= (1 - share[h["owner"]]) * h["cost"]
        fair, used = ZERO, ZERO
        for x in s.get("fair_value_adjustments", ()):
            fair, used, still = fair + x["amount"], used + x.get("used_since", ZERO), x["amount"] - x.get("used_since", ZERO)
            if x["line"] in liabilities:
                liabilities[x["line"]] -= still
            else:
                assets[x["line"]] = assets.get(x["line"], ZERO) + still
        bought = total(then) + fair
        method = _nci_method(framework, s.get("nci_method")) if p < 1 else None
        if method == "fair_value" and "nci_fair_value" not in s:
            raise need(f"What was the fair value of the {(1 - p) * HUNDRED}% of {name} that the group does not own?", "nci_fair_value")
        first = s["nci_fair_value"] if method == "fair_value" else (1 - p) * bought
        worth, lost = cost + first - bought, s.get("goodwill_impairment", ZERO)
        if lost > max(worth, ZERO):
            raise invalid(f"The impairment of {name} is larger than its goodwill.")
        lost_minority = lost * (1 - p) if method == "fair_value" else ZERO
        earned = now.get("retained_earnings", ZERO) - then.get("retained_earnings", ZERO) - used - held_back[name]
        minority[name] += first + (1 - p) * earned - lost_minority
        equity["retained_earnings"] += p * earned - (lost - lost_minority) + max(-worth, ZERO)
        for k, v in now.items():
            if k not in ("share_capital", "share_premium", "retained_earnings"):
                gap = v - then.get(k, ZERO)
                equity[k] = equity.get(k, ZERO) + p * gap
                minority[name] += (1 - p) * gap
        if worth > 0:
            assets["Goodwill"] = assets.get("Goodwill", ZERO) + worth - lost
        rows.append(
            {
                "name": name,
                "effective_ownership_percent": p * HUNDRED,
                "goodwill_at_acquisition": max(worth, ZERO),
                "goodwill": max(worth, ZERO) - lost,
                "bargain_purchase_gain": max(-worth, ZERO),
                "profit_since_acquisition": earned,
            }
        )
        steps += [
            f"{name}: the group's effective share is {p * HUNDRED}%",
            f"{name}: goodwill = group's share of cost {cost} + non-controlling interest {first} - net assets {bought} = {worth}",
        ]
    for x in intercompany_balances:
        for book, line in ((assets, x["receivable_line"]), (liabilities, x["payable_line"])):
            if line not in book:
                raise invalid(f"{line!r} (balance within the group) is not in the group's figures.")
            book[line] -= x["amount"]
    for r in rows:
        r["non_controlling_interest"] = minority[r["name"]]
        steps.append(
            f"{r['name']}: non-controlling interest {r['non_controlling_interest']}, after the indirect holding adjustment if it owns shares in the group"
        )
    assets, liabilities = ({k: v for k, v in d.items() if v} for d in (assets, liabilities))
    others = _sum(minority.values())
    return {
        "result": {
            "subsidiaries": rows,
            "goodwill": assets.get("Goodwill", ZERO),
            "non_controlling_interest": others,
            "retained_earnings": equity["retained_earnings"],
            "assets": assets,
            "liabilities": liabilities,
            "equity": equity,
            "total_assets": total(assets),
            "total_equity": total(equity) + others,
            "total_equity_and_liabilities": total(equity) + others + total(liabilities),
        },
        "steps": steps,
        "assumptions": [
            "Equity at acquisition is taken on the day the company joined this group: the later of the two purchase dates in a chain.",
            "Goodwill counts only the owners' share of a cost paid by a part-owned subsidiary. The rest is taken from that subsidiary's non-controlling interest.",
            "Tax on the adjustments is ignored.",
        ],
        "checks": [
            check_equal("Assets equal equity plus liabilities", money(total(assets)), money(total(equity) + others + total(liabilities)))
        ],
    }


def joint_operation(own, joint, share_percent, own_output_bought_back_profit=ZERO):
    part, out = share_percent / HUNDRED, {}
    for side in ("assets", "liabilities", "income", "expenses"):
        lines = dict(own.get(side) or {})
        for k, v in (joint.get(side) or {}).items():
            lines[k] = lines.get(k, ZERO) + part * v
        out[side] = lines
    profit = total(out["income"]) - total(out["expenses"]) - part * own_output_bought_back_profit
    return {
        "result": {**out, "profit": profit, "net_assets": total(out["assets"]) - total(out["liabilities"])},
        "steps": [f"Each line = own amount + {share_percent}% of the joint operation's amount", f"Profit = {profit}"],
        "assumptions": [
            "The parties have rights to the assets and duties for the debts. If they only have a right to net assets it is a joint venture: use group.equity_method."
        ],
    }


# --- Cash flow lines of a group --------------------------------------------------------------------


def group_cash_flows(non_controlling_interest=None, associate=None, purchase=None, sale=None, property=None, working_capital=()):
    result, steps = {}, []
    if non_controlling_interest is not None:
        x = non_controlling_interest
        paid = (
            x["opening"] + x.get("share_of_profit", ZERO) + x.get("share_of_oci", ZERO) + x.get("added_by_purchase", ZERO)
            - x.get("removed_by_sale", ZERO) - x["closing"]
        )  # fmt: skip
        result["dividends_paid_to_non_controlling_interest"] = paid
        steps.append(f"Dividends to non-controlling interest are the balancing figure: {paid}")
    if associate is not None:
        x = associate
        got = (
            x["opening"] + x.get("share_of_profit", ZERO) + x.get("share_of_oci", ZERO) + x.get("bought", ZERO)
            - x.get("sold_or_impaired", ZERO) - x["closing"]
        )  # fmt: skip
        result["dividends_received_from_associate"] = got
        steps.append(f"Dividends from the associate are the balancing figure: {got}")
    if purchase is not None:
        result["purchase_of_subsidiary_net_of_cash"] = -(purchase["cash_paid"] - purchase.get("cash_in_subsidiary", ZERO))
        steps.append(f"Purchase = {purchase['cash_paid']} paid less {purchase.get('cash_in_subsidiary', ZERO)} cash in the subsidiary")
    if sale is not None:
        result["sale_of_subsidiary_net_of_cash"] = sale["cash_received"] - sale.get("cash_in_subsidiary", ZERO)
        steps.append(
            f"Sale = {sale['cash_received']} received less {sale.get('cash_in_subsidiary', ZERO)} cash that left with the subsidiary"
        )
    if property is not None:
        x = property
        bought = (
            x["closing"] - x["opening"] + x.get("depreciation", ZERO) + x.get("carrying_amount_sold", ZERO) + x.get("sold_with_subsidiary", ZERO)
            - x.get("revaluation", ZERO) - x.get("bought_with_subsidiary", ZERO) - x.get("exchange_gain", ZERO) - x.get("added_without_cash", ZERO)
        )  # fmt: skip
        result["purchase_of_property"] = -bought
        steps.append(f"Property bought for cash is the balancing figure: {bought}")
    rows = []
    for x in working_capital:
        rise = (
            x["closing"]
            - x["opening"]
            - x.get("bought_with_subsidiary", ZERO)
            + x.get("sold_with_subsidiary", ZERO)
            - x.get("exchange_gain", ZERO)
        )
        rows.append({"name": x["name"], "cash_effect": rise if x["kind"] == "liability" else -rise})
        steps.append(f"{x['name']}: moved by {rise} without the subsidiary's balance and exchange effects")
    if rows:
        result["working_capital"] = rows
        result["working_capital_total"] = _sum(r["cash_effect"] for r in rows)
    if not result:
        raise need(
            "Give at least one of the group items.",
            "non_controlling_interest",
            "associate",
            "purchase",
            "sale",
            "property",
            "working_capital",
        )
    return {
        "result": result,
        "steps": steps,
        "assumptions": [
            "Positive figures are cash coming in. Use these lines with statements.cash_flow.",
            "Buying or selling shares without a change of control is a financing cash flow.",
        ],
    }


# --- Foreign operations ----------------------------------------------------------------------------


def foreign_subsidiary(
    opening_net_assets,
    profit,
    opening_rate,
    average_rate,
    closing_rate,
    ownership_percent=HUNDRED,
    dividends=ZERO,
    dividend_rate=None,
    other_comprehensive_income=ZERO,
    goodwill_foreign=ZERO,
    goodwill_impairment=ZERO,
    nci_shares_goodwill=False,
    earlier_differences=ZERO,
    assets=None,
    liabilities=None,
    income=None,
    expenses=None,
):
    if dividends and dividend_rate is None:
        raise need("What was the exchange rate on the day of the dividend?", "dividend_rate")
    day = dividend_rate or closing_rate
    closing = opening_net_assets + profit + other_comprehensive_income - dividends
    on_assets = (
        opening_net_assets * (closing_rate - opening_rate)
        + (profit + other_comprehensive_income) * (closing_rate - average_rate)
        - dividends * (closing_rate - day)
    )
    on_goodwill = goodwill_foreign * (closing_rate - opening_rate) - goodwill_impairment * (closing_rate - average_rate)
    q = 1 - ownership_percent / HUNDRED
    minority = q * on_assets + (q * on_goodwill if nci_shares_goodwill else ZERO)
    result = {
        "closing_net_assets": closing * closing_rate,
        "goodwill": (goodwill_foreign - goodwill_impairment) * closing_rate,
        "profit": profit * average_rate,
        "exchange_difference_on_net_assets": on_assets,
        "exchange_difference_on_goodwill": on_goodwill,
        "exchange_difference": on_assets + on_goodwill,
        "exchange_difference_of_owners": on_assets + on_goodwill - minority,
        "exchange_difference_of_non_controlling_interest": minority,
        "translation_reserve_of_owners": earlier_differences + on_assets + on_goodwill - minority,
        "goodwill_impairment": goodwill_impairment * average_rate,
    }
    checks = [
        check_equal(
            "Net assets translated equal their movement",
            money(closing * closing_rate),
            money(opening_net_assets * opening_rate + (profit + other_comprehensive_income) * average_rate - dividends * day + on_assets),
        )
    ]
    if assets is not None or liabilities is not None:
        if total(assets) - total(liabilities) != closing:
            raise invalid(f"Assets less liabilities are {total(assets) - total(liabilities)}, but the movements lead to {closing}.")
        result |= {
            side: {k: v * closing_rate for k, v in (x or {}).items()} for side, x in (("assets", assets), ("liabilities", liabilities))
        }
    if income is not None or expenses is not None:
        if total(income) - total(expenses) != profit:
            raise invalid(f"Income less expenses are {total(income) - total(expenses)}, not the profit of {profit}.")
        result |= {side: {k: v * average_rate for k, v in (x or {}).items()} for side, x in (("income", income), ("expenses", expenses))}
    return {
        "result": result,
        "steps": [
            f"Opening net assets {opening_net_assets} x ({closing_rate} - {opening_rate}) = {opening_net_assets * (closing_rate - opening_rate)}",
            f"Profit and OCI {profit + other_comprehensive_income} x ({closing_rate} - {average_rate}) = {(profit + other_comprehensive_income) * (closing_rate - average_rate)}",
            f"Dividends {dividends} x ({closing_rate} - {day}) = {dividends * (closing_rate - day)}, taken off",
            f"Goodwill: exchange difference {on_goodwill}",
        ],
        "assumptions": [
            "Rates are units of the group's currency for one unit of the subsidiary's. The subsidiary's own currency is its functional currency.",
            "Assets, liabilities, fair value adjustments and goodwill use the closing rate. Income and expenses use the average rate.",
            "The difference goes to OCI and is moved to profit when the operation is sold.",
        ],
        "checks": checks,
    }


def remeasure_foreign_books(lines, closing_rate, average_rate, opening_retained_earnings, dividends=ZERO, dividend_rate=None):
    if dividends and dividend_rate is None:
        raise need("What was the exchange rate on the day of the dividend?", "dividend_rate")
    sums, foreign, rows = dict.fromkeys(("asset", "liability", "equity", "income", "expense"), ZERO), ZERO, []
    for x in lines:
        if "rate" in x:
            rate = x["rate"]
        elif x["kind"] in ("asset", "liability"):
            if not x.get("monetary", True):
                raise need(f"{x['name']}: a non-monetary item needs the rate of the day it was bought or valued.", "rate")
            rate = closing_rate
        elif x["kind"] == "equity":
            raise need(f"{x['name']}: share capital needs the rate of the day it was issued or acquired.", "rate")
        else:
            rate = average_rate
        value = x["amount"] * rate
        sums[x["kind"]] += value
        foreign += x["amount"] * (1 if x["kind"] in ("asset", "expense") else -1)
        rows.append({"name": x["name"], "kind": x["kind"], "rate": rate, "amount": value})
    before = sums["income"] - sums["expense"]
    closing_retained = sums["asset"] - sums["liability"] - sums["equity"]
    paid = dividends * (dividend_rate or ZERO)
    profit = closing_retained - opening_retained_earnings + paid
    return {
        "result": {
            "lines": rows,
            "exchange_gain_in_profit": profit - before,
            "profit_before_exchange_gain": before,
            "profit": profit,
            "closing_retained_earnings": closing_retained,
            "total_assets": sums["asset"],
        },
        "steps": [
            f"Net assets {sums['asset'] - sums['liability']} - share capital {sums['equity']} = closing retained earnings {closing_retained}",
            f"Profit = {closing_retained} - opening {opening_retained_earnings} + dividends {paid} = {profit}",
            f"Exchange gain is the balancing figure: {profit} - {before} = {profit - before}",
        ],
        "assumptions": [
            "Used when the books are kept in a currency that is not the functional currency, or (US GAAP) when the economy is highly inflationary.",
            "Monetary items use the closing rate. Items at cost, and their depreciation or cost of sales, use the rate of the day they were bought.",
            "Opening retained earnings are already in the functional currency.",
        ],
    }


def hyperinflation(framework, lines, closing_index, opening_equity_restated=None):
    if framework == "us_gaap":
        raise Stop(
            "not_permitted",
            "US GAAP does not restate for inflation. It remeasures the books as if the parent's currency were the functional currency (ASC 830-10-45-11). Use fx.remeasure.",
        )
    sums, rows, old = dict.fromkeys(("asset", "liability", "equity", "income", "expense"), ZERO), [], ZERO
    for x in lines:
        monetary = x.get("monetary", False)
        if monetary and x["kind"] not in ("asset", "liability"):
            raise invalid(f"{x['name']}: only assets and liabilities can be monetary.")
        if not monetary and "index" not in x:
            raise need(f"{x['name']}: what was the price index on the day it was recorded?", "index")
        factor = ONE if monetary else closing_index / x["index"]
        value = money(x["amount"] * factor)
        sums[x["kind"]] += value
        old += x["amount"] * (1 if x["kind"] in ("asset", "expense") else -1)
        rows.append({"name": x["name"], "kind": x["kind"], "factor": factor, "restated": value})
    if old:
        raise invalid(f"The figures before restating do not balance: debits less credits = {old}.")
    if opening_equity_restated is not None:
        sums["equity"] = opening_equity_restated
    gain = sums["asset"] - sums["liability"] - sums["equity"] - (sums["income"] - sums["expense"])
    return {
        "result": {
            "lines": rows,
            "gain_on_net_monetary_position": gain,
            "profit_before_monetary_gain": sums["income"] - sums["expense"],
            "profit": sums["income"] - sums["expense"] + gain,
            "total_assets": sums["asset"],
        },
        "steps": [f"{r['name']}: x {r['factor']} = {r['restated']}" for r in rows]
        + [f"Gain on the net monetary position is the balancing figure: {gain}"],
        "assumptions": [
            "Monetary items (cash, receivables, loans) are not restated. Everything else is, by closing index / index of its date.",
            "Give income and expenses with the average index of the year. Restate last year's figures by closing index / last year's closing index.",
            "Restated assets must not exceed their recoverable amount.",
        ],
    }
