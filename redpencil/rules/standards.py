"""Tax, revenue, intangibles, leases, financial instruments, provisions and foreign currency (CAF-6)."""

from decimal import Decimal

from redpencil.engine import Stop, check_equal, cr, dr, invalid, money, need, signed_line
from redpencil.rules.quant import irr

ZERO, ONE, HUNDRED = Decimal(0), Decimal(1), Decimal(100)


def present_value(rate_percent, flows, first=1):
    """Value today of flows, the first one `first` periods from now."""
    return sum((x / (1 + rate_percent / HUNDRED) ** t for t, x in enumerate(flows, first)), ZERO)


# --- Income tax ------------------------------------------------------------------------------------


def deferred_tax(
    framework,
    items,
    tax_rate_percent,
    opening_net_liability=ZERO,
    tax_losses=ZERO,
    tax_losses_expected_to_be_used=None,
    other_comprehensive_income_before_tax=ZERO,
    current_tax=ZERO,
    current_tax_adjustment_of_last_year=ZERO,
):
    rate, rows, notes = tax_rate_percent / HUNDRED, [], []
    for i in items:
        gap = i["carrying_amount"] - i["tax_base"]
        taxable = gap if i["kind"] == "asset" else -gap
        row = {
            "name": i["name"],
            "temporary_difference": abs(gap),
            "type": "taxable" if taxable > 0 else "deductible" if taxable < 0 else "none",
            "deferred_tax": taxable * rate,
        }
        if i.get("exempt"):
            if framework == "us_gaap" and i["exempt"] == "first_recognition":
                raise Stop(
                    "not_permitted",
                    "US GAAP has no general exemption for differences that arise when an asset or liability is first recorded.",
                )
            row |= {
                "deferred_tax": ZERO,
                "left_out": "goodwill" if i["exempt"] == "goodwill" else "first recognition exemption (IAS 12.15, 12.24)",
            }
        rows.append(row)
    usable = ZERO
    if tax_losses:
        if tax_losses_expected_to_be_used is None:
            raise need("How much of the tax losses will probably be used against future taxable profit?", "tax_losses_expected_to_be_used")
        usable = min(tax_losses, tax_losses_expected_to_be_used)
        rows.append({"name": "Tax losses", "temporary_difference": usable, "type": "deductible", "deferred_tax": -usable * rate})
    liability, asset = sum((max(r["deferred_tax"], ZERO) for r in rows), ZERO), sum((max(-r["deferred_tax"], ZERO) for r in rows), ZERO)
    net = liability - asset
    movement, in_oci = net - opening_net_liability, other_comprehensive_income_before_tax * rate
    to_profit = movement - in_oci
    entries = [
        x
        for x in (
            signed_line("Deferred tax expense", to_profit),
            signed_line("Tax in other comprehensive income", in_oci),
            signed_line("Deferred tax", -movement),
        )
        if x["debit"] or x["credit"]
    ]
    unused = (tax_losses - usable) * rate
    if unused:
        notes.append(
            f"Deferred tax of {unused} on losses is not recognised"
            + (" (US GAAP shows it as an asset with a valuation allowance of the same amount)." if framework == "us_gaap" else ".")
        )
    if asset:
        notes.append("Enough future taxable profit is expected to use the deductible differences.")
    return {
        "result": {
            "deferred_tax_liability": liability,
            "deferred_tax_asset": asset,
            "net_liability": net,
            "movement": movement,
            "charge_to_profit": to_profit,
            "charge_to_oci": in_oci,
            "deferred_tax_not_recognised": unused,
            "tax_expense_in_profit": current_tax + current_tax_adjustment_of_last_year + to_profit,
            "items": rows,
        },
        "steps": [
            f"{r['name']}: {r['type']} difference {r['temporary_difference']} x {tax_rate_percent}% = {abs(r['deferred_tax'])}"
            + (f", left out: {r['left_out']}" if "left_out" in r else "")
            for r in rows
        ]
        + [
            f"Closing net liability {net} - opening {opening_net_liability} = {movement}, of which OCI {in_oci}",
            f"Tax expense = current {current_tax} + last year's adjustment {current_tax_adjustment_of_last_year} + deferred {to_profit}",
        ],
        "entries": entries,
        "assumptions": ["The rate is the one enacted for when the differences reverse. Deferred tax is not discounted."] + notes,
    }


def tax_reconciliation(profit_before_tax, tax_rate_percent, items, tax_expense=None):
    if not profit_before_tax:
        raise invalid("With no profit there is no effective rate.")
    rate, rows = tax_rate_percent / HUNDRED, []
    for i in items:
        effect = {"not_deductible": rate, "not_taxable": -rate, "tax_amount": ONE}[i["type"]] * i["amount"]
        rows.append({"name": i["name"], "effect": effect})
    start = profit_before_tax * rate
    expense = start + sum((r["effect"] for r in rows), ZERO)
    return {
        "result": {
            "tax_at_standard_rate": start,
            "items": rows,
            "tax_expense": expense,
            "effective_rate_percent": expense / profit_before_tax * 100,
        },
        "steps": [f"{profit_before_tax} x {tax_rate_percent}% = {start}"]
        + [f"{r['name']}: {r['effect']}" for r in rows]
        + [f"Tax expense = {expense}"],
        "checks": [check_equal("Agrees with the tax expense given", expense, tax_expense)] if tax_expense is not None else [],
        "assumptions": ["Temporary differences do not appear here: deferred tax already cancels them."],
    }


