"""Accounting for derivatives, hedges and changed debt (CFAP-1)."""

from decimal import Decimal

from redpencil.engine import check_equal, cr, dr, invalid, money, need, signed_line
from redpencil.rules.quant import irr
from redpencil.rules.standards import _schedule, present_value

ZERO, ONE, HUNDRED = Decimal(0), Decimal(1), Decimal(100)


def _sum(xs):
    return sum(xs, ZERO)


def _tidy(entries):
    return [e for e in entries if e["debit"] or e["credit"]]


def forward_contract(direction, amount, contract_rate, dates):
    sign, before, rows, steps = (1 if direction == "buy" else -1), ZERO, [], []
    for d in dates:
        years, rate = d.get("years_left", ZERO), d.get("discount_rate_percent", ZERO)
        value = money(sign * amount * (d["forward_rate"] - contract_rate) / (1 + rate / HUNDRED) ** years)
        rows.append({"date": d["date"], "fair_value": value, "gain": value - before})
        steps.append(
            f"{d['date']}: {amount} x ({d['forward_rate']} - {contract_rate})"
            + (f", discounted {years} years at {rate}%" if years and rate else "")
            + f" = {value}, change {value - before}"
        )
        before = value
    return {
        "result": {"dates": rows, "fair_value": before, "total_gain": before},
        "steps": steps,
        "assumptions": [
            "At the start a forward at the market rate is worth nothing. forward_rate is the rate now for the same settlement day.",
            "Without hedge accounting every gain or loss goes to profit. A positive value is an asset.",
        ],
    }


def fair_value_hedge(framework, item, periods, hedged_percent=HUNDRED, item_carrying_amount=None):
    rows, total, steps = [], ZERO, []
    to_oci = item == "shares_through_oci"
    if to_oci and framework == "us_gaap":
        raise invalid("US GAAP has no shares measured through OCI, so this hedge does not exist there.")
    for i, p in enumerate(periods, 1):
        on_item = money(p["change_in_item"] * hedged_percent / HUNDRED)
        net = p["change_in_instrument"] + on_item
        total += on_item
        rows.append(
            {
                "period": i,
                "instrument": p["change_in_instrument"],
                "item": on_item,
                "left_in_profit": ZERO if to_oci else net,
                "left_in_oci": net if to_oci else ZERO,
            }
        )
        steps.append(f"Period {i}: instrument {p['change_in_instrument']} + hedged part of the item {on_item} = {net}")
    result = {"periods": rows, "adjustment_of_item": total, "net_effect": _sum(r["left_in_profit"] + r["left_in_oci"] for r in rows)}
    if item_carrying_amount is not None:
        result["item_carrying_amount"] = item_carrying_amount + total
    where = "OCI" if to_oci else "Profit or loss"
    last = rows[-1]
    name = {
        "firm_commitment": "Firm commitment (asset or liability)",
        "shares_through_oci": "Shares",
        "debt": "Debt",
        "asset": "Hedged asset",
    }[item]
    return {
        "result": result,
        "steps": steps,
        "entries": _tidy(
            [
                signed_line("Hedging instrument", last["instrument"]),
                signed_line(f"{where}: hedging instrument", -last["instrument"]),
                signed_line(name, last["item"]),
                signed_line(f"{where}: hedged item", -last["item"]),
            ]
        ),
        "assumptions": [
            "Gains are positive for the company and losses negative, for the instrument and for the item. Entries show the last period.",
            "The hedge is documented, there is an economic link, and it qualifies.",
            "If the item is carried at amortised cost, spread the adjustment over its life through a new effective rate.",
        ],
    }


