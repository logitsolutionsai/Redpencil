"""US federal individual income tax. Figures by year live in tables/us_federal.json.

Amounts follow the IRS forms, which work in whole dollars line by line. A situation these rules do
not handle stops with `not_covered` instead of giving a figure that is nearly right.
"""

import json
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from pathlib import Path

from redpencil.engine import Stop, invalid, need

D = Decimal
ZERO = Decimal(0)
SURVIVOR = "surviving_spouse"


@lru_cache
def _tables():
    path = Path(__file__).parents[1] / "tables" / "us_federal.json"
    return json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal, parse_int=Decimal)["years"]


def year_figures(tax_year):
    years = _tables()
    key = str(int(tax_year))
    if key not in years:
        raise Stop(
            "not_covered",
            f"Tax year {key} is not stored. Available: {', '.join(years)}. Do not use another year's figures without saying so.",
        )
    return years[key]


def by_status(table, status):
    return table["married_joint" if status == SURVIVOR else status]


def whole(x):
    return D(x).quantize(D(1), ROUND_HALF_UP)


def floor0(x):
    return max(D(0), x)


def _up(x):
    """Round up to a whole number."""
    return x.to_integral_value(rounding="ROUND_CEILING")


def _down(x):
    return x.to_integral_value(rounding="ROUND_FLOOR")


def _is_joint(status):
    return status == "married_joint"


# --- Tax on taxable income -------------------------------------------------------------------------------------------


def bracket_tax(income, brackets):
    tax = D(0)
    for i, (start, rate) in enumerate(brackets):
        end = brackets[i + 1][0] if i + 1 < len(brackets) else income
        if income > start:
            tax += (min(income, end) - start) * rate / 100
    return tax


def ordinary_tax(income, brackets, use_table=True):
    """The IRS Tax Table applies below $100,000: tax on the middle of the band, in whole dollars."""
    if income <= 0:
        return D(0)
    if income < 100000 and use_table:
        if income < 5:
            return D(0)
        if income < 25:
            middle = D(10) if income < 15 else D(20)
        else:
            step = 25 if income < 3000 else 50
            middle = _down(income / step) * step + D(step) / 2
        return whole(bracket_tax(middle, brackets))
    return whole(bracket_tax(income, brackets))


def tax_with_gains(income, qualified, gain, unrecaptured, collectibles, fig, status, use_table=True):
    """Schedule D Tax Worksheet. Gives the same answer as the shorter worksheet when there is no 25% or 28% gain."""
    brackets = by_status(fig["brackets"], status)
    zero_to, fifteen_to = by_status(fig["capital_gain"], status)
    plain = ordinary_tax(income, brackets, use_table)
    pool = qualified + gain
    low = pool - min(gain, unrecaptured + collectibles)
    totals = {"low_rate": low, "special": min(pool, low + min(gain, unrecaptured))}  # Form 6251 needs these
    if income <= 0 or pool <= 0:
        return plain, {"ordinary": floor0(income), **totals, "at_0": D(0), "at_15": D(0), "at_20": D(0), "at_25": D(0), "at_28": D(0)}
    not_low = floor0(income - low)
    to_zero = min(income, zero_to)
    # Line 19 of the worksheet is the top of the 24% band. Income in it that is not low-rate gain is taxed at ordinary rates.
    top_24 = brackets[4][0]
    at_ordinary = max(floor0(income - pool), min(not_low, top_24))
    at_0 = to_zero - min(not_low, to_zero)
    left = min(income, low) - at_0
    at_15 = min(floor0(left), floor0(min(income, fifteen_to) - (at_ordinary + at_0)))
    at_20 = floor0(left - at_15)
    excess = floor0(pool + at_ordinary - income)
    at_25 = floor0(min(gain, unrecaptured) - excess)
    at_28 = floor0(income - (at_ordinary + at_0 + at_15 + at_20 + at_25))
    tax = (
        whole(at_15 * D("0.15"))
        + whole(at_20 * D("0.20"))
        + whole(at_25 * D("0.25"))
        + whole(at_28 * D("0.28"))
        + ordinary_tax(at_ordinary, brackets, use_table)
    )
    parts = {"ordinary": at_ordinary, **totals, "at_0": at_0, "at_15": at_15, "at_20": at_20, "at_25": at_25, "at_28": at_28}
    return min(tax, plain), parts


