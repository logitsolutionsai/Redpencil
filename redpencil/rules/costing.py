"""Management accounting: costing, variances and short-term decisions (CAF-5)."""

from decimal import Decimal

from redpencil.engine import Stop, check_equal, invalid, money, need
from redpencil.rules.reporting import total

ZERO, ONE, HUNDRED = Decimal(0), Decimal(1), Decimal(100)


def _sum(xs):
    return sum(xs, ZERO)


def favourable(x):
    return "favourable" if x > 0 else "adverse" if x < 0 else "none"


def _solve(matrix, right):
    """Small linear system by elimination with row swaps."""
    n, m = len(right), [[*row, r] for row, r in zip(matrix, right)]
    for k in range(n):
        best = max(range(k, n), key=lambda i: abs(m[i][k]))
        if abs(m[best][k]) < Decimal("1e-20"):
            raise Stop("no_solution", "The service departments pass all their cost round in a circle.")
        m[k], m[best] = m[best], m[k]
        for i in range(n):
            if i != k:
                f = m[i][k] / m[k][k]
                m[i] = [a - f * b for a, b in zip(m[i], m[k])]
    return [m[i][n] / m[i][i] for i in range(n)]


# --- Overheads -------------------------------------------------------------------------------------


def overhead_absorption(
    budgeted_overhead, budgeted_activity, actual_activity=None, actual_overhead=None, cost_of_sales=None, closing_inventory=None
):
    rate = budgeted_overhead / budgeted_activity
    result, steps = {"rate": rate}, [f"Rate = {budgeted_overhead} / {budgeted_activity} = {rate}"]
    if actual_activity is not None:
        absorbed = money(rate * actual_activity)
        result["absorbed"] = absorbed
        steps.append(f"Absorbed = {rate} x {actual_activity} = {absorbed}")
        if actual_overhead is not None:
            gap = absorbed - actual_overhead
            result |= {"over_absorbed": max(gap, ZERO), "under_absorbed": max(-gap, ZERO)}
            steps.append(f"{'Over' if gap >= 0 else 'Under'}-absorbed = {absorbed} - {actual_overhead} = {abs(gap)}")
            if cost_of_sales is not None and closing_inventory is not None:
                part = money(gap * cost_of_sales / (cost_of_sales + closing_inventory))
                result |= {"adjust_cost_of_sales": -part, "adjust_inventory": -(gap - part)}
                steps.append("Shared between cost of sales and inventory in proportion to their amounts")
    return {
        "result": result,
        "steps": steps,
        "assumptions": ["Unless shared out, the difference goes to profit or loss: under-absorbed lowers profit."],
    }


def overhead_allocation(production_departments, service_departments, overheads, service_use, method, order=None, absorption_base=None):
    names = [*production_departments, *service_departments]
    if len(set(names)) != len(names):
        raise invalid("Department names must be different.")
    primary, steps = dict.fromkeys(names, ZERO), []
    for x in overheads:
        share = x["shares"]
        if any(k not in names for k in share):
            raise invalid(f"{x['name']}: unknown department in shares.")
        base = total(share)
        if not base:
            raise invalid(f"{x['name']}: the shares add up to zero.")
        for k, v in share.items():
            primary[k] += x["amount"] * v / base
        steps.append(f"{x['name']} {x['amount']}: " + ", ".join(f"{k} {money(x['amount'] * v / base)}" for k, v in share.items()))
    for s in service_departments:
        if s not in service_use:
            raise need(f"Who uses {s}?", f"service_use.{s}")
        if any(k not in names for k in service_use[s]):
            raise invalid(f"{s}: unknown department in its use.")
    use = {s: {k: v for k, v in service_use[s].items() if k != s} for s in service_departments}  # work for itself is ignored
    final = {p: primary[p] for p in production_departments}
    if method == "reciprocal":
        n = len(service_departments)
        share = lambda s, k: use[s].get(k, ZERO) / total(use[s])  # noqa: E731
        matrix = [
            [(ONE if i == j else ZERO) - (share(service_departments[j], service_departments[i]) if i != j else ZERO) for j in range(n)]
            for i in range(n)
        ]
        full = dict(zip(service_departments, _solve(matrix, [primary[s] for s in service_departments])))
        steps += [f"{s}: full cost with services from others = {money(v)}" for s, v in full.items()]
        for s in service_departments:
            for p in production_departments:
                final[p] += full[s] * share(s, p)
    else:
        queue = list(service_departments) if order is None else list(order)
        if sorted(queue) != sorted(service_departments):
            raise invalid("order must list every service department once.")
        cost = {s: primary[s] for s in service_departments}
        for i, s in enumerate(queue):
            targets = [*production_departments, *(queue[i + 1 :] if method == "step" else [])]
            base = _sum(use[s].get(k, ZERO) for k in targets)
            if not base:
                raise invalid(f"{s} serves none of the departments left.")
            for k in targets:
                part = cost[s] * use[s].get(k, ZERO) / base
                if k in final:
                    final[k] += part
                else:
                    cost[k] += part
            steps.append(f"{s}: {money(cost[s])} shared out")
    result = {"primary": {k: money(v) for k, v in primary.items()}, "production_departments": {k: money(v) for k, v in final.items()}}
    if absorption_base:
        result["absorption_rates"] = {k: final[k] / absorption_base[k] for k in production_departments if absorption_base.get(k)}
    before, after = money(total(primary)), money(total(final))
    return {
        "result": result,
        "steps": steps + [f"{k}: {money(v)}" for k, v in final.items()],
        "checks": [check_equal("All overhead ends in production departments", before, after)],
        "assumptions": ["The repeated distribution method ends at the same figures as simultaneous equations."]
        if method == "reciprocal"
        else ["Service departments are closed in the order given."]
        if method == "step"
        else ["Work between service departments is ignored."],
    }


