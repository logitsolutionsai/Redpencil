"""Value-added tax and excise duty, for any country that has them (CFAP-5). Rates and limits come from the problem."""

from decimal import Decimal

from redpencil.engine import invalid, money, need

ZERO, HUNDRED = Decimal(0), Decimal(100)


def _sum(xs):
    return sum(xs, ZERO)


def vat_year_adjustment(periods, capital_items=(), round_up_percent=False):
    def share(taxable, exempt):
        total = taxable + exempt
        if not total:
            return ZERO
        exact = taxable / total * 100
        return exact.to_integral_value(rounding="ROUND_CEILING") if round_up_percent else exact

    steps, claimed, rows = [], ZERO, []
    for i, p in enumerate(periods, 1):
        percent = share(p["taxable_sales"], p["exempt_sales"])
        got = money(p["shared_input_tax"] * percent / 100)
        claimed += got
        rows.append({"recovery_percent": percent, "claimed": got})
        steps.append(f"Period {i}: {percent}% of {p['shared_input_tax']} = {got}")
    taxable, exempt, shared = (_sum(p[k] for p in periods) for k in ("taxable_sales", "exempt_sales", "shared_input_tax"))
    if not taxable + exempt:
        raise need("Sales of the year are needed to split the input tax.", "periods")
    yearly = share(taxable, exempt)
    right = money(shared * yearly / 100)
    steps.append(f"Whole year: {yearly}% of {shared} = {right}, claimed so far {claimed}, adjustment {right - claimed}")
    items = []
    for c in capital_items:
        this_year = c.get("recovery_percent_now", yearly)
        change = money(c["input_tax"] / c["adjustment_years"] * (this_year - c["first_year_recovery_percent"]) / 100)
        items.append({"name": c["name"], "adjustment": change})
        steps.append(
            f"{c['name']}: {c['input_tax']} / {c['adjustment_years']} years x ({this_year}% - {c['first_year_recovery_percent']}%) = {change}"
        )
    total = right - claimed + _sum(x["adjustment"] for x in items)
    return {
        "result": {
            "periods": rows,
            "yearly_recovery_percent": yearly,
            "input_tax_for_year": right,
            "shared_adjustment": right - claimed,
            "capital_items": items,
            "total_adjustment": total,
            "direction": "more to claim" if total > 0 else "pay back" if total < 0 else "none",
        },
        "steps": steps,
        "assumptions": [
            "taxable_sales include zero-rated sales, without tax and without sales of capital items.",
            "Adjustment years and rounding differ by country. The EU and UK mostly use 5 years for equipment and 10 or 20 for land.",
        ],
    }


def vat_registration(monthly_sales, threshold, expected_next_30_days=None, cancel_threshold=None, expected_next_12_months=None):
    steps = []
    result = {"must_register": False}
    for i in range(1, len(monthly_sales) + 1):
        window = _sum(monthly_sales[max(0, i - 12) : i])
        if window > threshold:
            result = {"must_register": True, "month_passed": i, "twelve_month_sales": window}
            steps.append(f"Sales of the 12 months to month {i} are {window}, above {threshold}")
            break
    else:
        steps.append(f"The highest 12-month total is not above {threshold}")
    if expected_next_30_days is not None and expected_next_30_days > threshold and not result["must_register"]:
        result = {"must_register": True, "month_passed": "next 30 days"}
        steps.append(f"Sales of {expected_next_30_days} expected in the next 30 days alone pass the limit")
    if cancel_threshold is not None and expected_next_12_months is not None:
        result["may_cancel"] = expected_next_12_months < cancel_threshold
        steps.append(f"Expected sales {expected_next_12_months} against the cancel limit {cancel_threshold}")
    return {
        "result": result,
        "steps": steps,
        "assumptions": [
            "monthly_sales are taxable sales, oldest month first, with zero-rated and without exempt sales.",
            "Register in time: late registration means paying tax on past sales out of the price already received.",
        ],
    }


def cross_border_vat(
    price,
    vat_rate_percent,
    kind="service",
    recovery_percent=HUNDRED,
    customs_duty_percent=ZERO,
    other_import_costs=ZERO,
    withholding_percent=ZERO,
):
    steps = []
    duty = ZERO
    if kind == "goods":
        duty = money((price + other_import_costs) * customs_duty_percent / 100)
        base = price + other_import_costs + duty
        steps.append(f"Customs duty = {customs_duty_percent}% x ({price} + {other_import_costs}) = {duty}. Value for tax {base}")
    else:
        if customs_duty_percent or other_import_costs:
            raise invalid("Customs duty and import costs belong to goods.")
        base = price
        steps.append(f"The buyer accounts for the tax itself (reverse charge) on {base}")
    output = money(base * vat_rate_percent / 100)
    claim = money(output * recovery_percent / 100)
    held = money(price * withholding_percent / 100)
    cost = base + output - claim
    return {
        "result": {
            "customs_duty": duty,
            "value_for_tax": base,
            "tax_charged": output,
            "input_tax_claimed": claim,
            "cost_to_buyer": cost,
            "withheld_from_supplier": held,
            "paid_to_supplier": price - held,
        },
        "steps": [
            *steps,
            f"Tax {vat_rate_percent}% x {base} = {output}, claimed back {recovery_percent}% = {claim}",
            f"Cost to the buyer = {base} + {output} - {claim} = {cost}",
        ],
        "assumptions": [
            "Business buyer. For private buyers the foreign seller must usually register or use a one-stop system.",
            "Exports are zero-rated in most countries with this tax, if the proof of export is kept.",
        ],
    }


def excise_duty(quantity, price_per_unit=None, rate_percent=ZERO, duty_per_unit=ZERO, higher_of=False, price_includes_duty=False, sales_tax_percent=ZERO, duty_paid_on_inputs=ZERO):  # fmt: skip
    if rate_percent and price_per_unit is None:
        raise need("A duty in percent needs the price of a unit.", "price_per_unit")
    price = price_per_unit if price_per_unit is not None else ZERO
    if price_includes_duty and higher_of:
        raise invalid("Give the price without duty when the higher of two duties applies.")
    if price_includes_duty:
        net = (price - duty_per_unit) * 100 / (100 + rate_percent)
        if net < 0:
            raise invalid("The price is lower than the duty.")
    else:
        net = price
    by_value = net * rate_percent / 100
    unit = max(by_value, duty_per_unit) if higher_of else by_value + duty_per_unit
    duty = money(unit * quantity)
    tax = money((net * quantity + duty) * sales_tax_percent / 100)
    return {
        "result": {
            "duty_per_unit": unit,
            "duty": duty,
            "duty_to_pay": duty - duty_paid_on_inputs,
            "sales_tax": tax,
            "price_with_all_taxes": net * quantity + duty + tax if price_per_unit is not None else None,
        },
        "steps": [
            f"Net price {net}. Duty by value {rate_percent}% = {by_value}, by quantity {duty_per_unit}: "
            + ("the higher one" if higher_of else "together")
            + f" = {unit} a unit",
            f"Duty = {unit} x {quantity} = {duty}, less duty paid on inputs {duty_paid_on_inputs}",
            f"Sales tax = {sales_tax_percent}% x (net price + duty) = {tax}",
        ],
        "assumptions": ["Sales tax or VAT is charged on the price with duty, as in most countries."],
    }