# --- Revenue ---------------------------------------------------------------------------------------


def _share(amount, weights):
    """Split an amount by weights to the cent, with rounding in the largest part."""
    whole = sum(weights, ZERO)
    if not whole:
        raise invalid("The weights add up to zero.")
    parts = [money(amount * w / whole) for w in weights]
    parts[weights.index(max(weights))] += money(amount) - sum(parts)
    return parts


def allocate_price(obligations, fixed_price=ZERO, variable_outcomes=(), variable_method=None, variable_limit=None, discount_belongs_to=()):
    steps, variable = [], ZERO
    if variable_outcomes:
        if variable_method is None:
            raise need(
                "Use the expected value (many similar contracts) or the most likely amount (two possible outcomes)?", "variable_method"
            )
        chance = sum((o["probability"] for o in variable_outcomes), ZERO)
        if chance != 1:
            raise invalid(f"The probabilities add up to {chance}, not 1.")
        variable = (
            sum((o["amount"] * o["probability"] for o in variable_outcomes), ZERO)
            if variable_method == "expected_value"
            else max(variable_outcomes, key=lambda o: o["probability"])["amount"]
        )
        steps.append(f"Variable part ({variable_method.replace('_', ' ')}) = {variable}")
        if variable_limit is not None and variable_limit < variable:
            variable = variable_limit
            steps.append(f"Limited to {variable_limit}: the rest could well be reversed later")
    price = fixed_price + variable
    alone = [o["standalone_price"] for o in obligations]
    chosen = [i for i, o in enumerate(obligations) if o["name"] in discount_belongs_to]
    if chosen:
        rest = sum((a for i, a in enumerate(alone) if i not in chosen), ZERO)
        inside = iter(_share(price - rest, [alone[i] for i in chosen]))
        parts = [next(inside) if i in chosen else a for i, a in enumerate(alone)]
        if min(parts) < 0:
            raise invalid("The discount is larger than the price of the items it belongs to.")
    else:
        parts = _share(price, alone)
    rows = [
        {
            "name": o["name"],
            "standalone_price": o["standalone_price"],
            "allocated": part,
            "revenue_to_date": money(part * o.get("percent_satisfied", ZERO) / HUNDRED),
        }
        for o, part in zip(obligations, parts)
    ]
    return {
        "result": {
            "transaction_price": price,
            "obligations": rows,
            "revenue_to_date": sum((r["revenue_to_date"] for r in rows), ZERO),
            "discount": sum(alone, ZERO) - price,
        },
        "steps": steps
        + [f"Transaction price = {price}, stand-alone prices total {sum(alone, ZERO)}"]
        + [f"{r['name']}: allocated {r['allocated']}, revenue so far {r['revenue_to_date']}" for r in rows],
        "assumptions": ["Each item listed is a separate promise the customer can use on its own."],
        "checks": [check_equal("Allocated amounts add up to the price", sum((r["allocated"] for r in rows), ZERO), money(price))],
    }


def revenue_over_time(
    contract_price,
    costs_to_date=None,
    costs_to_complete=None,
    percent_complete=None,
    revenue_recognised_before=ZERO,
    costs_recognised_before=ZERO,
    loss_provision_before=ZERO,
    billed_to_date=ZERO,
    received_to_date=ZERO,
    uninstalled_materials=ZERO,
    wasted_costs=ZERO,
    outcome_measurable=True,
):
    if costs_to_date is None or (costs_to_complete is None and outcome_measurable):
        raise need("Give the costs so far and the costs still to come.", "costs_to_date", "costs_to_complete")
    normal = costs_to_date - wasted_costs - uninstalled_materials
    if normal < 0:
        raise invalid("Wasted costs and uninstalled materials exceed the costs so far.")
    steps, notes = [], []
    if not outcome_measurable:
        revenue, share, expected_loss = min(costs_to_date - wasted_costs, contract_price), None, ZERO
        steps.append(f"The outcome cannot be measured yet, so revenue equals recoverable costs: {revenue}")
    else:
        whole = costs_to_date - wasted_costs + costs_to_complete
        if percent_complete is None:
            basis = whole - uninstalled_materials
            if not basis:
                raise invalid("There are no costs to measure progress with.")
            share = normal / basis
            steps.append(f"Progress = {normal} / {basis} = {share * 100}%")
        else:
            share = percent_complete / HUNDRED
        revenue = (contract_price - uninstalled_materials) * share + uninstalled_materials
        if uninstalled_materials:
            notes.append("Materials delivered but not yet installed bring revenue equal to their cost, without profit.")
        expected_loss = max(whole - contract_price, ZERO)
        if percent_complete is not None:
            notes.append("Costs are recognised as incurred, whatever the stage of completion.")
    revenue = money(revenue)
    profit_to_date = revenue - (costs_to_date - wasted_costs)
    provision = max(money(expected_loss) + profit_to_date, ZERO) if expected_loss else ZERO
    if expected_loss:
        steps.append(f"The contract will lose {expected_loss} in total, so all of it is recognised now: provision {money(provision)}")
    this_revenue, this_cost = revenue - revenue_recognised_before, costs_to_date - costs_recognised_before
    balance = revenue - billed_to_date
    return {
        "result": {
            "percent_complete": share * 100 if share is not None else None,
            "revenue_to_date": revenue,
            "revenue_this_year": this_revenue,
            "costs_this_year": this_cost,
            "loss_provision": money(provision),
            "profit_this_year": this_revenue - this_cost - (money(provision) - loss_provision_before),
            "contract_asset": max(balance, ZERO),
            "contract_liability": max(-balance, ZERO),
            "receivable": billed_to_date - received_to_date,
        },
        "steps": steps
        + [
            f"Revenue to date {revenue} - recognised before {revenue_recognised_before} = {this_revenue}",
            f"Revenue to date {revenue} - billed {billed_to_date} = {balance}",
        ],
        "assumptions": ["The contract meets the conditions for revenue over time.", *notes],
    }


