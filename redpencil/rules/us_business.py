"""US federal rules for business owners, property, employers and filing, plus sales tax and VAT."""

import calendar
from datetime import date
from decimal import Decimal

from redpencil.engine import Stop, invalid, money, need
from redpencil.rules.us_tax import _day, _up, by_status, floor0, whole, year_figures

D = Decimal
ZERO, HUNDRED = Decimal(0), Decimal(100)

# --- Depreciation ----------------------------------------------------------------------------------------------------

# IRS percentage tables (Rev. Proc. 87-57, repeated in Publication 946 Appendix A).
HALF_YEAR = {
    3: "33.33 44.45 14.81 7.41",
    5: "20 32 19.2 11.52 11.52 5.76",
    7: "14.29 24.49 17.49 12.49 8.93 8.92 8.93 4.46",
    10: "10 18 14.4 11.52 9.22 7.37 6.55 6.55 6.56 6.55 3.28",
    15: "5 9.5 8.55 7.7 6.93 6.23 5.9 5.9 5.91 5.9 5.91 5.9 5.91 5.9 5.91 2.95",
    20: "3.75 7.219 6.677 6.177 5.713 5.285 4.888 4.522 4.462 4.461 4.462 4.461 4.462 4.461 4.462 4.461 4.462 4.461 4.462 4.461 2.231",
}
MID_QUARTER = {
    5: ["35 26 15.6 11.01 11.01 1.38", "25 30 18 11.37 11.37 4.26", "15 34 20.4 12.24 11.3 7.06", "5 38 22.8 13.68 10.94 9.58"],
    7: [
        "25 21.43 15.31 10.93 8.75 8.74 8.75 1.09",
        "17.85 23.47 16.76 11.97 8.87 8.87 8.87 3.34",
        "10.71 25.51 18.22 13.02 9.3 8.85 8.86 5.53",
        "3.57 27.55 19.68 14.06 10.04 8.73 8.73 7.64",
    ],
}
REAL = {"residential_rental": D("27.5"), "nonresidential": D(39)}


def macrs_formula(life, first_share):
    """Declining balance switching to straight line, before the IRS rounds it into tables."""
    factor = D(2 if life <= 10 else D("1.5")) / life
    left, out, remaining = D(1), [], D(life)
    share = first_share
    while remaining > 0:
        use = min(share, remaining)
        amount = max(left * factor * use, left * use / remaining) if remaining > use else left
        amount = min(amount, left)
        out.append(amount * 100)
        left, remaining, share = left - amount, remaining - use, D(1)
    return out


def _real_rates(life, month):
    first = (D(12) - month + D("0.5")) / 12
    rates, remaining = [first], life - first
    while remaining > 0:
        rates.append(min(D(1), remaining))
        remaining -= rates[-1]
    return [r * 100 / life for r in rates]


def _bonus_rate(placed, acquired):
    if placed.year >= 2025:
        if acquired is None:
            raise need("From 2025 the bonus rate depends on whether the asset was acquired after 19 January 2025.", "acquired")
        if acquired > date(2025, 1, 19):
            return D(100)
    rates = {2022: 100, 2023: 80, 2024: 60, 2025: 40, 2026: 20}
    if placed.year not in rates:
        raise Stop("not_covered", "Bonus depreciation rates are stored for assets placed in service from 2022 to 2026.")
    return D(rates[placed.year])


