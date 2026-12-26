"""Employee benefits and share-based payment (CFAP-1)."""

from decimal import Decimal

from redpencil.engine import Stop, check_equal, dr, invalid, money, need, signed_line

ZERO, ONE, HUNDRED = Decimal(0), Decimal(1), Decimal(100)


def _sum(xs):
    return sum(xs, ZERO)


def _tidy(entries):
    return [e for e in entries if e["debit"] or e["credit"]]


# --- Employee benefits -----------------------------------------------------------------------------


def defined_benefit(
    framework,
    opening_obligation,
    opening_assets,
    closing_obligation,
    closing_assets,
    discount_rate_percent,
    current_service_cost,
    past_service_cost=ZERO,
    past_service_at_start=False,
    contributions=ZERO,
    benefits_paid=ZERO,
    settlement_paid=ZERO,
    obligation_settled=ZERO,
    asset_ceiling=None,
    opening_ceiling_effect=ZERO,
    expected_return_percent=None,
    opening_prior_service_cost=ZERO,
    prior_service_cost_amortised=ZERO,
    opening_unrecognised_loss=ZERO,
    average_remaining_service_years=None,
):
    r = discount_rate_percent / HUNDRED
    on_debt = (opening_obligation + (past_service_cost if past_service_at_start else ZERO)) * r
    settled = settlement_paid - obligation_settled
    expected_debt = opening_obligation + on_debt + current_service_cost + past_service_cost - benefits_paid - obligation_settled
    actuarial = closing_obligation - expected_debt
    actual_return = closing_assets - (opening_assets + contributions - benefits_paid - settlement_paid)
    steps = [
        f"Interest on the obligation = {on_debt}",
        f"Loss on the obligation = closing {closing_obligation} - expected {expected_debt} = {actuarial}",
        f"Actual return on plan assets = {actual_return}",
    ]
    deficit = closing_obligation - closing_assets
    if framework == "us_gaap":
        if asset_ceiling is not None or opening_ceiling_effect:
            raise Stop("not_permitted", "US GAAP has no asset ceiling. A plan surplus is shown in full (ASC 715-30-25).")
        if expected_return_percent is None:
            raise need("US GAAP uses the expected return on plan assets. What is it, in percent?", "expected_return_percent")
        expected = opening_assets * expected_return_percent / HUNDRED
        corridor = max(opening_obligation, opening_assets) / 10
        beyond = max(abs(opening_unrecognised_loss) - corridor, ZERO)
        if beyond and average_remaining_service_years is None:
            raise need(
                "The old loss is above the 10% corridor. Over how many years of service is it spread?", "average_remaining_service_years"
            )
        spread = beyond / average_remaining_service_years if beyond else ZERO
        spread = spread if opening_unrecognised_loss > 0 else -spread
        cost = current_service_cost + on_debt - expected + prior_service_cost_amortised + spread + settled
        new_loss = actuarial - (actual_return - expected)
        oci_loss = new_loss + past_service_cost - prior_service_cost_amortised - spread
        steps += [
            f"Expected return = {opening_assets} x {expected_return_percent}% = {expected}",
            f"Corridor = 10% of the larger of obligation and assets = {corridor}. Old loss above it {beyond}, spread: {spread}",
            f"Pension cost = {current_service_cost} + {on_debt} - {expected} + {prior_service_cost_amortised} + {spread} + settlement {settled} = {cost}",
        ]
        result = {
            "interest_cost": on_debt,
            "expected_return": expected,
            "loss_amortised": spread,
            "cost_in_profit": cost,
            "loss_in_oci": oci_loss,
            "net_liability": deficit,
            "closing_unrecognised_loss": opening_unrecognised_loss + new_loss - spread,
            "closing_prior_service_cost": opening_prior_service_cost + past_service_cost - prior_service_cost_amortised,
        }
        opening_net, notes = (
            opening_obligation - opening_assets,
            [
                "Service cost is an operating cost. The other parts are shown outside operating income (ASC 715-20-45-3A).",
                "Prior service cost first goes to OCI and is then spread over the service left.",
                "A settlement also moves part of the old loss from OCI to profit. That part is not worked out here.",
            ],
        )
        if not settlement_paid and not obligation_settled:
            notes.pop()
    else:
        on_assets = opening_assets * r
        on_ceiling = opening_ceiling_effect * r
        surplus = max(-deficit, ZERO)
        effect = max(surplus - asset_ceiling, ZERO) if asset_ceiling is not None else ZERO
        ceiling_loss = effect - opening_ceiling_effect - on_ceiling
        cost = current_service_cost + past_service_cost + settled + on_debt - on_assets + on_ceiling
        oci_loss = actuarial - (actual_return - on_assets) + ceiling_loss
        steps += [
            f"Net interest = {on_debt} - {on_assets} on plan assets + {on_ceiling} on the ceiling = {on_debt - on_assets + on_ceiling}",
            f"Profit or loss = service {current_service_cost} + past service {past_service_cost} + settlement {settled} + net interest = {cost}",
            f"OCI: loss on obligation {actuarial} - extra return {actual_return - on_assets} + change in ceiling {ceiling_loss} = {oci_loss}",
        ]
        result = {
            "net_interest": on_debt - on_assets + on_ceiling,
            "cost_in_profit": cost,
            "loss_in_oci": oci_loss,
            "loss_on_obligation": actuarial,
            "return_above_interest": actual_return - on_assets,
            "net_liability": deficit + effect,
            "ceiling_effect": effect,
        }
        opening_net, notes = opening_obligation - opening_assets + opening_ceiling_effect, ["Amounts in OCI never move to profit later."]
    paid = contributions
    return {
        "result": result,
        "steps": steps,
        "entries": _tidy(
            [
                signed_line("Pension cost (profit or loss)", cost),
                signed_line("Remeasurement (OCI)", oci_loss),
                signed_line("Cash (contributions)", -paid),
                signed_line("Net pension liability", -(cost + oci_loss - paid)),
            ]
        ),
        "assumptions": ["Contributions and benefits are paid at the end of the year.", *notes],
        "checks": [
            check_equal(
                "Opening + cost + OCI - contributions equals the closing net liability",
                money(opening_net + cost + oci_loss - paid),
                money(result["net_liability"]),
            )
        ],
    }


