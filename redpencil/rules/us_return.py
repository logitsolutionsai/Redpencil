"""A whole US federal individual return (Form 1040), built from the rules in us_tax.py."""

from decimal import Decimal

from redpencil.engine import Stop, invalid, need
from redpencil.rules import us_tax as t
from redpencil.rules.us_tax import by_status, floor0, whole

D = Decimal
ZERO = Decimal(0)
CLOSE_FAMILY = ("child", "sibling", "descendant", "foster_child")


def _sum(rows, key):
    return sum((whole(r.get(key, 0)) for r in rows), D(0))


def _aged_blind(person):
    return (person["age"] >= 65) + bool(person.get("blind"))


def _lives_with(d):
    return d["months_with_taxpayer"] > 6


def _young(d):
    return d["age"] < 19 or (d["age"] < 24 and d.get("full_time_student", False)) or d.get("disabled", False)


def _wages(w2s, person):
    return [w for w in w2s if w["person"] == person]


def _social_security_wages(rows):
    return _sum(rows, "social_security_wages") + _sum(rows, "social_security_tips")


def _excess_social_security(w2s, fig):
    """Only tax over the limit because of having two or more employers can be claimed here."""
    most = fig["wage_base"] * D("0.062")
    total = D(0)
    for person in ("taxpayer", "spouse"):
        by_employer = {}
        for i, w in enumerate(_wages(w2s, person)):
            key = w.get("employer") or i
            by_employer[key] = by_employer.get(key, D(0)) + w.get("social_security_tax", D(0))
        if len(by_employer) > 1:
            total += floor0(sum(min(x, most) for x in by_employer.values()) - most)
    return whole(total)


def _additional_medicare(w2s, earnings, fig, status):
    threshold = by_status(fig["additional_medicare_threshold"], status if status != t.SURVIVOR else "single")
    wages = _sum(w2s, "medicare_wages")
    on_wages = whole(floor0(wages - threshold) * D("0.009"))
    on_business = whole(floor0(earnings - floor0(threshold - wages)) * D("0.009"))
    # Employers withhold extra Medicare tax above $200,000. It counts as income tax withheld.
    withheld = D(0)
    if on_wages + on_business or any(w.get("medicare_wages", 0) > 200000 for w in w2s):
        withheld = floor0(_sum(w2s, "medicare_tax") - whole(wages * D("0.0145")))
    return on_wages + on_business, withheld


def _student_loan(fig, status, paid, magi):
    phase = by_status(fig["student_loan_phaseout"], "single" if status == t.SURVIVOR else status)
    if phase is None:
        return D(0)
    low, high = phase
    interest = min(whole(paid), fig["student_loan_max"])
    share = min(D(1), floor0(magi - low) / (high - low)).quantize(D("0.001"))
    return interest - whole(interest * share)


def _schedule_1a(tax_year, fig, status, people, agi, x, dependent):
    """Deductions that exist only for 2025 to 2028: tips, overtime, car loan interest and people aged 65 or over."""
    if tax_year < 2025:
        if x:
            raise invalid("Tips, overtime and car loan interest deductions start in 2025.")
        return D(0), D(0)
    joint = status == "married_joint"
    seniors = sum(1 for p in people if p["age"] >= 65 and p.get("has_ssn", True)) if status != "married_separate" else 0
    senior = seniors * floor0(6000 - whole(floor0(agi - (150000 if joint else 75000)) * D("0.06")))
    if status == "married_separate" and (x.get("qualified_tips") or x.get("qualified_overtime")):
        raise invalid("Married people must file jointly to deduct tips or overtime.")
    cut = t._down(floor0(agi - (300000 if joint else 150000)) / 1000) * 100
    tips = floor0(min(whole(x.get("qualified_tips", 0)), D(25000)) - cut)
    overtime = floor0(min(whole(x.get("qualified_overtime", 0)), D(25000 if joint else 12500)) - cut)
    car = floor0(min(whole(x.get("car_loan_interest", 0)), D(10000)) - t._up(floor0(agi - (200000 if joint else 100000)) / 1000) * 200)
    return tips + overtime + car + senior, D(senior)