def depreciation(
    cost,
    asset_class,
    placed_in_service,
    acquired=None,
    business_use_percent=HUNDRED,
    section_179=ZERO,
    bonus=False,
    convention="half_year",
    total_section_179_property=None,
    business_income=None,
    sold=None,
):
    placed = _day(placed_in_service, "placed_in_service")
    acquired = _day(acquired, "acquired") if acquired else None
    if acquired and acquired > placed:
        raise invalid("An asset cannot be placed in service before it is acquired.")
    sold = _day(sold, "sold") if sold else None
    if sold and sold.year <= placed.year:
        raise invalid(
            "An asset sold in the year it was placed in service gets no MACRS deduction."
            if sold >= placed
            else "The sale cannot be before the asset was placed in service."
        )
    real = asset_class in REAL
    basis, steps, assumptions = whole(cost * business_use_percent / 100), [], []
    if business_use_percent < 100:
        steps.append(f"Business part of cost: {cost} x {business_use_percent}% = {basis}")
    if business_use_percent <= 50 and not real:
        assumptions.append(
            "Listed property such as cars used 50% or less for business must use straight line instead. Check the asset is not listed property."
        )

    expensed = ZERO
    if section_179:
        if real:
            raise Stop(
                "not_permitted", "Buildings do not qualify for section 179, apart from certain improvements to nonresidential property."
            )
        if business_use_percent <= 50:
            raise Stop("not_permitted", "Section 179 needs more than 50% business use.")
        limit, start = year_figures(placed.year)["section_179"]
        limit = floor0(limit - floor0((total_section_179_property if total_section_179_property is not None else cost) - start))
        expensed = min(section_179, basis, limit)
        if business_income is None:
            assumptions.append("Business income is at least as large as the section 179 deduction.")
        else:
            expensed = min(expensed, floor0(business_income))
        steps.append(f"Section 179 deduction (year limit {limit}): {expensed}")
    extra = ZERO
    if bonus:
        if real:
            raise Stop("not_permitted", "Only property with a life of 20 years or less qualifies for bonus depreciation.")
        rate = _bonus_rate(placed, acquired)
        extra = whole((basis - expensed) * rate / 100)
        steps.append(f"Bonus depreciation at {rate}% of {basis - expensed}: {extra}")
    left = basis - expensed - extra

    quarter = (placed.month - 1) // 3
    if real:
        rates = _real_rates(REAL[asset_class], placed.month)
        steps.append(f"Straight line over {REAL[asset_class]} years, mid-month convention")
    else:
        life = int(asset_class.split("_")[0])
        if convention == "mid_quarter":
            table = MID_QUARTER.get(life)
            rates = (
                [D(x) for x in table[quarter].split()]
                if table
                else [r.quantize(D("0.001")) for r in macrs_formula(life, (D(4) - quarter - D("0.5")) / 4)]
            )
        else:
            rates = [D(x) for x in HALF_YEAR[life].split()]
        steps.append(f"MACRS {life}-year property, {convention.replace('_', '-')} convention, on {left}")
    schedule, total = [], ZERO
    for i, rate in enumerate(rates):
        year = placed.year + i
        amount = whole(left * rate / 100) if i < len(rates) - 1 else left - sum((r["macrs"] for r in schedule), ZERO)
        if sold and year == sold.year:
            part = (
                (D(sold.month) - D("0.5")) / 12
                if real
                else D("0.5")
                if convention == "half_year"
                else (((sold.month - 1) // 3) * 2 + 1) / D(8)
            )
            full = part if not real or i < len(rates) - 1 else D(1)
            amount = whole(left * rate / 100 * full)
        row = {"year": year, "rate_percent": rate, "macrs": amount, "total": amount + (expensed + extra if i == 0 else 0)}
        total += row["total"]
        schedule.append(row | {"basis_left": basis - total})
        if sold and year == sold.year:
            steps.append(f"Sold in {year}: only part of that year's deduction is allowed")
            break
    if asset_class == "5_year":
        assumptions.append("If this is a car, the yearly luxury car limits also apply and are not included.")
    if not real and convention == "half_year":
        assumptions.append(
            "The mid-quarter convention does not apply: 40% or less of the year's equipment was placed in service in the last quarter."
        )
    return {
        "result": {
            "first_year_deduction": schedule[0]["total"],
            "section_179": expensed,
            "bonus": extra,
            "schedule": schedule,
            "adjusted_basis_at_end": cost - total,
        },
        "steps": steps,
        "assumptions": assumptions,
    }


# --- Sales of property -----------------------------------------------------------------------------------------------


def property_sale(
    kind, sale_price, cost, held_more_than_one_year, selling_costs=ZERO, depreciation_taken=ZERO, improvements=ZERO, owner="individual"
):
    if depreciation_taken > cost + improvements:
        raise invalid("Depreciation taken cannot be larger than the cost.")
    if depreciation_taken and kind in ("investment", "personal_use"):
        raise invalid("Only business or rental property is depreciated. Use equipment or building.")
    realized = sale_price - selling_costs
    basis = cost + improvements - depreciation_taken
    gain = realized - basis
    r = {
        "amount_realized": realized,
        "adjusted_basis": basis,
        "gain_or_loss": gain,
        "ordinary_income": ZERO,
        "gain_taxed_up_to_25_percent": ZERO,
        "section_1231_gain_or_loss": ZERO,
        "capital_gain_or_loss": ZERO,
        "non_deductible_loss": ZERO,
    }
    steps = [
        f"Amount realized = {sale_price} - {selling_costs} = {realized}",
        f"Adjusted basis = {cost} + {improvements} - depreciation {depreciation_taken} = {basis}",
        f"Gain or loss = {gain}",
    ]
    if kind == "personal_use":
        if gain < 0:
            r["non_deductible_loss"] = -gain
            steps.append("A loss on personal-use property cannot be deducted")
        else:
            r["capital_gain_or_loss"] = gain
    elif kind == "investment":
        r["capital_gain_or_loss"] = gain
    elif not held_more_than_one_year:
        r["ordinary_income"] = gain
        steps.append("Business property held one year or less: ordinary gain or loss")
    else:
        if gain > 0 and kind == "equipment":
            r["ordinary_income"] = min(gain, depreciation_taken)
            steps.append(f"Section 1245 recapture: gain up to depreciation taken is ordinary = {r['ordinary_income']}")
        elif gain > 0 and owner == "corporation":
            r["ordinary_income"] = min(gain, depreciation_taken) / 5
            steps.append("Section 291: a corporation treats 20% of the gain up to depreciation as ordinary")
        elif gain > 0:
            r["gain_taxed_up_to_25_percent"] = min(gain, depreciation_taken)
            steps.append(f"Unrecaptured section 1250 gain, taxed at no more than 25% = {r['gain_taxed_up_to_25_percent']}")
        r["section_1231_gain_or_loss"] = gain - r["ordinary_income"]
        steps.append(f"The rest is a section 1231 gain or loss = {r['section_1231_gain_or_loss']}")
    out = {"result": r, "steps": steps}
    if kind in ("equipment", "building"):
        out["assumptions"] = [
            "A net section 1231 gain counts as long-term capital gain and a net loss is ordinary, unless there were net "
            "1231 losses in the last five years."
        ]
        if kind == "building":
            out["assumptions"].append("Depreciation was straight line, so there is no section 1250 ordinary recapture.")
    return out


def received_property_basis(how, sale_price, donor_basis=None, value_when_received=None):
    if value_when_received is None:
        raise need("The market value on the day of the gift, or on the day of death, is needed.", "value_when_received")
    if how == "inheritance":
        gain = sale_price - value_when_received
        return {
            "result": {"basis": value_when_received, "gain_or_loss": gain, "holding_period": "long"},
            "steps": [
                f"Inherited property takes its value at death as basis: {value_when_received}",
                f"Gain or loss = {gain}",
                "Inherited property is always treated as held long term",
            ],
        }
    if donor_basis is None:
        raise need("The donor's basis is needed for a gift.", "donor_basis")
    steps = [f"Donor's basis {donor_basis}, value at the gift {value_when_received}"]
    if value_when_received >= donor_basis or sale_price > donor_basis:
        basis = donor_basis
        steps.append("Use the donor's basis" + ("" if value_when_received >= donor_basis else " because the sale shows a gain on it"))
    elif sale_price < value_when_received:
        basis = value_when_received
        steps.append("Value at the gift was below the donor's basis, so a loss is measured from that lower value")
    else:
        steps.append("The price is between the lower value and the donor's basis: no gain and no loss")
        return {"result": {"basis": sale_price, "gain_or_loss": ZERO, "holding_period": "not relevant"}, "steps": steps}
    return {
        "result": {
            "basis": basis,
            "gain_or_loss": sale_price - basis,
            "holding_period": "includes the donor's" if basis == donor_basis else "starts on the day of the gift",
        },
        "steps": steps,
        "assumptions": ["No gift tax was paid that would increase the basis."],
    }


def home_sale(
    filing_status,
    sale_price,
    cost,
    months_owned,
    months_lived_in,
    selling_costs=ZERO,
    improvements=ZERO,
    depreciation_taken=ZERO,
    used_exclusion_in_last_two_years=False,
    qualifying_reason_for_early_sale=False,
    spouse_months_lived_in=None,
):
    joint = filing_status == "married_joint"
    gain = sale_price - selling_costs - (cost + improvements - depreciation_taken)
    steps = [f"Gain = {sale_price} - {selling_costs} - ({cost} + {improvements} - {depreciation_taken}) = {gain}"]
    if gain <= 0:
        return {
            "result": {"gain_or_loss": gain, "excluded": ZERO, "taxable_gain": ZERO},
            "steps": [*steps, "A loss on a personal home cannot be deducted"],
        }
    if joint and spouse_months_lived_in is None:
        raise need(
            "The $500,000 limit needs both spouses to have lived in the home. How many months did the spouse live there?",
            "spouse_months_lived_in",
        )
    top = D(500000) if joint and spouse_months_lived_in >= 24 else D(250000)
    tests = months_owned >= 24 and months_lived_in >= 24 and not used_exclusion_in_last_two_years
    if tests:
        limit = top
        steps.append("Owned and lived in for at least 24 of the last 60 months: full exclusion")
    elif qualifying_reason_for_early_sale:
        months = min(months_owned, months_lived_in, D(24))
        limit = top * months / 24
        steps.append(f"Tests not met, but the reason qualifies: {months}/24 of the exclusion")
    else:
        limit = ZERO
        steps.append("The two-year tests are not met, so nothing is excluded")
    excluded = min(floor0(gain - depreciation_taken), limit)
    return {
        "result": {"gain_or_loss": gain, "exclusion_limit": limit, "excluded": excluded, "taxable_gain": gain - excluded},
        "steps": [*steps, f"Excluded {excluded}, taxable {gain - excluded}"],
        "assumptions": [
            "Months are counted within the five years before the sale.",
            "The home was not used for something other than a main home after 2008 in a way that limits the exclusion.",
        ],
    }


# --- Owners ----------------------------------------------------------------------------------------------------------


def ira_deduction(
    tax_year,
    filing_status,
    contribution,
    compensation,
    modified_agi,
    age,
    covered_by_plan,
    spouse_covered_by_plan=False,
    lived_with_spouse=True,
):
    fig = year_figures(tax_year)["ira"]
    limit = min(fig["limit"] + (fig["catch_up"] if age >= 50 else 0), compensation)
    allowed = min(contribution, limit)
    steps = [f"Contribution limit: {limit}"]
    if contribution > limit:
        steps.append(f"{contribution - limit} is an excess contribution")
    status = "single" if filing_status == "married_separate" and not lived_with_spouse else filing_status
    phase = None
    if covered_by_plan:
        phase = by_status(fig["active"], status)
    elif spouse_covered_by_plan and status == "married_joint":
        phase = fig["spouse_active"]
    elif spouse_covered_by_plan and status == "married_separate":
        phase = [D(0), D(10000)]
    deduct = allowed
    if phase:
        low, high = phase
        steps.append(f"A workplace plan covers the person or the spouse, so the deduction phases out between {low} and {high}")
        if modified_agi >= high:
            deduct = ZERO
        elif modified_agi > low:
            full = fig["limit"] + (fig["catch_up"] if age >= 50 else 0)
            reduced = _up(full * (high - modified_agi) / (high - low) / 10) * 10
            deduct = min(allowed, max(reduced, D(200)))
    return {
        "result": {
            "deduction": deduct,
            "nondeductible_contribution": allowed - deduct,
            "excess_contribution": floor0(contribution - limit),
        },
        "steps": [*steps, f"Deductible: {deduct}"],
        "assumptions": ["Compensation includes the spouse's pay on a joint return if this person earned little."],
    }


def rental_loss(filing_status, net_rental_income, modified_agi, active_participation, suspended_losses=ZERO, lived_apart_all_year=False):
    net = net_rental_income - suspended_losses
    steps = [f"Net rental result after earlier suspended losses: {net}"]
    if net >= 0:
        return {"result": {"on_the_return": net, "suspended": ZERO}, "steps": steps}
    if filing_status == "married_separate":
        cap, start = (D(12500), D(50000)) if lived_apart_all_year else (ZERO, ZERO)
    else:
        cap, start = D(25000), D(100000)
    allowance = floor0(cap - floor0(modified_agi - start) / 2) if active_participation else ZERO
    allowed = min(-net, allowance)
    return {
        "result": {"on_the_return": -allowed, "suspended": -net - allowed, "allowance": allowance},
        "steps": [
            *steps,
            f"Special allowance {cap}, less half of income above {start} = {allowance}",
            f"Loss allowed {allowed}, rest carried forward",
        ],
        "assumptions": ["The owner is not a real estate professional and has no other passive income."],
    }


def owner_basis(
    entity,
    opening_basis,
    contributions=ZERO,
    share_of_income=ZERO,
    share_of_tax_exempt_income=ZERO,
    cash_distributions=ZERO,
    share_of_nondeductible_expenses=ZERO,
    share_of_losses=ZERO,
    change_in_share_of_liabilities=ZERO,
):
    if entity == "s_corporation" and change_in_share_of_liabilities:
        raise invalid("The debts of an S corporation do not change a shareholder's stock basis.")
    basis = opening_basis + contributions + share_of_income + share_of_tax_exempt_income + change_in_share_of_liabilities
    steps = [
        f"Opening {opening_basis} + contributions {contributions} + income {share_of_income} + tax-exempt income {share_of_tax_exempt_income}"
        + (f" + change in liabilities {change_in_share_of_liabilities}" if entity == "partnership" else "")
        + f" = {basis}"
    ]
    gain = ZERO
    if basis < 0:
        gain, basis = -basis, ZERO  # a fall in liabilities counts as a cash distribution
    gain += floor0(cash_distributions - basis)
    basis = floor0(basis - cash_distributions)
    steps.append(f"Less distributions {cash_distributions} = {basis}" + (f", with a gain of {gain}" if gain else ""))
    basis = floor0(basis - share_of_nondeductible_expenses)
    allowed = min(share_of_losses, basis)
    steps.append(f"Less nondeductible expenses {share_of_nondeductible_expenses} and losses allowed {allowed} = {basis - allowed}")
    return {
        "result": {
            "ending_basis": basis - allowed,
            "loss_allowed_by_basis": allowed,
            "loss_carried_forward": share_of_losses - allowed,
            "gain_on_distributions": gain,
        },
        "steps": steps,
        "assumptions": ["At-risk, passive activity and excess business loss limits are checked after this basis limit."],
    }


def corporation_tax(
    tax_year,
    income_before_special_deductions,
    dividends=(),
    charitable_contributions=ZERO,
    net_operating_loss_carryforward=ZERO,
    estimated_payments=ZERO,
):
    year_figures(tax_year)
    income = income_before_special_deductions
    steps = [f"Income before special deductions (dividends included): {income}"]

    nol_most = min(net_operating_loss_carryforward, floor0(income) * D("0.8"))
    charity_base = floor0(income - nol_most)
    charity = min(charitable_contributions, whole(charity_base / 10))
    over, lost = charitable_contributions - charity, ZERO
    if tax_year >= 2026:  # the first 1% is lost, unless the 10% limit also applies: then it is carried forward
        floor = min(charity, whole(charity_base / 100))
        charity -= floor
        over, lost = (over + floor, ZERO) if over else (ZERO, floor)
    if (
        net_operating_loss_carryforward
        and charitable_contributions
        and (tax_year >= 2026 or charitable_contributions > whole(charity_base / 10))
    ):
        raise Stop(
            "not_covered",
            "Limited charitable contributions together with a loss carryforward need a circular calculation that is not built in.",
        )
    if charitable_contributions:
        steps.append(
            f"Charitable contributions allowed (limit 10% of {charity_base}"
            + (", and only above 1% of it" if tax_year >= 2026 else "")
            + f"): {charity}"
        )
    after_charity = income - charity

    rates = {"under_20": D(50), "20_to_80": D(65), "80_or_more": D(100)}
    full = {k: sum((d["amount"] for d in dividends if d["ownership"] == k), ZERO) for k in rates}
    wanted = {k: full[k] * rates[k] / 100 for k in rates}
    deduction = sum(wanted.values(), ZERO)
    limited = False
    if deduction and after_charity - deduction >= 0:  # no limit when the full deduction creates or adds to a loss
        base = after_charity - wanted["80_or_more"]
        big = min(wanted["20_to_80"], floor0(base) * D("0.65"))
        small = min(wanted["under_20"], floor0(base - full["20_to_80"]) * D("0.5"))
        limited = big + small + wanted["80_or_more"] < deduction
        deduction = big + small + wanted["80_or_more"]
    deduction = whole(deduction)
    if dividends:
        steps.append(f"Dividends-received deduction: {deduction}" + (" (limited by taxable income)" if limited else ""))
    before_nol = after_charity - deduction
    nol = whole(min(net_operating_loss_carryforward, floor0(before_nol) * D("0.8")))
    if net_operating_loss_carryforward:
        steps.append(f"Net operating loss used, up to 80% of {before_nol}: {nol}")
    taxable = before_nol - nol
    tax = whole(floor0(taxable) * D("0.21"))
    steps.append(f"Tax = 21% x {floor0(taxable)} = {tax}")
    return {
        "result": {
            "taxable_income": taxable,
            "tax": tax,
            "charitable_deduction": charity,
            "charity_carried_forward": over,
            "charity_never_deductible": lost,
            "dividends_received_deduction": deduction,
            "net_operating_loss_used": nol,
            "net_operating_loss_carried_forward": net_operating_loss_carryforward - nol + floor0(-taxable),
            "balance_due": tax - estimated_payments,
        },
        "steps": steps,
        "assumptions": [
            "Loss carryforwards arose after 2017.",
            "The corporation is not subject to the corporate alternative minimum tax "
            "(average profits above $1 billion), and dividends meet the holding period.",
        ],
    }


BOOK_TAX = {  # name: (which side it goes, permanent or temporary, share)
    "fines_and_penalties": (1, "permanent", 1),
    "entertainment": (1, "permanent", 1),
    "meals": (1, "permanent", D("0.5")),
    "life_insurance_premiums": (1, "permanent", 1),
    "municipal_bond_interest": (-1, "permanent", 1),
    "life_insurance_proceeds": (-1, "permanent", 1),
    "capital_loss_over_gains": (1, "temporary", 1),
    "advance_income_taxed_now": (1, "temporary", 1),
    "advance_income_taxed_earlier": (-1, "temporary", 1),
}


def book_to_tax(
    net_income_per_books,
    federal_tax_expense=ZERO,
    items=None,
    book_depreciation=ZERO,
    tax_depreciation=ZERO,
    bad_debt_expense=ZERO,
    bad_debts_written_off=ZERO,
    warranty_expense=ZERO,
    warranty_paid=ZERO,
    other_additions=ZERO,
    other_deductions=ZERO,
):
    lines = [("Federal income tax expense", federal_tax_expense, "permanent")]
    for name, amount in (items or {}).items():
        sign, kind, share = BOOK_TAX[name]
        lines.append((name.replace("_", " "), sign * amount * share, kind))
    lines += [
        ("Depreciation: books less tax", book_depreciation - tax_depreciation, "temporary"),
        ("Bad debts: expense less amounts written off", bad_debt_expense - bad_debts_written_off, "temporary"),
        ("Warranties: expense less amounts paid", warranty_expense - warranty_paid, "temporary"),
        ("Other additions", other_additions, "unclassified"),
        ("Other deductions", -other_deductions, "unclassified"),
    ]
    lines = [x for x in lines if x[1]]
    taxable = net_income_per_books + sum((x[1] for x in lines), ZERO)
    return {
        "result": {
            "taxable_income": taxable,
            "adjustments": [{"item": n, "amount": a, "difference": k} for n, a, k in lines],
            "permanent": sum((a for _, a, k in lines if k == "permanent"), ZERO),
            "temporary": sum((a for _, a, k in lines if k == "temporary"), ZERO),
        },
        "steps": [
            f"Net income per books {net_income_per_books}",
            *(f"{n}: {a}" for n, a, _ in lines),
            f"Taxable income before special deductions = {taxable}",
        ],
    }


# --- Employers -------------------------------------------------------------------------------------------------------


def payroll_taxes(tax_year, wages_this_period, wages_before_this_period=ZERO, state_unemployment_paid=True):
    fig = year_figures(tax_year)
    room = floor0(fig["wage_base"] - wages_before_this_period)
    social = money(min(wages_this_period, room) * D("0.062"))
    medicare = money(wages_this_period * D("0.0145"))
    extra = money(floor0(wages_this_period - floor0(200000 - wages_before_this_period)) * D("0.009"))
    futa_base = min(wages_this_period, floor0(7000 - wages_before_this_period))
    futa = money(futa_base * (D("0.006") if state_unemployment_paid else D("0.06")))
    return {
        "result": {
            "employee_social_security": social,
            "employee_medicare": medicare + extra,
            "employee_total": social + medicare + extra,
            "employer_social_security": social,
            "employer_medicare": medicare,
            "federal_unemployment": futa,
            "employer_total": social + medicare + futa,
        },
        "steps": [
            f"Social security: 6.2% each on {min(wages_this_period, room)} (yearly limit {fig['wage_base']})",
            "Medicare: 1.45% each on all wages" + (f", plus 0.9% from the employee above 200,000: {extra}" if extra else ""),
            f"FUTA: on {futa_base} (first 7,000 a year), employer only",
        ],
        "assumptions": ["Income tax withholding and state taxes are separate.", "The state is not a FUTA credit reduction state."],
    }


# --- Filing and payment ----------------------------------------------------------------------------------------------


def _months_late(start, end):
    """Each month or part of a month counts as a full month."""
    if end <= start:
        return 0
    months = (end.year - start.year) * 12 + end.month - start.month
    last = calendar.monthrange(end.year, end.month)[1]
    return months + (end.day > min(start.day, last))


def _add_months(d, n):
    y, m = divmod(d.month - 1 + n, 12)
    return date(d.year + y, m + 1, min(d.day, calendar.monthrange(d.year + y, m + 1)[1]))


def late_penalties(tax_year, unpaid_tax, due_date, filed_date, paid_date, extension=False):
    fig = year_figures(tax_year)
    due, filed, paid = _day(due_date, "due_date"), _day(filed_date, "filed_date"), _day(paid_date, "paid_date")
    file_by = _add_months(due, 6) if extension else due
    file_months = min(_months_late(file_by, filed), 5)
    pay_months = min(_months_late(due, paid), 50)
    pay = unpaid_tax * D("0.005") * pay_months
    both = 0
    for i in range(file_months):  # the filing penalty is cut by the payment penalty in months when both apply
        if _add_months(file_by, i) < paid:
            both += 1
    file = unpaid_tax * (D("0.05") * file_months - D("0.005") * both)
    steps = [
        f"Late filing: {file_months} month(s) at 5%, less 0.5% for {both} month(s) when both penalties run = {money(file)}",
        f"Late payment: {pay_months} month(s) at 0.5% (never above 25%) = {money(pay)}",
    ]
    if (filed - file_by).days > 60:
        smallest = min(fig["late_filing_minimum"], unpaid_tax)
        if file < smallest:
            file = smallest
            steps.append(f"More than 60 days late: the filing penalty is at least {smallest}")
    return {
        "result": {"late_filing_penalty": money(file), "late_payment_penalty": money(pay), "total": money(file) + money(pay)},
        "steps": steps,
        "assumptions": [
            "Interest is charged as well and is not included. Reasonable cause or first-time relief may remove penalties.",
            "The unpaid tax did not change between the dates. With an extension, a small unpaid balance may avoid the payment penalty.",
        ],
    }


def estimated_tax(
    expected_tax, expected_withholding, prior_year_tax=None, prior_year_agi=None, married_separate=False, farmer_or_fisher=False
):
    owed = expected_tax - expected_withholding
    if owed < 1000:
        return {
            "result": {"required": False, "required_annual_payment": ZERO, "each_quarter": ZERO},
            "steps": [f"Tax after withholding is {owed}, under 1,000: no estimated payments are needed"],
        }
    if prior_year_tax is None:
        raise need("Last year's total tax sets the safe harbour. Use 0 if a full-year return showed no tax.", "prior_year_tax")
    if prior_year_tax == 0:
        return {
            "result": {"required": False, "required_annual_payment": ZERO, "each_quarter": ZERO},
            "steps": ["No tax for last year (a full 12-month year): no underpayment penalty"],
        }
    if prior_year_agi is None:
        raise need("Last year's AGI decides whether 100% or 110% of last year's tax applies.", "prior_year_agi")
    current = whole(expected_tax * (D(2) / 3 if farmer_or_fisher else D("0.9")))
    high = prior_year_agi > (75000 if married_separate else 150000) and not farmer_or_fisher
    prior = whole(prior_year_tax * (D("1.1") if high else 1))
    needed = min(current, prior)
    payment = floor0(needed - expected_withholding)
    return {
        "result": {"required": payment > 0, "required_annual_payment": needed, "still_to_pay": payment, "each_quarter": money(payment / 4)},
        "steps": [
            f"{'Two thirds' if farmer_or_fisher else '90%'} of this year's tax: {current}",
            f"{110 if high else 100}% of last year's tax: {prior}",
            f"Smaller amount {needed} less withholding {expected_withholding} = {payment}, normally in four equal parts",
        ],
        "assumptions": ["Income arrives evenly through the year."],
    }


def filing_requirement(
    tax_year,
    filing_status,
    gross_income,
    people_65_or_over=ZERO,
    claimed_as_dependent=False,
    unearned_income=None,
    earned_income=None,
    self_employment_net=ZERO,
    owes_special_taxes=False,
    advance_premium_credit_received=False,
    blind_count=ZERO,
):
    fig = year_figures(tax_year)
    reasons = []
    if self_employment_net * D("0.9235") >= 400:
        reasons.append("net self-employment earnings of 400 or more")
    if owes_special_taxes:
        reasons.append("special taxes are owed")
    if advance_premium_credit_received:
        reasons.append("advance premium tax credit was received")
    if claimed_as_dependent:
        if unearned_income is None or earned_income is None:
            raise need("A dependent's filing test needs earned and unearned income separately.", "unearned_income", "earned_income")
        extra = (people_65_or_over + blind_count) * by_status(fig["aged_blind"], filing_status)
        base = by_status(fig["standard_deduction"], filing_status)
        combined = max(fig["dependent_minimum"], min(earned_income + fig["dependent_floor_add_on"], base)) + extra
        threshold = combined
        if unearned_income > fig["dependent_minimum"] + extra:
            reasons.append(f"unearned income is above {fig['dependent_minimum'] + extra}")
        if earned_income > base + extra:
            reasons.append(f"earned income is above {base + extra}")
        if unearned_income + earned_income > combined:
            reasons.append(f"gross income is above {combined}")
    else:
        threshold = (
            D(5)
            if filing_status == "married_separate"
            else by_status(fig["standard_deduction"], filing_status) + people_65_or_over * by_status(fig["aged_blind"], filing_status)
        )
        if gross_income >= threshold:
            reasons.append(f"gross income is at least {threshold}")
    return {
        "result": {"must_file": bool(reasons), "threshold": threshold, "reasons": reasons},
        "steps": [f"Threshold for this person: {threshold}", "Must file: " + "; ".join(reasons) if reasons else "No filing test is met"],
        "assumptions": ["Filing may still be worthwhile to get back tax withheld or claim refundable credits."],
    }


def dependent_test(
    tax_year,
    age,
    relationship,
    lived_with_taxpayer_months,
    us_citizen_or_resident,
    full_time_student=False,
    permanently_disabled=False,
    provides_over_half_own_support=False,
    taxpayer_provides_over_half_support=None,
    gross_income=None,
    files_joint_return=False,
    has_ssn=True,
    taxpayer_is_dependent=False,
    younger_than_taxpayer=True,
):
    fig = year_figures(tax_year)
    close = relationship in ("child", "sibling", "descendant", "foster_child")
    steps, kind = [], "none"
    blockers = [
        text
        for flag, text in (
            (taxpayer_is_dependent, "The taxpayer can be claimed by someone else"),
            (files_joint_return, "The person files a joint return (allowed only to get a refund)"),
            (not us_citizen_or_resident, "Not a US citizen, national or resident, or a resident of Canada or Mexico"),
        )
        if flag
    ]
    if not blockers:
        young = permanently_disabled or (younger_than_taxpayer and (age < 19 or (age < 24 and full_time_student)))
        if close and young and lived_with_taxpayer_months > 6 and not provides_over_half_own_support:
            kind = "qualifying_child"
            steps.append("Relationship, age, residency and support tests for a qualifying child are met")
        else:
            steps.append("Not a qualifying child: a relationship, age, residency or support test fails")
            related = close or relationship in ("parent", "other_relative")
            if gross_income is None or taxpayer_provides_over_half_support is None:
                raise need(
                    "The qualifying relative test needs the person's gross income and who provides over half of the support.",
                    "gross_income",
                    "taxpayer_provides_over_half_support",
                )
            limit = fig["qualifying_relative_income"]
            if (related or lived_with_taxpayer_months >= 12) and gross_income < limit and taxpayer_provides_over_half_support:
                kind = "qualifying_relative"
                steps.append(f"Qualifying relative: gross income is under {limit} and the taxpayer gives over half the support")
            else:
                steps.append(
                    f"Not a qualifying relative: needs a listed relationship or living together all year, gross income under {limit}, over half the support"
                )
    credit = (
        "child_tax_credit"
        if kind == "qualifying_child" and age < 17 and has_ssn
        else "other_dependent_credit"
        if kind != "none"
        else "none"
    )
    return {"result": {"dependent": kind != "none", "type": kind, "credit": credit}, "steps": [*blockers, *steps]}


# --- Sales tax and VAT -----------------------------------------------------------------------------------------------


def vat_return(
    standard_rate_percent,
    taxable_sales=ZERO,
    zero_rated_sales=ZERO,
    exempt_sales=ZERO,
    reduced_rate_sales=(),
    amounts_include_tax=False,
    input_tax_on_taxable_supplies=ZERO,
    input_tax_on_exempt_supplies=ZERO,
    shared_input_tax=ZERO,
    blocked_input_tax=ZERO,
    credit_brought_forward=ZERO,
):
    if blocked_input_tax > input_tax_on_taxable_supplies:
        raise invalid("Blocked input tax must be part of input_tax_on_taxable_supplies.")

    def split(amount, rate):
        return (amount * 100 / (100 + rate), amount * rate / (100 + rate)) if amounts_include_tax else (amount, amount * rate / 100)

    net, output = split(taxable_sales, standard_rate_percent)
    for row in reduced_rate_sales:
        n, t = split(row["amount"], row["rate_percent"])
        net, output = net + n, output + t
    recoverable_sales = net + zero_rated_sales
    total = recoverable_sales + exempt_sales
    if shared_input_tax and not total:
        raise need("Shared input tax is split by sales, so sales are needed.", "taxable_sales")
    share = recoverable_sales / total if total else ZERO
    shared_ok = shared_input_tax * share
    claim = input_tax_on_taxable_supplies - blocked_input_tax + shared_ok
    due = output - claim - credit_brought_forward
    return {
        "result": {
            "output_tax": money(output),
            "input_tax_claimed": money(claim),
            "shared_input_tax_claimed": money(shared_ok),
            "recovery_percent": share * 100,
            "input_tax_not_claimed": money(input_tax_on_exempt_supplies + blocked_input_tax + shared_input_tax - shared_ok),
            "tax_payable": money(floor0(due)),
            "credit_carried_forward_or_refund": money(floor0(-due)),
        },
        "steps": [
            f"Output tax {money(output)}. Zero-rated sales carry 0% tax and exempt sales carry none",
            f"Shared input tax claimed: {shared_input_tax} x taxable and zero-rated sales {money(recoverable_sales)} / all {money(total)} = {money(shared_ok)}",
            f"Output tax {money(output)} - input tax {money(claim)} - credit brought forward {credit_brought_forward} = {money(due)}",
        ],
        "assumptions": [
            "This is the general method for a value-added or input-credit sales tax. Rates, minimum payments, input tax caps and "
            "rounding of the recovery percentage depend on the country."
        ],
    }


def us_sales_tax(rate_percent, items, seller_collected=True):
    taxable = sum((i["price"] - i.get("discount", ZERO) for i in items if not i.get("exempt", False)), ZERO)
    exempt = sum((i["price"] - i.get("discount", ZERO) for i in items if i.get("exempt", False)), ZERO)
    if any(i.get("discount", ZERO) > i["price"] for i in items):
        raise invalid("A discount cannot be larger than the price.")
    tax = money(taxable * rate_percent / 100)
    return {
        "result": {
            "taxable_total": taxable,
            "exempt_total": exempt,
            "tax": tax,
            "total_with_tax": taxable + exempt + tax,
            "who_pays_over": "seller" if seller_collected else "buyer, as use tax",
        },
        "steps": [f"{taxable} x {rate_percent}% = {tax}"]
        + ([] if seller_collected else ["The seller did not collect tax, so the buyer owes use tax"]),
        "assumptions": [
            "The rate given combines state and local rates for the right place. The US has no federal sales tax, and each state "
            "decides what is exempt."
        ],
    }