def income_tax(
    tax_year,
    filing_status,
    taxable_income,
    qualified_dividends=ZERO,
    long_term_gain=ZERO,
    unrecaptured_section_1250_gain=ZERO,
    collectibles_gain=ZERO,
    exact=False,
):
    fig = year_figures(tax_year)
    if unrecaptured_section_1250_gain + collectibles_gain > long_term_gain:
        raise invalid("The 25% and 28% gains are part of long_term_gain, so they cannot be larger than it.")
    brackets = by_status(fig["brackets"], filing_status)
    if exact and (qualified_dividends or long_term_gain):
        raise invalid("exact works only for ordinary income. Leave it out when there are gains or qualified dividends.")
    if exact:
        tax, parts = bracket_tax(taxable_income, brackets), None
    else:
        tax, parts = tax_with_gains(
            taxable_income, qualified_dividends, long_term_gain, unrecaptured_section_1250_gain, collectibles_gain, fig, filing_status
        )
    ordinary = taxable_income if parts is None else parts["ordinary"]
    marginal = next(r for s, r in reversed(brackets) if ordinary > s or s == 0)
    steps = [f"Ordinary income {ordinary}: {s} upwards taxed at {r}%" for s, r in brackets if ordinary > s]
    if parts and any(parts[k] for k in ("at_0", "at_15", "at_20", "at_25", "at_28")):
        steps.append(
            "Gains and qualified dividends: "
            + ", ".join(f"{parts[k]} at {k[3:]}%" for k in ("at_0", "at_15", "at_20", "at_25", "at_28") if parts[k])
        )
    if not exact and taxable_income < 100000:
        steps.append("The IRS Tax Table is used below $100,000, so tax can differ by a few dollars from the exact formula")
    return {
        "result": {
            "tax": tax,
            "marginal_rate_percent": marginal,
            "effective_rate_percent": tax / taxable_income * 100 if taxable_income else D(0),
        }
        | ({k: v for k, v in parts.items() if k.startswith("at_")} if parts else {}),
        "steps": steps,
    }


# --- Alternative minimum tax -----------------------------------------------------------------------------------------


def amt_amount(amti, regular_tax, regular_parts, regular_income, fig, status):
    a = fig["amt"]
    exemption, start = by_status(a["exemption"], status), by_status(a["phaseout"], status)
    rate = a["phaseout_rate"] / 100
    complete = start + exemption / rate
    if status == "married_separate" and amti > complete:
        raise Stop(
            "not_covered",
            "AMT for married filing separately with income above the exemption phaseout needs an extra add-back that is not built in.",
        )
    allowed = floor0(exemption - whole(floor0(amti - start) * rate))
    base = floor0(amti - allowed)
    upper = by_status(a["upper_rate_from"], status)

    def flat(x):
        return whole(x * D("0.26") if x <= upper else x * D("0.28") - upper * D("0.02"))

    minimum = flat(base)
    if regular_parts["special"] and base:
        zero_to, fifteen_to = by_status(fig["capital_gain"], status)
        low = regular_parts["low_rate"]
        special = min(base, regular_parts["special"])
        rest = base - special
        ordinary = floor0(regular_income - low)
        gain = min(base, low)
        at_0 = min(floor0(zero_to - ordinary), gain)
        at_15 = min(gain - at_0, floor0(fifteen_to - (at_0 + regular_parts["ordinary"])))
        at_20 = gain - at_0 - at_15
        at_25 = base - rest - at_0 - at_15 - at_20
        minimum = min(minimum, flat(rest) + whole(at_15 * D("0.15")) + whole(at_20 * D("0.20")) + whole(at_25 * D("0.25")))
    return floor0(minimum - regular_tax), {"amti": amti, "exemption": allowed, "amt_base": base, "tentative_minimum_tax": minimum}


def alternative_minimum_tax(
    tax_year, filing_status, taxable_income, deduction_added_back, other_adjustments=ZERO, qualified_dividends=ZERO, long_term_gain=ZERO
):
    fig = year_figures(tax_year)
    regular, parts = tax_with_gains(taxable_income, qualified_dividends, long_term_gain, D(0), D(0), fig, filing_status)
    amt, detail = amt_amount(taxable_income + deduction_added_back + other_adjustments, regular, parts, taxable_income, fig, filing_status)
    return {
        "result": {"amt": amt, "regular_tax": regular, **detail},
        "steps": [
            f"AMT income = taxable income {taxable_income} + {deduction_added_back} added back + other adjustments {other_adjustments} = {detail['amti']}",
            f"Less exemption {detail['exemption']} = {detail['amt_base']}",
            f"Tentative minimum tax {detail['tentative_minimum_tax']} less regular tax {regular}, not below zero = {amt}",
        ],
    }


# --- Deductions ------------------------------------------------------------------------------------------------------


def standard_deduction_amount(fig, status, extras, dependent, earned):
    base = by_status(fig["standard_deduction"], status)
    if dependent:
        base = min(base, max(fig["dependent_minimum"], whole(earned) + fig["dependent_floor_add_on"]))
    return base + extras * by_status(fig["aged_blind"], status)


def standard_deduction(
    tax_year, filing_status, aged_or_blind_count=ZERO, claimed_as_dependent=False, earned_income=None, spouse_itemizes=False
):
    fig = year_figures(tax_year)
    if aged_or_blind_count > (4 if filing_status in ("married_joint", "married_separate") else 2):
        raise invalid("aged_or_blind_count is one for each person aged 65 or over plus one for each blind person: at most 2 each.")
    if claimed_as_dependent and earned_income is None:
        raise need("A dependent's standard deduction depends on earned income.", "earned_income")
    if spouse_itemizes and filing_status == "married_separate":
        return {
            "result": {"standard_deduction": D(0)},
            "steps": ["Married filing separately and the spouse itemizes: the standard deduction is zero"],
        }
    amount = standard_deduction_amount(fig, filing_status, aged_or_blind_count, claimed_as_dependent, earned_income or D(0))
    steps = [f"Basic amount for {filing_status}: {by_status(fig['standard_deduction'], filing_status)}"]
    if claimed_as_dependent:
        steps.append(f"Dependent: limited to the larger of {fig['dependent_minimum']} and earned income + {fig['dependent_floor_add_on']}")
    if aged_or_blind_count:
        steps.append(f"Plus {aged_or_blind_count} x {by_status(fig['aged_blind'], filing_status)} for age 65+ or blindness")
    out = {"result": {"standard_deduction": amount}, "steps": steps}
    if tax_year >= 2025:
        out["assumptions"] = ["The separate senior deduction of up to $6,000 (2025 to 2028) is not in this figure."]
    return out