def sales_with_returns(units, price, unit_cost, expected_return_percent, recovery_cost_per_unit=ZERO, returns_can_be_estimated=True):
    share = expected_return_percent / HUNDRED if returns_can_be_estimated else ONE
    back = units * share
    refund, asset = back * price, max(back * (unit_cost - recovery_cost_per_unit), ZERO)
    revenue, cost = units * price - refund, units * unit_cost - asset
    return {
        "result": {
            "revenue": revenue,
            "refund_liability": refund,
            "cost_of_sales": cost,
            "right_to_returned_goods": asset,
            "gross_profit": revenue - cost,
        },
        "steps": [
            f"Expected returns = {back} units",
            f"Revenue = {units * price} - {refund} = {revenue}",
            f"Asset for goods to come back = {back} x ({unit_cost} - {recovery_cost_per_unit}) = {asset}",
        ],
        "entries": [
            dr("Cash or receivable", units * price),
            cr("Revenue", revenue),
            cr("Refund liability", refund),
            dr("Cost of sales", cost),
            dr("Right to returned goods", asset),
            cr("Inventory", units * unit_cost),
        ],
        "assumptions": []
        if returns_can_be_estimated
        else ["Returns cannot be estimated, so no revenue is recognised until the right to return ends."],
    }


def deferred_payment_sale(payments, rate_percent, payment_at_delivery=ZERO):
    value = money(present_value(rate_percent, payments))
    balance, rows = value, []
    for t, x in enumerate(payments, 1):
        interest = money(balance * rate_percent / HUNDRED) if t < len(payments) else x - balance
        balance += interest - x
        rows.append({"period": t, "interest": interest, "payment": x, "balance": balance})
    return {
        "result": {"revenue": payment_at_delivery + value, "total_interest": sum((r["interest"] for r in rows), ZERO), "schedule": rows},
        "steps": [f"Revenue = {payment_at_delivery} + present value of the payments {value}"],
        "assumptions": ["Payments fall at the end of each period.", "If the customer pays within a year, the discount may be ignored."],
    }


# --- Intangible assets -----------------------------------------------------------------------------

INTANGIBLE_COSTS = {  # category: (IFRS, US GAAP). True: asset, False: expense
    "research": (False, False),
    "development_before_criteria": (False, False),
    "development_after_criteria": (True, False),
    "bought_separately": (True, True),
    "acquired_in_business_combination": (True, True),
    "bought_research_project": (True, False),
    "own_brand_or_customer_list": (False, False),
    "own_goodwill": (False, False),
    "legal_costs_of_patent": (True, True),
    "training": (False, False),
    "advertising": (False, False),
    "start_up": (False, False),
    "administration": (False, False),
    "software_early_stage": (False, False),
    "software_development_stage": (True, True),
    "software_after_launch": (False, False),
    "website_planning": (False, False),
    "website_infrastructure": (True, True),
    "website_design": (True, True),
    "website_content": (True, None),
    "website_content_advertising": (False, False),
    "website_operating": (False, False),
}


def intangible_costs(framework, items, amortisation_years=None, months_used_this_year=Decimal(12), website_earns_money=None):
    col, assets, expenses = 0 if framework == "ifrs" else 1, [], []
    for i in items:
        c = i["category"]
        capital = INTANGIBLE_COSTS[c][col]
        if capital is None:
            raise Stop("not_covered", "US GAAP on website content depends on its kind (ASC 350-50-25). Decide with an accountant.")
        if framework == "ifrs" and capital and c.startswith("website"):
            if website_earns_money is None:
                raise need(
                    "Can the website itself earn money, for example by taking orders? If it only advertises, all costs are expenses.",
                    "website_earns_money",
                )
            capital = website_earns_money
        (assets if capital else expenses).append(i)
    add = lambda xs: sum((x["amount"] for x in xs), ZERO)  # noqa: E731
    cost, charge = add(assets), ZERO
    if amortisation_years is not None:
        charge = money(cost / amortisation_years * months_used_this_year / 12)
    return {
        "result": {"intangible_asset": cost, "expensed": add(expenses), "amortisation": charge, "carrying_amount": cost - charge},
        "steps": [f"{x['name']}: {x['amount']} asset" for x in assets]
        + [f"{x['name']}: {x['amount']} expense" for x in expenses]
        + ([f"Amortisation = {cost} / {amortisation_years} years x {months_used_this_year} months = {charge}"] if charge else []),
        "assumptions": ["Development counts as an asset only from the day all six conditions are met. Earlier costs are never added back."]
        if framework == "ifrs"
        else ["Software here is for the company's own use. Software to be sold follows ASC 985-20."],
    }