def activity_based_costing(activities, products, volume_base=None):
    names = [p["name"] for p in products]
    overhead, steps, pools = dict.fromkeys(names, ZERO), [], []
    for a in activities:
        if any(k not in names for k in a["drivers"]):
            raise invalid(f"{a['name']}: unknown product in drivers.")
        rate = a["cost"] / total(a["drivers"])
        pools.append({"activity": a["name"], "rate": rate})
        steps.append(f"{a['name']}: {a['cost']} / {total(a['drivers'])} = {rate} for each driver")
        for k, v in a["drivers"].items():
            overhead[k] += rate * v
    rows, whole = [], _sum(a["cost"] for a in activities)
    base = total(volume_base) if volume_base else None
    for p in products:
        direct = p.get("direct_cost_per_unit", ZERO)
        row = {
            "name": p["name"],
            "overhead": money(overhead[p["name"]]),
            "overhead_per_unit": overhead[p["name"]] / p["units"],
            "cost_per_unit": direct + overhead[p["name"]] / p["units"],
        }
        if base:
            old = whole * volume_base.get(p["name"], ZERO) / base
            row |= {"traditional_overhead_per_unit": old / p["units"], "traditional_cost_per_unit": direct + old / p["units"]}
        rows.append(row)
    return {
        "result": {"driver_rates": pools, "products": rows},
        "steps": steps + [f"{r['name']}: overhead {r['overhead']}, cost per unit {r['cost_per_unit']}" for r in rows],
        "checks": [check_equal("All overhead is charged to products", money(total(overhead)), money(whole))],
    }


def absorption_and_marginal(
    units_produced,
    units_sold,
    price,
    variable_production_cost,
    fixed_production_overhead,
    normal_output=None,
    variable_selling_cost=ZERO,
    other_fixed_costs=ZERO,
    opening_units=ZERO,
    opening_fixed_cost_per_unit=None,
):
    closing = opening_units + units_produced - units_sold
    if closing < 0:
        raise invalid("More units were sold than were available.")
    level = units_produced if normal_output is None else normal_output
    rate = fixed_production_overhead / level
    before = rate if opening_fixed_cost_per_unit is None else opening_fixed_cost_per_unit
    contribution = units_sold * (price - variable_production_cost - variable_selling_cost)
    marginal = contribution - fixed_production_overhead - other_fixed_costs
    held_open, held_close = opening_units * before, closing * rate
    absorption = marginal + held_close - held_open
    if closing > units_produced:
        raise Stop(
            "not_covered", "Closing inventory includes units from the opening inventory. Give the fixed cost of each layer separately."
        )
    gap = rate * units_produced - fixed_production_overhead
    return {
        "result": {
            "contribution": contribution,
            "marginal_costing_profit": marginal,
            "absorption_costing_profit": absorption,
            "closing_units": closing,
            "fixed_overhead_per_unit": rate,
            "over_absorbed": max(gap, ZERO),
            "under_absorbed": max(-gap, ZERO),
            "closing_inventory_marginal": closing * variable_production_cost,
            "closing_inventory_absorption": closing * (variable_production_cost + rate),
        },
        "steps": [
            f"Contribution = {units_sold} x ({price} - {variable_production_cost} - {variable_selling_cost}) = {contribution}",
            f"Marginal costing profit = {contribution} - fixed costs {fixed_production_overhead + other_fixed_costs} = {marginal}",
            f"Absorption costing profit = {marginal} + fixed cost in closing stock {held_close} - in opening stock {held_open} = {absorption}",
        ],
        "assumptions": ["Opening stock is sold first and has the same variable cost."],
    }


# --- Cost behaviour and labour ---------------------------------------------------------------------


def high_low(observations, predict=None, fixed_cost_step=None):
    low, high = min(observations, key=lambda x: x["activity"]), max(observations, key=lambda x: x["activity"])
    if low["activity"] == high["activity"]:
        raise invalid("The activity levels must differ.")
    lift = ZERO
    if fixed_cost_step and low["activity"] < fixed_cost_step["above_activity"] <= high["activity"]:
        lift = fixed_cost_step["extra_cost"]
    adjust = lambda x: x["cost"] / x.get("price_index", HUNDRED) * HUNDRED  # noqa: E731
    variable = (adjust(high) - lift - adjust(low)) / (high["activity"] - low["activity"])
    fixed = adjust(low) - variable * low["activity"]
    result = {"variable_cost_per_unit": variable, "fixed_cost": fixed}
    steps = [
        f"Variable cost = ({adjust(high)}{f' - step {lift}' if lift else ''} - {adjust(low)}) / ({high['activity']} - {low['activity']}) = {variable}",
        f"Fixed cost = {adjust(low)} - {variable} x {low['activity']} = {fixed}",
    ]
    if predict is not None:
        extra = fixed_cost_step["extra_cost"] if fixed_cost_step and predict >= fixed_cost_step["above_activity"] else ZERO
        result["predicted_cost"] = fixed + extra + variable * predict
        steps.append(f"At {predict}: {fixed + extra} + {variable} x {predict} = {result['predicted_cost']}")
    return {
        "result": result,
        "steps": steps,
        "assumptions": [
            "Costs move in a straight line. Only two points are used, so one odd figure can mislead. stats.regression uses all points."
        ]
        + (["Costs were restated to price index 100."] if any("price_index" in x for x in observations) else []),
    }


