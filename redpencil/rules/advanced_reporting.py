"""Assets for sale, cash-generating units, fair value, tax doubts, special leases, funds and insurance (CFAP-1)."""

from decimal import Decimal

from redpencil.engine import Stop, cr, dr, invalid, money, need, signed_line
from redpencil.rules.standards import _share, present_value

ZERO, ONE, HUNDRED = Decimal(0), Decimal(1), Decimal(100)


def _sum(xs):
    return sum(xs, ZERO)


def _tidy(entries):
    return [e for e in entries if e["debit"] or e["credit"]]


def _spread_loss(loss, assets):
    """Share a loss by carrying amount, never taking an asset below its own floor. Returns the shares and what is left."""
    taken, open_ = [ZERO] * len(assets), list(range(len(assets)))
    while loss > 0 and open_:
        parts = _share(loss, [assets[i]["carrying_amount"] for i in open_])
        over = [i for i, part in zip(open_, parts) if taken[i] + part > assets[i]["carrying_amount"] - assets[i].get("floor", ZERO)]
        if not over:
            for i, part in zip(open_, parts):
                taken[i] += part
            return taken, ZERO
        for i in over:
            room = max(assets[i]["carrying_amount"] - assets[i].get("floor", ZERO), ZERO)
            taken[i], loss = room, loss - room
            open_.remove(i)
    return taken, loss


# --- Assets held for sale --------------------------------------------------------------------------


def held_for_sale(
    framework,
    items,
    fair_value_less_costs,
    liabilities=ZERO,
    later_fair_value_less_costs=None,
    back_in_use=None,
):
    goodwill = [i for i in items if i["kind"] == "goodwill"]
    long_lived = [i for i in items if i["kind"] == "non_current"]
    carrying = _sum(i["carrying_amount"] for i in items) - liabilities
    loss = max(carrying - fair_value_less_costs, ZERO)
    good = _sum(i["carrying_amount"] for i in goodwill)
    first = min(loss, good)
    rest = loss - first
    pool = [{"carrying_amount": i["carrying_amount"]} for i in long_lived]
    shares, left = _spread_loss(rest, pool) if rest and pool else ([], rest)
    names = [(g["name"], money(first * g["carrying_amount"] / good)) for g in goodwill if good] + [
        (i["name"], s) for i, s in zip(long_lived, shares)
    ]
    rows = [
        {
            "name": i["name"],
            "loss": dict(names).get(i["name"], ZERO),
            "carrying_amount": i["carrying_amount"] - dict(names).get(i["name"], ZERO),
        }
        for i in items
    ]
    steps = [
        f"Carrying amount {carrying} against fair value less costs to sell {fair_value_less_costs}: loss {loss}",
        f"Goodwill takes {first} first, then the non-current assets take {rest - left} by carrying amount",
    ]
    notes = [
        "Depreciation stops from the day of classification.",
        "Bring each asset up to date first: its own depreciation or impairment under its own standard.",
    ]
    result = {"impairment_loss": loss, "items": rows, "carrying_amount_of_group": carrying - loss + left}
    if left:
        result["loss_not_allocated"] = left
        notes.append(
            f"A loss of {left} is more than the assets in scope can take. The standard does not say what to do with it, so choose a policy and explain it."
        )
    if later_fair_value_less_costs is not None:
        now = carrying - loss
        gain = max(min(later_fair_value_less_costs - now, loss - first if goodwill else loss), ZERO)
        more = max(now - later_fair_value_less_costs, ZERO)
        result |= {"later_gain": gain, "later_loss": more, "later_carrying_amount": now + gain - more}
        steps.append(
            f"Later value {later_fair_value_less_costs}: gain {gain} (not above earlier losses, goodwill never comes back), further loss {more}"
        )
    if back_in_use is not None:
        a, b = back_in_use["carrying_amount_if_never_for_sale"], back_in_use["recoverable_amount"]
        value = min(a, b)
        result["carrying_amount_when_back_in_use"] = value
        steps.append(
            f"No longer for sale: the lower of {a} (as if never classified) and {'recoverable amount' if framework == 'ifrs' else 'fair value'} {b} = {value}"
        )
    return {
        "result": result,
        "steps": steps,
        "entries": _tidy([dr("Impairment loss (profit or loss)", loss - left), *(cr(n, s) for n, s in names)]) if loss else [],
        "assumptions": notes,
    }


