"""US tax across borders: residence, credits, foreign companies, minimum taxes and transfer pricing (CFAP-5)."""

from decimal import Decimal

from redpencil.engine import Stop, check_equal, invalid, money, need
from redpencil.rules.us_tax import by_status, floor0, ordinary_tax, year_figures

D = Decimal
ZERO, HUNDRED, MILLION = D(0), D(100), D(1_000_000)
CORPORATE_RATE = D("0.21")


def _sum(xs):
    return sum(xs, ZERO)


def _from(tax_year, old, new):
    """Figures that Public Law 119-21 changed for tax years beginning after 2025."""
    return new if tax_year >= 2026 else old


NEW_LAW = "tax_year 2026 means a year that begins after 31 December 2025."

# --- People ----------------------------------------------------------------------------------------------------------


def residency(days_this_year, days_last_year=ZERO, days_year_before=ZERO, green_card=False, closer_connection_abroad=False):
    counted = days_this_year + days_last_year / 3 + days_year_before / 6
    passed = days_this_year >= 31 and counted >= 183
    exception = passed and closer_connection_abroad and days_this_year < 183
    resident = green_card or (passed and not exception)
    steps = [
        f"Counted days = {days_this_year} + {days_last_year}/3 + {days_year_before}/6 = {counted}",
        f"Test: at least 31 days this year and 183 counted days: {'met' if passed else 'not met'}",
    ]
    if green_card:
        steps.append("A green card makes a person resident without the day test")
    elif exception:
        steps.append("Under 183 days this year, with a tax home and closer ties in one foreign country: not resident (Form 8840)")
    return {
        "result": {"resident": resident, "counted_days": counted, "day_test_met": passed, "exception_used": exception},
        "steps": steps,
        "assumptions": [
            "Days as a student, teacher, diplomat, crew member, patient or commuter from Canada or Mexico are already left out.",
            "A tax treaty can still make a dual resident a nonresident (Form 8833).",
        ],
    }


def foreign_earned_income(
    tax_year,
    earned_abroad,
    qualifying_days,
    bona_fide_resident=False,
    days_abroad_in_twelve_months=None,
    housing_costs=ZERO,
    housing_limit=None,
    self_employed=False,
    other_taxable_income=None,
    filing_status="single",
):
    fig = year_figures(tax_year)
    in_year = D(366 if tax_year % 4 == 0 else 365)
    if qualifying_days > in_year:
        raise invalid("qualifying_days are the days of this tax year inside the qualifying period.")
    if not bona_fide_resident:
        if days_abroad_in_twelve_months is None:
            raise need(
                "Give the full days in foreign countries in any 12 months, or a full year as a resident.", "days_abroad_in_twelve_months"
            )
        if days_abroad_in_twelve_months < 330:
            raise Stop(
                "not_permitted", f"{days_abroad_in_twelve_months} full days abroad are under the 330 needed in 12 months. No exclusion."
            )
    share = qualifying_days / in_year
    most = money(fig["foreign_earned_income"] * share)
    base = money(fig["foreign_earned_income"] * D("0.16") * share)
    cap = housing_limit if housing_limit is not None else money(fig["foreign_earned_income"] * D("0.3") * share)
    wanted = floor0(min(housing_costs, cap) - base)
    if self_employed:
        excluded = min(earned_abroad, most)
        housing = min(wanted, earned_abroad - excluded)
    else:
        housing = min(wanted, earned_abroad)
        excluded = min(earned_abroad - housing, most)
    steps = [
        f"Highest exclusion = {fig['foreign_earned_income']} x {qualifying_days} / {in_year} = {most}",
        f"Housing: costs {housing_costs}, at most {cap}, less base amount {base} (16%) = {wanted}",
        f"Income exclusion {excluded}, housing {'deduction, only from income not excluded' if self_employed else 'exclusion, taken first'} {housing}",
    ]
    result = {
        "earned_income_excluded": excluded,
        "housing_amount": housing,
        "taxable_earned_income": earned_abroad - excluded - housing,
    }
    if other_taxable_income is not None:
        taxable = floor0(other_taxable_income + earned_abroad - excluded - housing)
        brackets = by_status(fig["brackets"], filing_status)
        whole_tax, part = ordinary_tax(taxable + excluded + housing, brackets), ordinary_tax(excluded + housing, brackets)
        result |= {"taxable_income": taxable, "tax": floor0(whole_tax - part) if taxable else ZERO}
        steps.append(f"Tax at the top rates: tax on {taxable + excluded + housing} is {whole_tax}, less tax on the excluded part {part}")
    return {
        "result": result,
        "steps": steps,
        "assumptions": [
            "other_taxable_income is after the standard or itemized deduction and has no capital gains.",
            "Self-employment tax is still due on the full profit unless a totalization agreement applies.",
            "Foreign tax on excluded income cannot be credited.",
        ],
    }