# --- Leases ----------------------------------------------------------------------------------------


def lease_classification(
    framework,
    lease_term_years,
    asset_life_years,
    payments_present_value,
    asset_fair_value,
    ownership_transfers=False,
    purchase_option_certain=False,
    specialised_asset=False,
):
    term, value = lease_term_years / asset_life_years * 100, payments_present_value / asset_fair_value * 100
    signs = [
        t
        for t, yes in (
            ("ownership passes to the lessee", ownership_transfers),
            ("a purchase option is reasonably certain to be used", purchase_option_certain),
            (f"the term is {term.quantize(Decimal('0.1'))}% of the asset's life", term >= 75),
            (f"payments are worth {value.quantize(Decimal('0.1'))}% of fair value", value >= 90),
            ("only this lessee can use the asset without big changes", specialised_asset),
        )
        if yes
    ]
    kind = "finance" if signs else "operating"
    return {
        "result": {"classification": kind, "reasons": signs, "term_percent_of_life": term, "present_value_percent_of_fair_value": value},
        "steps": [f"{s}" for s in signs] or ["None of the tests is met"],
        "assumptions": ["75% and 90% are common working limits. The standards say 'major part' and 'substantially all'."]
        + (
            ["Under IFRS 16 only the lessor classifies leases. A lessee uses one model for all."]
            if framework == "ifrs"
            else ["For the lessor a finance lease is called a sales-type lease."]
        ),
    }


def lessee(
    framework,
    payments,
    rate_percent_per_period,
    timing,
    classification=None,
    exemption=None,
    initial_direct_costs=ZERO,
    incentives_received=ZERO,
    restoration_costs=ZERO,
    residual_guarantee_expected=ZERO,
    purchase_price_at_end=ZERO,
    asset_life_periods=None,
):
    n, r = len(payments), rate_percent_per_period / HUNDRED
    if exemption:
        if framework == "us_gaap" and exemption == "low_value":
            raise Stop(
                "not_permitted", "US GAAP has no low-value exemption. Only leases of 12 months or less may stay off the balance sheet."
            )
        cost = money((sum(payments, ZERO) - incentives_received) / n)
        return {
            "result": {"expense_per_period": cost, "right_of_use_asset": ZERO, "lease_liability": ZERO},
            "steps": [f"Straight-line expense = {cost} a period"],
            "assumptions": [
                "A short-term lease lasts 12 months or less and has no purchase option."
                if exemption == "short_term"
                else "Low value is judged for the item when new, about 5,000 US dollars."
            ],
        }
    if framework == "us_gaap" and classification is None:
        raise need("Is it a finance or an operating lease? Use leases.classification.", "classification")
    if framework == "ifrs" and classification == "operating":
        raise Stop(
            "not_permitted",
            "Under IFRS 16 a lessee has no operating leases. Use the single model, or the short-term or low-value exemption.",
        )
    notes = []
    if restoration_costs and framework == "us_gaap":
        notes.append("Restoration costs are an asset retirement obligation under US GAAP and are left out of the right-of-use asset.")
        restoration_costs = ZERO
    ending = residual_guarantee_expected + purchase_price_at_end
    at_start = payments[0] if timing == "start" else ZERO
    later = [*payments[1:], ZERO] if timing == "start" else list(payments)
    flows = [x + (ending if t == n - 1 else ZERO) for t, x in enumerate(later)]
    liability = money(present_value(rate_percent_per_period, flows))
    asset = liability + at_start + initial_direct_costs - incentives_received + restoration_costs
    span = (
        Decimal(n) if asset_life_periods is None else (asset_life_periods if purchase_price_at_end else min(Decimal(n), asset_life_periods))
    )
    if purchase_price_at_end and asset_life_periods is None:
        raise need("The asset will be bought, so it is depreciated over its own life. How long is that?", "asset_life_periods")
    straight = (sum(payments, ZERO) + residual_guarantee_expected + initial_direct_costs - incentives_received) / n
    rows, balance, book, spread = [], liability, asset, ZERO
    for t, x in enumerate(flows, 1):
        interest = money(balance * r) if t < n else money(x) - balance
        balance += interest - x
        if classification == "operating":
            now = money(straight * t) - spread
            spread += now
            row = {"lease_cost": now, "depreciation": now - interest}
        else:
            row = {"depreciation": money(asset * min(t / span, ONE)) - (asset - book)}
            row["total_expense"] = row["depreciation"] + interest
        book -= row["depreciation"]
        rows.append({"period": t, "interest": interest, "payment": x, "liability": balance, **row, "right_of_use_asset": book})
    return {
        "result": {
            "lease_liability": liability,
            "right_of_use_asset": asset,
            "schedule": rows,
            "liability_after_first_period": {
                "current": rows[0]["liability"] - rows[1]["liability"] if n > 1 else rows[0]["liability"],
                "non_current": rows[1]["liability"] if n > 1 else ZERO,
            },
        },
        "steps": [
            f"Liability = present value of payments not yet made at {rate_percent_per_period}% = {liability}",
            f"Right-of-use asset = {liability} + paid at the start {at_start} + direct costs {initial_direct_costs} - incentives {incentives_received} + restoration {restoration_costs} = {asset}",
        ],
        "entries": [
            x
            for x in (
                dr("Right-of-use asset", asset),
                cr("Lease liability", liability),
                signed_line("Cash", -(at_start + initial_direct_costs - incentives_received)),
                cr("Provision for restoration", restoration_costs),
            )
            if x["debit"] or x["credit"]
        ],
        "assumptions": [
            f"Payments fall at the {timing} of each period. The rate is per period: the rate in the lease, or else the lessee's borrowing rate.",
            *notes,
        ],
    }


