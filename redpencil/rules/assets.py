"""Inventories and property, plant and equipment (PRC-1 D)."""

import calendar
from datetime import date, timedelta
from decimal import Decimal

from redpencil.engine import Stop, cr, dr, invalid, money, need, signed_line
from redpencil.rules.bookkeeping import _date

ZERO = Decimal(0)

# True = part of the asset's cost, False = expense when incurred, None = recoverable, so neither.
INVENTORY_COSTS = {
    "purchase_price": True,
    "import_duty": True,
    "non_recoverable_tax": True,
    "transport_in": True,
    "handling": True,
    "direct_labour": True,
    "production_overhead": True,
    "recoverable_tax": None,
    "abnormal_waste": False,
    "storage_after_production": False,
    "administration": False,
    "selling": False,
}
PPE_COSTS = {
    "purchase_price": True,
    "import_duty": True,
    "non_recoverable_tax": True,
    "delivery": True,
    "site_preparation": True,
    "installation": True,
    "professional_fees": True,
    "testing": True,
    "dismantling_provision": True,
    "recoverable_tax": None,
    "training": False,
    "administration": False,
    "advertising": False,
    "maintenance": False,
    "relocation": False,
    "initial_operating_loss": False,
}


def _initial_cost(items, trade_discount, table):
    capital, expense, recoverable = [], [], []
    for i in items:
        {True: capital, False: expense, None: recoverable}[table[i["category"]]].append(i)
    add = lambda xs: sum((x["amount"] for x in xs), ZERO)  # noqa: E731
    cost = add(capital) - trade_discount
    if cost < 0:
        raise invalid("The trade discount exceeds the cost.")
    return {
        "result": {"cost": cost, "expensed": add(expense), "recoverable_tax": add(recoverable)},
        "steps": [
            f"{i['description']}: {i['amount']} ({label})"
            for label, xs in (("in cost", capital), ("expensed", expense), ("recoverable, not a cost", recoverable))
            for i in xs
        ]
        + [f"Cost = {add(capital)} - trade discount {trade_discount} = {cost}"],
    }


def inventory_cost(items, trade_discount=ZERO):
    return _initial_cost(items, trade_discount, INVENTORY_COSTS)


def ppe_cost(items, trade_discount=ZERO):
    return _initial_cost(items, trade_discount, PPE_COSTS)