# --- Credit for foreign tax ------------------------------------------------------------------------------------------

NO_CARRY = "controlled_company_income"


def foreign_tax_credit(worldwide_taxable_income, us_tax, categories, small_passive_election=False, filing_status="single"):
    if small_passive_election:
        paid = _sum(c["foreign_tax"] for c in categories)
        top = D(600) if filing_status == "married_joint" else D(300)
        if paid > top or any(c["category"] != "passive" for c in categories):
            raise Stop("not_permitted", f"The election needs only passive income and at most {top} of foreign tax.")
        credit = min(paid, us_tax)
        return {
            "result": {"credit": credit, "tax_after_credit": us_tax - credit},
            "steps": [f"Foreign tax {paid} is within {top}: full credit without Form 1116, no carryover"],
        }
    if any(c["foreign_taxable_income"] < 0 for c in categories):
        raise Stop("not_covered", "A loss in one income category must be spread and recaptured later. That is not built in.")
    if worldwide_taxable_income <= 0:
        raise invalid("Without worldwide taxable income there is no US tax to credit against.")
    if len({c["category"] for c in categories}) < len(categories):
        raise invalid("Put all income of one category in one row.")
    rows, steps, total = [], [], ZERO
    for c in categories:
        limit = money(us_tax * min(c["foreign_taxable_income"] / worldwide_taxable_income, D(1)))
        carried = c.get("carried_in", ZERO)
        if carried and c["category"] == NO_CARRY:
            raise invalid("Foreign tax on controlled company income cannot be carried to another year.")
        used = min(c["foreign_tax"] + carried, limit)
        over = c["foreign_tax"] + carried - used
        lost = over if c["category"] == NO_CARRY else ZERO
        rows.append({"category": c["category"], "limit": limit, "credit": used, "carried_to_other_years": over - lost, "lost": lost})
        steps.append(
            f"{c['category']}: limit = {us_tax} x {c['foreign_taxable_income']} / {worldwide_taxable_income} = {limit}. "
            f"Tax {c['foreign_tax'] + carried}, credit {used}"
        )
        total += used
    if total > us_tax:
        raise invalid("The categories together have more income than worldwide taxable income.")
    return {
        "result": {"categories": rows, "credit": total, "tax_after_credit": us_tax - total},
        "steps": steps,
        "assumptions": [
            "Unused tax goes back 1 year, then forward 10 years, in the same category.",
            "Foreign taxable income is after its share of US deductions, and any income at reduced capital gain rates is already adjusted.",
        ],
    }


# --- Payments to foreigners ------------------------------------------------------------------------------------------