def itemized_amounts(fig, status, agi, x):
    get = lambda k: whole(x.get(k, 0))  # noqa: E731
    half = 2 if status == "married_separate" else 1
    medical = floor0(get("medical") - whole(floor0(agi) * fig["medical_floor_percent"] / 100))
    paid = get("state_income_or_sales_tax") + get("property_tax")
    salt = fig["salt"]
    cap = salt["cap"] / half
    if salt["phaseout"] is not None:
        cap = max(salt["floor"] / half, cap - whole(floor0(agi - salt["phaseout"] / half) * D("0.3")))
    taxes = min(paid, cap)
    base = floor0(agi)
    cash, property_gifts = get("cash_charity"), get("appreciated_property_charity")
    cash_ok = min(cash, whole(base * D("0.6")))
    property_ok = min(property_gifts, whole(base * D("0.3")), floor0(whole(base * D("0.5")) - cash))
    charity = cash_ok + property_ok
    over = cash + property_gifts - charity
    lost = D(0)
    if fig["qbi"]["minimum"]:  # 2026 onwards: only gifts above 0.5% of AGI count
        lost = min(charity, whole(base * D("0.005")))
    interest = get("mortgage_interest") + get("investment_interest")
    total = medical + taxes + interest + charity - lost + get("casualty_loss") + get("other")
    return total, {
        "medical": medical,
        "taxes": taxes,
        "interest": interest,
        "charity": charity - lost,
        "casualty_loss": get("casualty_loss"),
        "other": get("other"),
        # Gifts lost to the 0.5% rule are carried forward only in a year when the upper limits also apply.
        "charity_carried_forward": over + (lost if over else 0),
    }


def _itemized(tax_year, filing_status, adjusted_gross_income, **amounts):
    fig = year_figures(tax_year)
    total, parts = itemized_amounts(fig, filing_status, adjusted_gross_income, amounts)
    standard = by_status(fig["standard_deduction"], filing_status)
    out = {
        "result": {
            "itemized_deductions": total,
            **parts,
            "basic_standard_deduction": standard,
            "better": "itemize" if total > standard else "standard deduction",
        },
        "steps": [
            f"Medical above {fig['medical_floor_percent']}% of AGI: {parts['medical']}",
            f"State and local taxes after the cap: {parts['taxes']}",
            f"Interest {parts['interest']}, charity {parts['charity']}, other {parts['casualty_loss'] + parts['other']}",
        ],
        "assumptions": [
            "Mortgage interest given is already limited to interest on up to $750,000 of qualifying debt.",
            "The comparison uses the basic standard deduction, without extra amounts for age or blindness.",
        ],
    }
    if tax_year >= 2026 and adjusted_gross_income - total > by_status(fig["brackets"], filing_status)[6][0]:
        raise Stop(
            "not_covered", "Income in the 37% bracket has a further limit on itemized deductions from 2026. Use us_tax.individual_return."
        )
    return out


def itemized_deductions(
    tax_year,
    filing_status,
    adjusted_gross_income,
    medical=ZERO,
    state_income_or_sales_tax=ZERO,
    property_tax=ZERO,
    mortgage_interest=ZERO,
    investment_interest=ZERO,
    cash_charity=ZERO,
    appreciated_property_charity=ZERO,
    casualty_loss=ZERO,
    other=ZERO,
):
    return _itemized(
        tax_year,
        filing_status,
        adjusted_gross_income,
        medical=medical,
        state_income_or_sales_tax=state_income_or_sales_tax,
        property_tax=property_tax,
        mortgage_interest=mortgage_interest,
        investment_interest=investment_interest,
        cash_charity=cash_charity,
        appreciated_property_charity=appreciated_property_charity,
        casualty_loss=casualty_loss,
        other=other,
    )


# --- Income items ----------------------------------------------------------------------------------------------------


def social_security_amount(benefits, other_income, tax_exempt_interest, adjustments, fig, status, lived_apart):
    base, second = by_status(
        fig["social_security_base_amounts"],
        "single" if status == "married_separate" and lived_apart else ("single" if status == SURVIVOR else status),
    )
    half = whole(benefits / 2)
    combined = half + other_income + tax_exempt_interest - adjustments
    if combined <= base:
        return D(0), combined
    if status == "married_separate" and not lived_apart:
        return min(whole(combined * D("0.85")), whole(benefits * D("0.85"))), combined
    over = combined - base
    upper = floor0(over - second)
    lower = min(over, second)
    first = min(half, whole(lower / 2))
    return min(first + whole(upper * D("0.85")), whole(benefits * D("0.85"))), combined