# --- Impairment of a group of assets ---------------------------------------------------------------


def cash_generating_unit(framework, assets, recoverable_amount, owners_percent_of_goodwill=None):
    good = _sum(a["carrying_amount"] for a in assets if a["kind"] == "goodwill")
    others = [a for a in assets if a["kind"] == "asset"]
    whole = _sum(a["carrying_amount"] for a in assets)
    steps, notes, extra = [], [], ZERO
    if framework == "us_gaap":
        if not good:
            raise need(
                "US GAAP tests assets without goodwill as an asset group with undiscounted cash flows first. Use assets.impairment.",
                "goodwill",
            )
        loss = max(min(whole - recoverable_amount, good), ZERO)
        return {
            "result": {
                "impairment_loss": loss,
                "goodwill_loss": loss,
                "items": [
                    {"name": a["name"], "loss": loss * a["carrying_amount"] / good if a["kind"] == "goodwill" else ZERO} for a in assets
                ],
            },
            "steps": [
                f"Reporting unit: carrying amount {whole} - fair value {recoverable_amount}, limited to goodwill {good}: loss {loss}"
            ],
            "assumptions": [
                "recoverable_amount is the fair value of the reporting unit. Other assets were tested before goodwill (ASC 350-20-35).",
                "The loss is never reversed.",
            ],
        }
    if owners_percent_of_goodwill is not None and good:
        extra = good * HUNDRED / owners_percent_of_goodwill - good
        steps.append(
            f"Goodwill is only the owners' {owners_percent_of_goodwill}%, so add {extra} for the non-controlling interest in the test"
        )
        notes.append(
            "The part of the goodwill loss that belongs to the non-controlling interest is not recorded, because its goodwill never was."
        )
    loss = max(whole + extra - recoverable_amount, ZERO)
    on_goodwill = min(loss, good + extra)
    booked = on_goodwill * good / (good + extra) if good else ZERO
    shares, left = _spread_loss(loss - on_goodwill, others) if others else ([], loss - on_goodwill)
    steps += [
        f"Carrying amount {whole + extra} - recoverable amount {recoverable_amount} = loss {loss}",
        f"Goodwill takes {on_goodwill} first, of which {booked} is recorded. The other assets share {loss - on_goodwill - left} by carrying amount",
    ]
    if left:
        notes.append(
            f"{left} cannot be charged to any asset without going below its own recoverable amount. It becomes a liability only if another standard asks for one."
        )
    share = iter(shares)
    rows = []
    for a in assets:
        part = booked * a["carrying_amount"] / good if a["kind"] == "goodwill" else next(share) if a["kind"] == "asset" else ZERO
        rows.append({"name": a["name"], "loss": part, "carrying_amount": a["carrying_amount"] - part})
    total = _sum(r["loss"] for r in rows)
    return {
        "result": {"impairment_loss": total, "goodwill_loss": booked, "items": rows, "loss_not_allocated": left},
        "steps": steps,
        "entries": _tidy([dr("Impairment loss (profit or loss)", total), *(cr(r["name"], r["loss"]) for r in rows)]) if total else [],
        "assumptions": [
            "No asset goes below the highest of its own fair value less costs of disposal, its value in use and zero (floor).",
            "A goodwill loss is never reversed. Other losses may be, up to the amount without impairment.",
            *notes,
        ],
    }


# --- Fair value ------------------------------------------------------------------------------------