def incentive_pay(
    scheme,
    hours_worked,
    hourly_rate,
    units_made=None,
    standard_hours_per_unit=None,
    piece_rate=None,
    guaranteed_day_wage=True,
    share_percent=Decimal(50),
    rate_bands=(),
):
    time_wage = hours_worked * hourly_rate
    allowed = units_made * standard_hours_per_unit if None not in (units_made, standard_hours_per_unit) else None
    if scheme in ("halsey", "rowan", "differential_piece") and allowed is None:
        raise need("This scheme needs the units made and the standard hours for each.", "units_made", "standard_hours_per_unit")
    saved = max(allowed - hours_worked, ZERO) if allowed is not None else ZERO
    steps, bonus = [f"Time wage = {hours_worked} x {hourly_rate} = {time_wage}"], ZERO
    if allowed is not None:
        steps.append(f"Time allowed {allowed}, time saved {saved}")
    if scheme == "time":
        pay = time_wage
    elif scheme == "halsey":
        bonus = saved * hourly_rate * share_percent / HUNDRED
        pay = time_wage + bonus
    elif scheme == "rowan":
        bonus = saved / allowed * time_wage if allowed else ZERO
        pay = time_wage + bonus
    else:
        if units_made is None:
            raise need("How many units were made?", "units_made")
        if scheme == "piece":
            rate = (
                piece_rate
                if piece_rate is not None
                else hourly_rate * standard_hours_per_unit
                if standard_hours_per_unit is not None
                else None
            )
            if rate is None:
                raise need("Give the piece rate, or the standard hours for a unit.", "piece_rate")
        else:
            if piece_rate is None or not rate_bands:
                raise need("Give the piece rate and the bands of efficiency with their percent of that rate.", "piece_rate", "rate_bands")
            efficiency = allowed / hours_worked * 100
            fits = [b for b in rate_bands if efficiency >= b["from_efficiency_percent"]]
            if not fits:
                raise invalid(f"No band covers an efficiency of {efficiency}%.")
            rate = piece_rate * max(fits, key=lambda b: b["from_efficiency_percent"])["percent_of_rate"] / HUNDRED
            steps.append(f"Efficiency = {efficiency}%, so the rate is {rate}")
        pay = units_made * rate
        steps.append(f"Piece pay = {units_made} x {rate} = {pay}")
        if guaranteed_day_wage and pay < time_wage:
            pay = time_wage
            steps.append("The guaranteed time wage is higher")
    result = {"total_pay": pay, "bonus": bonus, "pay_per_hour": pay / hours_worked, "hours_saved": saved}
    if units_made:
        result["labour_cost_per_unit"] = pay / units_made
    return {"result": result, "steps": steps + [f"Total pay = {pay}"], "assumptions": []}


def labour_ratios(actual_hours, standard_hours_of_output=None, budgeted_hours=None, leavers_replaced=None, average_staff=None):
    result, steps = {}, []
    if standard_hours_of_output is not None:
        result["efficiency_percent"] = standard_hours_of_output / actual_hours * 100
        steps.append(f"Efficiency = {standard_hours_of_output} / {actual_hours}")
        if budgeted_hours is not None:
            result["production_volume_percent"] = standard_hours_of_output / budgeted_hours * 100
            steps.append(f"Production volume = {standard_hours_of_output} / {budgeted_hours}")
    if budgeted_hours is not None:
        result["capacity_percent"] = actual_hours / budgeted_hours * 100
        steps.append(f"Capacity = {actual_hours} / {budgeted_hours}")
    if leavers_replaced is not None and average_staff:
        result["labour_turnover_percent"] = leavers_replaced / average_staff * 100
        steps.append(f"Labour turnover = {leavers_replaced} / {average_staff}")
    if not result:
        raise need("Give standard hours of output, budgeted hours or staff figures.", "standard_hours_of_output", "budgeted_hours")
    return {"result": result, "steps": steps}


def learning_curve(first_time, learning_rate_percent, total_units, units_already_made=ZERO, steady_from_unit=None, rate_per_hour=None):
    rate = learning_rate_percent / HUNDRED
    b = rate.ln() / Decimal(2).ln()
    whole = lambda x: first_time * x ** (1 + b) if x else ZERO  # noqa: E731

    def hours(x):
        if steady_from_unit is None or x <= steady_from_unit:
            return whole(x)
        return whole(steady_from_unit) + (x - steady_from_unit) * (whole(steady_from_unit) - whole(steady_from_unit - 1))

    if units_already_made >= total_units:
        raise invalid("total_units counts from the very first unit, so it must be above the units already made.")
    so_far, extra = hours(total_units), hours(total_units) - hours(units_already_made)
    result = {
        "index": b,
        "average_time": so_far / total_units,
        "total_time": so_far,
        "time_for_these_units": extra,
        "average_time_for_these_units": extra / (total_units - units_already_made),
    }
    if rate_per_hour is not None:
        result["labour_cost"] = money(extra * rate_per_hour)
    return {
        "result": result,
        "steps": [
            f"b = log {rate} / log 2 = {b}",
            f"Average time for {total_units} = {first_time} x {total_units}^b = {so_far / total_units}",
            f"Time for the {total_units - units_already_made} units wanted = {extra}",
        ],
        "assumptions": [
            "The average time of all units falls by the same percent each time output doubles.",
            "If learning is by batches, count batches, with first_time for the first batch.",
        ],
    }


# --- Manufacturing, process and joint costs --------------------------------------------------------


def cost_of_goods_manufactured(
    opening_materials,
    purchases,
    closing_materials,
    direct_labour,
    production_overheads,
    opening_work_in_progress=ZERO,
    closing_work_in_progress=ZERO,
    opening_finished_goods=ZERO,
    closing_finished_goods=ZERO,
    direct_expenses=ZERO,
    scrap_sales=ZERO,
    sales=None,
):
    used = opening_materials + purchases - closing_materials
    prime = used + direct_labour + direct_expenses
    factory = prime + total(production_overheads) - scrap_sales
    made = factory + opening_work_in_progress - closing_work_in_progress
    sold = made + opening_finished_goods - closing_finished_goods
    if min(used, made, sold) < 0:
        raise invalid("A cost comes out negative. Check the inventory figures.")
    return {
        "result": {
            "materials_used": used,
            "prime_cost": prime,
            "conversion_cost": direct_labour + total(production_overheads),
            "factory_cost": factory,
            "cost_of_goods_manufactured": made,
            "cost_of_sales": sold,
            "gross_profit": None if sales is None else sales - sold,
        },
        "steps": [
            f"Materials used = {opening_materials} + {purchases} - {closing_materials} = {used}",
            f"Prime cost = {used} + {direct_labour} + {direct_expenses} = {prime}",
            f"Factory cost = {prime} + overheads {total(production_overheads)} - scrap {scrap_sales} = {factory}",
            f"Cost of goods manufactured = {factory} + {opening_work_in_progress} - {closing_work_in_progress} = {made}",
            f"Cost of sales = {made} + {opening_finished_goods} - {closing_finished_goods} = {sold}",
        ],
    }