def cash_flow_hedge(framework, periods, kind="cash_flow", ends_in=None, item_amount=None):
    instrument, item, reserve, rows, steps = ZERO, ZERO, ZERO, [], []
    for i, p in enumerate(periods, 1):
        instrument += p["change_in_instrument"]
        if framework == "ifrs" and "change_in_item" not in p:
            raise need(
                f"Period {i}: IFRS 9 also needs the change in value of the expected cash flows, to find the ineffective part.",
                "change_in_item",
            )
        item += p.get("change_in_item", ZERO)
        if framework == "us_gaap" or instrument * -item < 0:
            target = instrument if framework == "us_gaap" else ZERO
        else:
            size = min(abs(instrument), abs(item))
            target = size if instrument >= 0 else -size
        to_oci = target - reserve
        to_profit = p["change_in_instrument"] - to_oci
        rows.append({"period": i, "to_oci": to_oci, "ineffective_in_profit": to_profit, "reserve": target})
        steps.append(
            f"Period {i}: instrument {instrument} to date"
            + (f", expected cash flows {item} to date: reserve {target}" if framework == "ifrs" else ", all in OCI")
            + f". OCI {to_oci}, profit {to_profit}"
        )
        reserve = target
    result = {"periods": rows, "reserve": reserve, "total_ineffective": _sum(r["ineffective_in_profit"] for r in rows)}
    last = rows[-1]
    entries = _tidy(
        [
            signed_line("Hedging instrument", periods[-1]["change_in_instrument"]),
            signed_line("OCI: hedging reserve", -last["to_oci"]),
            signed_line("Profit or loss: ineffective part", -last["ineffective_in_profit"]),
        ]
    )
    notes = ["Gains are positive for the company and losses negative. Entries show the last period."]
    if framework == "us_gaap":
        notes.append(
            "The hedge is highly effective (80% to 125%). US GAAP then keeps the whole change in OCI and measures no ineffective part (ASC 815-20-35)."
        )
    if kind == "net_investment":
        if ends_in:
            raise invalid("The reserve of a net investment hedge moves to profit only when the foreign operation is sold.")
        notes.append("The reserve joins the translation differences and moves to profit when the foreign operation is sold.")
    elif ends_in == "asset_bought":
        if item_amount is None:
            raise need("What was paid for the asset at the spot rate?", "item_amount")
        if framework == "ifrs":
            result |= {"item_first_amount": item_amount - reserve, "reserve": ZERO, "moved_to_item": reserve}
            steps.append(f"The reserve joins the cost of the asset: {item_amount} - ({reserve}) = {item_amount - reserve}")
            entries += _tidy([signed_line("OCI: hedging reserve", reserve), signed_line("Asset bought", -reserve)])
        else:
            result |= {"item_first_amount": item_amount}
            steps.append(
                f"The asset is recorded at {item_amount}. The reserve of {reserve} stays in OCI and moves to profit as the asset is used or sold"
            )
    elif ends_in == "profit":
        result |= {"moved_to_profit": reserve, "reserve": ZERO}
        steps.append(f"The hedged cash flow affects profit now, so {reserve} moves from the reserve to profit")
        entries += _tidy([signed_line("OCI: hedging reserve", reserve), signed_line("Profit or loss: hedged item", -reserve)])
    elif ends_in == "no_longer_expected":
        result |= {"moved_to_profit": reserve, "reserve": ZERO}
        steps.append(f"The cash flow will not happen any more, so {reserve} moves to profit at once")
        entries += _tidy([signed_line("OCI: hedging reserve", reserve), signed_line("Profit or loss", -reserve)])
    return {"result": result, "steps": steps, "entries": entries, "assumptions": notes}