FOREIGN_PAYMENTS = {  # type: (rate, form, note)
    "dividend": (30, "1042-S", "Dividends from US companies are US income."),
    "interest": (30, "1042-S", "Interest to a 10% owner or a bank on its loans does not get the portfolio exemption."),
    "portfolio_interest": (0, "1042-S", "Portfolio interest is exempt if the lender owns under 10% and gives Form W-8BEN or W-8BEN-E."),
    "bank_deposit_interest": (0, "1042-S", "Interest on US bank deposits is exempt if not tied to a US business."),
    "royalty": (30, "1042-S", "Royalties are US income if the right is used in the United States."),
    "rent": (30, "1042-S", "The owner can choose to be taxed on net rent instead (Form W-8ECI)."),
    "services_in_us": (30, "1042-S", "Work done in the United States is US income. An employee's pay has normal wage withholding instead."),
    "services_abroad": (0, "none", "Work done outside the United States is foreign income."),
    "share_sale": (0, "none", "Gains of foreigners on shares are normally not taxed, unless the company is mainly US real property."),
    "us_real_property": (15, "8288", "The buyer withholds on the full price."),
    "partnership_interest": (10, "8288", "The buyer withholds 10% of the price if the partnership has a US business."),
}


def foreign_payment(kind, amount, treaty_rate_percent=None, us_business_income=False, payer_bears_tax=False, home_for_buyer=False):
    rate, form, note = FOREIGN_PAYMENTS[kind]
    rate, steps = D(rate), [note]
    if kind == "us_real_property" and home_for_buyer:
        rate = ZERO if amount <= 300_000 else D(10) if amount <= MILLION else rate
        steps.append("The buyer will live there: nothing up to 300,000, 10% up to 1,000,000")
    elif us_business_income and form == "1042-S":
        rate = ZERO
        steps.append("Income of the receiver's US business: no withholding with Form W-8ECI. It is taxed net on a US return")
    elif treaty_rate_percent is not None and form == "1042-S" and treaty_rate_percent < rate:
        rate = treaty_rate_percent
        steps.append(f"The treaty lowers the rate to {rate}% (Form W-8BEN or W-8BEN-E with a tax number)")
    if payer_bears_tax:
        if rate >= 100:
            raise invalid("The rate must be under 100% to gross up.")
        gross = money(amount * 100 / (100 - rate))
        steps.append(f"The receiver must get {amount} net, so the gross payment = {amount} / (1 - {rate}%) = {gross}")
    else:
        gross = amount
    tax = money(gross * rate / 100)
    return {
        "result": {"rate_percent": rate, "gross_payment": gross, "tax_withheld": tax, "net_payment": gross - tax, "form": form},
        "steps": [*steps, f"Tax withheld = {gross} x {rate}% = {tax}"],
        "assumptions": [
            "The payer has the right form from the receiver. Without it the full rate applies, and a payer who does not withhold owes the tax.",
        ],
    }


def branch_profits(us_business_profit, opening_us_equity, closing_us_equity, treaty_rate_percent=None, taxable_income=None):
    income_tax = money(floor0(taxable_income if taxable_income is not None else us_business_profit) * CORPORATE_RATE)
    after = us_business_profit - income_tax
    grown = closing_us_equity - opening_us_equity
    base = floor0(after - grown)
    rate = min(D(30), treaty_rate_percent) if treaty_rate_percent is not None else D(30)
    tax = money(base * rate / 100)
    return {
        "result": {"income_tax": income_tax, "deemed_dividend": base, "branch_tax": tax, "total_tax": income_tax + tax},
        "steps": [
            f"US business profit {us_business_profit} less 21% tax {income_tax} = {after}",
            f"Less money kept in the US branch (equity {opening_us_equity} to {closing_us_equity}): deemed dividend {base}",
            f"Branch profits tax = {base} x {rate}% = {tax}",
        ],
        "assumptions": ["A fall in US equity counts only up to past untaxed branch profits, and those are large enough here."],
    }


# --- Foreign companies -----------------------------------------------------------------------------------------------