def lessor(
    framework,
    classification,
    payments,
    timing,
    rate_percent_per_period=None,
    asset_fair_value=None,
    asset_carrying_amount=None,
    guaranteed_residual=ZERO,
    unguaranteed_residual=ZERO,
    initial_direct_costs=ZERO,
    manufacturer_or_dealer=False,
):
    n = len(payments)
    if classification == "operating":
        income = money(sum(payments, ZERO) / n)
        return {
            "result": {"income_per_period": income},
            "steps": [f"Straight-line rent income = {income} a period"],
            "assumptions": [
                "The lessor keeps the asset and goes on depreciating it. Direct costs are added to the asset and spread over the lease."
            ],
        }
    first = 0 if timing == "start" else 1
    residual = guaranteed_residual + unguaranteed_residual
    steps, notes = [], []
    if rate_percent_per_period is None:
        if asset_fair_value is None:
            raise need("Give the rate in the lease, or the asset's fair value to find it.", "rate_percent_per_period", "asset_fair_value")
        flows = [ZERO] * (n + 1)
        for t, x in enumerate(payments, first):
            flows[t] += x
        flows[n] += residual
        flows[0] -= asset_fair_value + (ZERO if manufacturer_or_dealer else initial_direct_costs)
        rate_percent_per_period = irr(flows)["result"]["irr_percent"]
        steps.append(f"Rate in the lease = {rate_percent_per_period}% a period")
    r = rate_percent_per_period / HUNDRED
    in_rent = present_value(rate_percent_per_period, payments, first)
    pv = lambda x: x / (1 + r) ** n  # noqa: E731
    net = money(in_rent + pv(residual))
    balance, rows = net - (payments[0] if timing == "start" else ZERO), []
    later = [*payments[1:], ZERO] if timing == "start" else list(payments)
    for t, x in enumerate(later, 1):
        income = money(balance * r) if t < n else x + residual - balance
        balance += income - x
        rows.append({"period": t, "finance_income": income, "payment": x, "net_investment": balance})
    gross = sum(payments, ZERO) + residual
    result = {
        "net_investment": net,
        "gross_investment": gross,
        "unearned_finance_income": gross - net,
        "rate_percent_per_period": rate_percent_per_period,
        "schedule": rows,
    }
    if manufacturer_or_dealer:
        if asset_fair_value is None or asset_carrying_amount is None:
            raise need("A maker or dealer needs the asset's fair value and carrying amount.", "asset_fair_value", "asset_carrying_amount")
        revenue = money(min(asset_fair_value, in_rent + pv(guaranteed_residual)))
        cost = asset_carrying_amount - money(pv(unguaranteed_residual))
        result |= {
            "sales_revenue": revenue,
            "cost_of_sales": cost,
            "selling_profit": revenue - cost,
            "direct_costs_expensed": initial_direct_costs,
        }
        steps.append(f"Selling profit = {revenue} - ({asset_carrying_amount} - present value of unguaranteed residual) = {revenue - cost}")
    return {
        "result": result,
        "steps": [*steps, f"Net investment = present value of payments and residual = {net}"],
        "assumptions": [f"Payments fall at the {timing} of each period.", *notes],
    }


# --- Financial instruments -------------------------------------------------------------------------


def _schedule(start, rate, flows):
    rows, balance = [], start
    for t, x in enumerate(flows, 1):
        interest = money(balance * rate / HUNDRED) if t < len(flows) else x - balance
        opening = balance
        balance += interest - x
        rows.append({"period": t, "opening": opening, "interest": interest, "cash": x, "closing": balance})
    return rows