def debt_change(
    framework,
    carrying_amount,
    effective_rate_percent,
    new_payments,
    fees=ZERO,
    fees_paid_to_lender=ZERO,
    market_rate_percent=None,
    old_payments=None,
    in_financial_difficulty=False,
):
    kept = present_value(effective_rate_percent, new_payments)
    test = kept + (fees if framework == "ifrs" else fees_paid_to_lender)
    base = carrying_amount if old_payments is None else present_value(effective_rate_percent, old_payments)
    change = abs(test - base) / base * 100
    steps = [
        f"New payments at the old effective rate {effective_rate_percent}%, with fees = {money(test)} against {money(base)}: a change of {change}%"
    ]
    notes = ["Payments fall at the end of each period and the rate is per period. The new lender is the same as the old one."]
    if framework == "us_gaap" and in_financial_difficulty and _sum(new_payments) + fees_paid_to_lender < carrying_amount:
        gain = carrying_amount - _sum(new_payments) - fees_paid_to_lender
        return {
            "result": {
                "treatment": "troubled_debt_restructuring",
                "change_percent": change,
                "carrying_amount": _sum(new_payments),
                "gain": gain - (fees - fees_paid_to_lender),
            },
            "steps": [
                f"Undiscounted new payments are below the debt of {carrying_amount}: write it down to them. Gain {gain}, and later no interest is recorded"
            ],
            "assumptions": ["The lender gave a concession because of the borrower's trouble (ASC 470-60)."],
        }
    if change >= 10 and not (framework == "us_gaap" and in_financial_difficulty):
        if market_rate_percent is None:
            raise need(
                "The terms changed by 10% or more, so the new debt is recorded at fair value. What is today's market rate per period?",
                "market_rate_percent",
            )
        new = money(present_value(market_rate_percent, new_payments))
        cost = fees if framework == "ifrs" else fees_paid_to_lender
        gain = carrying_amount - new - cost
        add = ZERO if framework == "ifrs" else fees - fees_paid_to_lender
        rows = _schedule(
            new - add,
            market_rate_percent if not add else irr([-(new - add), *new_payments])["result"]["irr_percent"],
            [money(x) for x in new_payments],
        )
        steps.append(
            f"10% or more: the old debt ends. New debt at {market_rate_percent}% = {new}. Gain = {carrying_amount} - {new} - fees {cost} = {gain}"
        )
        return {
            "result": {
                "treatment": "old_debt_ends",
                "change_percent": change,
                "carrying_amount": new - add,
                "gain": gain,
                "schedule": rows,
            },
            "steps": steps,
            "entries": _tidy(
                [dr("Old debt", carrying_amount), cr("New debt", new - add), cr("Cash (fees)", fees), signed_line("Gain in profit", -gain)]
            ),
            "assumptions": notes + (["Fees paid to others than the lender lower the new debt under US GAAP."] if add else []),
        }
    if framework == "ifrs":
        new = money(kept)
        gain = carrying_amount - new
        start = new - fees
        steps.append(
            f"Below 10%: the debt goes on at the old rate. Gain = {carrying_amount} - {new} = {gain}. Fees of {fees} are spread over the term"
        )
    else:
        gain, start = -(fees - fees_paid_to_lender), carrying_amount - fees_paid_to_lender
        steps.append("Below 10%: no gain. A new effective rate spreads the difference. Fees to others than the lender are an expense")
    same = framework == "ifrs" and not fees
    rate = effective_rate_percent if same else irr([-start, *new_payments])["result"]["irr_percent"]
    return {
        "result": {
            "treatment": "old_debt_goes_on",
            "change_percent": change,
            "carrying_amount": start,
            "gain": gain,
            "effective_rate_percent": rate,
            "schedule": _schedule(money(start), rate, [money(x) for x in new_payments]),
        },
        "steps": steps,
        "entries": _tidy(
            [signed_line("Debt", carrying_amount - start), signed_line("Cash (fees)", -fees), signed_line("Gain or loss in profit", -gain)]
        ),
        "assumptions": notes,
    }


def debt_paid_with_shares(
    framework,
    carrying_amount,
    shares_issued,
    share_fair_value=None,
    nominal_value_per_share=ZERO,
    debt_fair_value=None,
    lender_is_owner=False,
):
    if lender_is_owner:
        return {
            "result": {"gain": ZERO, "equity_issued": carrying_amount},
            "steps": ["The lender acts as an owner, so the debt moves to equity without a gain."],
            "entries": [dr("Debt", carrying_amount), cr("Equity", carrying_amount)],
        }
    value = shares_issued * share_fair_value if share_fair_value is not None else debt_fair_value
    if value is None:
        raise need("What is the fair value of the shares, or else of the debt?", "share_fair_value", "debt_fair_value")
    gain, capital = carrying_amount - value, shares_issued * nominal_value_per_share
    return {
        "result": {"equity_issued": value, "gain": gain},
        "steps": [f"Shares at fair value = {value}", f"Gain = {carrying_amount} - {value} = {gain}"],
        "entries": _tidy(
            [
                dr("Debt", carrying_amount),
                cr("Share capital", capital),
                signed_line("Share premium", -(value - capital)),
                signed_line("Gain in profit", -gain),
            ]
        ),
        "assumptions": ["If the shares cannot be valued reliably, the fair value of the debt is used."]
        + (["For troubled debt US GAAP also measures at fair value (ASC 470-60-35)."] if framework == "us_gaap" else ["IFRIC 19."]),
        "checks": [check_equal("Equity plus gain equals the debt", value + gain, carrying_amount)],
    }