def process_costing(
    method,
    units_started,
    costs_added,
    good_units,
    opening_units=ZERO,
    opening_completion=None,
    opening_costs=None,
    closing_units=ZERO,
    closing_completion=None,
    normal_loss_percent=ZERO,
    normal_loss_units=None,
    scrap_value_per_unit=ZERO,
    loss_completion=None,
    scrap_reduces=None,
):
    parts = list(costs_added)
    if opening_units and (opening_completion is None or opening_costs is None):
        raise need("Opening work in progress needs its completion and costs.", "opening_completion", "opening_costs")
    if closing_units and closing_completion is None:
        raise need("How complete is the closing work in progress, for each cost?", "closing_completion")
    for name, d in (
        ("opening_completion", opening_completion),
        ("closing_completion", closing_completion),
        ("loss_completion", loss_completion),
        ("opening_costs", opening_costs),
    ):
        if d is not None and set(d) != set(parts):
            raise invalid(f"{name} must have the same costs as costs_added: {', '.join(parts)}.")
    lost = opening_units + units_started - good_units - closing_units
    if lost < 0:
        raise invalid(f"{-lost} more units come out than went in.")
    normal = units_started * normal_loss_percent / HUNDRED if normal_loss_units is None else normal_loss_units
    abnormal = lost - normal  # negative: abnormal gain
    done = lambda d, k: (d or {}).get(k, HUNDRED) / HUNDRED  # noqa: E731
    first = scrap_reduces or parts[0]
    if first not in parts:
        raise invalid(f"scrap_reduces must be one of: {', '.join(parts)}.")
    steps, unit_cost, equivalent, pot = (
        [f"Units lost {lost}: normal {normal}, abnormal {'gain' if abnormal < 0 else 'loss'} {abs(abnormal)}"],
        {},
        {},
        {},
    )
    fifo = method == "fifo"
    for k in parts:
        completed = good_units - opening_units * done(opening_completion, k) if fifo and opening_units else good_units
        equivalent[k] = completed + closing_units * done(closing_completion, k) + abnormal * done(loss_completion, k)
        pot[k] = (
            costs_added[k]
            + (ZERO if fifo or not opening_units else opening_costs[k])
            - (normal * scrap_value_per_unit if k == first else ZERO)
        )
        if equivalent[k] <= 0:
            raise invalid(f"There are no equivalent units for {k}.")
        unit_cost[k] = pot[k] / equivalent[k]
        steps.append(f"{k}: {pot[k]} / {equivalent[k]} equivalent units = {unit_cost[k]}")
    closing = money(_sum(closing_units * done(closing_completion, k) * unit_cost[k] for k in parts))
    odd = money(_sum(abnormal * done(loss_completion, k) * unit_cost[k] for k in parts))
    brought = total(opening_costs) if opening_units else ZERO
    everything = brought + total(costs_added) - normal * scrap_value_per_unit
    output = money(everything) - closing - odd
    exact = _sum(
        (good_units - (opening_units * done(opening_completion, k) if fifo and opening_units else ZERO)) * unit_cost[k] for k in parts
    ) + (brought if fifo else ZERO)
    net_odd = odd - abnormal * scrap_value_per_unit
    return {
        "result": {
            "equivalent_units": equivalent,
            "cost_per_equivalent_unit": unit_cost,
            "total_cost_per_equivalent_unit": total(unit_cost),
            "cost_of_good_output": output,
            "closing_work_in_progress": closing,
            "normal_loss_units": normal,
            "normal_loss_scrap_value": normal * scrap_value_per_unit,
            "abnormal_loss_units": max(abnormal, ZERO),
            "abnormal_gain_units": max(-abnormal, ZERO),
            "abnormal_cost": odd,
            "abnormal_loss_net_charge_to_profit": net_odd,
        },
        "steps": steps + [f"Good output {output}, closing work in progress {closing}, abnormal {odd}"],
        "checks": [
            {
                "name": "Good output at unit cost agrees with the balance of the account",
                "passed": abs(exact - output) <= Decimal("0.05"),
                "left": money(exact),
                "right": output,
            }
        ],
        "assumptions": [
            f"Money from selling normal loss lowers the cost of {first}.",
            "The cost of normal loss is carried by all good units, including closing work in progress.",
            "Loss is found at the end of the process." if loss_completion is None else "Abnormal units are costed at the completion given.",
        ],
    }


def joint_costs(method, joint_cost, products, by_product_income=ZERO):
    pool = joint_cost - by_product_income
    if pool < 0:
        raise invalid("By-product income is larger than the joint cost.")
    rows = []
    for p in products:
        extra, final = p.get("further_cost", ZERO), p.get("final_price")
        at_split = p.get("price_at_split_off")
        if method == "physical_units":
            weight = p["units"]
        elif method == "sales_value_at_split_off":
            if at_split is None:
                raise need(f"{p['name']}: what is its price at split-off?", "price_at_split_off")
            weight = p["units"] * at_split
        else:
            price = final if final is not None else at_split
            if price is None:
                raise need(f"{p['name']}: what is its final price?", "final_price")
            weight = p["units"] * price - (extra if final is not None else ZERO)
        rows.append(
            {
                "p": p,
                "weight": weight,
                "sales": p["units"] * (final if final is not None else at_split or ZERO),
                "extra": extra if final is not None else ZERO,
            }
        )
    steps = [f"Joint cost to share = {joint_cost} - by-product {by_product_income} = {pool}"]
    if method == "constant_gross_margin":
        sales = _sum(r["sales"] for r in rows)
        margin = (sales - pool - _sum(r["extra"] for r in rows)) / sales
        steps.append(f"Overall margin = {margin * 100}%")
        shares = [r["sales"] * (1 - margin) - r["extra"] for r in rows]
    else:
        if any(r["weight"] < 0 for r in rows):
            raise invalid("A product has a negative net realisable value. Treat it as waste or a by-product.")
        base = _sum(r["weight"] for r in rows)
        shares = [pool * r["weight"] / base for r in rows]
    shares = [money(x) for x in shares]
    shares[shares.index(max(shares))] += money(pool) - _sum(shares)
    out = []
    for r, share in zip(rows, shares):
        cost = share + r["extra"]
        out.append(
            {
                "name": r["p"]["name"],
                "joint_cost": share,
                "total_cost": cost,
                "cost_per_unit": cost / r["p"]["units"],
                "sales": r["sales"],
                "gross_profit": r["sales"] - cost if r["sales"] else None,
            }
        )
    return {
        "result": {"products": out},
        "steps": steps + [f"{x['name']}: joint cost {x['joint_cost']}" for x in out],
        "checks": [check_equal("All joint cost is shared", _sum(shares), money(pool))],
        "assumptions": ["Shared joint costs are for valuing stock. Never use them to decide on further processing."],
    }


