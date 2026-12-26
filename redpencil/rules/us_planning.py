"""US tax planning for companies and owners: deals, credits, limits, state tax, penalties and deadlines (CFAP-5)."""

import calendar
from datetime import timedelta
from decimal import Decimal

from redpencil.engine import Stop, check_equal, invalid, money, need
from redpencil.rules.us_business import _add_months
from redpencil.rules.us_company import next_business_day
from redpencil.rules.us_tax import (
    _day,
    by_status,
    floor0,
    qbi_amount,
    se_tax_amount,
    standard_deduction_amount,
    tax_with_gains,
    whole,
    year_figures,
)

D = Decimal
ZERO, HUNDRED, MILLION = D(0), D(100), D(1_000_000)
CORPORATE_RATE = D("0.21")


def _sum(xs):
    return sum(xs, ZERO)


# --- Which form of business ------------------------------------------------------------------------------------------


def _owner_tax(fig, status, ordinary, dividends=ZERO, qbi=ZERO, wages_paid=ZERO, service=False):
    """Income tax of the owner. ordinary is income before the standard deduction, without dividends."""
    before = floor0(ordinary + dividends - standard_deduction_amount(fig, status, 0, False, ZERO))
    business = [{"qbi": qbi, "w2_wages": wages_paid, "specified_service": service}] if qbi > 0 else []
    deduction = qbi_amount(business, before, dividends, ZERO, fig, status)[0] if business else ZERO
    taxable = floor0(before - deduction)
    tax = tax_with_gains(taxable, min(dividends, taxable), ZERO, ZERO, ZERO, fig, status)[0]
    extra = min(dividends, floor0(ordinary + dividends - by_status(fig["net_investment_threshold"], status))) * D("0.038")
    return tax + whole(extra)


def choice_of_form(tax_year, filing_status, profit, owner_salary, other_income=ZERO, dividend_percent=HUNDRED, specified_service=False):
    fig = year_figures(tax_year)
    over = by_status(fig["additional_medicare_threshold"], filing_status)

    def medicare_extra(earned):
        return whole(floor0(earned - over) * D("0.009"))

    base_tax = _owner_tax(fig, filing_status, other_income)
    se, half, earnings = se_tax_amount(profit, ZERO, fig)
    sole_income = _owner_tax(fig, filing_status, other_income + profit - half, qbi=profit - half, service=specified_service) - base_tax
    sole = {"income_tax": sole_income, "payroll_or_self_employment_tax": se + medicare_extra(earnings), "company_tax": ZERO}

    one_side = whole(min(owner_salary, fig["wage_base"]) * D("0.062")) + whole(owner_salary * D("0.0145"))
    payroll = 2 * one_side + medicare_extra(owner_salary)
    left = profit - owner_salary - one_side
    if left < 0:
        raise invalid("The profit does not cover the owner's salary and the employer's payroll tax.")
    s_income = _owner_tax(
        fig, filing_status, other_income + owner_salary + left, qbi=left, wages_paid=owner_salary, service=specified_service
    )
    s = {"income_tax": s_income - base_tax, "payroll_or_self_employment_tax": payroll, "company_tax": ZERO}

    company_tax = whole(left * CORPORATE_RATE)
    dividend = whole((left - company_tax) * dividend_percent / 100)
    c_income = _owner_tax(fig, filing_status, other_income + owner_salary, dividends=dividend) - base_tax
    c = {"income_tax": c_income, "payroll_or_self_employment_tax": payroll, "company_tax": company_tax}

    forms = {"sole_owner_or_partner": sole, "s_corporation": s, "c_corporation": c}
    for row in forms.values():
        row["total_tax"] = _sum(row.values())
        row["left_after_tax"] = profit - row["total_tax"]
    best = min(forms, key=lambda k: forms[k]["total_tax"])
    return {
        "result": {**forms, "kept_in_c_corporation": left - company_tax - dividend, "lowest_tax": best},
        "steps": [
            f"Sole owner: self-employment tax {se}, extra income tax {sole_income}",
            f"S corporation: salary {owner_salary}, payroll tax {payroll}, rest {left} taxed to the owner without payroll tax",
            f"C corporation: 21% of {left} = {company_tax}, then dividend {dividend} taxed again",
            f"Lowest total tax: {best}",
        ],
        "assumptions": [
            "The owner's salary must be reasonable for the work. other_income is not wages of the owner.",
            "Standard deduction, no children, no state tax, no unemployment tax. Later tax on profits kept in a C corporation is not counted.",
        ],
    }


# --- Limits on interest and losses -----------------------------------------------------------------------------------