def social_security_benefits(
    tax_year, filing_status, benefits, other_income, tax_exempt_interest=ZERO, adjustments=ZERO, lived_apart_all_year=False
):
    fig = year_figures(tax_year)
    taxable, combined = social_security_amount(
        benefits, other_income, tax_exempt_interest, adjustments, fig, filing_status, lived_apart_all_year
    )
    return {
        "result": {"taxable_benefits": taxable, "tax_free_benefits": benefits - taxable, "combined_income": combined},
        "steps": [
            f"Combined income = half of benefits {benefits / 2} + other income {other_income} + tax-exempt interest "
            f"{tax_exempt_interest} - adjustments {adjustments} = {combined}",
            f"Taxable benefits = {taxable} (never more than 85% of benefits)",
        ],
    }


def se_tax_amount(net_profit, social_security_wages, fig):
    """Tax for one person. Both spouses need their own calculation."""
    earnings = whole(net_profit * D("0.9235")) if net_profit > 0 else net_profit
    if earnings < 400:
        return D(0), D(0), D(0)
    room = floor0(fig["wage_base"] - social_security_wages)
    tax = whole(min(earnings, room) * D("0.124")) + whole(earnings * D("0.029"))
    return tax, whole(tax / 2), earnings


def self_employment_tax(tax_year, net_profit, social_security_wages=ZERO):
    fig = year_figures(tax_year)
    tax, half, earnings = se_tax_amount(net_profit, social_security_wages, fig)
    room = floor0(fig["wage_base"] - social_security_wages)
    steps = [
        f"Net earnings = {net_profit} x 92.35% = {earnings}",
        f"Social security part: 12.4% on up to {room} (limit {fig['wage_base']} less wages {social_security_wages})",
        "Medicare part: 2.9% on all net earnings",
    ]
    if not tax:
        steps = ["Net earnings (92.35% of net profit) are under $400, so there is no self-employment tax"]
    return {
        "result": {"self_employment_tax": tax, "deductible_half": half, "net_earnings": earnings},
        "steps": steps,
        "assumptions": ["Additional Medicare Tax of 0.9% on high earnings is separate."],
    }


def _vehicle(v, fig):
    rates = fig["mileage"]
    if len(rates) > 1 and "business_miles_second_half" not in v:
        raise need(
            "The mileage rate changed on 1 July 2026. Give business_miles for January to June and "
            "business_miles_second_half for July to December.",
            "business_miles_second_half",
        )
    if len(rates) == 1 and v.get("business_miles_second_half"):
        raise invalid("business_miles_second_half is only for 2026, when the rate changed in July.")
    miles = [v["business_miles"], v.get("business_miles_second_half", D(0))]
    cost = sum(m * r for m, (_, r) in zip(miles, rates))
    total = sum(miles) + v.get("other_miles", D(0))
    share = sum(miles) / total if total else D(0)
    return whole(cost) + whole(v.get("parking_and_tolls", 0)) + whole((v.get("loan_interest", D(0)) + v.get("property_tax", D(0))) * share)


def business_amounts(b, fig):
    gross = (
        whole(b["gross_receipts"]) - whole(b.get("returns", 0)) - whole(b.get("cost_of_goods_sold", 0)) + whole(b.get("other_income", 0))
    )
    costs = sum((whole(x) for x in b.get("expenses", {}).values()), D(0)) + whole(b.get("meals", D(0)) / 2)
    if "vehicle" in b:
        costs += _vehicle(b["vehicle"], fig)
    tentative = gross - costs
    office = b.get("home_office")
    home = carried = D(0)
    if office:
        if "square_feet" in office and "actual_costs" not in office:
            home = min(whole(min(office["square_feet"], D(300)) * 5 * office.get("months", D(12)) / 12), floor0(tentative))
        elif "actual_costs" in office and "square_feet" in office and "home_square_feet" in office:
            if office["square_feet"] > office["home_square_feet"]:
                raise invalid("The office cannot be larger than the home.")
            wanted = whole(office["actual_costs"] * office["square_feet"] / office["home_square_feet"])
            home = min(wanted, floor0(tentative))
            carried = wanted - home
        else:
            raise need(
                "A home office needs square_feet (simplified method, $5 a square foot), or actual_costs with square_feet and "
                "home_square_feet.",
                "square_feet",
            )
    return {
        "gross_income": gross,
        "expenses": costs,
        "home_office": home,
        "home_office_carried_forward": carried,
        "net_profit": tentative - home,
    }


def sole_trader(tax_year, business):
    fig = year_figures(tax_year)
    r = business_amounts(business, fig)
    steps = [f"Gross income {r['gross_income']} less expenses {r['expenses']}"]
    if business.get("meals"):
        steps.append("Business meals are 50% deductible")
    if business.get("home_office"):
        steps.append(f"Home office {r['home_office']}, limited to profit before it")
    if "vehicle" in business:
        steps.append(
            "Vehicle at the standard mileage rate: " + ", ".join(f"{rate * 100} cents from {start}" for start, rate in fig["mileage"])
        )
    return {
        "result": r,
        "steps": [*steps, f"Net profit = {r['net_profit']}"],
        "assumptions": [
            "Expenses given are ordinary, necessary and fully deductible business costs.",
            "The owner takes part actively enough for the passive loss and at-risk limits not to apply.",
        ],
    }