def fair_value(markets=(), uses=()):
    if bool(markets) == bool(uses):
        raise need("Give the markets where the item can be sold, or the possible uses of a non-financial asset.", "markets", "uses")
    if uses:
        rows = [{"name": u["name"], "net_value": u["value"] - u.get("costs_to_convert", ZERO)} for u in uses if u.get("possible", True)]
        if not rows:
            raise invalid("At least one use must be possible, legal and financially sensible.")
        best = max(rows, key=lambda r: r["net_value"])
        return {
            "result": {"fair_value": best["net_value"], "highest_and_best_use": best["name"], "uses": rows},
            "steps": [f"{r['name']}: {r['net_value']}" for r in rows] + [f"Highest and best use: {best['name']}"],
            "assumptions": [
                "Judge the use as buyers would, even if the owner plans something else. It must be possible, legal and pay off."
            ],
        }
    rows = [
        {
            "name": m["name"],
            "received_net": m["price"] - m.get("transport_costs", ZERO) - m.get("transaction_costs", ZERO),
            "fair_value": m["price"] - m.get("transport_costs", ZERO),
        }
        for m in markets
    ]
    volumes = [m.get("volume") for m in markets]
    named = [i for i, m in enumerate(markets) if m.get("principal")]
    if len(named) > 1:
        raise invalid("Only one market can be the principal market.")
    if named:
        pick, why = named[0], "the principal market"
    elif all(v is not None for v in volumes) and volumes.count(max(volumes)) == 1:
        pick, why = volumes.index(max(volumes)), "the principal market, with the largest volume"
    else:
        pick = max(range(len(rows)), key=lambda i: rows[i]["received_net"])
        why = "the most advantageous market, as no principal market is known"
    return {
        "result": {"fair_value": rows[pick]["fair_value"], "market": rows[pick]["name"], "markets": rows},
        "steps": [f"{r['name']}: {r['received_net']} after all costs, {r['fair_value']} after transport only" for r in rows]
        + [f"Use {rows[pick]['name']}: {why}. Fair value = price less transport = {rows[pick]['fair_value']}"],
        "assumptions": [
            "Transaction costs help to choose the market but never reduce fair value. Transport does if location is a feature of the item."
        ],
    }


# --- Tax -------------------------------------------------------------------------------------------


def uncertain_tax(framework, outcomes, accepted_probability_percent=None, many_outcomes=False, amount_claimed=None):
    chance = _sum(o["probability"] for o in outcomes)
    if chance != 1:
        raise invalid(f"The probabilities add up to {chance}, not 1.")
    claimed = amount_claimed if amount_claimed is not None else max(o["benefit"] for o in outcomes)
    steps = []
    if framework == "us_gaap":
        if accepted_probability_percent is None:
            raise need(
                "How likely is it that the position itself is sustained on its technical merits, in percent?",
                "accepted_probability_percent",
            )
        if accepted_probability_percent <= 50:
            benefit = ZERO
            steps.append(f"Step 1: {accepted_probability_percent}% is not more likely than not, so no benefit is recorded")
        else:
            running, benefit = ZERO, ZERO
            for o in sorted(outcomes, key=lambda o: -o["benefit"]):
                running += o["probability"]
                if running > Decimal("0.5"):
                    benefit = o["benefit"]
                    break
            steps.append(f"Step 2: the largest benefit with more than 50% cumulative probability is {benefit} ({running * 100}%)")
    else:
        if accepted_probability_percent is not None and accepted_probability_percent > 50:
            benefit = claimed
            steps.append(
                f"The tax authority will probably accept the treatment ({accepted_probability_percent}%), so follow the return: {claimed}"
            )
        elif many_outcomes:
            benefit = _sum(o["benefit"] * o["probability"] for o in outcomes)
            steps.append(f"Expected value = {benefit}")
        else:
            benefit = max(outcomes, key=lambda o: o["probability"])["benefit"]
            steps.append(f"Most likely amount = {benefit}")
    return {
        "result": {"benefit_recorded": benefit, "liability_for_uncertain_tax": claimed - benefit},
        "steps": [*steps, f"Liability = claimed {claimed} - recorded {benefit} = {claimed - benefit}"],
        "assumptions": ["Assume the authority will examine the matter and knows all the facts."]
        + (
            ["Expected value suits a wide range of outcomes, the most likely amount suits two outcomes or one main one."]
            if framework == "ifrs"
            else []
        ),
    }