def projected_unit_credit(
    salary_now,
    salary_growth_percent,
    benefit_percent_of_final_salary,
    years_of_service,
    discount_rate_percent,
    chance_of_staying_percent=HUNDRED,
):
    n, g, r = int(years_of_service), salary_growth_percent / HUNDRED, discount_rate_percent / HUNDRED
    final = salary_now * (1 + g) ** (n - 1)
    unit = final * benefit_percent_of_final_salary / HUNDRED * chance_of_staying_percent / HUNDRED
    rows, opening = [], ZERO
    for y in range(1, n + 1):
        interest, service = opening * r, unit / (1 + r) ** (n - y)
        closing = opening + interest + service
        rows.append(
            {
                "year": y,
                "opening": money(opening),
                "interest": money(interest),
                "current_service_cost": money(service),
                "closing": money(closing),
            }
        )
        opening = closing
    return {
        "result": {"final_salary": final, "benefit_earned_per_year": unit, "benefit_at_end": unit * n, "schedule": rows},
        "steps": [
            f"Final salary = {salary_now} x (1 + {salary_growth_percent}%)^{n - 1} = {money(final)}",
            f"Benefit earned each year = {benefit_percent_of_final_salary}% of it"
            + (f" x {chance_of_staying_percent}% chance of staying" if chance_of_staying_percent != 100 else "")
            + f" = {money(unit)}",
            "Service cost of a year = that benefit discounted from the end of service",
        ],
        "assumptions": [
            "The benefit is a lump sum at the end of service. Salary rises once a year, first after year 1. No changes in estimates."
        ],
        "checks": [check_equal("The obligation ends at the full benefit", money(opening), money(unit * n))],
    }