def interest_limit(
    tax_year,
    income_before_interest,
    interest_expense,
    average_gross_receipts=None,
    small_business=None,
    interest_income=ZERO,
    depreciation=ZERO,
    carried_in=ZERO,
    floor_plan_interest=ZERO,
):
    line = year_figures(tax_year)["small_business_receipts"]
    total = interest_expense + carried_in + floor_plan_interest
    if average_gross_receipts is None and small_business is None:
        raise need(
            f"What were the average gross receipts of the three earlier years? The limit applies above {line}.",
            "average_gross_receipts",
            "small_business",
        )
    if small_business if average_gross_receipts is None else average_gross_receipts <= line:
        return {
            "result": {"limited": False, "deductible_interest": total, "carried_forward": ZERO},
            "steps": [f"Average receipts are not above {line}: the small business exception applies"],
            "assumptions": ["Not a tax shelter. Receipts of related companies are added."],
        }
    adjusted = floor0(income_before_interest + (depreciation if tax_year >= 2025 else ZERO))
    limit = interest_income + D("0.3") * adjusted + floor_plan_interest
    allowed = min(total, limit)
    return {
        "result": {
            "limited": allowed < total,
            "adjusted_taxable_income": adjusted,
            "limit": limit,
            "deductible_interest": allowed,
            "carried_forward": total - allowed,
        },
        "steps": [
            f"Adjusted taxable income = {income_before_interest}"
            + (f" + depreciation {depreciation}" if tax_year >= 2025 else " (depreciation is not added back for 2022 to 2024)")
            + f" = {adjusted}",
            f"Limit = interest income {interest_income} + 30% x {adjusted} + floor plan interest {floor_plan_interest} = {limit}",
            f"Deductible {allowed}, carried forward without time limit {total - allowed}",
        ],
        "assumptions": [
            "income_before_interest is taxable income without business interest, loss carryforwards and the 20% business deduction.",
            "From 2026 income from controlled foreign companies is not part of it.",
        ],
    }


def business_loss(
    tax_year, filing_status, business_income, business_deductions, other_taxable_income=ZERO, loss_carryforward=ZERO, before_2018=ZERO
):
    line = by_status(year_figures(tax_year)["excess_business_loss"], filing_status)
    excess = floor0(business_deductions - business_income - line)
    income = other_taxable_income + business_income - (business_deductions - excess)
    old = min(before_2018, floor0(income))
    new = min(loss_carryforward, D("0.8") * floor0(income - old))
    this_year = floor0(-income) + excess
    return {
        "result": {
            "excess_business_loss": excess,
            "income_before_loss_carryforward": income,
            "carryforward_used": old + new,
            "taxable_income": floor0(income) - old - new,
            "carried_to_next_year": loss_carryforward - new + before_2018 - old + this_year,
        },
        "steps": [
            f"Business loss over the limit: {business_deductions} - {business_income} - {line} = {excess}, treated as a loss carryforward",
            f"Income this year = {other_taxable_income} + {business_income} - {business_deductions - excess} = {income}",
            f"Carryforward used: before 2018 {old}, later losses up to 80% of the rest {new}",
        ],
        "assumptions": [
            "The basis, at-risk and passive loss limits were applied first. Wages are not business income here.",
            "other_taxable_income is after the standard or itemized deduction.",
        ],
    }


def loss_after_ownership_change(
    company_value,
    long_term_rate_percent,
    yearly_income,
    loss_carryforward=ZERO,
    before_2018=ZERO,
    ownership_increase_percent=HUNDRED,
    business_continued=True,
    first_year_days=None,
):
    if ownership_increase_percent <= 50:
        return {
            "result": {"limited": False},
            "steps": [
                f"Large owners gained {ownership_increase_percent} points in three years. Only more than 50 points is an ownership change"
            ],
        }
    yearly = money(company_value * long_term_rate_percent / 100) if business_continued else ZERO
    steps = [
        f"Yearly limit = company value {company_value} x long-term tax-exempt rate {long_term_rate_percent}% = {yearly}"
        if business_continued
        else "The old business was not continued for two years: the limit is nil"
    ]
    rows, spare = [], ZERO
    for i, income in enumerate(yearly_income):
        room = yearly * (first_year_days / D(365) if i == 0 and first_year_days is not None else 1) + spare
        old = min(before_2018, room, floor0(income))
        new = min(loss_carryforward, room - old, D("0.8") * floor0(income - old))
        used = money(old + new)
        before_2018, loss_carryforward, spare = before_2018 - old, loss_carryforward - new, room - old - new
        rows.append({"income": income, "limit": money(room), "loss_used": used, "taxable_income": floor0(income) - used})
        steps.append(f"Year {i + 1}: income {income}, room {money(room)}, loss used {used}")
    return {
        "result": {"limited": True, "yearly_limit": yearly, "years": rows, "losses_left": money(before_2018 + loss_carryforward)},
        "steps": steps,
        "assumptions": [
            "company_value is the value of all shares just before the change. Take the rate of that month from the IRS.",
            "No built-in gains or losses. Losses made after 2017 can use at most 80% of income, older ones expire after 20 years.",
        ],
    }


# --- Moving money and shares between a corporation and its owners ----------------------------------------------------


def corporate_distribution(
    current_profit,
    accumulated_profit,
    stock_basis,
    cash=ZERO,
    property_value=ZERO,
    property_basis=ZERO,
    property_debt=ZERO,
    owner_percent=HUNDRED,
):
    if property_debt and not property_value:
        raise need("Give the value of the property that carries the debt.", "property_value")
    value = max(property_value, property_debt)
    gain = floor0(value - property_basis) if property_value else ZERO
    tax = money(gain * CORPORATE_RATE)
    current = current_profit + gain - tax
    amount = cash + value - property_debt
    pool = current + floor0(accumulated_profit) if current >= 0 else floor0(accumulated_profit + current)
    dividend = min(amount, pool)
    charge = cash + (max(property_value, property_basis) if property_value else ZERO) - property_debt
    left = current + accumulated_profit - min(charge, pool)
    share = owner_percent / 100
    mine, mine_dividend = amount * share, dividend * share
    back = min(mine - mine_dividend, stock_basis)
    over = mine - mine_dividend - back
    return {
        "result": {
            "company_gain": gain,
            "company_tax_on_gain": tax,
            "distribution": amount,
            "dividend": mine_dividend,
            "return_of_basis": back,
            "capital_gain": over,
            "stock_basis_after": stock_basis - back,
            "basis_of_property_received": property_value * share,
            "profits_after": left,
        },
        "steps": [
            f"Company: gain on the property {gain}, tax {tax}. A loss would not be deductible",
            f"Profits available: this year {current}, earlier years {accumulated_profit}, so {pool}",
            f"Distribution {amount}: dividend {dividend}, the rest first lowers the share basis, then is a capital gain",
            f"This owner ({owner_percent}%): dividend {mine_dividend}, return of basis {back}, gain {over}",
        ],
        "assumptions": [
            "C corporation. Profits mean earnings and profits for tax, not book retained earnings.",
            "A loss of this year is counted in full against earlier profits.",
        ],
    }