def interim_tax(periods, annual_profit, tax_rate_percent, permanent_differences=ZERO, tax_credits=ZERO, one_off_tax=()):
    if annual_profit <= 0:
        raise Stop("not_covered", "A forecast loss for the year needs a judgement on whether the loss can be used. That is not covered.")
    yearly = (annual_profit + permanent_differences) * tax_rate_percent / HUNDRED - tax_credits
    rate, sofar, booked, rows = yearly / annual_profit, ZERO, ZERO, []
    extra = {int(x["period"]): ZERO for x in one_off_tax}
    for x in one_off_tax:
        if x["period"] > len(periods):
            raise invalid("A one-off tax item lies in a period that is not listed.")
        extra[int(x["period"])] += x["amount"]
    for i, p in enumerate(periods, 1):
        sofar += p
        due = money(sofar * rate)
        rows.append({"period": i, "profit": p, "tax": due - booked + extra.get(i, ZERO)})
        booked = due
    return {
        "result": {"effective_rate_percent": rate * 100, "periods": rows, "tax_to_date": booked + _sum(extra.values())},
        "steps": [
            f"Yearly rate = ({annual_profit} + {permanent_differences}) x {tax_rate_percent}% - credits {tax_credits} = {yearly}, or {rate * 100}% of profit"
        ]
        + [f"Period {r['period']}: tax {r['tax']}" for r in rows],
        "assumptions": [
            "Update the yearly rate each period and charge the change in the current period.",
            "Tax on one-off events, such as a change in tax rates, falls in the period of the event.",
        ],
    }


def contract_modification(
    original_units,
    original_price,
    units_delivered,
    units_added=ZERO,
    price_of_added_units=ZERO,
    price_change=ZERO,
    remaining_goods_distinct=True,
    added_price_is_standalone=False,
    percent_complete_after=None,
    revenue_recognised_before=None,
):
    before = original_units * original_price
    if units_delivered > original_units:
        raise invalid("More units were delivered than ordered.")
    done = units_delivered * original_price if revenue_recognised_before is None else revenue_recognised_before
    left = original_units - units_delivered
    if units_added and added_price_is_standalone and remaining_goods_distinct and not price_change:
        return {
            "result": {
                "treatment": "separate_contract",
                "price_per_remaining_original_unit": original_price,
                "price_per_added_unit": price_of_added_units / units_added,
                "revenue_adjustment_now": ZERO,
            },
            "steps": [
                f"The {units_added} extra units are distinct and sold at their stand-alone price, so they are a new contract. The old one goes on unchanged."
            ],
            "assumptions": ["A small discount for saved selling costs is still a stand-alone price."],
        }
    price = before + price_of_added_units + price_change
    if remaining_goods_distinct:
        units = left + units_added
        if not units:
            raise need("Nothing is left to deliver. A price change for goods already delivered is recorded at once.", "remaining units")
        each = (price - done) / units
        return {
            "result": {
                "treatment": "new_contract_for_the_rest",
                "price_per_remaining_unit": each,
                "remaining_revenue": price - done,
                "revenue_adjustment_now": ZERO,
            },
            "steps": [
                f"Price not yet recorded {before - done} + {price_of_added_units} + {price_change} = {price - done}, over {units} units = {each} each"
            ],
            "assumptions": ["Revenue already recorded is not touched."],
        }
    if percent_complete_after is None:
        raise need(
            "The goods are one promise with those delivered. How complete is it after the change, in percent?", "percent_complete_after"
        )
    new = money(price * percent_complete_after / HUNDRED)
    return {
        "result": {"treatment": "catch_up", "transaction_price": price, "revenue_to_date": new, "revenue_adjustment_now": new - done},
        "steps": [f"New price {price} x {percent_complete_after}% = {new}, less {done} already recorded = {new - done} now"],
        "assumptions": ["The change is part of the original promise, so revenue is corrected to date."],
    }


# --- Special leases --------------------------------------------------------------------------------