def inventory_cost_flow(method, movements, framework, system=None, opening_units=ZERO, opening_unit_cost=None, selling_price=None):
    if method == "lifo" and framework == "ifrs":
        raise Stop("not_permitted", "IFRS does not allow LIFO. Use FIFO or weighted average (IAS 2.25).")
    if method != "fifo" and system is None:
        raise need("Weighted average and LIFO give different answers under perpetual and periodic systems. Which one?", "system")
    if opening_units and opening_unit_cost is None:
        raise need("Give the unit cost of the opening inventory.", "opening_unit_cost")
    kinds = {m["type"] for m in movements}
    for n, m in enumerate(movements, 1):
        if m["type"] in ("purchase", "purchase_return") and "unit_cost" not in m:
            raise need(f"Movement {n} is a {m['type'].replace('_', ' ')} without a unit cost.", f"unit_cost of movement {n}")
    periodic = system == "periodic" and method != "fifo"
    if periodic and method == "lifo" and "loss" in kinds:
        raise Stop("not_covered", "Stock losses under periodic LIFO are not covered: the split from cost of sales is a policy choice.")

    layers = [[opening_units, opening_unit_cost]] if opening_units else []  # [units, unit cost], oldest first
    issued = []  # layers used by sales, most recent last, so that a customer return can undo them
    units = lambda kind: sum((m["units"] for m in movements if m["type"] == kind), ZERO)  # noqa: E731
    value = lambda kind: sum((m["units"] * m["unit_cost"] for m in movements if m["type"] == kind), ZERO)  # noqa: E731
    available_units = opening_units + units("purchase") - units("purchase_return")
    available_cost = sum((u * c for u, c in layers), ZERO) + value("purchase") - value("purchase_return")
    sold, lost = units("sale") - units("sale_return"), units("loss")
    if available_units < 0 or available_cost < 0 or sold + lost > available_units:
        raise invalid(f"{sold + lost} units left stock but only {available_units} were available.")
    if sold < 0:
        raise invalid("Customers returned more units than were sold.")

    def on_hand():
        return sum((x[0] for x in layers), ZERO)

    def pool():  # weighted average keeps one layer
        if method == "average" and layers:
            count = on_hand()
            total = sum((u * c for u, c in layers), ZERO)
            layers[:] = [[count, total / count]] if count else []

    def take(count, record):
        cost = ZERO
        while count:
            k = 0 if method == "fifo" else -1
            used = min(count, layers[k][0])
            cost += used * layers[k][1]
            record.append([used, layers[k][1]])
            layers[k][0] -= used
            count -= used
            if not layers[k][0]:
                layers.pop(k)
        return cost

    def send_back(count, unit_cost, n):
        if method == "average":
            total = sum((u * c for u, c in layers), ZERO) - count * unit_cost
            left = on_hand() - count
            if left < 0 or total < 0 or (not left and total):
                raise invalid(f"Movement {n} returns more units or value than is in stock.")
            layers[:] = [[left, total / left]] if left else []
            return
        for k in range(len(layers) - 1, -1, -1):
            if layers[k][1] == unit_cost and count:
                used = min(count, layers[k][0])
                layers[k][0] -= used
                count -= used
        if count:
            raise invalid(f"Movement {n} returns goods costing {unit_cost}, but not enough of them are still in stock.")
        layers[:] = [x for x in layers if x[0]]

    steps, cost_sold, cost_lost = [], ZERO, ZERO
    if periodic and method == "average":
        average = available_cost / available_units if available_units else ZERO
        cost_sold, cost_lost = sold * average, lost * average
        steps.append(f"Average = {available_cost} / {available_units} units")
    elif periodic:
        for n, m in enumerate(movements, 1):
            if m["type"] == "purchase":
                layers.append([m["units"], m["unit_cost"]])
            elif m["type"] == "purchase_return":
                send_back(m["units"], m["unit_cost"], n)
        cost_sold = take(sold, issued)
    else:
        for n, m in enumerate(movements, 1):
            kind, count = m["type"], m["units"]
            if kind == "purchase":
                layers.append([count, m["unit_cost"]])
                pool()
            elif kind == "purchase_return":
                send_back(count, m["unit_cost"], n)
            elif kind == "sale_return":
                if count > sum((x[0] for x in issued), ZERO):
                    raise invalid(f"Movement {n} returns more units than have been sold so far.")
                back = ZERO
                while count:
                    used = min(count, issued[-1][0])
                    back += used * issued[-1][1]
                    layers.insert(0 if method == "fifo" else len(layers), [used, issued[-1][1]])
                    issued[-1][0] -= used
                    count -= used
                    if not issued[-1][0]:
                        issued.pop()
                pool()
                cost_sold -= back
                steps.append(f"Movement {n}: {m['units']} units returned by a customer at cost {money(back)}")
                continue
            else:
                if count > on_hand():
                    raise invalid(f"Movement {n} takes {count} units but only {on_hand()} are on hand. Check the order.")
                cost = take(count, issued if kind == "sale" else [])
                if kind == "sale":
                    cost_sold += cost
                else:
                    cost_lost += cost
                steps.append(f"Movement {n}: {count} units {'sold' if kind == 'sale' else 'lost'} at cost {money(cost)}")
                continue
            if method == "average" and layers:
                steps.append(f"Movement {n}: new average = {layers[0][1].quantize(Decimal('0.0001'))}")
    cogs, losses = money(cost_sold), money(cost_lost)
    closing = money(available_cost) - cogs - losses
    steps.append(f"Closing inventory = available {money(available_cost)} - cost of sales {cogs} - losses {losses} = {closing}")
    result = {
        "cost_of_sales": cogs,
        "closing_inventory": closing,
        "closing_units": available_units - sold - lost,
        "cost_available": money(available_cost),
        "inventory_losses": losses,
    }
    if selling_price is not None:
        result["gross_profit"] = money(sold * selling_price) - cogs
    checks = []
    if not (periodic and method == "average"):
        layer_value = sum((u * c for u, c in layers), ZERO)
        checks = [
            {
                "name": "Closing inventory agrees with units left on hand",
                "passed": abs(layer_value - closing) <= Decimal("0.02"),
                "left": money(layer_value),
                "right": closing,
            }
        ]
    notes = ["Movements are in date order."]
    if "sale_return" in kinds:
        notes.append("Goods returned by customers come back at the cost of the units most recently sold.")
    if "loss" in kinds:
        notes.append("Losses are shown separately from cost of sales.")
    return {"result": result, "steps": steps, "checks": checks, "assumptions": notes}