def share_redemption(
    price,
    share_basis,
    owner_shares_before,
    total_shares_before,
    shares_sold_back,
    profits_available,
    sold_back_by_others=ZERO,
    partly_liquidating=False,
):
    """Shares of close family count as the owner's, so give owner_shares_before with them."""
    if shares_sold_back > owner_shares_before or owner_shares_before > total_shares_before:
        raise invalid("The owner cannot sell back more shares than owned, or own more than all.")
    before = owner_shares_before / total_shares_before * 100
    rest = total_shares_before - shares_sold_back - sold_back_by_others
    after = (owner_shares_before - shares_sold_back) / rest * 100 if rest > 0 else ZERO
    ended = owner_shares_before == shares_sold_back
    enough = after < 50 and after < before * D("0.8")
    sale = ended or enough or partly_liquidating
    steps = [f"Ownership {before}% before, {after}% after. 80% of the old share is {before * D('0.8')}%"]
    if sale:
        gain = price - share_basis
        steps.append(
            ("All shares given up" if ended else "Under 50% and under 80% of the old share" if enough else "Partial liquidation")
            + ": taxed as a sale"
        )
        result = {"treated_as": "sale", "gain": gain, "dividend": ZERO}
    else:
        dividend = min(price, floor0(profits_available))
        back = min(price - dividend, share_basis)
        steps.append("No test is met: taxed like a distribution. The unused basis moves to the shares that are left")
        result = {"treated_as": "distribution", "dividend": dividend, "return_of_basis": back, "gain": price - dividend - back}
    return {
        "result": {"percent_before": before, "percent_after": after, **result},
        "steps": steps,
        "assumptions": [
            "Shares of spouse, children, grandchildren, parents and of the owner's companies count as the owner's.",
            "A complete end can ignore family shares if the owner leaves the company for 10 years.",
            "A smaller fall can still count as a sale if it is a meaningful reduction. That needs judgement.",
        ],
    }


def company_formation(contributors, form="corporation"):
    total = _sum(
        c.get("property_value", ZERO) + c.get("cash", ZERO) - c.get("debt", ZERO) - c.get("cash_back", ZERO) + c.get("services", ZERO)
        for c in contributors
    )
    rows, steps, company_basis = [], [], ZERO
    worth = [c.get("property_value", ZERO) + c.get("cash", ZERO) - c.get("debt", ZERO) - c.get("cash_back", ZERO) for c in contributors]
    if any(w < 0 for w in worth) or total <= 0:
        raise invalid("Each contributor must put in at least as much as is taken over or paid back.")
    group = _sum(w + c.get("services", ZERO) for c, w in zip(contributors, worth, strict=True) if w > 0)
    controlled = group / total >= D("0.8")
    if form == "corporation":
        steps.append(f"Owners who gave property or cash hold {group / total * 100}% after: {'at least' if controlled else 'under'} 80%")
    all_debt = _sum(c.get("debt", ZERO) for c in contributors)
    for c, w in zip(contributors, worth, strict=True):
        services, back, debt, cash = (c.get(k, ZERO) for k in ("services", "cash_back", "debt", "cash"))
        value, basis = c.get("property_value", ZERO), c.get("property_basis", ZERO)
        percent = (w + services) / total * 100
        possible = value - basis
        if form == "corporation":
            if controlled:
                from_debt = floor0(debt - basis - cash)
                gain = from_debt + min(back, floor0(possible - from_debt))
            else:
                gain = possible
            own = basis + cash + gain - back - debt + services
            taken = basis + gain
            if controlled and taken > value:
                taken = value
                steps.append(f"{c['name']}: the property is worth less than its basis, so the company takes the value")
        else:
            own = basis + cash + services - back - debt + all_debt * percent / 100
            gain = floor0(-own)
            own, taken = floor0(own), basis
        company_basis += taken + cash + (services if form == "corporation" else ZERO)
        rows.append(
            {
                "name": c["name"],
                "percent": percent,
                "gain": gain,
                "income_from_services": services,
                "owner_basis": own,
                "company_basis_of_property": taken,
            }
        )
        steps.append(f"{c['name']}: {percent}%, gain {gain}, income from services {services}, basis of the owner's share {own}")
    return {
        "result": {"tax_free": form == "partnership" or controlled, "owners": rows},
        "steps": steps,
        "assumptions": [
            "Shares are given in proportion to what each owner put in. Debt was not taken on to avoid tax.",
            "Corporation: gain only on cash back or debt above basis, if the givers of property hold 80% (section 351).",
            "Partnership: no gain (section 721), unless debt relief is more than the basis. Partnership debt is shared by ownership.",
            "Services for shares are taxed as pay in both.",
        ],
    }


# --- Selling property ------------------------------------------------------------------------------------------------