def controlled_companies(tax_year, companies, other_us_taxable_income=None, use_high_tax_exclusion=False):
    """Net CFC tested income, called GILTI before 2026, for a US corporation."""
    year_figures(tax_year)
    share_deducted, credit_share = _from(tax_year, D("0.5"), D("0.4")), _from(tax_year, D("0.8"), D("0.9"))
    steps, counted, left_out = [], [], []
    for c in companies:
        gross = c["profit_after_foreign_tax"] + c["foreign_tax"]
        rate = c["foreign_tax"] / gross * 100 if gross > 0 else ZERO
        if use_high_tax_exclusion and rate > D("18.9"):
            left_out.append(c["name"])
            steps.append(f"{c['name']}: foreign rate {rate}% is above 18.9%, left out by election")
        else:
            counted.append(c)
    owned = {c["name"]: c.get("owned_percent", HUNDRED) / 100 for c in counted}
    if any(x < D("0.1") for x in owned.values()):
        raise Stop("not_permitted", "Only owners of 10% or more include this income. Check the passive company (PFIC) rules instead.")
    plus = _sum(floor0(c["profit_after_foreign_tax"]) * owned[c["name"]] for c in counted)
    minus = _sum(floor0(-c["profit_after_foreign_tax"]) * owned[c["name"]] for c in counted)
    net = floor0(plus - minus)
    steps.append(f"Profits {plus} less losses {minus} = net tested income {net}")
    allowance = ZERO
    if tax_year < 2026:
        winners = [c for c in counted if c["profit_after_foreign_tax"] > 0]
        assets = _sum(c.get("tangible_assets", ZERO) * owned[c["name"]] for c in winners)
        interest = _sum(c.get("interest_to_outsiders", ZERO) * owned[c["name"]] for c in counted)
        allowance = min(net, floor0(assets * D("0.1") - interest))
        steps.append(f"Normal return on tangible assets = 10% x {assets} - interest {interest}, used {allowance}")
    included = net - allowance
    part = included / plus if plus else ZERO
    taxes = _sum(c["foreign_tax"] * owned[c["name"]] for c in counted if c["profit_after_foreign_tax"] > 0) * part
    gross_up = money(taxes)
    base = included + gross_up
    deduction = base * share_deducted
    if other_us_taxable_income is not None and base > floor0(other_us_taxable_income + base):
        deduction = floor0(other_us_taxable_income + base) * share_deducted
        steps.append("The deduction is limited because taxable income is lower than this income")
    taxable = base - deduction
    tax = money(taxable * CORPORATE_RATE)
    if other_us_taxable_income is not None and other_us_taxable_income < 0:
        tax = money(floor0(other_us_taxable_income + taxable) * CORPORATE_RATE)
    credit = min(money(taxes * credit_share), tax)
    steps += [
        f"Included income {included}. Foreign tax that goes with it {gross_up} is added as income",
        f"Deduction {share_deducted * 100}% of {base} = {deduction}. US tax before credit = 21% x {taxable} = {tax}",
        f"Credit = {credit_share * 100}% of {gross_up}, at most the US tax: {credit}",
    ]
    return {
        "result": {
            "included_income": included,
            "foreign_tax_added": gross_up,
            "deduction": deduction,
            "us_tax_before_credit": tax,
            "foreign_tax_credit": credit,
            "us_tax_due": tax - credit,
            "credit_lost": money(taxes * credit_share) - credit,
            "left_out": left_out,
        },
        "steps": steps,
        "assumptions": [
            NEW_LAW,
            "The owner is a US corporation. No US expenses are allocated to this income, and subpart F income is already taken out.",
            "Unused credits in this category cannot be carried to other years.",
        ],
    }