def sale_and_leaseback(
    framework,
    sale_price,
    fair_value,
    carrying_amount,
    payments,
    rate_percent_per_period,
    timing="end",
    is_a_sale=True,
    leaseback_is_finance=False,
):
    first = 0 if timing == "start" else 1
    owed = money(present_value(rate_percent_per_period, payments, first))
    if not is_a_sale or (framework == "us_gaap" and leaseback_is_finance):
        why = (
            "Control does not pass to the buyer"
            if not is_a_sale
            else "A leaseback that is a finance lease means control did not pass (ASC 842-40-25-2)"
        )
        return {
            "result": {"treatment": "loan", "loan": sale_price, "gain": ZERO, "asset_kept": carrying_amount},
            "steps": [f"{why}, so the seller keeps the asset and records a loan of {sale_price}"],
            "entries": [dr("Cash", sale_price), cr("Loan", sale_price)],
            "assumptions": ["Payments repay the loan with interest."],
        }
    gap = sale_price - fair_value
    lease = owed - gap
    if lease < 0:
        raise invalid("The payments are worth less than the extra price received. Check the figures.")
    steps = [f"Present value of the payments = {owed}"]
    if gap:
        steps.append(
            f"Sale price {sale_price} - fair value {fair_value} = {gap}: "
            + ("extra financing from the buyer" if gap > 0 else "treated as rent paid in advance")
        )
    whole = fair_value - carrying_amount
    if framework == "ifrs":
        kept = lease / fair_value
        if kept > 1:
            raise invalid("The lease is worth more than the asset. Check the rate and payments.")
        right = money(carrying_amount * kept)
        gain = money(whole * (1 - kept))
        steps += [
            f"Part kept = lease {lease} / fair value {fair_value}",
            f"Right-of-use asset = {carrying_amount} x that part = {right}",
            f"Gain = total gain {whole} x the part given up = {gain}",
        ]
        gain = sale_price + right - carrying_amount - owed  # the same figure, exact to the cent
    else:
        right, gain = lease, whole
        steps.append(f"The whole gain of {whole} is recorded at once. Right-of-use asset = {right}")
    return {
        "result": {
            "treatment": "sale_and_lease",
            "gain": gain,
            "right_of_use_asset": right,
            "lease_liability": lease if gap > 0 else owed,
            "extra_financing": max(gap, ZERO),
            "rent_paid_in_advance": max(-gap, ZERO),
        },
        "steps": steps,
        "entries": _tidy(
            [
                dr("Cash", sale_price),
                dr("Right-of-use asset", right),
                cr("Asset sold", carrying_amount),
                cr("Lease liability", lease if gap > 0 else owed),
                cr("Extra financing", max(gap, ZERO)),
                signed_line("Gain on sale", -gain),
            ]
        ),
        "assumptions": [
            f"Payments fall at the {timing} of each period and are fixed. Control passes to the buyer under the revenue standard."
        ]
        + (["Under IFRS 16 no gain may arise later on the part kept, even with variable payments."] if framework == "ifrs" else []),
    }


def lease_change(
    framework,
    change,
    liability_before,
    asset_before,
    remaining_payments=None,
    rate_percent_per_period=None,
    timing="end",
    scope_decrease_percent=ZERO,
    settlement_paid=ZERO,
):
    if change == "separate_lease":
        return {
            "result": {
                "treatment": "separate_lease",
                "lease_liability": liability_before,
                "right_of_use_asset": asset_before,
                "gain": ZERO,
            },
            "steps": ["More assets at a stand-alone price: record a new lease with leases.lessee. The old lease goes on unchanged."],
        }
    if change == "index_or_rate" and framework == "us_gaap":
        raise Stop(
            "not_permitted",
            "Under US GAAP a change in an index or rate does not change the liability. The extra is a variable lease cost of the period (ASC 842-10-35-5).",
        )
    if change == "ends_early":
        gain = liability_before - asset_before - settlement_paid
        return {
            "result": {"treatment": "ended", "lease_liability": ZERO, "right_of_use_asset": ZERO, "gain": gain},
            "steps": [f"Gain = liability {liability_before} - asset {asset_before} - paid {settlement_paid} = {gain}"],
            "entries": _tidy(
                [
                    dr("Lease liability", liability_before),
                    cr("Right-of-use asset", asset_before),
                    cr("Cash", settlement_paid),
                    signed_line("Gain on ending the lease", -gain),
                ]
            ),
        }
    if remaining_payments is None or rate_percent_per_period is None:
        raise need("Give the payments left after the change and the rate per period.", "remaining_payments", "rate_percent_per_period")
    if change == "smaller_scope" and not scope_decrease_percent:
        raise need("By what percent does the leased space or asset shrink?", "scope_decrease_percent")
    new = money(present_value(rate_percent_per_period, remaining_payments, 0 if timing == "start" else 1))
    gain, less_asset, less_liability, steps = ZERO, ZERO, ZERO, []
    if change == "smaller_scope":
        less_asset, less_liability = (money(x * scope_decrease_percent / HUNDRED) for x in (asset_before, liability_before))
        gain = less_liability - less_asset
        steps.append(f"Remove {scope_decrease_percent}% of the asset ({less_asset}) and of the liability ({less_liability}): gain {gain}")
    move = new - (liability_before - less_liability)
    asset = asset_before - less_asset + move
    below = max(-asset, ZERO)
    gain, asset = gain + below, asset + below
    which = "unchanged rate of the lease" if change == "index_or_rate" else "new rate on the day of the change"
    steps.append(f"New liability at the {which} ({rate_percent_per_period}%) = {new}, a change of {move} that also changes the asset")
    return {
        "result": {
            "treatment": "remeasured",
            "lease_liability": new,
            "right_of_use_asset": asset,
            "gain": gain,
            "change_in_liability": new - liability_before,
        },
        "steps": steps,
        "entries": _tidy(
            [
                signed_line("Right-of-use asset", asset - asset_before),
                signed_line("Lease liability", liability_before - new),
                signed_line("Gain or loss", -gain),
            ]
        ),
        "assumptions": [
            f"Payments fall at the {timing} of each period. The asset cannot go below zero: any rest is a gain.",
            "Use the old rate for changes in an index, a market rent review or a residual guarantee, and a new rate for a change in term, a purchase option, a floating rate or a changed contract.",
        ],
    }