def like_kind_exchange(
    basis_given,
    value_received,
    cash_received=ZERO,
    cash_paid=ZERO,
    debt_given_up=ZERO,
    debt_taken_on=ZERO,
    other_property_received=ZERO,
    selling_costs=ZERO,
    transfer_date=None,
    related_party=False,
):
    steps = []
    got = value_received + cash_received + other_property_received + debt_given_up
    gave = basis_given + cash_paid + debt_taken_on + selling_costs
    gain = got - gave
    boot = floor0(cash_received + other_property_received + floor0(debt_given_up - debt_taken_on - cash_paid) - selling_costs)
    taxed = min(gain, boot) if gain > 0 else ZERO
    deferred = gain - taxed
    new_basis = value_received - deferred
    steps += [
        f"Received: property {value_received}, cash {cash_received}, other {other_property_received}, debt given up {debt_given_up} = {got}",
        f"Given: basis {basis_given}, cash {cash_paid}, debt taken on {debt_taken_on}, costs {selling_costs} = {gave}",
        f"Gain {gain}. Not like-kind received {boot}. Taxed now {taxed}, deferred {deferred}",
        f"Basis of the new property = value {value_received} - deferred {deferred} = {new_basis}",
    ]
    result = {"gain": gain, "taxed_now": taxed, "deferred": deferred, "basis_of_new_property": new_basis}
    if transfer_date:
        start = _day(transfer_date, "transfer_date")
        result |= {"identify_by": (start + timedelta(45)).isoformat(), "receive_by": (start + timedelta(180)).isoformat()}
        steps.append("Name the new property within 45 days and receive it within 180 days, or by the due date of the return if earlier")
    return {
        "result": result,
        "steps": steps,
        "assumptions": [
            "Both are real property in the United States held for business or investment. Other property does not qualify since 2018.",
            "A loss is never recognised. The holding period carries over. Depreciation recapture is taxed first out of the taxed gain.",
        ]
        + (["Related party: both must keep the property for two years, or the gain is taxed."] if related_party else []),
        "checks": [
            check_equal(
                "New basis = old basis + given - received + taxed gain",
                new_basis,
                gave + taxed - cash_received - other_property_received - debt_given_up,
            )
        ],
    }


def instalment_sale(selling_price, basis, payments, selling_costs=ZERO, buyer_takes_debt=ZERO, depreciation_recapture=ZERO):
    cost = basis + selling_costs + depreciation_recapture
    profit = selling_price - cost
    if selling_price - basis - selling_costs <= 0:
        raise Stop("not_permitted", "A loss cannot be spread. It is counted in the year of sale.")
    profit = floor0(profit)
    extra = floor0(buyer_takes_debt - cost)
    contract = selling_price - buyer_takes_debt + extra
    share = profit / contract
    rows, paid, counted, shown = [], ZERO, ZERO, ZERO
    first = min(p["year"] for p in payments)
    for p in sorted(payments, key=lambda p: p["year"]):
        received = p["principal"] + (extra if p["year"] == first else ZERO)
        counted += received
        gain = money(counted * share) - shown  # on the running total, so that the years add up
        shown += gain
        recapture = min(depreciation_recapture, selling_price - basis - selling_costs) if p["year"] == first else ZERO
        rows.append({"year": p["year"], "counted_payment": received, "instalment_gain": gain, "recapture_income": recapture})
        paid += p["principal"]
    if len({p["year"] for p in payments}) < len(payments):
        raise invalid("Add up the payments of one year in one row.")
    still = selling_price - buyer_takes_debt - paid
    if still < 0:
        raise invalid("The payments are more than the price less the debt taken over.")
    return {
        "result": {
            "gross_profit": profit,
            "contract_price": contract,
            "gross_profit_percent": share * 100,
            "years": rows,
            "still_to_come": still,
        },
        "steps": [
            f"Gross profit = {selling_price} - (basis {basis} + costs {selling_costs} + recapture {depreciation_recapture}) = {profit}",
            f"Contract price = {selling_price} - debt taken over {buyer_takes_debt} + debt above basis {extra} = {contract}",
            f"Gross profit percentage = {share * 100}%",
        ],
        "assumptions": [
            "principal is without interest. Interest is ordinary income.",
            "Not for goods held for sale or listed shares. Depreciation recapture is income in the year of sale.",
            "Sales above $150,000 with more than $5 million outstanding at year end carry an interest charge.",
        ],
    }


def small_business_stock(acquired_date, sale_date, gain, basis, gain_excluded_before=ZERO, qualifies=True):
    got, sold = _day(acquired_date, "acquired_date"), _day(sale_date, "sale_date")
    if sold <= got:
        raise invalid("The sale must come after the purchase.")
    new = acquired_date > "2025-07-04"
    if new:
        percent = next((D(p) for y, p in ((5, 100), (4, 75), (3, 50)) if sold >= _add_months(got, 12 * y)), ZERO)
        most = D(15_000_000)
    else:
        long = sold > _add_months(got, 60)
        percent = D(100 if acquired_date > "2010-09-27" else 75 if acquired_date > "2009-02-17" else 50) if long else ZERO
        most = D(10_000_000)
    if not qualifies:
        percent = ZERO
    if new and sold.year > 2026 and gain > most and percent and basis * 10 < gain:
        raise Stop("not_covered", "From 2027 the 15 million limit rises with inflation. The new figure is not stored.")
    cap = max(most - gain_excluded_before, basis * 10)
    counted = min(gain, cap) if percent else ZERO
    excluded = counted * percent / 100
    return {
        "result": {
            "percent_excluded": percent,
            "limit": cap,
            "gain_excluded": excluded,
            "taxable_at_28_percent_rate": counted - excluded,
            "taxable_as_normal_long_term_gain": gain - counted,
        },
        "steps": [
            f"Held from {acquired_date} to {sale_date}, {'new' if new else 'old'} rules: {percent}% excluded",
            f"Limit = larger of {most} less earlier {gain_excluded_before}, and 10 x basis {basis} = {cap}",
            f"Excluded {counted} x {percent}% = {excluded}",
        ],
        "assumptions": [
            "qualifies: bought new from a US C corporation with gross assets up to $75 million ($50 million for shares issued by 4 July 2025), "
            "at least 80% used in an active business that is not professional services, finance, farming, mining, hotels or restaurants.",
        ],
    }