def export_income(
    tax_year, eligible_income, foreign_customer_income, tangible_assets=ZERO, controlled_company_income=ZERO, taxable_income=None
):
    """Foreign-derived deduction eligible income, called FDII before 2026."""
    year_figures(tax_year)
    if foreign_customer_income > eligible_income or eligible_income <= 0:
        raise invalid("foreign_customer_income is part of eligible_income, which must be positive.")
    if tax_year < 2026:
        extra = floor0(eligible_income - tangible_assets * D("0.1"))
        base, rate = extra * foreign_customer_income / eligible_income, D("0.375")
        steps = [
            f"Income above a normal return = {eligible_income} - 10% x {tangible_assets} = {extra}",
            f"Foreign part = {extra} x {foreign_customer_income} / {eligible_income} = {base}",
        ]
    else:
        base, rate = foreign_customer_income, D("0.3334")
        steps = [f"Income from foreign customers and foreign use: {base}. No asset return is taken off after 2025"]
    if taxable_income is not None and base + controlled_company_income > taxable_income:
        over = base + controlled_company_income - floor0(taxable_income)
        cut = over * base / (base + controlled_company_income)
        base -= cut
        steps.append(f"Taxable income {taxable_income} is lower, so the base falls by its share {cut}")
    deduction = money(base * rate)
    return {
        "result": {
            "income_that_counts": base,
            "deduction": deduction,
            "tax_saved": money(deduction * CORPORATE_RATE),
            "effective_rate_percent": (1 - rate) * CORPORATE_RATE * 100,
        },
        "steps": [*steps, f"Deduction = {rate * 100}% x {base} = {deduction}"],
        "assumptions": [
            NEW_LAW,
            "Only US C corporations get this deduction. Income from selling intangible property itself is left out from June 2025.",
        ],
    }


# --- Minimum taxes of large corporations -----------------------------------------------------------------------------


def base_erosion_tax(
    tax_year,
    average_gross_receipts,
    taxable_income,
    base_erosion_benefits,
    total_deductions,
    regular_tax,
    credits=ZERO,
    protected_credits=ZERO,
    bank_or_dealer=False,
):
    year_figures(tax_year)
    if protected_credits > credits:
        raise invalid("protected_credits are part of credits.")
    percent = base_erosion_benefits / total_deductions * 100 if total_deductions else ZERO
    line = D(2) if bank_or_dealer else D(3)
    subject = average_gross_receipts >= 500 * MILLION and percent >= line
    steps = [f"Average receipts {average_gross_receipts} against 500 million, base erosion {percent}% against {line}%"]
    if not subject:
        return {
            "result": {"subject": False, "base_erosion_percent": percent, "extra_tax": ZERO},
            "steps": [*steps, "A test is not met: no extra tax"],
            "assumptions": [NEW_LAW],
        }
    rate = _from(tax_year, D(10), D("10.5")) + bank_or_dealer
    modified = taxable_income + base_erosion_benefits
    minimum = money(floor0(modified) * rate / 100)
    compare = floor0(regular_tax - (credits - protected_credits))
    extra = floor0(minimum - compare)
    return {
        "result": {
            "subject": True,
            "base_erosion_percent": percent,
            "modified_taxable_income": modified,
            "rate_percent": rate,
            "minimum": minimum,
            "extra_tax": extra,
        },
        "steps": [
            *steps,
            f"Modified taxable income = {taxable_income} + {base_erosion_benefits} = {modified}, x {rate}% = {minimum}",
            f"Regular tax {regular_tax} less credits that do not count {credits - protected_credits} = {compare}",
            f"Extra tax = {extra}",
        ],
        "assumptions": [NEW_LAW, "protected_credits are the research credit and up to 80% of certain energy and housing credits."],
    }