def sublease(
    framework,
    right_of_use_asset,
    sublease_term_periods,
    head_lease_periods_left,
    payments,
    rate_percent_per_period,
    timing="end",
    head_lease_short_term=False,
    asset_life_periods=None,
):
    limit = Decimal(75)
    base = head_lease_periods_left if framework == "ifrs" else asset_life_periods
    if base is None:
        raise need("US GAAP compares the sublease with the life of the asset itself. How long is that?", "asset_life_periods")
    share = sublease_term_periods / base * 100
    value = money(present_value(rate_percent_per_period, payments, 0 if timing == "start" else 1))
    finance = share >= limit and not head_lease_short_term
    if finance:
        gain = value - right_of_use_asset
        return {
            "result": {"classification": "finance", "net_investment": value, "gain": gain},
            "steps": [
                f"The sublease covers {share}% of the {'head lease' if framework == 'ifrs' else 'asset life'}: a finance lease",
                f"Gain = {value} - {right_of_use_asset} = {gain}",
            ],
            "entries": _tidy(
                [
                    dr("Net investment in sublease", value),
                    cr("Right-of-use asset", right_of_use_asset),
                    signed_line("Gain on sublease", -gain),
                ]
            ),
            "assumptions": ["75% is a common working limit for 'major part'. The head lease liability stays in the books."],
        }
    income = money(_sum(payments) / sublease_term_periods)
    return {
        "result": {"classification": "operating", "income_per_period": income, "right_of_use_asset": right_of_use_asset},
        "steps": [
            f"The sublease covers {share}%: an operating lease"
            if not head_lease_short_term
            else "The head lease is short-term, so the sublease is an operating lease"
        ],
        "assumptions": ["Keep the right-of-use asset and go on depreciating it. Rent income is spread evenly."],
    }


# --- Funds and insurance ---------------------------------------------------------------------------


def fund_unit_value(
    assets,
    liabilities,
    units,
    front_load_percent=ZERO,
    back_load_percent=ZERO,
    issue_units=ZERO,
    redeem_units=ZERO,
    undistributed_income=ZERO,
):
    net = _sum(assets.values()) - _sum((liabilities or {}).values())
    if net <= 0:
        raise invalid("Net assets must be positive.")
    value = net / units
    offer, back = value * (1 + front_load_percent / HUNDRED), value * (1 - back_load_percent / HUNDRED)
    if redeem_units > units:
        raise invalid("More units are redeemed than exist.")
    after = net + (issue_units - redeem_units) * value
    return {
        "result": {
            "net_assets": net,
            "net_asset_value_per_unit": value,
            "offer_price": offer,
            "redemption_price": back,
            "income_in_unit_price": undistributed_income / units,
            "element_of_income_in_new_units": (issue_units - redeem_units) * undistributed_income / units,
            "net_assets_after": after,
            "units_after": units + issue_units - redeem_units,
        },
        "steps": [
            f"Net asset value per unit = {net} / {units} = {value}",
            f"Offer price = {value} + {front_load_percent}%, redemption price = {value} - {back_load_percent}%",
        ],
        "assumptions": [
            "Investments are at fair value on the day. The load goes to the manager or distributor, not to the fund.",
            "Units are issued and redeemed at net asset value.",
        ],
    }