# --- Penalty taxes, credits and instalments of a corporation ---------------------------------------------------------


def undistributed_profits_tax(
    kind,
    taxable_income,
    income_tax,
    dividends_paid=ZERO,
    dividends_received_deduction=ZERO,
    loss_deduction=ZERO,
    disallowed_charity=ZERO,
    net_long_term_gain=ZERO,
    opening_accumulated_profit=ZERO,
    reasonable_needs=ZERO,
    service_company=False,
    passive_income_percent=None,
    top_five_owners_percent=None,
):
    gain_after_tax = net_long_term_gain - net_long_term_gain * CORPORATE_RATE
    base = taxable_income + dividends_received_deduction + loss_deduction - income_tax - disallowed_charity - gain_after_tax
    steps = [
        f"Adjusted income = {taxable_income} + {dividends_received_deduction} + {loss_deduction} - tax {income_tax} - {disallowed_charity} "
        f"- long-term gain after tax {gain_after_tax} = {base}"
    ]
    credit = ZERO
    if kind == "personal_holding":
        if None in (passive_income_percent, top_five_owners_percent):
            raise need(
                "Give the share of passive income and of the five largest owners.", "passive_income_percent", "top_five_owners_percent"
            )
        if passive_income_percent < 60 or top_five_owners_percent <= 50:
            return {
                "result": {"subject": False, "tax": ZERO},
                "steps": [
                    f"Passive income {passive_income_percent}% (line 60%), five owners {top_five_owners_percent}% (line above 50%): not both met"
                ],
            }
    else:
        least = D(150_000) if service_company else D(250_000)
        profit = base + gain_after_tax
        needed = floor0(min(floor0(reasonable_needs - opening_accumulated_profit), profit - dividends_paid) - gain_after_tax)
        credit = max(needed, floor0(least - opening_accumulated_profit))
        steps.append(
            f"Credit = larger of needs {reasonable_needs} and {least}, less profits already kept {opening_accumulated_profit} = {credit}"
        )
    left = floor0(base - dividends_paid - credit)
    tax = money(left * D("0.2"))
    steps.append(f"Tax = 20% x ({base} - dividends {dividends_paid} - credit {credit}) = {tax}")
    return {
        "result": {"subject": tax > 0, "adjusted_income": base, "credit": credit, "taxed_amount": left, "tax": tax},
        "steps": steps,
        "assumptions": [
            "Dividends paid within 3½ months after the year end count, for a personal holding company only if chosen and limited.",
            "The IRS must find that profits were kept to avoid tax on dividends. The personal holding company tax needs no such intent.",
        ],
    }


def research_credit(
    tax_year,
    wages=ZERO,
    supplies=ZERO,
    contractors=ZERO,
    earlier_three_years=(),
    method="simplified",
    fixed_percent=None,
    average_receipts_four_years=None,
    reduced_credit=False,
    first_receipts_years=None,
    gross_receipts=None,
):
    if tax_year < 2016:
        raise Stop("not_covered", "Rules before 2016 are not stored.")
    spent = wages + supplies + contractors * D("0.65")
    steps = [f"Qualified costs = {wages} + {supplies} + 65% x contractors {contractors} = {spent}"]
    if method == "simplified":
        if len(earlier_three_years) != 3:
            raise need(
                "The simplified method needs the qualified costs of the three earlier years. Use 0 for a year without any.",
                "earlier_three_years",
            )
        if min(earlier_three_years) == 0:
            credit = spent * D("0.06")
            steps.append(f"One of the three earlier years had none: credit = 6% x {spent} = {credit}")
        else:
            half = _sum(earlier_three_years) / 6
            credit = floor0(spent - half) * D("0.14")
            steps.append(f"Credit = 14% x ({spent} - half of the three-year average {half}) = {credit}")
    else:
        if None in (fixed_percent, average_receipts_four_years):
            raise need(
                "The regular method needs the fixed-base percent and average receipts of four years.",
                "fixed_percent",
                "average_receipts_four_years",
            )
        floor = max(min(fixed_percent, D(16)) / 100 * average_receipts_four_years, spent / 2)
        credit = (spent - floor) * D("0.2") if spent > floor else ZERO
        steps.append(f"Credit = 20% x ({spent} - base {floor}, at least half of the costs) = {credit}")
    if reduced_credit:
        credit *= D("0.79")
        steps.append(f"Reduced credit chosen: x 79% = {credit}. The deduction for research costs stays whole")
    credit = money(credit)
    result = {"qualified_costs": spent, "credit": credit, "deduction_lowered_by": ZERO if reduced_credit else credit}
    if gross_receipts is not None:
        small = gross_receipts < 5 * MILLION and first_receipts_years is not None and first_receipts_years <= 5
        result["can_offset_payroll_tax"] = min(credit, D(500_000)) if small else ZERO
        steps.append(
            "Under 5 million receipts and at most 5 years with receipts: up to 500,000 can offset payroll tax"
            if small
            else "Not a start-up for the payroll offset"
        )
    return {
        "result": result,
        "steps": steps,
        "assumptions": [
            "Work is done in the United States, is technical, faces real uncertainty and tests alternatives.",
            "US research costs can be deducted at once again from 2025. Foreign research is spread over 15 years.",
        ],
    }


