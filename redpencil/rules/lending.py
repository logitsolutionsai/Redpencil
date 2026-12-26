"""Loans, household finance, property and project finance."""

from decimal import Decimal

from redpencil.engine import check_equal, invalid, need
from redpencil.rules.fixed_income import _root, _sum

ZERO, ONE, HUNDRED = Decimal(0), Decimal(1), Decimal(100)


def _factor(rate, n):
    """Present value of 1 a period for n periods."""
    return (1 - (1 + rate) ** -n) / rate if rate else Decimal(n)


def _run_down(balance, rate, payment, extra=ZERO, limit=1200):
    """(payments made, interest paid) until a loan is gone."""
    n, interest = 0, ZERO
    while balance > Decimal("0.005"):
        due = balance * rate
        if payment + extra <= due:
            raise invalid("The payment does not even cover the interest, so the loan never ends.")
        interest += due
        balance = max(balance + due - payment - extra, ZERO)
        n += 1
        if n > limit:
            raise invalid("The loan runs for more than 100 years.")
    return n, interest


def time_value(
    find, periods=None, rate_percent=None, present_value=ZERO, payment=ZERO, future_value=ZERO, timing="end", growth_percent=ZERO
):
    """Money in is positive, money out negative, as in a spreadsheet."""
    due = lambda r: 1 + r if timing == "start" else ONE  # noqa: E731
    g = growth_percent / HUNDRED

    def pays(r, n):
        if r == g:
            return n / (1 + r) * due(r)
        return (1 - ((1 + g) / (1 + r)) ** n) / (r - g) * due(r)

    total = lambda r, n, pmt: present_value + pmt * pays(r, n) + future_value * (1 + r) ** -n  # noqa: E731
    if find != "periods" and periods is None:
        raise need("How many periods?", "periods")
    if find != "rate" and rate_percent is None:
        raise need("What is the rate for each period?", "rate_percent")
    r = None if rate_percent is None else rate_percent / HUNDRED
    steps = ["Present value + payments + future value, all in today's money, add up to zero"]
    if find == "present_value":
        x = -(payment * pays(r, periods) + future_value * (1 + r) ** -periods)
    elif find == "future_value":
        x = -(present_value + payment * pays(r, periods)) * (1 + r) ** periods
    elif find == "payment":
        x = -(present_value + future_value * (1 + r) ** -periods) / pays(r, periods)
        if g:
            steps.append(f"This is the first payment. Each later one is {growth_percent}% larger")
    elif find == "rate":
        x = _root(lambda q: total(q, periods, payment), Decimal("-0.9"), Decimal(10), "rate") * HUNDRED
    else:
        x = _root(lambda n: total(r, n, payment), ZERO, Decimal(12_000), "number of periods")
        steps.append(f"That is {int(x)} full periods" + ("" if x == int(x) else " and a smaller last payment"))
    steps.append(f"{find.replace('_', ' ').capitalize()} = {x}")
    return {
        "result": {find if find != "rate" else "rate_percent": x},
        "steps": steps,
        "assumptions": ["Money received is positive and money paid is negative."],
    }


def annual_percentage_rate(amount, rate_percent, months, finance_charges, payment=None):
    r = rate_percent / 1200
    pay = payment if payment is not None else amount / _factor(r, int(months))
    got = amount - finance_charges
    if got <= 0:
        raise invalid("The fees take the whole loan.")
    if pay * months <= got:
        raise invalid("The payments do not repay the money received.")
    apr = _root(lambda q: pay * _factor(q, int(months)) - got, ZERO, ONE, "monthly rate") * 1200
    return {
        "result": {
            "payment": pay,
            "amount_financed": got,
            "apr_percent": apr,
            "effective_yearly_rate_percent": ((1 + apr / 1200) ** 12 - 1) * HUNDRED,
            "total_finance_charge": pay * months - got,
            "total_of_payments": pay * months,
        },
        "steps": [
            f"Payment = {pay}",
            f"Money received = {amount} - {finance_charges} = {got}",
            f"The monthly rate at which the payments are worth {got}, times 12 = {apr}%",
        ],
        "assumptions": [
            "Equal monthly payments, a month after each other. Only fees that count as finance charges belong in finance_charges."
        ],
    }