def _guard(status, taxpayer, spouse, w2s, businesses, dependents, care):
    joint = status == "married_joint"
    if joint and spouse is None:
        raise need("A joint return needs the spouse's age.", "spouse")
    if not joint and spouse is not None:
        raise invalid("Give spouse only on a joint return.")
    if not joint and any(r["person"] == "spouse" for r in [*w2s, *businesses]):
        raise invalid("Only a joint return can include the spouse's income.")
    if status in ("head_of_household", t.SURVIVOR) and taxpayer.get("claimed_as_dependent"):
        raise invalid("Someone who is another person's dependent cannot use this filing status.")
    either = taxpayer.get("claimed_as_dependent") or (spouse or {}).get("claimed_as_dependent")
    if either and (any(d.get("claimed", True) for d in dependents) or (care or {}).get("persons")):
        raise invalid("If either person on the return can be claimed as a dependent, they cannot claim dependents or dependent care costs.")


def individual_return(
    tax_year,
    filing_status,
    taxpayer,
    spouse=None,
    dependents=(),
    w2s=(),
    businesses=(),
    taxable_interest=ZERO,
    tax_exempt_interest=ZERO,
    ordinary_dividends=ZERO,
    qualified_dividends=ZERO,
    capital_gain_distributions=ZERO,
    sales=(),
    short_term_loss_carryover=ZERO,
    long_term_loss_carryover=ZERO,
    retirement_income=ZERO,
    social_security_benefits=ZERO,
    unemployment=ZERO,
    rental_and_partnership_income=ZERO,
    taxable_state_refund=ZERO,
    other_income=ZERO,
    adjustments=None,
    itemized=None,
    additional_deductions=None,
    qbi_loss_carryforward=ZERO,
    education=(),
    dependent_care=None,
    retirement_saver_contributions=(),
    marketplace_insurance=None,
    foreign_tax_credit=ZERO,
    other_nonrefundable_credits=ZERO,
    other_taxes=ZERO,
    amt_adjustments=ZERO,
    investment_expenses=ZERO,
    withheld_elsewhere=ZERO,
    estimated_payments=ZERO,
    extension_payment=ZERO,
    choose_itemized=False,
    lived_apart_all_year=False,
):
    fig = t.year_figures(tax_year)
    status, joint = filing_status, filing_status == "married_joint"
    adj, steps = adjustments or {}, []
    _guard(status, taxpayer, spouse, w2s, businesses, dependents, dependent_care)
    people = [taxpayer, spouse] if joint else [taxpayer]
    names = ("taxpayer", "spouse") if joint else ("taxpayer",)
    if qualified_dividends > ordinary_dividends:
        raise invalid("Qualified dividends are part of ordinary dividends, so they cannot be larger.")
    if marketplace_insurance and any(b.get("health_insurance") for b in businesses):
        raise Stop(
            "not_covered",
            "Self-employed health insurance bought through the Marketplace needs a circular calculation that is not built in.",
        )

    # Business income, self-employment tax and the deductions that depend on them, person by person
    firms = [dict(b, **t.business_amounts(b, fig)) for b in businesses]
    se_tax = se_half = se_health = se_earnings = D(0)
    person_earned = {}
    for name in names:
        mine = [b for b in firms if b["person"] == name]
        net = sum((b["net_profit"] for b in mine), D(0))
        tax, half, earnings = t.se_tax_amount(net, _social_security_wages(_wages(w2s, name)), fig)
        se_tax, se_half, se_earnings = se_tax + tax, se_half + half, se_earnings + earnings
        plan = whole(sum((b.get("retirement_contribution", D(0)) for b in mine), D(0)))
        profits = sum((b["net_profit"] for b in mine if b["net_profit"] > 0), D(0))
        for b in mine:
            share = (b["net_profit"] / profits).quantize(D("0.00001")) if b["net_profit"] > 0 else D(0)
            b["half"], b["plan"] = whole(half * share), whole(b.get("retirement_contribution", D(0)))
            b["health"] = min(whole(b.get("health_insurance", 0)), floor0(b["net_profit"] - b["half"] - b["plan"]))
            se_health += b["health"]
        person_earned[name] = _sum(_wages(w2s, name), "wages") + (net - half if net else D(0))
        adj_plan = plan
        if adj_plan > floor0(net - half):
            raise invalid("Self-employed retirement contributions cannot be larger than earnings from the business.")
    business_net = sum((b["net_profit"] for b in firms), D(0))
    excess_loss = floor0(-business_net - by_status(fig["excess_business_loss"], "single" if status == t.SURVIVOR else status))

    # Capital gains
    short, long, market_discount = t.sales_totals(sales)
    taxable_interest = whole(taxable_interest) + market_discount
    short -= whole(short_term_loss_carryover)
    long += whole(capital_gain_distributions) - whole(long_term_loss_carryover)
    limit = by_status(fig["capital_loss_limit"], status)
    gains = t.capital_amounts(short, long, limit)

    # Employer care benefits that are not covered by qualifying costs become wages
    care = dependent_care or {}
    care_benefits = (
        _sum(w2s, "dependent_care_benefits") + whole(care.get("carried_over_benefits", 0)) - whole(care.get("forfeited_benefits", 0))
    )
    earned_for_care = {}
    for name, person in zip(names, people):
        deemed = D(0)
        if (person.get("full_time_student") or person.get("disabled")) and joint:
            deemed = D(250 if care.get("persons", 0) == 1 else 500) * 12
        earned_for_care[name] = max(person_earned[name], deemed)
    care_args = (care.get("persons", D(0)), whole(care.get("expenses", 0)))
    _, taxable_care = t.dependent_care_amounts(
        fig, tax_year, status, *care_args, D(0), earned_for_care["taxpayer"], earned_for_care.get("spouse"), care_benefits
    )

    # Total income
    wages = _sum(w2s, "wages")
    wage_line = wages + taxable_care
    if taxable_care:
        steps.append(f"Employer dependent care benefits of {taxable_care} are taxable")
    schedule_1 = (
        whole(taxable_state_refund)
        + business_net
        + excess_loss
        + whole(rental_and_partnership_income)
        + whole(unemployment)
        + whole(other_income)
    )
    before_benefits = (
        wage_line + whole(taxable_interest) + whole(ordinary_dividends) + whole(retirement_income) + gains["allowed"] + schedule_1
    )

    educator = D(0)
    for k in ("educator_expenses_taxpayer", "educator_expenses_spouse"):
        if k.endswith("spouse") and adj.get(k) and not joint:
            raise invalid("Only a joint return can include the spouse's educator expenses.")
        educator += min(whole(adj.get(k, 0)), fig["educator"])
    plans = sum((b["plan"] for b in firms), D(0))
    other_adjustments = (
        educator
        + whole(adj.get("hsa_deduction", 0))
        + se_half
        + plans
        + se_health
        + whole(adj.get("early_withdrawal_penalty", 0))
        + whole(adj.get("ira_deduction", 0))
        + whole(adj.get("other", 0))
    )
    benefits_taxed, _ = t.social_security_amount(
        whole(social_security_benefits), before_benefits, whole(tax_exempt_interest), other_adjustments, fig, status, lived_apart_all_year
    )
    total_income = before_benefits + benefits_taxed
    student_loan = D(0)
    if adj.get("student_loan_interest") and not any(p.get("claimed_as_dependent") for p in people):
        student_loan = _student_loan(fig, status, adj["student_loan_interest"], total_income - other_adjustments)
    total_adjustments = other_adjustments + student_loan
    agi = total_income - total_adjustments
    steps.append(f"Total income {total_income} less adjustments {total_adjustments} = AGI {agi}")

    # Deductions
    earned = sum(person_earned.values(), D(0))
    dependent = any(p.get("claimed_as_dependent") for p in people)
    unearned = floor0(total_income - earned)
    if taxpayer.get("claimed_as_dependent") and not joint and unearned > 2 * fig["dependent_minimum"] and _young(taxpayer):
        raise Stop(
            "not_covered", "A child with this much unearned income pays tax at the parents' rate (Form 8615), which is not built in."
        )
    standard = t.standard_deduction_amount(fig, status, sum(_aged_blind(p) for p in people), dependent, floor0(earned))
    itemized_total, item_parts = t.itemized_amounts(fig, status, agi, itemized) if itemized else (D(0), {})
    if status == "married_separate" and taxpayer.get("spouse_itemizes"):
        standard = D(0)
    uses_itemized = bool(itemized) and (choose_itemized or itemized_total > standard)
    deduction = itemized_total if uses_itemized else standard
    extra, senior = _schedule_1a(tax_year, fig, status, people, agi, additional_deductions or {}, dependent)
    if tax_year >= 2026 and itemized and not uses_itemized:
        extra += min(whole(itemized.get("cash_charity", 0)), D(2000 if joint else 1000))

    top = by_status(fig["brackets"], status)[6][0]
    qualified = [
        {
            "qbi": b.get("qualified_income_given", b["net_profit"] - b["half"] - b["plan"] - b["health"]),
            "w2_wages": b.get("w2_wages", D(0)),
            "property_basis": b.get("property_basis", D(0)),
            "specified_service": b.get("specified_service", False),
        }
        for b in firms
        if b.get("qualified_business", True)
    ]
    if tax_year >= 2026 and uses_itemized and agi - extra > top:
        if qualified:
            raise Stop("not_covered", "Business income together with itemized deductions in the 37% bracket is not built in for 2026.")
        cut = whole(min(deduction, floor0(agi - extra - top)) * 2 / 37)
        deduction -= cut
        steps.append(f"Itemized deductions cut by {cut} because income is in the 37% bracket")
    before_qbi = floor0(agi - deduction - extra)
    net_gain = whole(qualified_dividends) + gains["long_term_gain"]
    qbi, qbi_carry = (
        t.qbi_amount(qualified, before_qbi, net_gain, whole(qbi_loss_carryforward), fig, status)
        if qualified or qbi_loss_carryforward
        else (D(0), D(0))
    )
    taxable = floor0(before_qbi - qbi)
    steps.append(
        f"{'Itemized' if uses_itemized else 'Standard'} deduction {deduction}, other deductions {extra}, "
        f"business income deduction {qbi}: taxable income {taxable}"
    )
    final_gains = t.capital_amounts(short, long, limit, agi - deduction - extra - qbi)

    # Tax and nonrefundable credits
    special = D(0), D(0)
    tax, parts = t.tax_with_gains(taxable, whole(qualified_dividends), gains["long_term_gain"], *special, fig, status)
    added_back = item_parts.get("taxes", D(0)) if uses_itemized else standard
    amti = (
        (taxable if taxable > 0 else agi - deduction - extra - qbi)
        + added_back
        + senior
        + whole(amt_adjustments)
        - whole(taxable_state_refund)
    )
    amt, _ = t.amt_amount(amti, tax, parts, taxable, fig, status)
    if amt:
        steps.append(f"Alternative minimum tax {amt}")

    premium = {}
    if marketplace_insurance:
        if status == "married_separate":
            raise Stop("not_covered", "The premium tax credit for married people filing separately is not built in.")
        m = marketplace_insurance
        family = len(people) + sum(1 for d in dependents if d.get("claimed", True))
        income = agi + whole(tax_exempt_interest) + whole(social_security_benefits) - benefits_taxed + whole(m.get("dependents_income", 0))
        t.check_policy(m)
        premium = t.premium_credit_amounts(tax_year, fig, status, family, income, m.get("region", "contiguous"), m)
    tax_before = tax + amt + premium.get("repayment", D(0))

    left = tax_before - whole(foreign_tax_credit)
    care_credit, _ = t.dependent_care_amounts(
        fig, tax_year, status, *care_args, agi, earned_for_care["taxpayer"], earned_for_care.get("spouse"), care_benefits
    )
    care_credit = min(care_credit, floor0(left))
    left -= care_credit
    aoc, lifetime, _ = t.education_amounts(fig, status, education, agi)
    if education and dependent:
        aoc = lifetime = D(0)
        steps.append("Someone who can be claimed as a dependent cannot claim education credits")
    refundable_aoc = whole(aoc * D("0.4")) if all(s.get("refundable_part_allowed", True) for s in education) else D(0)
    education_credit = min(aoc - refundable_aoc + lifetime, floor0(left))
    left -= education_credit
    savers = D(0)
    if retirement_saver_contributions:
        if len(retirement_saver_contributions) > len(people):
            raise invalid("Give one retirement contribution total for each person on the return.")
        savers = min(t.savers_amount(fig, status, retirement_saver_contributions, agi)[0], floor0(left))
        left -= savers
    left -= whole(other_nonrefundable_credits)

    claimed = [d for d in dependents if d.get("claimed", True)]
    young = [d for d in claimed if d["age"] < 17 and d["relationship"] in CLOSE_FAMILY and _lives_with(d) and d.get("has_ssn", True)]
    others = [d for d in claimed if d not in young]

    # Earned income credit
    investment = whole(taxable_interest) + whole(tax_exempt_interest) + whole(ordinary_dividends) + floor0(short + long)
    children = [
        d
        for d in dependents
        if d["relationship"] in CLOSE_FAMILY and _lives_with(d) and _young(d) and d.get("has_ssn", True) and d.get("counts_for_eic", True)
    ]
    eic = D(0)
    eligible = status != "married_separate" and not dependent and all(p.get("has_ssn", True) for p in people)
    if eligible and not children and not any(25 <= p["age"] <= 64 for p in people):
        eligible = False
    if eligible:
        eic = t.eic_amount(fig, status, D(len(children)), earned, agi, investment)

    excess_ss = _excess_social_security(w2s, fig)
    additional_medicare, medicare_withheld = _additional_medicare(w2s, se_earnings, fig, status)
    uncollected = _sum(w2s, "uncollected_payroll_tax")
    payroll = (
        _sum(w2s, "social_security_tax")
        + _sum(w2s, "medicare_tax")
        + se_half
        + uncollected
        + (additional_medicare - medicare_withheld if additional_medicare else D(0))
    )
    ctc, actc, _ = t.child_credit_amounts(fig, status, len(young), len(others), agi, left, earned, payroll - excess_ss, eic)

    # Other taxes
    invest_net = (
        whole(taxable_interest)
        + whole(ordinary_dividends)
        + gains["allowed"]
        + whole(rental_and_partnership_income)
        - whole(investment_expenses)
    )
    threshold = by_status(fig["net_investment_threshold"], status)
    niit = whole(min(floor0(invest_net), floor0(agi - threshold)) * D("0.038"))
    credits = whole(foreign_tax_credit) + care_credit + education_credit + savers + whole(other_nonrefundable_credits) + ctc
    after_credits = floor0(tax_before - credits)
    other_tax = se_tax + additional_medicare + niit + uncollected + whole(other_taxes)
    total_tax = after_credits + other_tax
    steps.append(f"Tax {tax_before} less credits {min(credits, tax_before)} plus other taxes {other_tax} = total tax {total_tax}")

    # Payments
    withheld = _sum(w2s, "federal_tax_withheld") + whole(withheld_elsewhere) + medicare_withheld
    credit_payments = eic + actc + refundable_aoc + premium.get("extra_credit", D(0)) + excess_ss + whole(extension_payment)
    payments = withheld + whole(estimated_payments) + credit_payments
    balance = payments - total_tax
    steps.append(f"Payments {payments} less total tax {total_tax} = {'refund' if balance >= 0 else 'amount owed'} {abs(balance)}")

    result = {
        "wages": wage_line,
        "taxable_social_security": benefits_taxed,
        "capital_gain_or_loss": gains["allowed"],
        "business_income": business_net,
        "total_income": total_income,
        "adjustments": total_adjustments,
        "adjusted_gross_income": agi,
        "deduction": deduction,
        "deduction_type": "itemized" if uses_itemized else "standard",
        "additional_deductions": extra,
        "qbi_deduction": qbi,
        "taxable_income": taxable,
        "tax": tax,
        "alternative_minimum_tax": amt,
        "premium_credit_repayment": premium.get("repayment", D(0)),
        "dependent_care_credit": care_credit,
        "education_credit": education_credit,
        "savers_credit": savers,
        "child_and_dependent_credit": ctc,
        "self_employment_tax": se_tax,
        "additional_medicare_tax": additional_medicare,
        "net_investment_income_tax": niit,
        "total_tax": total_tax,
        "withholding": withheld,
        "estimated_payments": whole(estimated_payments),
        "earned_income_credit": eic,
        "additional_child_tax_credit": actc,
        "refundable_education_credit": refundable_aoc,
        "net_premium_credit": premium.get("extra_credit", D(0)),
        "excess_social_security": excess_ss,
        "other_payments_and_refundable_credits": credit_payments,
        "total_payments": payments,
        "refund": floor0(balance),
        "amount_owed": floor0(-balance),
        "carried_forward": {
            "short_term_capital_loss": final_gains["short_carryover"],
            "long_term_capital_loss": final_gains["long_carryover"],
            "qualified_business_loss": qbi_carry,
            "excess_business_loss": excess_loss,
        },
    }
    assumptions = [
        "Everyone is a US citizen or resident for the whole year.",
        "Each dependent marked as claimed meets the dependent tests (see us_tax.dependent_test).",
        "Interest and penalties for late payment or underpaid estimates are not included. State tax is not included.",
    ]
    if excess_loss:
        assumptions.append(
            f"Business losses are limited for the year: {excess_loss} is added back and becomes a net operating loss for later years."
        )
    if adj.get("ira_deduction") or adj.get("hsa_deduction"):
        assumptions.append("IRA and HSA deductions given are already within their limits.")
    return {"result": result, "steps": steps, "assumptions": assumptions}