def inventory_valuation(items, framework, basis="item", cost_method=None):
    if framework == "ifrs" and basis != "item":
        raise Stop(
            "not_permitted",
            "IAS 2.29 compares cost and NRV item by item (or for groups of similar items). "
            "Combine similar items into one line if they qualify.",
        )
    if framework == "us_gaap" and cost_method is None:
        raise need("Under US GAAP the test depends on the cost method: fifo, average, lifo or retail?", "cost_method")
    use_market = framework == "us_gaap" and cost_method in ("lifo", "retail")
    rows = []
    for i in items:
        nrv = i["selling_price"] - i.get("costs_to_complete", ZERO) - i.get("costs_to_sell", ZERO)
        limit = max(nrv, ZERO)
        if use_market:
            gaps = [k for k in ("replacement_cost", "normal_profit") if k not in i]
            if gaps:
                raise need(
                    f"{i['name']}: LIFO and retail use lower of cost or market, which needs more facts.",
                    *[f"{k} of {i['name']}" for k in gaps],
                )
            limit = max(min(i["replacement_cost"], nrv), nrv - i["normal_profit"], ZERO)
        prior = i.get("prior_write_down", ZERO)
        cost = i["units"] * i["unit_cost"]
        if prior > cost:
            raise invalid(f"{i['name']}: the earlier write-down exceeds cost.")
        # US GAAP: an earlier write-down sets a new, lower cost basis that cannot be reversed.
        ceiling = cost - prior if framework == "us_gaap" else cost
        rows.append(
            {
                "name": i["name"],
                "cost": cost,
                "book_before": cost - prior,
                "ceiling": ceiling,
                "limit": i["units"] * limit,
                "nrv_per_unit": nrv,
            }
        )
    if basis == "item":
        for r in rows:
            r["carrying_amount"] = money(min(r["ceiling"], r["limit"]))
        carrying = sum((r["carrying_amount"] for r in rows), ZERO)
    else:
        carrying = money(min(sum((r["ceiling"] for r in rows), ZERO), sum((r["limit"] for r in rows), ZERO)))
    before = money(sum((r["book_before"] for r in rows), ZERO))
    change = before - carrying
    entries = [signed_line("Cost of sales", change), signed_line("Inventories", -change)] if change else []
    return {
        "result": {
            "carrying_amount": carrying,
            "carrying_amount_before": before,
            "write_down": max(change, ZERO),
            "reversal": max(-change, ZERO),
            "items": [{k: v for k, v in r.items() if k not in ("ceiling", "book_before")} for r in rows],
        },
        "steps": [f"{r['name']}: cost {r['cost']}, upper limit {r['limit']} (NRV per unit {r['nrv_per_unit']})" for r in rows]
        + [f"Carrying amount = {carrying}, change = {-change}"],
        "entries": entries,
        "assumptions": ["Market = replacement cost, capped at NRV and floored at NRV less normal profit."] if use_market else [],
    }


def _add_years(d, n):
    return date(d.year + n, d.month, calendar.monthrange(d.year + n, d.month)[1])


def _fractions(years, convention, start, first_end, disposal):
    """Share of each year the asset is depreciated for."""
    if start is None:
        return [Decimal(1)] * years, [f"Year {i + 1}" for i in range(years)]
    ends = [_add_years(first_end, i) for i in range(years)]
    index = lambda d: d.year * 12 + d.month  # noqa: E731
    out = []
    for i, end in enumerate(ends):
        begin = _add_years(first_end, i - 1) + timedelta(days=1)
        if convention == "monthly":  # month of purchase counts, month of disposal does not
            last = min(index(end), index(disposal) - 1) if disposal else index(end)
            out.append(Decimal(max(0, last - max(index(start), index(begin)) + 1)) / 12)
        elif convention == "daily":
            last = min(end, disposal - timedelta(days=1)) if disposal else end
            days = (last - max(start, begin)).days + 1
            out.append(Decimal(max(0, days)) / ((end - begin).days + 1))
        else:  # full year in the year of purchase, none in the year of disposal
            out.append(Decimal(0 if disposal and disposal <= end else 1))
    return out, [e.isoformat() for e in ends]