def refinance(balance, rate_percent, months_left, new_rate_percent, new_months, costs, costs_added_to_loan=False, months_until_sale=None):
    old = balance / _factor(rate_percent / 1200, int(months_left))
    start = balance + (costs if costs_added_to_loan else ZERO)
    new = start / _factor(new_rate_percent / 1200, int(new_months))
    saving, stay = old - new, int(months_until_sale if months_until_sale is not None else max(months_left, new_months))

    def cost(principal, rate, pay, months, stay=stay):
        """Everything paid while the owner stays, with what is still owed at the end."""
        left, paid = principal, ZERO
        for _ in range(min(stay, int(months))):
            left = left * (1 + rate / 1200) - pay
            paid += pay
        return paid + max(left, ZERO)

    before, after = (
        cost(balance, rate_percent, old, months_left),
        cost(start, new_rate_percent, new, new_months) + (ZERO if costs_added_to_loan else costs),
    )
    out = {"old_payment": old, "new_payment": new, "monthly_saving": saving, "total_saving": before - after, "worth_it": before > after}
    steps = [f"Payment falls from {old} to {new}", f"Over {stay} months the old loan costs {before}, the new one {after} with its costs"]
    if costs_added_to_loan:  # nothing is paid up front, so compare what has been paid and is still owed
        longest = int(max(months_left, new_months))
        ahead = lambda m: cost(start, new_rate_percent, new, new_months, m) < cost(balance, rate_percent, old, months_left, m)  # noqa: E731
        even = next((m for m in range(1, longest + 1) if ahead(m)), None)
        if even:
            out["months_to_break_even"] = even
            steps.append(f"With the costs in the loan, the new one is ahead from month {even}")
    elif saving > 0:
        out["months_to_break_even"] = (costs / saving).to_integral_value(rounding="ROUND_CEILING")
        steps.append(f"The costs come back after {costs} / {saving} months")
    return {
        "result": out,
        "steps": steps,
        "assumptions": ["Interest on the difference and tax are not counted. A longer new loan can lower the payment and still cost more."],
    }


def early_payoff(balance, rate_percent, months_left=None, payment=None, extra_each_month=ZERO, lump_sum=ZERO):
    r = rate_percent / 1200
    if payment is None:
        if months_left is None:
            raise need("Give the monthly payment or the months left.", "payment")
        payment = balance / _factor(r, int(months_left))
    if lump_sum > balance:
        raise invalid("The lump sum is more than the loan.")
    n, interest = _run_down(balance, r, payment)
    m, less = _run_down(balance - lump_sum, r, payment, extra_each_month)
    return {
        "result": {
            "payment": payment,
            "months_before": n,
            "months_after": m,
            "months_saved": n - m,
            "interest_before": interest,
            "interest_after": less,
            "interest_saved": interest - less,
        },
        "steps": [f"Without extra money: {n} payments, interest {interest}", f"With it: {m} payments, interest {less}"],
        "assumptions": ["The lender takes extra money off the principal at once and charges no fee."],
    }


def affordability(
    monthly_income,
    rate_percent,
    months,
    monthly_debts=ZERO,
    housing_limit_percent=Decimal(28),
    debt_limit_percent=Decimal(36),
    tax_and_insurance=ZERO,
    down_payment=ZERO,
):
    by_housing = monthly_income * housing_limit_percent / HUNDRED - tax_and_insurance
    by_debt = monthly_income * debt_limit_percent / HUNDRED - monthly_debts - tax_and_insurance
    pay = max(min(by_housing, by_debt), ZERO)
    loan = pay * _factor(rate_percent / 1200, int(months))
    return {
        "result": {
            "highest_payment": pay,
            "highest_loan": loan,
            "highest_price": loan + down_payment,
            "limited_by": "housing costs" if by_housing <= by_debt else "all debts",
        },
        "steps": [
            f"By housing costs: {monthly_income} x {housing_limit_percent}% - {tax_and_insurance} = {by_housing}",
            f"By all debts: {monthly_income} x {debt_limit_percent}% - {monthly_debts} - {tax_and_insurance} = {by_debt}",
            f"A payment of {pay} carries a loan of {loan}",
        ],
        "assumptions": [
            f"Limits of {housing_limit_percent}% for housing and {debt_limit_percent}% for all debts, before tax. Lenders use their own."
        ],
    }