def _limit_tables(b, fig, status, income_before):
    """QBI component for one business above the income threshold (Form 8995-A)."""
    threshold, span = by_status(fig["qbi"]["threshold"], status), by_status(fig["qbi"]["range"], status)
    over = income_before - threshold
    qbi, wages, basis = b["qbi"], b.get("w2_wages", D(0)), b.get("property_basis", D(0))
    if b.get("specified_service"):
        if over >= span:
            return D(0)
        share = 1 - over / span
        qbi, wages, basis = qbi * share, wages * share, basis * share
    full = qbi * D("0.2")
    cap = max(wages / 2, wages / 4 + basis * D("0.025"))
    if cap >= full:
        return full
    if over >= span:
        return cap
    return full - (full - cap) * over / span


def qbi_amount(businesses, income_before, net_capital_gain, loss_carryforward, fig, status):
    """Returns the deduction and the business loss carried to next year."""
    losses = sum((b["qbi"] for b in businesses if b["qbi"] < 0), D(0)) - loss_carryforward
    winners = [dict(b) for b in businesses if b["qbi"] > 0]
    profit = sum((b["qbi"] for b in winners), D(0))
    if profit + losses <= 0:
        return D(0), -(profit + losses)
    if losses:
        for b in winners:
            b["qbi"] += losses * b["qbi"] / profit
    threshold = by_status(fig["qbi"]["threshold"], status)
    if income_before <= threshold:
        component = whole((profit + losses) * D("0.2"))
    else:
        component = sum((whole(_limit_tables(b, fig, status, income_before)) for b in winners), D(0))
    limit = whole(floor0(income_before - net_capital_gain) * D("0.2"))
    deduction = min(component, limit)
    if fig["qbi"]["minimum"] and profit + losses >= 1000:
        deduction = max(deduction, min(fig["qbi"]["minimum"], floor0(income_before)))
    return deduction, D(0)


def qualified_business_income(
    tax_year, filing_status, businesses, taxable_income_before_deduction, net_capital_gain=ZERO, loss_carryforward=ZERO
):
    fig = year_figures(tax_year)
    deduction, carry = qbi_amount(businesses, taxable_income_before_deduction, net_capital_gain, loss_carryforward, fig, filing_status)
    threshold = by_status(fig["qbi"]["threshold"], filing_status)
    over = taxable_income_before_deduction > threshold
    return {
        "result": {"deduction": deduction, "loss_carried_forward": carry},
        "steps": [
            "Net qualified business income = " + f"{sum(b['qbi'] for b in businesses) - loss_carryforward}",
            (
                f"Taxable income is above {threshold}, so the wage and property limits and the service-business limit apply"
                if over
                else f"Taxable income is not above {threshold}, so no wage or property limit applies"
            ),
            f"Overall limit: 20% of (taxable income {taxable_income_before_deduction} - net capital gain and qualified dividends {net_capital_gain})",
            f"Deduction = {deduction}",
        ],
        "assumptions": [
            "Each qbi figure is already reduced by the deductible half of self-employment tax, self-employed health "
            "insurance and retirement plan contributions."
        ],
    }


def capital_amounts(short, long, limit, taxable_before_floor=None):
    """Nets one year's gains and losses. Losses above the limit are carried forward by type."""
    net = short + long
    if net >= 0:
        return {
            "net": net,
            "allowed": net,
            "long_term_gain": max(D(0), min(long, net)) if long > 0 else D(0),
            "short_carryover": D(0),
            "long_carryover": D(0),
        }
    allowed = max(net, -limit)
    used = -allowed
    if taxable_before_floor is not None:  # part of the loss is wasted only if income was too low to use it
        used = min(used, floor0(taxable_before_floor + used))
    # The loss used comes out of short-term losses first.
    short_loss, long_loss = floor0(-short), floor0(-long)
    short_carry = floor0(short_loss - used - floor0(long))
    long_carry = floor0(long_loss - floor0(short) - floor0(used - short_loss))
    return {"net": net, "allowed": allowed, "long_term_gain": D(0), "short_carryover": short_carry, "long_carryover": long_carry}


def capital_gains(
    tax_year,
    filing_status,
    sales=(),
    capital_gain_distributions=ZERO,
    short_term_carryover=ZERO,
    long_term_carryover=ZERO,
    taxable_income_before_floor=None,
):
    fig = year_figures(tax_year)
    short, long, discount = sales_totals(sales)
    short, long = short - short_term_carryover, long + capital_gain_distributions - long_term_carryover
    r = capital_amounts(short, long, by_status(fig["capital_loss_limit"], filing_status), taxable_income_before_floor)
    out = {
        "result": {
            "net_short_term": short,
            "net_long_term": long,
            "net_gain_or_loss": r["net"],
            "on_the_return": r["allowed"],
            "gain_taxed_at_low_rates": r["long_term_gain"],
            "short_term_carried_forward": r["short_carryover"],
            "long_term_carried_forward": r["long_carryover"],
        },
        "steps": [
            f"Short term: {short}. Long term: {long}. Net: {r['net']}",
            f"Amount on this year's return: {r['allowed']} (a net loss is limited to {by_status(fig['capital_loss_limit'], filing_status)})",
        ],
    }
    if discount:
        out["result"]["market_discount_taxed_as_interest"] = discount
        out["steps"].append(f"Accrued market discount of {discount} is interest income, not capital gain")
    if r["net"] < 0 and taxable_income_before_floor is None:
        out["assumptions"] = [
            "Income was high enough to use the loss allowed this year. If taxable income would be negative, give "
            "taxable_income_before_floor to get the right carryforward."
        ]
    return out