def business_credit_limit(regular_tax, credits, tentative_minimum_tax=ZERO, minimum_tax=ZERO, other_credits=ZERO):
    net_regular = floor0(regular_tax - other_credits)
    net_income = floor0(regular_tax + minimum_tax - other_credits)
    quarter = floor0(net_regular - 25_000) / 4
    limit = floor0(net_income - max(tentative_minimum_tax, quarter))
    used = min(credits, limit)
    return {
        "result": {"limit": limit, "credit_used": used, "unused": credits - used, "tax_after_credit": net_income - used},
        "steps": [
            f"Net income tax = {regular_tax} + {minimum_tax} - {other_credits} = {net_income}",
            f"25% of ({net_regular} - 25,000) = {quarter}, tentative minimum tax {tentative_minimum_tax}: the larger one must stay",
            f"Limit {limit}, used {used}. Unused {credits - used} goes back 1 year, then forward 20 years, oldest first",
        ],
        "assumptions": ["Some credits of small companies can also lower the minimum tax. That is not counted."],
    }


def corporate_instalments(expected_tax, prior_year_tax, large_corporation=False, year_start=None):
    if expected_tax < 500:
        return {"result": {"required": False, "instalments": []}, "steps": [f"Expected tax {expected_tax} is under 500: none needed"]}
    safe = prior_year_tax if prior_year_tax > 0 else expected_tax
    low = min(expected_tax, safe)
    if large_corporation:
        rows = [low / 4, expected_tax / 2 - low / 4, expected_tax / 4, expected_tax / 4]
        steps = [f"Large corporation: last year's tax {prior_year_tax} may be used only for the first instalment, the second catches up"]
    else:
        rows = [low / 4] * 4
        steps = [f"Smaller of this year's tax {expected_tax} and last year's tax {prior_year_tax}: {low}, in four equal parts"]
    out = [{"amount": money(x)} for x in rows]
    if year_start:
        start = _day(year_start, "year_start")
        for row, month in zip(out, (3, 5, 8, 11), strict=True):
            row["due"] = next_business_day(_add_months(start.replace(day=1), month) + timedelta(14)).isoformat()
        steps.append("Due on the 15th of months 4, 6, 9 and 12, or the next business day")
    return {
        "result": {"required": True, "instalments": out},
        "steps": steps,
        "assumptions": [
            "Large: taxable income of $1 million or more in any of the last three years. Last year had 12 months.",
            "If last year had no tax, it cannot be used as a safe amount.",
        ],
    }


def buyback_tax(shares_bought_back, shares_issued=ZERO, listed=True):
    if not listed or shares_bought_back <= MILLION:
        why = "Only listed companies pay" if not listed else f"Buybacks of {shares_bought_back} are not above 1,000,000"
        return {"result": {"subject": False, "tax": ZERO}, "steps": [f"{why}: no tax"]}
    base = floor0(shares_bought_back - shares_issued)
    return {
        "result": {"subject": base > 0, "taxed_amount": base, "tax": money(base / 100)},
        "steps": [f"1% x (bought back {shares_bought_back} - issued {shares_issued}) = {money(base / 100)}"],
        "assumptions": [
            "Values at market price in the tax year. Shares issued to staff count. Buybacks that are taxed as dividends, or go to a pension plan, are left out.",
            "Paid with Form 720 for the first full quarter after the year end. It is not deductible.",
        ],
    }


# --- Deadlines, penalties and interest -------------------------------------------------------------------------------


def limitation_dates(due_date, filed_date=None, paid_date=None, income_left_out_percent=ZERO, fraud=False, assessed_date=None):
    due = _day(due_date, "due_date")
    steps, result = [], {}
    if filed_date is None or fraud:
        result["assessment_until"] = "no limit"
        steps.append("Fraud, or no return filed: the IRS can assess tax at any time")
    else:
        start = max(due, _day(filed_date, "filed_date"))
        years = 6 if income_left_out_percent > 25 else 3
        result["assessment_until"] = _add_months(start, 12 * years).isoformat()
        steps.append(f"{years} years from {start} (an early return counts as filed on the due date)")
    if filed_date:
        early = max(due, _day(filed_date, "filed_date"))
        claim = _add_months(early, 36)
        if paid_date:
            claim = max(claim, _add_months(_day(paid_date, "paid_date"), 24))
        result["refund_claim_until"] = claim.isoformat()
        steps.append("Refund claim: 3 years from filing or 2 years from payment, whichever is later")
    elif paid_date:
        result["refund_claim_until"] = _add_months(max(due, _day(paid_date, "paid_date")), 24).isoformat()
        steps.append("No return: refund claim within 2 years from payment")
    if assessed_date:
        result["collection_until"] = _add_months(_day(assessed_date, "assessed_date"), 120).isoformat()
        steps.append("Collection: 10 years from assessment")
    return {
        "result": result,
        "steps": steps,
        "assumptions": [
            "Dates move if the taxpayer agrees (Form 872), or during a Tax Court case, bankruptcy or an offer in compromise.",
            "A refund claim within 3 years of filing gets back only tax paid in those 3 years plus any extension.",
            "Missing foreign forms, such as Form 5471, keep the assessment period open.",
        ],
    }