def short_term_benefits(leave=None, bonus=None):
    if leave is None and bonus is None:
        raise need("Give the leave details, the bonus plan, or both.", "leave", "bonus")
    result, steps, cost = {}, [], ZERO
    if leave is not None:
        days = _sum(g["employees"] * g["extra_days_expected"] for g in leave["groups"])
        cost = days * leave["pay_per_day"]
        result |= {"leave_days": days, "leave_liability": cost}
        steps.append(f"Days expected to be used or paid because of the unused leave = {days} x {leave['pay_per_day']} = {cost}")
    if bonus is not None:
        rate, basis = bonus["percent"] / HUNDRED, bonus["basis"]
        t = bonus.get("tax_rate_percent", ZERO) / HUNDRED
        p = bonus["profit_before_bonus_and_tax"] - bonus.get("minimum_profit", ZERO)
        if "tax_rate_percent" not in bonus and basis in ("after_tax", "after_bonus_and_tax"):
            raise need("The bonus depends on profit after tax. What is the tax rate?", "tax_rate_percent")
        share = {
            "before_bonus": rate,
            "after_bonus": rate / (1 + rate),
            "after_tax": rate * (1 - t) / (1 - rate * t),
            "after_bonus_and_tax": rate * (1 - t) / (1 + rate * (1 - t)),
        }[basis]
        pay = max(money(p * share * bonus.get("expected_payout_percent", HUNDRED) / HUNDRED), ZERO)
        result["bonus"] = pay
        steps.append(f"Bonus on profit {basis.replace('_', ' ')} = {p} x {share} = {pay}")
        cost += pay
    return {
        "result": result | {"total_liability": cost},
        "steps": steps,
        "entries": _tidy([dr("Staff costs", cost), signed_line("Accrued staff benefits", -cost)]),
        "assumptions": [
            "Leave that can be carried forward is a liability as staff work. Leave that lapses is an expense only when taken.",
            "A bonus is recorded when there is a duty to pay, by contract or habit, and it can be estimated.",
        ],
    }


# --- Share-based payment ---------------------------------------------------------------------------


def _heads(y, start, gone):
    here = start - gone - y.get("expected_to_leave", ZERO)
    if here < 0:
        raise invalid("More employees leave than there are.")
    return here


def equity_settled(
    employees,
    instruments_each,
    fair_value,
    years,
    vesting_years=None,
    modification=None,
    cancellation=None,
    framework="ifrs",
    expect_forfeitures=True,
):
    """years: one entry per year with those who left and are still expected to leave."""
    if framework == "ifrs" and not expect_forfeitures:
        raise Stop(
            "not_permitted", "IFRS 2 needs an estimate of those who will leave. Recording leavers only when they leave is a US GAAP choice."
        )
    rows, gone, before, steps, extra_before, stopped = [], ZERO, ZERO, [], ZERO, False
    change_at = modification["at_end_of_year"] if modification else None
    for i, y in enumerate(years, 1):
        gone += y.get("left", ZERO)
        whole = y.get("total_vesting_years", vesting_years)
        if whole is None:
            raise need("How many years must staff stay?", "vesting_years")
        each = y.get("instruments_each", instruments_each)
        heads = _heads(y if expect_forfeitures else {}, employees, gone)
        part = min(Decimal(i) / whole, ONE)
        if y.get("conditions_met", True) is False:
            heads = ZERO  # a target other than the share price will be missed
        sofar = money(heads * each * fair_value * part)
        extra = ZERO
        if modification and i > change_at:
            left = whole + modification.get("extra_vesting_years", ZERO) - change_at
            extra = money(heads * each * modification["incremental_fair_value"] * min((Decimal(i) - change_at) / left, ONE))
        charge = sofar + extra - before - extra_before
        row = {"year": i, "expected_to_vest": heads * each, "cumulative": sofar + extra, "expense": charge}
        if cancellation and i == cancellation["at_end_of_year"]:
            full = money(_heads({}, employees, gone) * each * fair_value) + (
                extra and money(heads * each * modification["incremental_fair_value"])
            )
            speed = full - sofar - extra
            paid = _heads({}, employees, gone) * each * cancellation.get("paid_per_instrument", ZERO)
            over = max(paid - _heads({}, employees, gone) * each * cancellation.get("fair_value_now", ZERO), ZERO) if paid else ZERO
            if paid and "fair_value_now" not in cancellation:
                raise need("What is one instrument worth on the day of the cancellation?", "fair_value_now")
            row |= {"expense": charge + speed + over, "cumulative": full, "speeded_up": speed, "paid": paid, "paid_above_fair_value": over}
            steps.append(
                f"Year {i}: cancelled, so the rest of {speed} is an expense at once. Payment {paid}, of which {over} above fair value is an expense and the rest reduces equity"
            )
            stopped = True
        rows.append(row)
        steps.insert(
            len(rows) - 1,
            f"Year {i}: {heads} staff x {each} x {fair_value} x {part} = {sofar}"
            + (f", plus change in terms {extra}" if extra else "")
            + f". Expense {row['expense']}",
        )
        before, extra_before = sofar, extra
        if stopped:
            break
    last = rows[-1]
    return {
        "result": {"total_expense": _sum(r["expense"] for r in rows), "equity": last["cumulative"], "years": rows},
        "steps": steps,
        "entries": _tidy(
            [
                dr("Staff costs (last year shown)", last["expense"]),
                signed_line("Cash", -last.get("paid", ZERO)),
                signed_line("Equity: share-based payment", last.get("paid", ZERO) - last["expense"]),
            ]
        ),
        "assumptions": [
            "Fair value is that of the grant date and is never updated. It already includes conditions on the share price.",
            "If each part of a grant vests after a different time, run this once for each part.",
            "A change in terms counts only if it helps the staff.",
        ],
    }