def target_cost(selling_price, required_margin_percent, current_cost, margin_on="price"):
    target = (
        selling_price * (1 - required_margin_percent / HUNDRED)
        if margin_on == "price"
        else selling_price / (1 + required_margin_percent / HUNDRED)
    )
    return {
        "result": {"target_cost": target, "cost_gap": max(current_cost - target, ZERO)},
        "steps": [f"Target cost = {target}", f"Gap = {current_cost} - {target} = {current_cost - target}"],
        "assumptions": ["Close the gap by redesign, fewer parts, cheaper materials or less waste, without losing what customers value."],
    }


# --- Variances (favourable is positive) ------------------------------------------------------------


def _named(d):
    return {k: {"amount": abs(money(v)), "type": favourable(money(v)), "signed": money(v)} for k, v in d.items()}


def _inputs_variances(items, output_units, amount, price, words, purchased=False):
    """Price, usage, mix and yield for materials or labour grades. amount/price: names of the inputs."""
    rows, used, standard_input = [], ZERO, ZERO
    for i in items:
        actual, std_price = i[f"actual_{amount}"], i[f"standard_{price}"]
        bought = i.get("purchased_quantity", actual) if purchased else actual
        if f"actual_{price}" in i:
            paid = bought * i[f"actual_{price}"]
        elif "actual_cost" in i:
            paid = i["actual_cost"]
        else:
            raise need(f"{i['name']}: give the actual {price} or the actual cost.", f"actual_{price}")
        allowed = output_units * i[f"standard_{amount}_per_unit"]
        used, standard_input = used + actual, standard_input + allowed
        rows.append(
            {
                "i": i,
                "actual": actual,
                "std_price": std_price,
                "allowed": allowed,
                "price": bought * std_price - paid,
                "usage": (allowed - actual) * std_price,
            }
        )
    out = []
    for r in rows:
        line = {words[0]: r["price"], words[1]: r["usage"]}
        if len(rows) > 1:
            in_mix = used * r["allowed"] / standard_input
            line |= {"mix": (in_mix - r["actual"]) * r["std_price"], "yield": (r["allowed"] - in_mix) * r["std_price"]}
        out.append(line)
    sums = {k: _sum(x[k] for x in out) for k in out[0]}
    return [{"name": r["i"]["name"], **_named(x)} for r, x in zip(rows, out)], sums


def material_variances(output_units, materials):
    lines, sums = _inputs_variances(materials, output_units, "quantity", "price", ("price", "usage"), purchased=True)
    result = _named(sums | {"total": sums["price"] + sums["usage"]})
    return {
        "result": {**result, "materials": lines},
        "steps": [f"{k}: {v['amount']} {v['type']}" for k, v in result.items()],
        "assumptions": [
            "Price = (standard - actual price) x quantity bought, or used if purchases are not given.",
            "Usage = (standard quantity for actual output - actual quantity) x standard price. Mix + yield = usage.",
        ],
    }


def labour_variances(output_units, grades):
    worked = [g | {"actual_hours": g["hours_paid"] - g.get("idle_hours", ZERO)} for g in grades]
    if any(g["actual_hours"] < 0 for g in worked):
        raise invalid("Idle hours exceed the hours paid.")
    for g in grades:
        if "actual_rate" not in g and "actual_cost" not in g:
            raise need(f"{g['name']}: give the actual rate or the actual cost.", "actual_rate")
    lines, sums = _inputs_variances(worked, output_units, "hours", "rate", ("rate", "efficiency"))
    idle = -_sum(g.get("idle_hours", ZERO) * g["standard_rate"] for g in grades)
    # The rate variance is on all hours paid, so add back idle hours at standard rate.
    sums["rate"] = _sum(
        g["hours_paid"] * g["standard_rate"] - (g["actual_cost"] if "actual_cost" in g else g["hours_paid"] * g["actual_rate"])
        for g in grades
    )
    result = _named(sums | {"idle_time": idle, "total": sums["rate"] + sums["efficiency"] + idle})
    keep = [{"name": x["name"], **{k: v for k, v in x.items() if k in ("efficiency", "mix", "yield")}} for x in lines]
    return {
        "result": {**result, "grades": keep},
        "steps": [f"{k}: {v['amount']} {v['type']}" for k, v in result.items()],
        "assumptions": ["Rate is on hours paid, efficiency on hours worked, and idle time at the standard rate."],
    }