def corporate_minimum_tax(
    profits_last_three_years,
    adjusted_profit,
    regular_tax,
    loss_carryforward=ZERO,
    foreign_tax_credit=ZERO,
    base_erosion_tax=ZERO,
    foreign_parent=False,
    us_profits_last_three_years=(),
    simplified_test=False,
    credit_brought_forward=ZERO,
    already_subject=False,
):
    size = D("0.8") if simplified_test else D(1)
    average = _sum(profits_last_three_years) / len(profits_last_three_years)
    subject = average > size * 1000 * MILLION
    steps = [f"Average adjusted profit of three years {average} against {size * 1000 * MILLION}"]
    if foreign_parent:
        if not us_profits_last_three_years:
            raise need("A group with a foreign parent also needs the US profits of the last three years.", "us_profits_last_three_years")
        local = _sum(us_profits_last_three_years) / len(us_profits_last_three_years)
        subject = subject and local >= size * 100 * MILLION
        steps.append(f"Foreign parent: US average {local} against {size * 100 * MILLION}")
    subject = subject or already_subject
    tentative = ZERO
    if subject:
        used = min(loss_carryforward, floor0(adjusted_profit) * D("0.8"))
        tentative = floor0(money(floor0(adjusted_profit - used) * D("0.15")) - foreign_tax_credit)
        steps.append(
            f"Tentative minimum tax = 15% x ({adjusted_profit} - losses {used}) - foreign tax credit {foreign_tax_credit} = {tentative}"
        )
    normal = regular_tax + base_erosion_tax
    extra = floor0(tentative - normal)
    credit = min(credit_brought_forward, floor0(normal - tentative))
    steps.append(f"Compared with regular tax {normal}: extra tax {extra}, earlier credit used {credit}")
    return {
        "result": {
            "subject": subject,
            "average_profit": average,
            "tentative_minimum_tax": tentative,
            "minimum_tax": extra,
            "credit_used": credit,
            "credit_carried_forward": credit_brought_forward - credit + extra,
            "total_tax": normal + extra - credit,
        },
        "steps": steps,
        "assumptions": [
            "Adjusted profit starts from the audited accounts, with tax depreciation instead of book depreciation and other listed changes.",
            "Once a company is subject, it stays subject unless the IRS agrees otherwise (already_subject).",
            "S corporations, regulated investment companies and REITs are exempt.",
        ],
    }


# --- Prices between related companies --------------------------------------------------------------------------------


def _quantile(xs, share):
    """US rule: the lowest result with at least this share at or below it. If exactly that share, average with the next one."""
    k = len(xs) * share
    i = int(k)
    if k == i:
        return (xs[i - 1] + xs[i]) / 2 if i < len(xs) else xs[-1]
    return xs[i]


MARGIN_BASE = {
    "comparable_price": "units",
    "resale_price": "resale revenue",
    "cost_plus": "cost",
    "net_margin": "revenue or cost",
}


def transfer_price(method, comparables, actual, base, seller=True, full_range=False, gross_receipts=None, tax_rate_percent=None):
    xs = sorted(comparables)
    middle = _quantile(xs, D("0.5"))
    low, high = (xs[0], xs[-1]) if full_range else (_quantile(xs, D("0.25")), _quantile(xs, D("0.75")))
    inside = low <= actual <= high
    target = actual if inside else middle
    unit = base if method == "comparable_price" else base / 100
    change = (target - actual) * unit * (1 if seller or method != "comparable_price" else -1)
    steps = [
        f"Range from {len(xs)} comparables: {low} to {high}, median {middle}" + (" (all results)" if full_range else " (middle half)"),
        f"Tested result {actual} is {'inside: no change' if inside else 'outside: move it to the median'}",
    ]
    if not inside:
        steps.append(
            f"Change of profit = ({target} - {actual}) x {base} {MARGIN_BASE[method]}{'' if method == 'comparable_price' else ' / 100'} = {change}"
        )
    result = {"low": low, "median": middle, "high": high, "inside_range": inside, "profit_change": change}
    if tax_rate_percent is not None:
        result["extra_tax"] = money(floor0(change) * tax_rate_percent / 100)
    if gross_receipts is not None:
        first, second = min(5 * MILLION, gross_receipts / 10), min(20 * MILLION, gross_receipts / 5)
        result["us_penalty_percent"] = 40 if change > second else 20 if change > first else 0
        steps.append(f"US penalty lines on the change of income: 20% above {first}, 40% above {second}")
    return {
        "result": result,
        "steps": steps,
        "assumptions": [
            "The comparables were already adjusted for differences in terms, functions, assets and risks.",
            "US penalties fall away with good documents that existed when the return was filed.",
        ],
        "checks": [check_equal("The new result is in the range", low <= target <= high, True)],
    }