def _day(text, name):
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise invalid(f"{name} must be a date written YYYY-MM-DD.") from None


def sale_term(s):
    """Long term means held for more than one year, starting the day after purchase."""
    if "acquired" not in s or "sold" not in s:
        if "term" not in s:
            raise need("Each sale needs term (short or long), or both acquired and sold dates.", "term")
        return s["term"]
    acquired, sold = _day(s["acquired"], "acquired"), _day(s["sold"], "sold")
    if sold < acquired:
        raise invalid("A sale cannot be before the purchase.")
    anniversary = (acquired.year + 1, acquired.month, acquired.day)
    term = "long" if (sold.year, sold.month, sold.day) > anniversary else "short"
    if s.get("term", term) != term:
        raise invalid(f"The dates {s['acquired']} to {s['sold']} make this sale {term} term, but it is marked {s['term']}.")
    return term


def sales_totals(sales):
    """Net short-term gain, net long-term gain, and gain on bonds that is really interest (market discount)."""
    totals, interest = {"short": D(0), "long": D(0)}, D(0)
    for s in sales:
        gain = s["proceeds"] - s["cost_basis"]
        disallowed = s.get("wash_sale_loss_disallowed", D(0))
        if disallowed and (gain >= 0 or disallowed > -gain):
            raise invalid("A wash sale can only disallow a loss, up to the amount of that loss.")
        discount = whole(min(s.get("accrued_market_discount", D(0)), floor0(gain)))
        interest += discount
        totals[sale_term(s)] += whole(gain + disallowed) - discount
    return totals["short"], totals["long"], interest


# --- Credits ---------------------------------------------------------------------------------------------------------


def child_credit_amounts(fig, status, children, others, agi, tax_available, earned, payroll_taxes, eic):
    full = children * fig["child_credit"] + others * 500
    over = floor0(agi - by_status(fig["child_credit_phaseout"], status))
    credit = floor0(full - _up(over / 1000) * 50)
    used = min(credit, floor0(tax_available))
    left = min(credit - used, children * fig["child_credit_refundable"])
    by_earnings = whole(floor0(earned - 2500) * D("0.15"))
    if children >= 3:
        by_earnings = max(by_earnings, floor0(payroll_taxes - eic))
    return used, min(left, by_earnings), credit


def child_tax_credit(
    tax_year,
    filing_status,
    qualifying_children,
    adjusted_gross_income,
    tax_after_other_credits,
    earned_income,
    other_dependents=ZERO,
    payroll_taxes_paid=ZERO,
    earned_income_credit=ZERO,
):
    fig = year_figures(tax_year)
    used, refundable, credit = child_credit_amounts(
        fig,
        filing_status,
        qualifying_children,
        other_dependents,
        adjusted_gross_income,
        tax_after_other_credits,
        earned_income,
        payroll_taxes_paid,
        earned_income_credit,
    )
    return {
        "result": {"credit_against_tax": used, "refundable_credit": refundable, "credit_before_tax_limit": credit},
        "steps": [
            f"{qualifying_children} x {fig['child_credit']} + {other_dependents} x 500, less $50 for each $1,000 of income "
            f"above {by_status(fig['child_credit_phaseout'], filing_status)} = {credit}",
            f"Used against tax: {used}",
            f"Refundable part: the smallest of what is left, {fig['child_credit_refundable']} a child and 15% of earned income above 2,500 = {refundable}",
        ],
    }


EIC_RATES = [(D("0.0765"), D("0.0765")), (D("0.34"), D("0.1598")), (D("0.4"), D("0.2106")), (D("0.45"), D("0.2106"))]


def eic_table(amount, children, joint, fig):
    """The IRS EIC Table: the credit at the middle of each $50 band."""
    if amount < 1:
        return D(0)
    e = fig["eic"]
    rate, out_rate = EIC_RATES[int(children)]
    start = e["phaseout_joint" if joint else "phaseout"][int(children)]
    top = e["maximum"][int(children)]
    low = _down(amount / 50) * 50
    # The band that contains the earned income amount or the phaseout amount gets the full credit.
    credit = (low + 25) * rate if low + 50 <= e["earned"][int(children)] else top
    if low >= start:
        credit = min(credit, top - (low + 25 - start) * out_rate)
    return whole(floor0(credit))


def eic_amount(fig, status, children, earned, agi, investment_income):
    children = min(children, D(3))
    joint = _is_joint(status)
    if earned <= 0 or investment_income > fig["eic"]["investment_limit"]:
        return D(0)
    credit = eic_table(earned, children, joint, fig)
    start = fig["eic"]["phaseout_joint" if joint else "phaseout"][int(children)]
    if agi != earned and agi >= start:
        credit = min(credit, eic_table(agi, children, joint, fig))
    return credit