def overhead_variances(
    output_units,
    standard_hours_per_unit=None,
    actual_hours=None,
    variable_rate_per_hour=None,
    actual_variable_overhead=None,
    budgeted_fixed_overhead=None,
    budgeted_units=None,
    actual_fixed_overhead=None,
    costing="absorption",
):
    out, steps = {}, []
    hours_known = standard_hours_per_unit is not None and actual_hours is not None
    if variable_rate_per_hour is not None:
        if actual_variable_overhead is None or not hours_known:
            raise need(
                "Variable overhead needs actual cost, actual hours and standard hours for a unit.",
                "actual_variable_overhead",
                "actual_hours",
                "standard_hours_per_unit",
            )
        out["variable_expenditure"] = actual_hours * variable_rate_per_hour - actual_variable_overhead
        out["variable_efficiency"] = (output_units * standard_hours_per_unit - actual_hours) * variable_rate_per_hour
        steps += [
            f"Variable expenditure = {actual_hours} x {variable_rate_per_hour} - {actual_variable_overhead}",
            f"Variable efficiency = ({output_units * standard_hours_per_unit} - {actual_hours}) x {variable_rate_per_hour}",
        ]
    if budgeted_fixed_overhead is not None:
        if actual_fixed_overhead is None:
            raise need("What was the actual fixed overhead?", "actual_fixed_overhead")
        out["fixed_expenditure"] = budgeted_fixed_overhead - actual_fixed_overhead
        steps.append(f"Fixed expenditure = {budgeted_fixed_overhead} - {actual_fixed_overhead}")
        if costing == "absorption":
            if budgeted_units is None:
                raise need("How many units were budgeted?", "budgeted_units")
            per_unit = budgeted_fixed_overhead / budgeted_units
            out["fixed_volume"] = (output_units - budgeted_units) * per_unit
            steps.append(f"Fixed volume = ({output_units} - {budgeted_units}) x {per_unit}")
            if hours_known:
                rate = per_unit / standard_hours_per_unit
                out["fixed_capacity"] = (actual_hours - budgeted_units * standard_hours_per_unit) * rate
                out["fixed_efficiency"] = (output_units * standard_hours_per_unit - actual_hours) * rate
                steps.append(
                    f"Volume = capacity ({actual_hours} - {budgeted_units * standard_hours_per_unit}) x {rate} + efficiency ({output_units * standard_hours_per_unit} - {actual_hours}) x {rate}"
                )
    if not out:
        raise need("Give the figures for variable or fixed overhead.", "variable_rate_per_hour", "budgeted_fixed_overhead")
    whole = _sum(v for k, v in out.items() if k not in ("fixed_capacity", "fixed_efficiency"))
    return {
        "result": _named(out | {"total": whole}),
        "steps": steps,
        "assumptions": ["Under marginal costing there is no fixed volume variance."]
        if costing == "marginal"
        else ["Use hours worked, without idle time, for efficiency."],
    }


def sales_variances(products, costing="absorption"):
    actual_total, budget_total = _sum(p["actual_units"] for p in products), _sum(p["budgeted_units"] for p in products)
    if not budget_total:
        raise invalid("Budgeted units are zero.")
    lines, sums = [], {"price": ZERO, "volume": ZERO, "mix": ZERO, "quantity": ZERO}
    for p in products:
        in_mix = actual_total * p["budgeted_units"] / budget_total
        x = {
            "price": (p["actual_price"] - p["standard_price"]) * p["actual_units"],
            "volume": (p["actual_units"] - p["budgeted_units"]) * p["standard_margin"],
            "mix": (p["actual_units"] - in_mix) * p["standard_margin"],
            "quantity": (in_mix - p["budgeted_units"]) * p["standard_margin"],
        }
        for k in sums:
            sums[k] += x[k]
        lines.append({"name": p["name"], **_named(x)})
    result = _named(sums | {"total": sums["price"] + sums["volume"]})
    if len(products) == 1:
        result = {k: v for k, v in result.items() if k not in ("mix", "quantity")}
    return {
        "result": {**result, "products": lines},
        "steps": [f"{k}: {v['amount']} {v['type']}" for k, v in result.items()],
        "assumptions": [
            f"standard_margin is standard {'profit' if costing == 'absorption' else 'contribution'} per unit.",
            "Mix + quantity = volume.",
        ],
    }


def operating_statement(budgeted_profit, sales_variances, cost_variances, actual_profit=None):
    flexed = budgeted_profit + total(sales_variances)
    end = flexed + total(cost_variances)
    lines = {k: v for d in (sales_variances, cost_variances) for k, v in d.items()}
    return {
        "result": {
            "profit_after_sales_variances": flexed,
            "actual_profit": end,
            "total_favourable": _sum(max(v, ZERO) for v in lines.values()),
            "total_adverse": _sum(max(-v, ZERO) for v in lines.values()),
        },
        "steps": [f"Budgeted profit {budgeted_profit}"]
        + [f"{k}: {abs(v)} {favourable(v)}" for k, v in lines.items()]
        + [f"Actual profit {end}"],
        "checks": [check_equal("Agrees with the actual profit given", end, actual_profit)] if actual_profit is not None else [],
    }


# --- Decisions -------------------------------------------------------------------------------------


def multi_product_breakeven(products, fixed_costs, target_profit=ZERO):
    sales = _sum(p["price"] * p["mix_units"] for p in products)
    contribution = _sum((p["price"] - p["variable_cost"]) * p["mix_units"] for p in products)
    if contribution <= 0:
        raise Stop("no_solution", "The mix makes no contribution, so it can never break even.")
    ratio, bundles = contribution / sales, (fixed_costs + target_profit) / contribution
    budget = _sum(p["price"] * p.get("budgeted_units", ZERO) for p in products)
    result = {
        "contribution_to_sales_percent": ratio * 100,
        "sales_value_needed": (fixed_costs + target_profit) / ratio,
        "units": {p["name"]: bundles * p["mix_units"] for p in products},
    }
    if budget:
        point = fixed_costs / ratio
        result |= {"margin_of_safety": budget - point, "margin_of_safety_percent": (budget - point) / budget * 100}
    return {
        "result": result,
        "steps": [
            f"One set of the mix: sales {sales}, contribution {contribution}, ratio {ratio * 100}%",
            f"Sets needed = {fixed_costs + target_profit} / {contribution} = {bundles}",
        ],
        "assumptions": ["The sales mix stays the same."],
    }