def debt_payoff(debts, monthly_budget):
    """Compares paying the dearest debt first with paying the smallest first."""
    least = _sum(d["minimum_payment"] for d in debts)
    if monthly_budget < least:
        raise invalid(f"The budget is below the minimum payments of {least}.")

    def run(order):
        left, interest, done, month = {i: d["balance"] for i, d in enumerate(debts)}, ZERO, [], 0
        while left:
            month += 1
            if month > 1200:
                raise invalid("At this budget the debts are not paid off within 100 years.")
            for i in left:
                add = left[i] * debts[i]["rate_percent"] / 1200
                left[i] += add
                interest += add
            money = monthly_budget
            for i in list(left):
                pay = min(debts[i]["minimum_payment"], left[i])
                left[i] -= pay
                money -= pay
            for i in sorted(left, key=order):
                pay = min(money, left[i])
                left[i] -= pay
                money -= pay
            for i in [i for i, v in left.items() if v <= Decimal("0.005")]:
                done.append({"name": debts[i]["name"], "month": month})
                del left[i]
        return {"months": month, "interest": interest, "order": done}

    dear = run(lambda i: (-debts[i]["rate_percent"], debts[i]["balance"]))
    small = run(lambda i: (debts[i]["balance"], -debts[i]["rate_percent"]))
    return {
        "result": {
            "highest_rate_first": dear,
            "smallest_balance_first": small,
            "interest_saved_by_highest_rate_first": small["interest"] - dear["interest"],
        },
        "steps": [
            f"Highest rate first: {dear['months']} months, interest {dear['interest']}",
            f"Smallest balance first: {small['months']} months, interest {small['interest']}",
        ],
        "assumptions": ["Minimum payments stay the same, and money freed by a paid debt goes to the next one."],
    }


def retirement(
    years_to_retirement,
    years_in_retirement,
    yearly_spending_today,
    return_before_percent,
    return_after_percent,
    inflation_percent=ZERO,
    saved_now=ZERO,
    other_income_today=ZERO,
    yearly_saving=None,
    saving_growth_percent=ZERO,
):
    inf, before, after, grow = (
        x / HUNDRED for x in (inflation_percent, return_before_percent, return_after_percent, saving_growth_percent)
    )
    n, m = int(years_to_retirement), int(years_in_retirement)
    first = max(yearly_spending_today - other_income_today, ZERO) * (1 + inf) ** n
    real = (1 + after) / (1 + inf) - 1
    pot = first * _factor(real, m) * (1 + real)
    grown = saved_now * (1 + before) ** n
    each = _sum((1 + grow) ** (k - 1) * (1 + before) ** (n - k) for k in range(1, n + 1))
    gap = max(pot - grown, ZERO)
    out = {
        "first_year_spending": first,
        "pot_needed": pot,
        "savings_will_grow_to": grown,
        "first_yearly_saving_needed": gap / each if n else gap,
    }
    steps = [
        f"Spending in the first year of retirement = {first}",
        f"Pot needed at retirement = {pot}",
        f"Present savings grow to {grown}",
        f"Saving needed in the first year = {gap} / {each}" if n else f"Short by {gap}",
    ]
    if yearly_saving is not None:
        have = grown + yearly_saving * each
        left, spend, years = have, first, 0
        while years < 100 and left >= spend > 0:
            left, spend, years = (left - spend) * (1 + after), spend * (1 + inf), years + 1
        out |= {"pot_with_this_saving": have, "surplus": have - pot, "money_lasts_years": years}
        steps.append(f"Saving {yearly_saving} a year gives {have}, enough for {years}{' or more' if years == 100 else ''} full years")
    return {
        "result": out,
        "steps": steps,
        "assumptions": [
            "Saving at the end of each year, spending at the start, and the same return every year. Real markets vary, so test lower returns too."
        ],
    }


# --- Property and projects -------------------------------------------------------------------------------------------


def rental_property(
    price,
    gross_rent,
    vacancy_percent=ZERO,
    other_income=ZERO,
    operating_costs=ZERO,
    loan=ZERO,
    rate_percent=ZERO,
    loan_months=None,
    buying_costs=ZERO,
    market_cap_rate_percent=None,
    required_cover=None,
):
    income = gross_rent * (1 - vacancy_percent / HUNDRED) + other_income
    noi = income - operating_costs
    out = {
        "effective_income": income,
        "net_operating_income": noi,
        "cap_rate_percent": noi / price * HUNDRED,
        "gross_rent_multiplier": price / gross_rent,
        "expense_ratio_percent": operating_costs / income * HUNDRED,
    }
    steps = [
        f"Effective income = {gross_rent} less {vacancy_percent}% vacancy + {other_income} = {income}",
        f"Net operating income = {income} - {operating_costs} = {noi}",
        f"Cap rate = {noi} / {price}",
    ]
    if loan or required_cover is not None:
        if loan_months is None:
            raise need("Over how many months is the loan repaid?", "loan_months")
        factor = _factor(rate_percent / 1200, int(loan_months)) / 12
    if loan:
        service, own = loan / factor, price + buying_costs - loan
        out |= {
            "debt_service": service,
            "debt_service_cover": noi / service,
            "loan_to_value_percent": loan / price * HUNDRED,
            "cash_flow_before_tax": noi - service,
            "break_even_occupancy_percent": (operating_costs + service - other_income) / gross_rent * HUNDRED,
        }
        steps.append(f"Debt service = {service} a year, covered {noi / service} times")
        if own > 0:
            out["cash_on_cash_percent"] = (noi - service) / own * HUNDRED
            steps.append(f"Cash on cash = {noi - service} / {own}")
    if required_cover is not None:
        out["highest_loan_by_cover"] = max(noi, ZERO) / required_cover * factor
    if market_cap_rate_percent is not None:
        out["value_by_income"] = noi / market_cap_rate_percent * HUNDRED
        steps.append(f"Value by income = {noi} / {market_cap_rate_percent}% = {out['value_by_income']}")
    return {
        "result": out,
        "steps": steps,
        "assumptions": ["Yearly figures. Loan payments, depreciation and income tax are not operating costs."],
    }