def amortised_cost(
    party,
    face_value,
    coupon_rate_percent,
    periods,
    issue_price=None,
    market_rate_percent=None,
    transaction_costs=ZERO,
    redemption_amount=None,
):
    n, coupon = int(periods), face_value * coupon_rate_percent / HUNDRED
    back = face_value if redemption_amount is None else redemption_amount
    flows = [coupon] * (n - 1) + [coupon + back]
    if issue_price is None:
        if market_rate_percent is None:
            raise need("Give the issue price or the market rate.", "issue_price", "market_rate_percent")
        issue_price = money(present_value(market_rate_percent, flows))
    start = issue_price + (transaction_costs if party == "holder" else -transaction_costs)
    if start <= 0:
        raise invalid("The amount after costs must be positive.")
    if sum(flows) < start:
        raise invalid("The holder would get back less than was paid, so there is no positive effective rate.")
    if market_rate_percent is not None and not transaction_costs and start == money(present_value(market_rate_percent, flows)):
        rate = market_rate_percent
    else:
        rate = irr([-start, *flows])["result"]["irr_percent"]
    rows = _schedule(money(start), rate, [money(x) for x in flows])
    name, sign = ("Bond liability", 1) if party == "issuer" else ("Bond asset", -1)
    return {
        "result": {
            "initial_amount": money(start),
            "effective_rate_percent": rate,
            "schedule": rows,
            "total_interest": sum((r["interest"] for r in rows), ZERO),
        },
        "steps": [
            f"Initial amount = {issue_price} {'+' if party == 'holder' else '-'} costs {transaction_costs} = {start}",
            f"Effective rate = {rate}% a period",
            f"First period: interest {rows[0]['interest']}, cash {rows[0]['cash']}, closing {rows[0]['closing']}",
        ],
        "entries": [
            signed_line("Cash", sign * money(start)),
            signed_line(name, -sign * money(start)),
            signed_line("Interest", sign * rows[0]["interest"]),
            signed_line("Cash", -sign * rows[0]["cash"]),
            signed_line(name, -sign * (rows[0]["interest"] - rows[0]["cash"])),
        ],
        "assumptions": [
            "Rates and interest are per period, paid at its end. Entries show the start and the first period.",
            "Held to collect payments of principal and interest only.",
        ],
    }


def convertible_bond(
    framework, face_value, coupon_rate_percent, periods, market_rate_without_conversion_percent, issue_price=None, transaction_costs=ZERO
):
    price = face_value if issue_price is None else issue_price
    if framework == "us_gaap":
        return {
            "result": {"liability": price - transaction_costs, "equity": ZERO},
            "steps": ["US GAAP keeps most convertible debt as one liability since ASU 2020-06."],
            "assumptions": ["No large premium, and the conversion right is not a separate derivative."],
        }
    coupon = face_value * coupon_rate_percent / HUNDRED
    flows = [coupon] * (int(periods) - 1) + [coupon + face_value]
    debt = money(present_value(market_rate_without_conversion_percent, flows))
    equity = price - debt
    if equity < 0:
        raise invalid("The debt alone is worth more than the price. Check the market rate.")
    cost_debt = money(transaction_costs * debt / price)
    result = {"liability": debt - cost_debt, "equity": equity - (transaction_costs - cost_debt)}
    rate = market_rate_without_conversion_percent if not transaction_costs else irr([-result["liability"], *flows])["result"]["irr_percent"]
    return {
        "result": result | {"effective_rate_percent": rate, "schedule": _schedule(result["liability"], rate, [money(x) for x in flows])},
        "steps": [
            f"Liability = present value at {market_rate_without_conversion_percent}% = {debt}",
            f"Equity = {price} - {debt} = {equity}",
            f"Costs are shared in the same proportion: {cost_debt} and {transaction_costs - cost_debt}",
        ],
        "entries": [
            dr("Cash", price - transaction_costs),
            cr("Convertible bond liability", result["liability"]),
            cr("Equity component", result["equity"]),
        ],
        "assumptions": ["The equity part is never remeasured."],
    }


def investment_measurement(
    framework,
    category,
    purchase_price,
    fair_value,
    transaction_costs=ZERO,
    sale_price=None,
    earlier_gains_in_oci=ZERO,
    carrying_amount=None,
):
    allowed = {
        "ifrs": ("fair_value_through_profit", "fair_value_through_oci_debt", "fair_value_through_oci_equity"),
        "us_gaap": ("trading", "available_for_sale_debt", "equity_securities"),
    }
    if category not in allowed[framework]:
        raise invalid(
            f"For {framework} the category must be one of: {', '.join(allowed[framework])}. Use instruments.amortised_cost for items at amortised cost."
        )
    in_oci = category in ("fair_value_through_oci_debt", "fair_value_through_oci_equity", "available_for_sale_debt")
    start = carrying_amount if carrying_amount is not None else purchase_price + (transaction_costs if in_oci else ZERO)
    costs = ZERO if in_oci or carrying_amount is not None else transaction_costs
    end = fair_value if sale_price is None else sale_price
    gain = end - start
    result = {
        "initial_amount": start,
        "carrying_amount": ZERO if sale_price is not None else fair_value,
        "gain_in_profit": ZERO if in_oci else gain,
        "gain_in_oci": gain if in_oci else ZERO,
        "costs_expensed": costs,
    }
    steps = [f"{end} - {start} = {gain}, in {'other comprehensive income' if in_oci else 'profit or loss'}"]
    if sale_price is not None and in_oci:
        whole = earlier_gains_in_oci + gain
        if category == "fair_value_through_oci_equity":
            result["moved_to_retained_earnings"] = whole
            steps.append(f"The total of {whole} never goes to profit. It may be moved to retained earnings.")
        else:
            result |= {"moved_from_oci_to_profit": whole, "gain_in_profit": whole, "gain_in_oci": gain - whole}
            steps.append(f"The total of {whole} is moved from other comprehensive income to profit on sale")
    return {
        "result": result,
        "steps": steps,
        "assumptions": [
            "For debt, interest and credit losses are recorded in profit first. The figures here are the remaining change in value."
        ]
        if "debt" in category
        else [],
    }