def earned_income_credit(
    tax_year, filing_status, qualifying_children, earned_income, adjusted_gross_income, investment_income=ZERO, taxpayer_age=None
):
    fig = year_figures(tax_year)
    if filing_status == "married_separate":
        raise Stop("not_covered", "Married people filing separately get this credit only in limited cases that are not built in.")
    steps, credit = [], D(0)
    if qualifying_children == 0:
        if taxpayer_age is None:
            raise need("Without a qualifying child, the credit depends on age (25 to 64).", "taxpayer_age")
        if not 25 <= taxpayer_age <= 64:
            return {"result": {"credit": D(0)}, "steps": ["No qualifying child and age is outside 25 to 64: no credit"]}
    if investment_income > fig["eic"]["investment_limit"]:
        steps.append(f"Investment income is above {fig['eic']['investment_limit']}: no credit")
    else:
        credit = eic_amount(fig, filing_status, qualifying_children, earned_income, adjusted_gross_income, investment_income)
        steps.append(
            f"Credit from the EIC Table for {min(qualifying_children, 3)} qualifying children, using the lower of the amounts "
            f"for earned income {earned_income} and AGI {adjusted_gross_income}: {credit}"
        )
    return {
        "result": {"credit": credit},
        "steps": steps,
        "assumptions": ["Everyone counted has a Social Security number valid for work and the other eligibility tests are met."],
    }


def education_amounts(fig, status, students, magi):
    phase = by_status(fig["education_phaseout"], status if status != SURVIVOR else "single")
    if phase is None:
        return D(0), D(0), D(0)
    low, high = phase
    share = min(D(1), floor0(high - magi) / (high - low)).quantize(D("0.001"), ROUND_HALF_UP)
    aoc = llc = D(0)
    for s in students:
        cost = whole(s["qualified_expenses"])
        if s["credit"] == "american_opportunity":
            aoc += min(cost, D(2000)) + whole(floor0(min(cost, D(4000)) - 2000) / 4)
        else:
            llc += cost
    aoc = whole(aoc * share)
    lifetime = whole(whole(min(llc, D(10000)) * D("0.2")) * share)
    return aoc, lifetime, share


def education_credits(tax_year, filing_status, students, modified_agi, tax_available, refundable_part_allowed=True):
    fig = year_figures(tax_year)
    aoc, lifetime, share = education_amounts(fig, filing_status, students, modified_agi)
    refundable = whole(aoc * D("0.4")) if refundable_part_allowed else D(0)
    against_tax = min(aoc - refundable + lifetime, floor0(tax_available))
    return {
        "result": {"american_opportunity": aoc, "lifetime_learning": lifetime, "refundable": refundable, "against_tax": against_tax},
        "steps": [
            "American opportunity: 100% of the first 2,000 and 25% of the next 2,000 for each student",
            "Lifetime learning: 20% of up to 10,000 for the whole family",
            f"Income phaseout factor {share}",
            f"40% of the American opportunity credit is refundable: {refundable}",
        ],
        "assumptions": ["Expenses are net of tax-free scholarships, and each student meets the tests for the credit chosen."],
    }


def dependent_care_rate(tax_year, agi, joint):
    if tax_year < 2026:
        return max(D(20), 35 - _up(floor0(agi - 15000) / 2000)) / 100
    first = max(D(35), 50 - _up(floor0(agi - 15000) / 2000))
    start, step = (150000, 4000) if joint else (75000, 2000)
    return max(D(20), first - _up(floor0(agi - start) / step)) / 100


def dependent_care_amounts(fig, tax_year, status, persons, expenses, agi, earned, spouse_earned, benefits):
    """Returns (credit before the tax limit, taxable employer benefits)."""
    lower = min(earned, spouse_earned) if spouse_earned is not None else earned
    limit = fig["dependent_care_exclusion"] / (2 if status == "married_separate" else 1)
    excluded = min(benefits, expenses if persons else D(0), floor0(lower), limit)
    if not persons:
        return D(0), benefits
    cap = floor0((D(3000) if persons == 1 else D(6000)) - excluded)
    base = min(cap, floor0(expenses - excluded), floor0(lower))
    if status == "married_separate":
        base = D(0)
    return whole(base * dependent_care_rate(tax_year, agi, _is_joint(status))), benefits - excluded


def dependent_care_credit(
    tax_year,
    filing_status,
    qualifying_persons,
    expenses,
    adjusted_gross_income,
    earned_income,
    tax_available,
    spouse_earned_income=None,
    employer_benefits=ZERO,
):
    fig = year_figures(tax_year)
    if _is_joint(filing_status) and spouse_earned_income is None:
        raise need("For a joint return the limit uses the lower of the two earned incomes.", "spouse_earned_income")
    credit, taxable = dependent_care_amounts(
        fig,
        tax_year,
        filing_status,
        qualifying_persons,
        expenses,
        adjusted_gross_income,
        earned_income,
        spouse_earned_income,
        employer_benefits,
    )
    rate = dependent_care_rate(tax_year, adjusted_gross_income, _is_joint(filing_status)) * 100
    return {
        "result": {
            "credit": min(credit, floor0(tax_available)),
            "credit_before_tax_limit": credit,
            "rate_percent": rate,
            "taxable_employer_benefits": taxable,
        },
        "steps": [
            f"Expenses counted: the smallest of cost, {3000 if qualifying_persons == 1 else 6000} less excluded employer benefits, and the lower earned income",
            f"Rate for income of {adjusted_gross_income}: {rate}%",
            f"Credit {credit}, limited to tax of {tax_available}",
        ],
    }