def accuracy_penalty(
    correct_tax, tax_on_return, taxpayer="individual", careless=False, well_supported_part=ZERO, fraud_part=ZERO, gross_misvaluation_part=ZERO,
    claimed_business_deduction=False, reasonable_cause=False,
):  # fmt: skip
    short = correct_tax - tax_on_return
    if short <= 0:
        return {"result": {"underpaid": ZERO, "penalty": ZERO}, "steps": ["No tax was underpaid"]}
    if fraud_part + gross_misvaluation_part + well_supported_part > short:
        raise invalid("The parts are more than the underpaid tax.")
    if taxpayer == "corporation":
        line = min(max(correct_tax / 10, D(10_000)), 10 * MILLION)
    else:
        line = max(correct_tax * (D("0.05") if claimed_business_deduction else D("0.1")), D(5000))
    understated = short - well_supported_part
    large = understated > line
    normal = understated - fraud_part - gross_misvaluation_part if (large or careless) and not reasonable_cause else ZERO
    parts = {
        "at_20": normal * D("0.2"),
        "at_40": ZERO if reasonable_cause else gross_misvaluation_part * D("0.4"),
        "at_75": fraud_part * D("0.75"),
    }
    return {
        "result": {
            "underpaid": short,
            "substantial_line": line,
            "substantial": large,
            **{k: money(v) for k, v in parts.items()},
            "penalty": money(_sum(parts.values())),
        },
        "steps": [
            f"Underpaid = {correct_tax} - {tax_on_return} = {short}, without well supported or disclosed positions {understated}",
            f"Substantial if above {line}: {'yes' if large else 'no'}. Careless: {'yes' if careless else 'no'}",
            f"20% x {normal} + 40% x {gross_misvaluation_part} + 75% x fraud {fraud_part}",
        ],
        "assumptions": [
            "Interest runs on the penalty too. A fraud penalty needs clear and convincing proof by the IRS.",
            "well_supported_part: substantial authority, or a reasonable basis that was disclosed (Form 8275).",
        ],
    }


# Federal short-term rate plus 3 points: IRS quarterly interest rates page.
UNDERPAYMENT_RATES = {
    2024: (8, 8, 8, 8),
    2025: (7, 7, 7, 7),
    2026: (7, 6, 7, 7),
    2027: (8,),
}


def tax_interest(amount, from_date, to_date, kind="owed", payer="individual"):
    start, end = _day(from_date, "from_date"), _day(to_date, "to_date")
    if end < start:
        raise invalid("to_date is before from_date.")
    shift = {("owed", "large_corporation"): D(2), ("refund", "corporation"): D(-1), ("refund", "large_corporation"): D(-1)}.get(
        (kind, payer), ZERO
    )
    tiers = [(amount, shift)]
    if kind == "refund" and payer != "individual" and amount > 10_000:
        tiers = [(D(10_000), D(-1)), (amount - 10_000, D("-2.5"))]
    totals, steps = [t[0] for t in tiers], []
    day = start + timedelta(1)
    while day <= end:
        quarter = (day.month - 1) // 3
        rates = UNDERPAYMENT_RATES.get(day.year, ())
        if quarter >= len(rates):
            raise Stop(
                "not_covered",
                f"The IRS interest rate for quarter {quarter + 1} of {day.year} is not stored. Stored: 2024 to the first quarter of 2027.",
            )
        last = _add_months(day.replace(day=1), 2 - (day.month - 1) % 3)
        last = min(last.replace(day=calendar.monthrange(last.year, last.month)[1]), end)
        days = (last - day).days + 1
        year_days = 366 if calendar.isleap(day.year) else 365
        for i, (_, change) in enumerate(tiers):
            totals[i] *= (1 + (rates[quarter] + change) / 100 / year_days) ** days
        steps.append(f"{day} to {last}: {days} days at {', '.join(str(rates[quarter] + c) for _, c in tiers)}%")
        day = last + timedelta(1)
    interest = money(_sum(totals) - amount)
    return {
        "result": {"days": (end - start).days, "interest": interest, "total": amount + interest},
        "steps": [*steps, "Interest is added every day"],
        "assumptions": [
            "from_date is the original due date of the return. An extension to file does not stop interest.",
            "No interest on a refund paid within 45 days after the later of due date and filing.",
            "large_corporation: a C corporation that owes more than $100,000, from 30 days after the first IRS letter.",
        ],
    }


# --- State taxes -----------------------------------------------------------------------------------------------------


def state_apportionment(business_income, everywhere, states):
    steps, rows, shares = [], [], ZERO
    for s in states:
        weights = {"sales_only": (1, 0, 0), "three_factors": (1, 1, 1), "double_sales": (2, 1, 1)}[s.get("formula", "sales_only")]
        top = weight = ZERO
        for name, w in zip(("sales", "property", "payroll"), weights, strict=True):
            total = everywhere.get(name, ZERO)
            if not w or not total:
                continue
            mine = s.get(name, ZERO) + (s.get("thrown_back_sales", ZERO) if name == "sales" else ZERO)
            if mine > total:
                raise invalid(f"{s['name']}: {name} are more than the total everywhere.")
            top += mine / total * w
            weight += w
        if not weight:
            raise need("Give the totals everywhere for the factors of the formula.", "everywhere")
        share = top / weight
        income = money(business_income * share) + s.get("allocated_income", ZERO)
        tax = money(floor0(income) * s["rate_percent"] / 100)
        shares += share
        rows.append({"name": s["name"], "share_percent": share * 100, "income": income, "tax": tax})
        steps.append(f"{s['name']}: share {share * 100}% of {business_income} = income {income}, x {s['rate_percent']}% = {tax}")
    return {
        "result": {"states": rows, "total_tax": _sum(r["tax"] for r in rows), "share_taxed_percent": shares * 100},
        "steps": steps,
        "assumptions": [
            "Property is at original cost, rented property at 8 times the yearly rent. Goods are sold where they are delivered, "
            "services mostly where the customer gets the benefit.",
            "Thrown-back sales go to a state where the company is not taxable, and count in the state of shipping if its law says so.",
            "allocated_income is non-business income, such as rent of land in that state.",
        ],
    }