def expected_credit_loss(framework, exposures=(), ageing=(), opening_allowance=ZERO, written_off=ZERO):
    if not exposures and not ageing:
        raise need("Give loans (exposures) or receivables by age (ageing).", "exposures or ageing")
    rows = []
    for x in exposures:
        stage = int(x["stage"])
        lifetime = stage > 1 or framework == "us_gaap"
        key = "lifetime_default_percent" if lifetime else "twelve_month_default_percent"
        if stage == 3 and key not in x:
            x = x | {key: HUNDRED}
        if key not in x:
            raise need(f"{x['name']}: the {key.replace('_', ' ')} is needed.", key)
        loss = (
            x["balance"]
            * x[key]
            / HUNDRED
            * x["loss_if_default_percent"]
            / HUNDRED
            / (1 + x.get("effective_rate_percent", ZERO) / HUNDRED) ** x.get("years_to_loss", ZERO)
        )
        interest_on = x["balance"] - loss if stage == 3 and framework == "ifrs" else x["balance"]
        rows.append(
            {
                "name": x["name"],
                "basis": "lifetime" if lifetime else "12 months",
                "allowance": money(loss),
                "interest_is_charged_on": money(interest_on),
            }
        )
    for x in ageing:
        rows.append({"name": x["name"], "basis": "lifetime", "allowance": money(x["balance"] * x["loss_percent"] / HUNDRED)})
    closing = sum((r["allowance"] for r in rows), ZERO)
    charge = closing - opening_allowance + written_off
    return {
        "result": {"allowance": closing, "charge_to_profit": charge, "items": rows},
        "steps": [f"{r['name']}: {r['basis']} loss {r['allowance']}" for r in rows]
        + [f"Charge = closing {closing} - opening {opening_allowance} + written off {written_off} = {charge}"],
        "entries": [signed_line("Credit loss expense", charge), signed_line("Loss allowance", -charge)] if charge else [],
        "assumptions": ["Loss rates already reflect current conditions and forecasts."]
        + (["US GAAP uses lifetime losses from the first day (ASC 326)."] if framework == "us_gaap" and exposures else []),
    }


# --- Provisions and foreign currency ---------------------------------------------------------------


def provision(
    framework,
    present_obligation,
    probability_percent,
    outcomes=(),
    low=None,
    high=None,
    many_similar_items=False,
    years_to_payment=ZERO,
    discount_rate_percent=None,
    judged_likely=None,
):
    if not present_obligation:
        return {
            "result": {"treatment": "nothing", "provision": ZERO},
            "steps": ["No past event has created a duty, so nothing is recorded. Future costs that can be avoided are not provisions."],
        }
    if framework == "us_gaap" and 50 < probability_percent < 75 and judged_likely is None:
        raise need(
            "US GAAP asks whether the payment is likely, a higher bar than 'more likely than not'. Do you judge it likely?", "judged_likely"
        )
    likely = judged_likely if judged_likely is not None and framework == "us_gaap" else probability_percent > 50
    if not likely:
        remote = probability_percent <= 5
        return {
            "result": {"treatment": "nothing" if remote else "disclose_contingent_liability", "provision": ZERO},
            "steps": [
                f"A chance of {probability_percent}% is {'remote: no note is needed' if remote else 'not enough to record a liability: explain it in the notes'}"
            ],
        }
    if outcomes:
        chance = sum((o["probability"] for o in outcomes), ZERO)
        if chance != 1:
            raise invalid(f"The probabilities add up to {chance}, not 1.")
        amount = (
            sum((o["amount"] * o["probability"] for o in outcomes), ZERO)
            if many_similar_items
            else max(outcomes, key=lambda o: o["probability"])["amount"]
        )
        why = "expected value, as there are many similar items" if many_similar_items else "most likely outcome of a single case"
    elif low is not None and high is not None:
        amount, why = (
            (low, "lowest figure of the range, as no figure is better")
            if framework == "us_gaap"
            else ((low + high) / 2, "middle of the range, as every figure is equally likely")
        )
    else:
        raise need("Give the possible outcomes, or the low and high ends of a range.", "outcomes", "low", "high")
    steps, notes = [f"Best estimate = {amount} ({why})"], []
    if years_to_payment and discount_rate_percent is not None:
        if framework == "us_gaap":
            notes.append("US GAAP discounts only if both the amount and the dates are fixed or can be reliably found.")
        amount = amount / (1 + discount_rate_percent / HUNDRED) ** years_to_payment
        steps.append(f"Discounted {years_to_payment} years at {discount_rate_percent}% = {money(amount)}")
    return {
        "result": {
            "treatment": "record_provision",
            "provision": money(amount),
            "unwinding_next_year": money(amount * discount_rate_percent / HUNDRED) if years_to_payment and discount_rate_percent else ZERO,
        },
        "steps": steps,
        "entries": [dr("Expense", money(amount)), cr("Provision", money(amount))],
        "assumptions": [
            *notes,
            "An expected refund from an insurer is a separate asset, recorded only when it is virtually certain."
            if framework == "ifrs"
            else "An expected insurance recovery is a separate asset, recorded when it is probable.",
        ],
    }