def project_debt(cash_flows_available, rate_percent, cover_required, tail_cash_flows=()):
    r, rows = rate_percent / HUNDRED, []
    size = _sum(c / cover_required / (1 + r) ** t for t, c in enumerate(cash_flows_available, 1))
    left = size
    for t, c in enumerate(cash_flows_available, 1):
        service, interest = c / cover_required, left * r
        rows.append(
            {
                "year": t,
                "debt_service": service,
                "interest": interest,
                "principal": service - interest,
                "balance": left + interest - service,
            }
        )
        left += interest - service
    life = _sum(c / (1 + r) ** t for t, c in enumerate([*cash_flows_available, *tail_cash_flows], 1))
    loan_life = size * cover_required
    grows = any(x["principal"] < 0 for x in rows)
    return {
        "result": {"debt": size, "schedule": rows, "loan_life_cover": loan_life / size, "project_life_cover": life / size},
        "steps": [
            f"Debt service each year = cash flow / {cover_required}",
            f"Debt = present value of the debt service at {rate_percent}% = {size}",
        ],
        "checks": [check_equal("The debt is repaid at the end", left, ZERO)],
        "assumptions": ["Repayments follow the cash flow (sculpted), paid at the end of each year."]
        + (["In some years the interest is above the debt service, so the balance grows. Lenders seldom allow this."] if grows else []),
    }


def lease_or_buy(
    price,
    lease_payments,
    borrowing_rate_percent,
    tax_rate_percent=ZERO,
    tax_depreciation=(),
    residual_value=ZERO,
    payments_in_advance=False,
    yearly_owner_costs=ZERO,
    tax_residual_gain=True,
):
    n, t = len(lease_payments), tax_rate_percent / HUNDRED
    if len(tax_depreciation) > n:
        raise invalid("There are more years of depreciation than of lease.")
    if _sum(tax_depreciation) > price:
        raise invalid("The tax depreciation is more than the price.")
    k = borrowing_rate_percent / HUNDRED * (1 - t)
    v = lambda x, year: x / (1 + k) ** year  # noqa: E731
    shift = 1 if payments_in_advance else 0
    lease = _sum(v(p, y - shift) - v(p * t, y) for y, p in enumerate(lease_payments, 1))
    shield = _sum(v(d * t, y) for y, d in enumerate(tax_depreciation, 1))
    gain = residual_value - (price - _sum(tax_depreciation))
    end = v(residual_value - (gain * t if tax_residual_gain else ZERO), n)
    upkeep = _sum(v(yearly_owner_costs * (1 - t), y) for y in range(1, n + 1))
    buy = price - shield - end + upkeep
    return {
        "result": {
            "cost_of_leasing": lease,
            "cost_of_buying": buy,
            "advantage_of_leasing": buy - lease,
            "cheaper": "lease" if lease < buy else "buy" if buy < lease else "equal",
            "discount_rate_percent": k * HUNDRED,
        },
        "steps": [
            f"Discount rate = {borrowing_rate_percent}% x (1 - {tax_rate_percent}%) = {k * HUNDRED}%",
            f"Leasing costs {lease} today, after tax",
            f"Buying costs {price} - {shield} tax saved on depreciation - {end} sale + {upkeep} upkeep = {buy}",
        ],
        "assumptions": [
            "Tax is saved at the end of each year, and the firm has profits to use it. The after-tax borrowing rate fits because a lease replaces a loan."
        ],
    }