def insurance_contracts(
    framework, premiums, claims_and_costs, discount_rate_percent, risk_adjustment=ZERO, acquisition_costs=ZERO, coverage_units=None
):
    if framework == "us_gaap":
        raise Stop(
            "not_covered", "US GAAP measures insurance contracts under ASC 944, with other rules for each product. That is not covered."
        )
    n, r = len(claims_and_costs), discount_rate_percent / HUNDRED
    came = present_value(discount_rate_percent, premiums, 0)
    goes = present_value(discount_rate_percent, claims_and_costs, 1) + acquisition_costs
    first = money(came - goes - risk_adjustment)
    units = coverage_units or [ONE] * n
    if len(units) != n:
        raise invalid("Give one coverage unit figure for each year of claims.")
    margin, rows = max(first, ZERO), []
    left = _sum(units)
    if not left:
        raise invalid("Coverage units add up to zero.")
    for t in range(n):
        interest = money(margin * r)
        out = money((margin + interest) * units[t] / left) if t < n - 1 else margin + interest
        margin, left = margin + interest - out, left - units[t]
        rows.append({"year": t + 1, "interest": interest, "released_to_revenue": out, "contractual_service_margin": margin})
    return {
        "result": {
            "fulfilment_cash_flows": money(goes - came) + risk_adjustment,
            "contractual_service_margin": max(first, ZERO),
            "loss_at_start": max(-first, ZERO),
            "schedule": rows,
        },
        "steps": [
            f"Present value of premiums {money(came)} - claims and costs {money(goes)} - risk adjustment {risk_adjustment} = {first}",
            "A profit is held back as contractual service margin and released with the cover given"
            if first >= 0
            else "The group is onerous: the loss is recorded at once",
        ],
        "assumptions": [
            "General measurement model (IFRS 17). The first premium comes on day one, later ones a year apart. Claims are paid at the end of each year.",
            "Actual events follow the plan. Changes in estimates of future service would change the margin.",
        ],
    }


def premium_allocation(
    framework,
    premium,
    coverage_months,
    months_passed,
    acquisition_costs=ZERO,
    expense_acquisition_costs=False,
    expected_claims_for_rest=None,
    claims_incurred=ZERO,
    claims_paid=ZERO,
):
    if framework == "us_gaap":
        raise Stop("not_covered", "US short-duration contracts follow ASC 944-605 and ASC 944-40. That is not covered.")
    if months_passed > coverage_months:
        raise invalid("More months have passed than the contract covers.")
    if coverage_months > 12:
        raise need(
            "Is the simplified model a fair match for the general model? Cover above 12 months needs that test. Give 12 months or less here.",
            "coverage_months",
        )
    part = months_passed / coverage_months
    kept = ZERO if expense_acquisition_costs else acquisition_costs * (1 - part)
    earned, unearned = money(premium * part), money(premium * (1 - part))
    remaining = unearned - money(kept)
    loss = max((expected_claims_for_rest or ZERO) - remaining, ZERO)
    spent = acquisition_costs if expense_acquisition_costs else money(acquisition_costs * part)
    return {
        "result": {
            "insurance_revenue": earned,
            "liability_for_remaining_coverage": remaining + loss,
            "loss_component": loss,
            "liability_for_incurred_claims": claims_incurred - claims_paid,
            "acquisition_costs_expensed": spent,
            "insurance_service_result": earned - claims_incurred - spent - loss,
        },
        "steps": [
            f"Revenue = {premium} x {months_passed}/{coverage_months} = {earned}",
            f"Remaining coverage = {unearned} - acquisition costs not yet expensed {money(kept)} = {remaining}"
            + (f", plus loss {loss}" if loss else ""),
        ],
        "assumptions": [
            "Premium allocation approach (IFRS 17). Premium received at the start. Risk is even over the period. No discounting, as claims are paid within a year."
        ],
    }