# Remote seller lines at the end of 2026. (sales, number of sales, both needed). Other states with a sales tax: 100,000 of sales only.
NEXUS = {
    **{s: (100_000, 200, False) for s in "AR GA HI MD MI MN NE NV NJ OH RI VT VA WV DC PR".split()},
    "CT": (100_000, 200, True),
    "NY": (500_000, 101, True),
    "CA": (500_000, None, False),
    "TX": (500_000, None, False),
    "AL": (250_000, None, False),
    "MS": (250_000, None, False),
}
STATES = set("AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC PR".split())  # fmt: skip
NO_SALES_TAX = {"DE", "MT", "NH", "OR"}


def sales_tax_nexus(states):
    rows, steps = [], []
    for s in states:
        code = s["state"].upper()
        if code not in STATES:
            raise invalid(f"{code} is not a US state code.")
        sales, count = s.get("sales", ZERO), s.get("number_of_sales", ZERO)
        line, number, both = NEXUS.get(code, (100_000, None, False))
        reached = [sales >= line, number is not None and count >= number]
        if code in NO_SALES_TAX:
            must, why = False, "the state has no sales tax"
        elif s.get("physical_presence", False):
            must, why = True, "staff, stock or property in the state"
        elif all(reached) if both else any(reached):
            must, why = True, f"line of {line}" + (f"{' and' if both else ' or'} {number} sales" if number else "") + " reached"
        else:
            must, why = False, f"below {line}" + (f"{' or' if both else ' and'} {number} sales" if number else "")
        rows.append({"state": code, "must_register": must, "reason": why})
        steps.append(f"{code}: sales {sales}, {count} sales: {why}")
    return {
        "result": {"states": rows, "register_in": [r["state"] for r in rows if r["must_register"]]},
        "steps": steps,
        "assumptions": [
            "Lines for remote sellers at the end of 2026, from tax service tables. Check the state's own page before acting.",
            "States differ on the period (this or last year, or 12 months) and on whether exempt and marketplace sales count.",
            "Alaska has no state tax, but many of its cities use the same 100,000 line together.",
        ],
    }


# --- Federal excise taxes --------------------------------------------------------------------------------------------

EXCISE = {  # type: (rate, unit)
    "gasoline": ("0.184", "gallon"),
    "diesel": ("0.244", "gallon"),
    "kerosene": ("0.244", "gallon"),
    "aviation_gasoline": ("0.194", "gallon"),
    "jet_fuel_private": ("0.219", "gallon"),
    "jet_fuel_airline": ("0.044", "gallon"),
    "air_cargo": ("6.25", "percent"),
    "local_telephone": ("3", "percent"),
    "heavy_truck": ("12", "percent"),
    "indoor_tanning": ("10", "percent"),
    "fishing_equipment": ("10", "percent"),
    "bows": ("11", "percent"),
    "pistols": ("10", "percent"),
    "other_firearms_and_ammunition": ("11", "percent"),
    "cash_remittance_abroad": ("1", "percent"),
    "foreign_insurance_property": ("4", "percent"),
    "foreign_insurance_life_or_reinsurance": ("1", "percent"),
    "ship_passenger": ("3", "passenger"),
    "cigarette_pack": ("1.0066", "pack of 20"),
    "beer_barrel": ("18", "barrel"),
    "still_wine": ("1.07", "gallon"),
    "distilled_spirits": ("13.5", "proof gallon"),
}


def federal_excise(tax_year, items):
    fig = year_figures(tax_year)["air_tax"]
    rows, steps = [], []
    for i in items:
        kind, amount = i["type"], i["amount"]
        if kind == "domestic_flight":
            legs = i.get("segments")
            if legs is None:
                raise need("Give the number of flight segments, for all passengers together.", "items")
            tax = amount * D("0.075") + legs * fig["segment"]
            how = f"7.5% x {amount} + {legs} segments x {fig['segment']}"
        elif kind == "international_flight":
            tax, how = amount * fig["international"], f"{amount} arrivals and departures x {fig['international']}"
        else:
            if kind == "cash_remittance_abroad" and tax_year < 2026:
                raise Stop("not_in_force", "The 1% tax on cash remittances started on 1 January 2026.")
            rate, unit = EXCISE[kind]
            tax = amount * D(rate) / (100 if unit == "percent" else 1)
            how = f"{amount} x {rate}{'%' if unit == 'percent' else ' per ' + unit}"
        rows.append({"type": kind, "tax": money(tax)})
        steps.append(f"{kind}: {how} = {money(tax)}")
    return {
        "result": {"items": rows, "total": _sum(r["tax"] for r in rows)},
        "steps": steps,
        "assumptions": [
            "Full federal rates. Small breweries, wineries and distilleries pay less, and states add their own excise.",
            "Fuel for export, farms, off-road and state use is exempt or refunded. Most of these taxes go on Form 720 each quarter.",
        ],
    }