def decommissioning(framework, asset_cost, estimated_cost, life_years, discount_rate_percent, years, changes=()):
    n = int(life_years)
    by_year = {int(c["at_end_of_year"]): c for c in changes}
    if changes and framework == "us_gaap":
        raise Stop(
            "not_covered", "Under US GAAP each change in an asset retirement obligation is a layer with its own rate. That is not covered."
        )
    if any(not 0 < y < n for y in by_year):
        raise invalid("A change must fall before the end of the asset's life.")
    rate, estimate = discount_rate_percent, estimated_cost
    duty = money(estimate / (1 + rate / HUNDRED) ** n)
    asset, rows, to_profit_total, first = asset_cost + duty, [], ZERO, duty
    for y in range(1, int(years) + 1):
        if y > n:
            raise invalid("The schedule is longer than the asset's life.")
        charge = money(asset / (n - y + 1))
        unwinding = money(duty * rate / HUNDRED)
        asset, duty, change, gain = asset - charge, duty + unwinding, ZERO, ZERO
        if y in by_year:
            rate, estimate = by_year[y].get("discount_rate_percent", rate), by_year[y].get("estimated_cost", estimate)
            new = money(estimate / (1 + rate / HUNDRED) ** (n - y))
            change = new - duty
            gain = max(-change - asset, ZERO)  # the asset cannot fall below zero
            duty, asset = new, max(asset + change, ZERO)
            to_profit_total += gain
        rows.append(
            {
                "year": y,
                "depreciation": charge,
                "finance_cost": unwinding,
                "change_in_provision": change,
                "gain_in_profit": gain,
                "asset": asset,
                "provision": duty,
            }
        )
    return {
        "result": {"provision_at_start": first, "asset_at_start": asset_cost + first, "schedule": rows},
        "steps": [f"Provision = {estimated_cost} discounted {n} years at {discount_rate_percent}% = {first}"]
        + [
            f"Year {r['year']}: depreciation {r['depreciation']}, unwinding {r['finance_cost']}, change {r['change_in_provision']}, provision {r['provision']}, asset {r['asset']}"
            for r in rows
        ],
        "entries": [dr("Asset", asset_cost + first), cr("Cash", asset_cost), cr("Provision", first)],
        "assumptions": ["Straight-line depreciation, no residual value, cost model. Changes happen at the end of the year."],
    }


def onerous_contract(framework, cost_to_fulfil, benefits, cost_to_exit=None):
    if framework == "us_gaap":
        raise Stop(
            "not_permitted",
            "US GAAP does not record a general provision for onerous contracts. Only specific cases, such as loss-making construction contracts, are recorded.",
        )
    net = cost_to_fulfil - benefits
    amount = max(net if cost_to_exit is None else min(net, cost_to_exit), ZERO)
    return {
        "result": {"provision": amount, "onerous": amount > 0},
        "steps": [
            f"Net cost of going on = {cost_to_fulfil} - {benefits} = {net}, cost of leaving = {cost_to_exit}",
            f"Provision = the lower one = {amount}",
        ],
        "assumptions": [
            "Cost to fulfil includes direct costs and a share of other costs that relate to contracts. Test the assets used for impairment first."
        ],
    }


def foreign_currency(kind, amount, rate_at_transaction, changes):
    if kind == "non_monetary_at_cost":
        return {
            "result": {
                "recorded_amount": money(amount * rate_at_transaction),
                "carrying_amount": money(amount * rate_at_transaction),
                "total_gain": ZERO,
            },
            "steps": [f"{amount} x {rate_at_transaction} = {money(amount * rate_at_transaction)}. Items at cost are not retranslated."],
        }
    sign = 1 if kind == "receivable" else -1
    left, rate, first, rows = amount, rate_at_transaction, money(amount * rate_at_transaction), []
    for c in changes:
        settled = c.get("amount_settled", ZERO)
        if settled > left:
            raise invalid(f"{c['date']}: {settled} is settled but only {left} is outstanding.")
        moved = settled if c.get("event", "year_end") == "settlement" else left
        if c.get("event", "year_end") == "settlement" and not settled:
            moved = settled = left
        gain = money(sign * moved * (c["rate"] - rate))
        rows.append(
            {
                "date": c["date"],
                "event": c.get("event", "year_end"),
                "rate_before": rate,
                "rate": c["rate"],
                "foreign_amount": moved,
                "gain": gain,
                "cash": money(settled * c["rate"]),
            }
        )
        left -= settled
        if c.get("event", "year_end") == "year_end":
            rate = c["rate"]
    total = sum((r["gain"] for r in rows), ZERO)
    return {
        "result": {
            "recorded_amount": first,
            "carrying_amount": money(left * rate),
            "foreign_amount_outstanding": left,
            "total_gain": total,
            "changes": rows,
        },
        "steps": [f"Recorded at {amount} x {rate_at_transaction} = {first}"]
        + [
            f"{r['date']}: {r['foreign_amount']} x ({r['rate']} - {r['rate_before']}) = {'gain' if r['gain'] >= 0 else 'loss'} {abs(r['gain'])}"
            for r in rows
        ],
        "assumptions": [
            "Rates are units of the company's own currency for one unit of foreign currency. Gains and losses go to profit or loss."
        ],
    }