def limiting_factor(products, available, name="scarce resource"):
    for p in products:
        if p.get("minimum_units", ZERO) > p["demand"]:
            raise invalid(f"{p['name']}: the minimum is above demand.")
    rows = []
    for p in products:
        gain = p["price"] - p["variable_cost"]
        if "buy_in_cost" in p:
            gain = min(p["buy_in_cost"], p["price"]) - p["variable_cost"]
        rows.append({"p": p, "gain": gain, "per": gain / p["resource_per_unit"], "make": p.get("minimum_units", ZERO)})
    left = available - _sum(r["make"] * r["p"]["resource_per_unit"] for r in rows)
    if left < 0:
        raise Stop("no_solution", f"The minimum output alone needs more of the {name} than there is.")
    steps = []
    for rank, r in enumerate(sorted(rows, key=lambda r: -r["per"]), 1):
        r["rank"] = rank
        more = max(min(r["p"]["demand"] - r["make"], left / r["p"]["resource_per_unit"]), ZERO) if r["per"] > 0 else ZERO
        r["make"] += more
        left -= more * r["p"]["resource_per_unit"]
        steps.append(
            f"{rank}. {r['p']['name']}: {r['gain']} / {r['p']['resource_per_unit']} = {r['per']} per unit of {name}, make {r['make']}"
        )
    out, contribution = [], ZERO
    for r in rows:
        p, buy = r["p"], ZERO
        if "buy_in_cost" in p and p["buy_in_cost"] < p["price"]:
            buy = p["demand"] - r["make"]
        contribution += r["make"] * (p["price"] - p["variable_cost"]) + (buy * (p["price"] - p["buy_in_cost"]) if buy else ZERO)
        out.append(
            {
                "name": p["name"],
                "rank": r["rank"],
                "per_unit_of_resource": r["per"],
                "make": r["make"],
                "buy": buy,
                "unmet_demand": p["demand"] - r["make"] - buy,
            }
        )
    return {
        "result": {"plan": out, "contribution": contribution, "resource_left": left},
        "steps": steps + [f"Contribution = {contribution}"],
        "assumptions": [
            "Only one resource is scarce. With two, use lp.two_variable.",
            "Fixed costs do not change.",
            "Units can be split. Round down if they cannot.",
        ],
    }


def relevant_cost(materials=(), labour=(), other=(), offered_price=None):
    rows = []
    for m in materials:
        need_units, stock = m["required"], m.get("in_stock", ZERO)
        from_stock = min(need_units, stock)
        if need_units > stock and "replacement_price" not in m:
            raise need(f"{m['name']}: what does it cost to buy more?", "replacement_price")
        if not from_stock:
            each, why = ZERO, ""
        elif m.get("used_regularly"):
            if "replacement_price" not in m:
                raise need(f"{m['name']} is in regular use, so it must be replaced. At what price?", "replacement_price")
            each, why = m["replacement_price"], "must be replaced"
        else:
            each = max(m.get("resale_price", ZERO), m.get("saving_in_other_use", ZERO))
            why = "best other use or sale" if each else "no other use"
            each = max(each, -m.get("disposal_cost", ZERO)) if each else -m.get("disposal_cost", ZERO)
        cost = from_stock * each + (need_units - from_stock) * m.get("replacement_price", ZERO)
        rows.append(
            {
                "name": m["name"],
                "cost": cost,
                "why": f"{from_stock} from stock at {each} ({why}), {need_units - from_stock} bought" if from_stock else "all bought",
            }
        )
    for x in labour:
        idle = min(x["hours"], x.get("idle_hours_available", ZERO))
        rest = x["hours"] - idle
        choices = {}
        if "hire_or_overtime_rate" in x:
            choices["hire or overtime"] = x["hire_or_overtime_rate"]
        if "contribution_lost_per_hour" in x:
            choices["take from other work"] = x["contribution_lost_per_hour"] + x.get("normal_rate", ZERO)
        if rest and not choices:
            raise need(f"{x['name']}: how will the other {rest} hours be found?", "hire_or_overtime_rate", "contribution_lost_per_hour")
        way = min(choices, key=choices.get) if rest else "idle time already paid"
        rows.append(
            {
                "name": x["name"],
                "cost": rest * choices[way] if rest else ZERO,
                "why": f"{idle} idle hours at no extra cost, {rest} hours: {way}",
            }
        )
    for x in other:
        rows.append(
            {
                "name": x["name"],
                "cost": x["amount"] if x["changes_with_decision"] else ZERO,
                "why": "changes with the decision" if x["changes_with_decision"] else "sunk, allocated or paid anyway: left out",
            }
        )
    if not rows:
        raise need("Give at least one cost.", "materials", "labour", "other")
    cost = _sum(r["cost"] for r in rows)
    result = {"relevant_cost": cost, "items": rows, "minimum_price": cost}
    if offered_price is not None:
        result |= {"gain": offered_price - cost, "accept": offered_price > cost}
    return {
        "result": result,
        "steps": [f"{r['name']}: {r['cost']} ({r['why']})" for r in rows],
        "assumptions": ["Also weigh other customers' reactions, spare capacity, quality and future orders."],
    }


def make_or_buy(items):
    rows = []
    for i in items:
        make = i["units"] * i["variable_cost_to_make"] + i.get("avoidable_fixed_cost", ZERO)
        buy = i["units"] * i["buy_price"] - i.get("contribution_from_freed_capacity", ZERO)
        rows.append(
            {
                "name": i["name"],
                "cost_to_make": make,
                "cost_to_buy": buy,
                "decision": "make" if make < buy else "buy" if buy < make else "either",
                "saving": abs(make - buy),
            }
        )
    return {
        "result": {"items": rows, "total_saving": _sum(r["saving"] for r in rows)},
        "steps": [f"{r['name']}: make {r['cost_to_make']}, buy {r['cost_to_buy']}: {r['decision']}, saving {r['saving']}" for r in rows],
        "assumptions": [
            "There is enough capacity. If not, use decisions.limiting_factor with buy_in_cost.",
            "Quality, reliable delivery and staff also matter.",
        ],
    }


def further_processing(products):
    rows = []
    for p in products:
        extra = (
            p["units"] * (p["price_after"] - p["price_now"])
            if "units_after" not in p
            else p["units_after"] * p["price_after"] - p["units"] * p["price_now"]
        )
        gain = extra - p["further_cost"]
        rows.append({"name": p["name"], "extra_income": extra, "extra_cost": p["further_cost"], "gain": gain, "process_further": gain > 0})
    return {
        "result": {"products": rows, "gain_from_best_plan": _sum(max(r["gain"], ZERO) for r in rows)},
        "steps": [f"{r['name']}: {r['extra_income']} - {r['extra_cost']} = {r['gain']}" for r in rows],
        "assumptions": ["Joint costs are the same either way, so they are left out."],
    }