def savers_amount(fig, status, contributions, agi):
    limits = by_status(fig["savers"], "single" if status == SURVIVOR else status)
    rate = next((r for cap, r in zip(limits, (D("0.5"), D("0.2"), D("0.1"))) if agi <= cap), D(0))
    return whole(sum((min(whole(c), D(2000)) for c in contributions), D(0)) * rate), rate


def savers_credit(tax_year, filing_status, contributions, adjusted_gross_income, tax_available):
    fig = year_figures(tax_year)
    if len(contributions) > (2 if _is_joint(filing_status) else 1):
        raise invalid("Give one contribution total for each person: two only on a joint return.")
    credit, rate = savers_amount(fig, filing_status, contributions, adjusted_gross_income)
    return {
        "result": {"credit": min(credit, floor0(tax_available)), "rate_percent": rate * 100},
        "steps": [f"Up to 2,000 for each person x {rate * 100}% = {credit}, limited to tax of {tax_available}"],
        "assumptions": [
            "Contributions are net of recent distributions. Each person is 18 or over, not a full-time student and not a dependent."
        ],
    }


PTC_POINTS = {
    2025: [(150, "0"), (200, "2"), (250, "4"), (300, "6"), (400, "8.5")],
    2026: [(133, "3.14"), (150, "4.19"), (200, "6.60"), (250, "8.44"), (300, "9.96"), (400, "9.96")],
}


def applicable_figure(tax_year, percent):
    if tax_year >= 2026 and percent < 133:
        return D("0.021")
    points = [(D(a), D(b)) for a, b in PTC_POINTS[2026 if tax_year >= 2026 else 2025]]
    if percent <= points[0][0]:
        return points[0][1] / 100
    for (a, x), (b, y) in zip(points, points[1:]):
        if percent < b or (b == 400 and percent == 400):
            return ((x + (y - x) * (percent - a) / (b - a)) / 100).quantize(D("0.0001"), ROUND_HALF_UP)
    return points[-1][1] / 100


def premium_credit_amounts(tax_year, fig, status, family_size, income, region, policy):
    """policy has yearly totals, or a list of months when coverage or premiums changed during the year."""
    months = policy.get("months")
    advance = sum((whole(m.get("advance_credit", 0)) for m in months), D(0)) if months else whole(policy.get("annual_advance_credit", 0))
    first, more = fig["poverty"][region]
    line = first + (family_size - 1) * more
    percent = min(_down(income / line * 100), D(401)) if income > 0 else D(0)
    eligible = (percent >= 100 or advance > 0) and not (tax_year >= 2026 and percent > 400)
    share = applicable_figure(tax_year, percent)
    contribution = whole(whole(income) * share)
    if not eligible:
        credit = D(0)
    elif months:
        each = whole(contribution / 12)
        credit = sum((min(whole(m["premium"]), floor0(whole(m["benchmark_premium"]) - each)) for m in months), D(0))
    else:
        credit = min(whole(policy["annual_premium"]), floor0(whole(policy["annual_benchmark_premium"]) - contribution))
    extra = floor0(credit - advance)
    repay = floor0(advance - credit)
    caps = fig["ptc_repayment"]
    if repay and caps and percent < 400:
        band = "200" if percent < 200 else "300" if percent < 300 else "400"
        repay = min(repay, caps[band][0 if status == "single" else 1])
    return {
        "credit": credit,
        "extra_credit": extra,
        "repayment": repay,
        "contribution": contribution,
        "poverty_line": line,
        "income_percent_of_poverty_line": percent,
        "applicable_percent": share * 100,
        "advance_credit": advance,
    }


def check_policy(policy):
    if ("months" in policy) == ("annual_premium" in policy) or ("annual_premium" in policy) != ("annual_benchmark_premium" in policy):
        raise invalid("Give annual_premium and annual_benchmark_premium for a full year on one plan, or months, but not both.")


def premium_tax_credit(tax_year, filing_status, family_size, household_income, policy, region="contiguous"):
    fig = year_figures(tax_year)
    check_policy(policy)
    if filing_status == "married_separate":
        raise Stop("not_covered", "Married people filing separately get this credit only in limited cases that are not built in.")
    r = premium_credit_amounts(tax_year, fig, filing_status, family_size, household_income, region, policy)
    return {
        "result": r,
        "steps": [
            f"Income is {r['income_percent_of_poverty_line']}% of the poverty line {r['poverty_line']}",
            f"Expected contribution = {household_income} x {r['applicable_percent']}% = {r['contribution']}",
            f"Credit = the lower of the premium and the benchmark premium less the contribution = {r['credit']}",
            f"Compared with {r['advance_credit']} paid in advance: extra credit {r['extra_credit']}, repay {r['repayment']}",
        ],
        "assumptions": [
            "Yearly totals mean the same plan and family for all 12 months. Otherwise give months.",
            "Income under 100% of the poverty line qualifies only if advance payments were made on a good-faith estimate.",
        ],
    }