def depreciation_schedule(
    cost,
    method,
    years=None,
    residual_value=ZERO,
    useful_life_years=None,
    rate_percent=None,
    total_units=None,
    units_per_year=None,
    start_date=None,
    first_year_end=None,
    disposal_date=None,
    convention=None,
):
    if residual_value > cost:
        raise invalid("Residual value exceeds cost, so there is nothing to depreciate.")
    wanted = {
        "straight_line": "useful_life_years",
        "sum_of_years_digits": "useful_life_years",
        "double_declining": "useful_life_years",
        "reducing_balance": "rate_percent",
    }
    given = {"useful_life_years": useful_life_years, "rate_percent": rate_percent}
    assumptions = []
    if method == "straight_line" and useful_life_years is None and rate_percent is not None:
        useful_life_years = 100 / rate_percent
        assumptions.append("The straight-line rate applies to cost less residual value.")
    elif method in wanted and given[wanted[method]] is None:
        raise need(f"The {method} method needs {wanted[method]}.", wanted[method])
    depreciable = cost - residual_value

    if method == "units_of_production":
        if total_units is None or units_per_year is None:
            raise need("Units of production needs total_units and units_per_year.", "total_units", "units_per_year")
        fractions, labels = [Decimal(1)] * len(units_per_year), [f"Year {i + 1}" for i in range(len(units_per_year))]
    else:
        if years is None:
            raise need("How many financial years should the schedule cover?", "years")
        years = int(years)
        start = _date(start_date, "start_date") if start_date else None
        end = _date(first_year_end, "first_year_end") if first_year_end else None
        disposal = _date(disposal_date, "disposal_date") if disposal_date else None
        if (start is None) != (end is None):
            raise need("start_date and first_year_end go together.", "start_date" if start is None else "first_year_end")
        if disposal and start is None:
            raise need("A disposal date needs start_date and first_year_end too.", "start_date", "first_year_end")
        if start:
            if end.day != calendar.monthrange(end.year, end.month)[1]:
                raise invalid("first_year_end must be the last day of a month.")
            if not _add_years(end, -1) < start <= end:
                raise invalid("start_date must fall inside the year that ends on first_year_end.")
            if disposal and not start <= disposal <= _add_years(end, years - 1):
                raise invalid("disposal_date must fall after start_date and inside the schedule.")
            if convention is None:
                convention = "monthly"
                assumptions.append(
                    "No policy was given for part years. Charged monthly: a full month in the month of "
                    "purchase and none in the month of disposal. Other policies change the answer."
                )
        fractions, labels = _fractions(years, convention, start, end, disposal)

    if method == "sum_of_years_digits":
        if useful_life_years != useful_life_years.to_integral_value():
            raise invalid("Sum of the years' digits needs a whole number of years.")
        life = int(useful_life_years)

        def used_up(t):
            whole = min(int(t), life)
            parts = sum(life - k for k in range(whole)) + (t - whole) * max(life - whole, 0)
            return depreciable * parts / (life * (life + 1) // 2)

    accumulated, elapsed, units, rows = ZERO, ZERO, ZERO, []
    for i, (fraction, label) in enumerate(zip(fractions, labels)):
        opening = money(accumulated)
        if method == "straight_line":
            accumulated += depreciable / useful_life_years * fraction
        elif method == "units_of_production":
            units += units_per_year[i]
            accumulated = depreciable * units / total_units
        elif method == "sum_of_years_digits":
            elapsed += fraction
            accumulated = used_up(elapsed)
        else:
            rate = rate_percent / 100 if method == "reducing_balance" else 2 / useful_life_years
            accumulated += (cost - accumulated) * min(rate, Decimal(1)) * fraction
        accumulated = min(accumulated, depreciable)
        rows.append(
            {
                "period": label,
                "charge": money(accumulated) - opening,
                "accumulated": money(accumulated),
                "carrying_amount": money(cost) - money(accumulated),
            }
        )
    return {
        "result": {"schedule": rows, "total_depreciation": money(accumulated), "carrying_amount": money(cost) - money(accumulated)},
        "steps": [f"{r['period']}: charge {r['charge']}, carrying amount {r['carrying_amount']}" for r in rows],
        "assumptions": assumptions
        + ["The cost given holds only capital items: no staff training, maintenance, insurance or administration."],
    }


def revised_depreciation(carrying_amount, remaining_life_years, residual_value=ZERO):
    if residual_value >= carrying_amount:
        return {"result": {"annual_charge": ZERO}, "steps": ["Residual value is at or above the carrying amount, so the charge is zero."]}
    charge = money((carrying_amount - residual_value) / remaining_life_years)
    return {
        "result": {"annual_charge": charge},
        "steps": [f"({carrying_amount} - {residual_value}) / {remaining_life_years} = {charge}"],
        "assumptions": ["A change of estimate applies from now on. Earlier years are not restated. Straight-line."],
    }


def ppe_disposal(cost, accumulated_depreciation, proceeds, selling_costs=ZERO, part_exchange_allowance=ZERO):
    if accumulated_depreciation > cost:
        raise invalid("Accumulated depreciation exceeds cost.")
    carrying = cost - accumulated_depreciation
    net = proceeds + part_exchange_allowance - selling_costs
    gain = net - carrying
    entries = [cr("Asset at cost", cost)]
    if accumulated_depreciation:
        entries.append(dr("Accumulated depreciation", accumulated_depreciation))
    if proceeds - selling_costs:
        entries.append(signed_line("Cash", proceeds - selling_costs))
    if part_exchange_allowance:
        entries.append(dr("New asset (part exchange)", part_exchange_allowance))
    if gain:
        entries.append(signed_line("Gain or loss on disposal", -gain))
    return {
        "result": {"carrying_amount": carrying, "net_proceeds": net, "gain": max(gain, ZERO), "loss": max(-gain, ZERO)},
        "steps": [
            f"Carrying amount = {cost} - {accumulated_depreciation} = {carrying}",
            f"Net proceeds {net} - carrying amount {carrying} = {gain}",
        ],
        "entries": entries,
        "assumptions": [
            "Depreciation has been charged up to the disposal date.",
            "Any part-exchange allowance equals the old asset's fair value.",
        ],
    }