def shut_down(
    contribution,
    avoidable_fixed_costs,
    closing_costs=ZERO,
    sale_of_assets=ZERO,
    contribution_lost_elsewhere=ZERO,
    other_use_of_space=ZERO,
    periods=ONE,
):
    keep = (contribution + contribution_lost_elsewhere - avoidable_fixed_costs) * periods
    close = other_use_of_space * periods + sale_of_assets - closing_costs
    return {
        "result": {
            "benefit_of_keeping": keep,
            "benefit_of_closing": close,
            "decision": "close" if close > keep else "keep open",
            "difference": abs(keep - close),
        },
        "steps": [
            f"Keep: ({contribution} + {contribution_lost_elsewhere} elsewhere - avoidable fixed costs {avoidable_fixed_costs}) x {periods} = {keep}",
            f"Close: {other_use_of_space} x {periods} + {sale_of_assets} - {closing_costs} = {close}",
        ],
        "assumptions": [
            "Head office costs that stay are left out.",
            "Money today and later is treated alike. For several years use appraisal.npv.",
        ],
    }


# --- Inventory control -----------------------------------------------------------------------------


def order_quantity(
    annual_demand,
    cost_per_order,
    holding_cost_per_unit=None,
    holding_cost_percent_of_price=None,
    unit_price=None,
    discounts=(),
    production_per_year=None,
    safety_stock=ZERO,
):
    if holding_cost_per_unit is None and holding_cost_percent_of_price is None:
        raise need("What does it cost to hold one unit for a year?", "holding_cost_per_unit")
    if (discounts or holding_cost_percent_of_price is not None) and unit_price is None:
        raise need("What is the unit price without a discount?", "unit_price")
    if production_per_year is not None and production_per_year <= annual_demand:
        raise invalid("Production must be faster than demand.")
    slow = 1 - annual_demand / production_per_year if production_per_year else ONE
    bands = [{"from_quantity": ZERO, "price": unit_price or ZERO}, *sorted(discounts, key=lambda d: d["from_quantity"])]

    def cost(q, price):
        hold = (holding_cost_per_unit or ZERO) + (holding_cost_percent_of_price or ZERO) / HUNDRED * price
        return {
            "quantity": q,
            "price": price,
            "ordering": annual_demand / q * cost_per_order,
            "holding": (q / 2 * slow + safety_stock) * hold,
            "purchase": annual_demand * price,
        }

    options = []
    for i, b in enumerate(bands):
        hold = ((holding_cost_per_unit or ZERO) + (holding_cost_percent_of_price or ZERO) / HUNDRED * b["price"]) * slow
        best = (2 * annual_demand * cost_per_order / hold).sqrt()
        if i + 1 < len(bands) and best >= bands[i + 1]["from_quantity"]:
            continue  # a cheaper band already applies at this size
        options.append(cost(max(best, b["from_quantity"]), b["price"]))
    for o in options:
        o["total"] = o["ordering"] + o["holding"] + o["purchase"]
    win = min(options, key=lambda o: o["total"])
    return {
        "result": {
            "order_quantity": win["quantity"],
            "orders_per_year": annual_demand / win["quantity"],
            "ordering_cost": money(win["ordering"]),
            "holding_cost": money(win["holding"]),
            "total_cost": money(win["total"]),
            "options": [{k: (v if k in ("quantity", "price") else money(v)) for k, v in o.items()} for o in options],
        },
        "steps": [
            f"Order {o['quantity']} at {o['price']}: ordering {money(o['ordering'])} + holding {money(o['holding'])} + purchases {money(o['purchase'])} = {money(o['total'])}"
            for o in options
        ],
        "assumptions": ["Demand and lead time are steady. Half an order is in stock on average."]
        + (["Items are made at a steady rate while they are being sold."] if production_per_year else []),
    }


def reorder_levels(
    maximum_use,
    maximum_lead_time,
    average_use=None,
    average_lead_time=None,
    minimum_use=None,
    minimum_lead_time=None,
    reorder_quantity=None,
):
    level = maximum_use * maximum_lead_time
    result, steps = {"reorder_level": level}, [f"Reorder level = {maximum_use} x {maximum_lead_time} = {level}"]
    if None not in (average_use, average_lead_time):
        result["minimum_level"] = level - average_use * average_lead_time
        steps.append(f"Minimum level (safety stock) = {level} - {average_use} x {average_lead_time} = {result['minimum_level']}")
        if reorder_quantity is not None:
            result["average_stock"] = result["minimum_level"] + reorder_quantity / 2
    if None not in (minimum_use, minimum_lead_time, reorder_quantity):
        result["maximum_level"] = level + reorder_quantity - minimum_use * minimum_lead_time
        steps.append(f"Maximum level = {level} + {reorder_quantity} - {minimum_use} x {minimum_lead_time} = {result['maximum_level']}")
    return {"result": result, "steps": steps, "assumptions": ["Use and lead time are in the same unit of time."]}


def safety_stock(demand_in_lead_time, orders_per_year, stockout_cost_per_unit, holding_cost_per_unit):
    chance = _sum(d["probability"] for d in demand_in_lead_time)
    if chance != 1:
        raise invalid(f"The probabilities add up to {chance}, not 1.")
    mean = _sum(d["demand"] * d["probability"] for d in demand_in_lead_time)
    rows = []
    for level in sorted({d["demand"] for d in demand_in_lead_time if d["demand"] >= mean} | {mean}):
        short = _sum(max(d["demand"] - level, ZERO) * d["probability"] for d in demand_in_lead_time)
        hold, out = (level - mean) * holding_cost_per_unit, short * orders_per_year * stockout_cost_per_unit
        rows.append(
            {"reorder_level": level, "safety_stock": level - mean, "holding_cost": hold, "expected_stockout_cost": out, "total": hold + out}
        )
    best = min(rows, key=lambda r: r["total"])
    return {
        "result": {
            "safety_stock": best["safety_stock"],
            "reorder_level": best["reorder_level"],
            "total_cost": best["total"],
            "options": rows,
        },
        "steps": [f"Average demand in the lead time = {mean}"]
        + [
            f"Safety stock {r['safety_stock']}: holding {r['holding_cost']} + stockouts {r['expected_stockout_cost']} = {r['total']}"
            for r in rows
        ],
    }