def cash_settled(employees, rights_each, years, vesting_years):
    gone, used, before, rows, steps = ZERO, ZERO, ZERO, [], []
    for i, y in enumerate(years, 1):
        gone += y.get("left", ZERO)
        now = y.get("exercised_by", ZERO)
        if now and Decimal(i) < vesting_years:
            raise invalid(f"Year {i}: rights cannot be used before they vest.")
        used += now
        heads = _heads(y, employees, gone) - used
        if heads < 0:
            raise invalid("More employees used their rights than hold them.")
        part = min(Decimal(i) / vesting_years, ONE)
        paid = now * rights_each * y.get("paid_per_right", ZERO)
        if now and "paid_per_right" not in y:
            raise need(f"Year {i}: how much was paid for each right used?", "paid_per_right")
        owed = money(heads * rights_each * y["fair_value"] * part)
        rows.append({"year": i, "liability": owed, "paid": paid, "expense": owed - before + paid})
        steps.append(
            f"Year {i}: liability {heads} x {rights_each} x {y['fair_value']} x {part} = {owed}, expense {owed} - {before} + paid {paid} = {owed - before + paid}"
        )
        before = owed
    last = rows[-1]
    return {
        "result": {"total_expense": _sum(r["expense"] for r in rows), "liability": before, "years": rows},
        "steps": steps,
        "entries": _tidy(
            [
                signed_line("Staff costs (last year shown)", last["expense"]),
                signed_line("Cash", -last["paid"]),
                signed_line("Liability", last["paid"] - last["expense"]),
            ]
        ),
        "assumptions": [
            "The liability is measured again at fair value at each year end until it is paid.",
            "A US private company may choose intrinsic value (ASC 718-30-30-2).",
        ],
    }


def share_payment_with_choice(cash_shares, share_price_at_grant, share_alternative_fair_value, vesting_years, share_prices, chosen=None):
    debt = cash_shares * share_price_at_grant
    equity = share_alternative_fair_value - debt
    if equity < 0:
        raise invalid(
            "The share alternative is worth less than the cash one. Then the staff would never choose it: treat all as cash-settled."
        )
    rows, before = [], ZERO
    if len(share_prices) > vesting_years:
        raise invalid("Give one share price for each year until vesting.")
    for i, price in enumerate(share_prices, 1):
        owed = money(cash_shares * price * i / vesting_years)
        part = money(equity * i / vesting_years) - money(equity * (i - 1) / vesting_years)
        rows.append(
            {"year": i, "liability": owed, "expense_liability": owed - before, "expense_equity": part, "expense": owed - before + part}
        )
        before = owed
    result = {"debt_part_at_grant": debt, "equity_part": equity, "years": rows, "liability": before}
    steps = [
        f"Debt part = {cash_shares} x {share_price_at_grant} = {debt}",
        f"Equity part = {share_alternative_fair_value} - {debt} = {equity}",
    ]
    entries = []
    if chosen and len(share_prices) == vesting_years:
        entries = [dr("Liability", before), signed_line("Cash" if chosen == "cash" else "Share capital and premium", -before)]
        steps.append(
            f"At the end the staff choose {chosen}: the liability of {before} is "
            + ("paid" if chosen == "cash" else "moved to equity")
            + ". The equity part stays in equity."
        )
    return {
        "result": result,
        "steps": steps,
        "entries": entries,
        "assumptions": [
            "The staff choose between cash and shares (IFRS 2.34-40). If the company chooses, treat it as equity-settled unless it has a duty or habit to pay cash."
        ],
    }
