"""Group audits, data tests, independence limits, US single audits, forensic work and pro forma figures (CFAP-6)."""

import math
from collections import Counter
from decimal import ROUND_CEILING, Decimal

from redpencil.engine import check_equal, invalid, money, need
from redpencil.rules.audit import _day, _gamma_at_most, _solve

ZERO, ONE, HUNDRED, MILLION = Decimal(0), Decimal(1), Decimal(100), Decimal(1_000_000)


def _sum(xs):
    return sum(xs, ZERO)


def _dec(x):
    return Decimal(repr(x))


# --- Statistics ------------------------------------------------------------------------------------------------------


def _beta_at_most(a, b, x):
    """Regularised incomplete beta function, by continued fraction."""
    if x <= 0 or x >= 1:
        return 0.0 if x <= 0 else 1.0
    if x > (a + 1) / (a + b + 2):
        return 1 - _beta_at_most(b, a, 1 - x)
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x)) / a
    tiny = 1e-300
    c, d = 1.0, 1 - (a + b) * x / (a + 1)
    d = 1 / (d or tiny)
    h = d
    for m in range(1, 10000):
        for top in (m * (b - m) * x / ((a + 2 * m - 1) * (a + 2 * m)), -(a + m) * (a + b + m) * x / ((a + 2 * m) * (a + 2 * m + 1))):
            d = 1 / ((1 + top * d) or tiny)
            c = (1 + top / c) or tiny
            h *= d * c
        if abs(d * c - 1) < 1e-15:
            break
    return front * h


def student_t(probability, freedom):
    """t value with this chance below it (above one half)."""
    return _solve(lambda t: 1 - _beta_at_most(freedom / 2, 0.5, freedom / (freedom + t * t)) / 2 - probability, 0.0, 1e4)


def chi_square(table=None, observed=None, expected=None, expected_percent=None, significance_percent=Decimal(5), estimated_parameters=0):
    if table is not None:
        if len(table) < 2 or len({len(r) for r in table}) != 1 or len(table[0]) < 2:
            raise invalid("The table needs at least two rows and two columns, all rows of the same length.")
        rows, columns = [_sum(r) for r in table], [_sum(c) for c in zip(*table, strict=True)]
        total = _sum(rows)
        if min(rows) == 0 or min(columns) == 0:
            raise invalid("A row or column is empty. Leave it out.")
        want = [[r * c / total for c in columns] for r in rows]
        pairs = [(o, e) for a, b in zip(table, want, strict=True) for o, e in zip(a, b, strict=True)]
        freedom = (len(rows) - 1) * (len(columns) - 1)
        claim = "the two features are independent"
    elif observed is not None:
        total = _sum(observed)
        if expected_percent is not None:
            if _sum(expected_percent) != 100:
                raise invalid("The expected percentages must add up to 100.")
            want = [total * p / 100 for p in expected_percent]
        else:
            want = expected if expected is not None else [total / len(observed)] * len(observed)
        if len(want) != len(observed) or min(want) <= 0:
            raise invalid("Give one expected count above zero for each class.")
        if abs(_sum(want) - total) > Decimal("0.01"):
            raise invalid("Expected and observed counts must have the same total.")
        pairs = list(zip(observed, want, strict=True))
        freedom = len(observed) - 1 - int(estimated_parameters)
        claim = "the counts follow the expected pattern"
    else:
        raise need("Give a table (independence) or observed counts (fit to a pattern).", "table", "observed")
    if freedom < 1:
        raise invalid("No degree of freedom is left.")
    value = _sum((o - e) ** 2 / e for o, e in pairs)
    chance = 1 - _gamma_at_most(freedom / 2, float(value) / 2)
    line = 2 * _solve(lambda x: _gamma_at_most(freedom / 2, x) - (1 - float(significance_percent) / 100), 0.0, 100.0 + 5 * freedom)
    reject = value > _dec(line)
    small = min(e for _, e in pairs)
    result = {
        "chi_square": value,
        "degrees_of_freedom": freedom,
        "critical_value": _dec(line),
        "p_value_percent": _dec(chance * 100),
        "reject": reject,
        "expected": want,
        "smallest_expected": small,
    }
    if table is not None:
        result["strength_of_link"] = (value / total / min(len(rows) - 1, len(columns) - 1)).sqrt()
    return {
        "result": result,
        "steps": [
            f"Claim to test: {claim}",
            "Expected count = row total x column total / grand total" if table is not None else "Expected counts from the pattern",
            f"Chi-square = sum of (observed - expected)^2 / expected = {value}, {freedom} degrees of freedom",
            f"Critical value at {significance_percent}%: {line:.6f}. The claim is {'rejected' if reject else 'not rejected'}",
        ],
        "assumptions": ["Counts, not percentages, from independent observations."]
        + (["An expected count is under 5: join classes or use an exact test."] if small < 5 else []),
    }


# --- Group audits ----------------------------------------------------------------------------------------------------


def group_scope(components, full_audit_percent=Decimal(15), target_coverage_percent=Decimal(70)):
    measures = [m for m in ("revenue", "assets", "profit") if all(m in c for c in components)]
    if not measures:
        raise need("Give revenue, assets or profit for every component.", "components")
    totals = {m: _sum(abs(c[m]) for c in components) for m in measures}
    if min(totals.values()) == 0:
        raise invalid("A measure is zero for all components.")
    rows = []
    for c in components:
        shares = {m: abs(c[m]) / totals[m] * 100 for m in measures}
        top, risk = max(shares.values()), c.get("risk", "normal")
        work = (
            "full audit"
            if top >= full_audit_percent or risk == "high"
            else "selected balances"
            if risk == "one_area"
            else "group level only"
        )
        why = "size" if top >= full_audit_percent else {"high": "risk", "one_area": "risk in one area"}.get(risk, "small and normal risk")
        rows.append({"name": c["name"], "largest_share_percent": top, "work": work, "reason": why, "shares": shares})

    def covered():
        return {m: _sum(r["shares"][m] for r in rows if r["work"] != "group level only") for m in measures}

    for r in sorted(rows, key=lambda r: -r["largest_share_percent"]):
        if min(covered().values()) >= target_coverage_percent:
            break
        if r["work"] == "group level only":
            r["work"], r["reason"] = "selected balances", "needed for coverage"
    cover = covered()
    for r in rows:
        del r["shares"]
    return {
        "result": {"components": rows, "coverage_percent": cover, "not_covered_percent": {m: 100 - v for m, v in cover.items()}},
        "steps": [f"{r['name']}: {r['largest_share_percent']}% of the group at most, {r['work']} ({r['reason']})" for r in rows]
        + [f"Coverage: {', '.join(f'{m} {v}%' for m, v in cover.items())}"],
        "assumptions": [
            f"The lines of {full_audit_percent}% and {target_coverage_percent}% are firm policy, not part of a standard.",
            "ISA 600 (Revised) starts from risks in the group accounts, so the final scope needs judgement. Vary the work on small components each year.",
        ],
    }


def component_materiality(group_performance_materiality, components, method="square_root", multiple=ONE, highest_percent=Decimal(90)):
    total = _sum(c["size"] for c in components)
    if len(components) < 2 or total <= 0:
        raise invalid("Give at least two components with a size.")
    cap = group_performance_materiality * highest_percent / 100
    rows = []
    for c in components:
        share = c["size"] / total
        amount = group_performance_materiality * (share.sqrt() if method == "square_root" else share * multiple)
        limits = [cap] + ([c["local_materiality"]] if "local_materiality" in c else [])
        rows.append({"name": c["name"], "performance_materiality": money(min(amount, *limits)), "capped": amount > min(limits)})
    amounts = [r["performance_materiality"] for r in rows]
    together = _sum(a * a for a in amounts).sqrt()
    return {
        "result": {"components": rows, "simple_sum": _sum(amounts), "square_root_of_squares": together},
        "steps": [f"{r['name']}: {r['performance_materiality']}{' (at the cap)' if r['capped'] else ''}" for r in rows]
        + [f"Highest allowed for one component: {highest_percent}% of {group_performance_materiality} = {cap}"],
        "assumptions": [
            "square_root: errors of components are independent, so their squares add up to the group amount. proportional: shares of size x multiple.",
            "The standard only says that each amount must be lower than the group's. Lower it more for higher risk.",
        ],
    }


# --- Evidence --------------------------------------------------------------------------------------------------------


def analytic_test(recorded, expected=None, threshold=None, history=(), driver=None, confidence_percent=Decimal(95)):
    result, steps = {}, []
    if expected is None:
        if len(history) < 4 or driver is None:
            raise need(
                "Give the expected amount, or at least four past pairs of driver and amount with the driver now.",
                "expected",
                "history",
                "driver",
            )
        n = Decimal(len(history))
        mx, my = _sum(h["driver"] for h in history) / n, _sum(h["amount"] for h in history) / n
        sxx = _sum((h["driver"] - mx) ** 2 for h in history)
        if not sxx:
            raise invalid("The driver never changes, so it explains nothing.")
        slope = _sum((h["driver"] - mx) * (h["amount"] - my) for h in history) / sxx
        start = my - slope * mx
        expected = start + slope * driver
        left = _sum((h["amount"] - start - slope * h["driver"]) ** 2 for h in history)
        spread = (left / (n - 2) * (1 + 1 / n + (driver - mx) ** 2 / sxx)).sqrt()
        width = spread * _dec(student_t(0.5 + float(confidence_percent) / 200, int(n) - 2))
        syy = _sum((h["amount"] - my) ** 2 for h in history)
        result |= {"fixed_part": start, "per_unit_of_driver": slope, "fit_percent": (1 - left / syy) * 100 if syy else HUNDRED}
        result |= {"range_low": expected - width, "range_high": expected + width}
        steps += [
            f"Line through {n} periods: {start} + {slope} x driver",
            f"Expected at {driver}: {expected}, {confidence_percent}% range +/- {width}",
        ]
        if threshold is not None and width > threshold:
            steps.append("The range is wider than the threshold: the model is too rough to be the only evidence")
            result["precise_enough"] = False
        threshold = threshold if threshold is not None else width
    elif threshold is None:
        raise need("Set the difference that is acceptable without an explanation, from performance materiality and risk.", "threshold")
    gap = recorded - expected
    return {
        "result": {
            **result,
            "expected": expected,
            "difference": gap,
            "difference_percent": gap / expected * 100 if expected else None,
            "threshold": threshold,
            "investigate": abs(gap) > threshold,
        },
        "steps": [*steps, f"Recorded {recorded} - expected {expected} = {gap}, against {threshold}"],
        "assumptions": [
            "Expected amounts come from data the client could not bend, and were set before looking at the recorded amount.",
            "Ask management about a large difference and check the answer against other evidence.",
        ],
    }


def cash_headroom(opening_cash, months, credit_line=ZERO, minimum_cash=ZERO, receipts_fall_percent=ZERO):
    keep = 1 - receipts_fall_percent / 100

    def path(factor):
        cash, out = opening_cash, []
        for m in months:
            cash += m["receipts"] * factor - m["payments"]
            out.append(cash + m.get("credit_line", credit_line) - minimum_cash)
        return out

    rooms = path(keep)
    low = min(rooms)
    first = next((i for i, r in enumerate(rooms, 1) if r < 0), None)
    full, received, limits = path(ONE), ZERO, []
    for m, r in zip(months, full, strict=True):
        received += m["receipts"]
        if received:
            limits.append(r / received * 100)
    fall = min(limits) if limits else None
    return {
        "result": {
            "headroom": rooms,
            "lowest_headroom": low,
            "lowest_month": rooms.index(low) + 1,
            "first_month_short": first,
            "receipts_can_fall_percent": fall,
            "enough": first is None,
        },
        "steps": [
            f"Headroom = opening cash {opening_cash} + receipts x {keep} - payments + credit line - minimum cash {minimum_cash}",
            f"Lowest headroom {low} in month {rooms.index(low) + 1}",
            f"Without the stress, receipts could be {fall}% lower in every month before cash runs out",
        ],
        "assumptions": [
            "The credit line stays open. Check end dates and covenants, and give another credit_line in the months after it ends.",
            f"{len(months)} months were given. The assessment must cover at least 12 months from "
            "the approval of the accounts (ISA 570 Revised 2024) or from their issue (US GAAP).",
        ],
    }


def estimate_range(management_amount, range_low=None, range_high=None, auditor_amount=None, performance_materiality=None, past=()):
    steps, result = [], {}
    if auditor_amount is not None:
        gap = management_amount - auditor_amount
        steps.append(f"Auditor's amount {auditor_amount}: misstatement {gap}")
    elif None not in (range_low, range_high):
        if range_low > range_high:
            raise invalid("range_low is above range_high.")
        gap = min(management_amount - range_low, ZERO) + max(management_amount - range_high, ZERO)
        steps.append(f"Range {range_low} to {range_high}: {'inside, no misstatement' if not gap else f'outside by {gap}'}")
        if performance_materiality is not None:
            result["range_wider_than_materiality"] = range_high - range_low > performance_materiality
            if result["range_wider_than_materiality"]:
                steps.append(
                    "The range is wider than performance materiality: narrow it, or stress the uncertainty in the notes and report"
                )
    else:
        raise need("Give the auditor's amount or both ends of a range.", "auditor_amount", "range_low", "range_high")
    if past:
        errors = [(p["actual"] - p["estimate"]) / p["estimate"] * 100 if p["estimate"] else ZERO for p in past]
        up = sum(e > 0 for e in errors)
        down = sum(e < 0 for e in errors)
        result |= {
            "past_errors_percent": errors,
            "average_error_percent": _sum(errors) / len(errors),
            "possible_bias": len(past) >= 3 and max(up, down) == len(past),
        }
        steps.append(f"Earlier estimates were too low {up} times and too high {down} times")
    return {
        "result": {"misstatement": gap, **result},
        "steps": steps,
        "assumptions": [
            "A difference from the auditor's own amount, or to the nearest end of the range, is a judgemental misstatement.",
            "Estimates that all lean one way inside their ranges can still show bias.",
        ],
    }


def journal_tests(entries, period_end, closing_day=None, approval_limit=None, usual_people=()):
    end = _day(period_end, "period_end")
    close = _day(closing_day, "closing_day") if closing_day else None
    doubles = Counter((e["account"], e["amount"]) for e in entries)
    rows, counts = [], Counter()
    for e in entries:
        booked = _day(e["entered"], "entered") if "entered" in e else _day(e["date"], "date")
        size, flags = abs(e["amount"]), []
        if booked.weekday() >= 5:
            flags.append("weekend")
        if close and booked > close >= _day(e["date"], "date"):
            flags.append("entered after closing")
        elif 0 <= (end - _day(e["date"], "date")).days <= 3 and e.get("manual", False):
            flags.append("manual entry in the last days")
        if size >= 10_000 and size % 1000 == 0:
            flags.append("round amount")
        if approval_limit and approval_limit * Decimal("0.95") <= size < approval_limit:
            flags.append("just under the approval limit")
        if e.get("approved_by") is not None and e["approved_by"] == e.get("prepared_by"):
            flags.append("prepared and approved by one person")
        if usual_people and e.get("prepared_by") not in usual_people:
            flags.append("unusual person")
        if not e.get("description", "").strip():
            flags.append("no description")
        if doubles[e["account"], e["amount"]] > 1:
            flags.append("same account and amount")
        counts.update(flags)
        if flags:
            rows.append({"id": e["id"], "amount": e["amount"], "points": len(flags), "flags": flags})
    rows.sort(key=lambda r: (-r["points"], -abs(r["amount"])))
    return {
        "result": {"tested": len(entries), "flagged": len(rows), "by_test": dict(sorted(counts.items())), "entries": rows[:200]},
        "steps": [f"{name}: {count}" for name, count in sorted(counts.items())] or ["No entry was flagged"],
        "assumptions": [
            "A flag is a reason to look, not proof. Read the support of the entries with the most points first.",
            "First agree the list with the general ledger, so that no entry is missing.",
        ],
    }


# --- Independence ----------------------------------------------------------------------------------------------------


def fee_dependence(public_interest, years, other_service_fees=None, audit_fees_last_three_years=()):
    line = Decimal(15) if public_interest else Decimal(30)
    percents = [y["client_fees"] / y["firm_fees"] * 100 for y in years]
    run = 0
    for p in reversed(percents):
        if p <= line:
            break
        run += 1
    if public_interest:
        action = (
            "stop as auditor after this year's opinion, unless a public interest exception is agreed"
            if run >= 5
            else "review of the audit by an outside accountant before the opinion, and publish the fact and the fees"
            if run >= 2
            else "tell those charged with governance and weigh safeguards"
            if run == 1
            else "none from this test"
        )
    else:
        action = (
            "outside review of the audit before the fifth opinion"
            if run >= 5
            else "weigh the threat and safeguards"
            if run
            else "none from this test"
        )
    result = {"fee_percent": percents, "limit_percent": line, "years_above_in_a_row": run, "action": action}
    steps = [
        f"Client's share of the firm's fees: {', '.join(str(p) for p in percents)}%, line {line}%",
        f"Years above the line in a row up to now: {run}: {action}",
    ]
    if other_service_fees is not None:
        if len(audit_fees_last_three_years) != 3:
            raise need("The EU limit needs the audit fees of the last three years.", "audit_fees_last_three_years")
        cap = _sum(audit_fees_last_three_years) / 3 * Decimal("0.7")
        result |= {"eu_limit_for_other_services": cap, "eu_limit_kept": other_service_fees <= cap}
        steps.append(f"EU public interest entity: other services {other_service_fees} against 70% of the average audit fee = {cap}")
    return {
        "result": result,
        "steps": steps,
        "assumptions": ["IESBA Code section 410. Count the fees of the client and its related entities. The US has no fixed percentage."],
    }


def partner_rotation(rules, engagement_partner_years=0, quality_reviewer_years=0, other_partner_years=0):
    lead, review, other = (int(x) for x in (engagement_partner_years, quality_reviewer_years, other_partner_years))
    total = lead + review + other
    if rules == "iesba":
        most, served = 7, total
        away = 5 if lead >= 4 or (lead + review >= 4 and lead >= 3) else 3 if lead + review >= 4 else 2
        why = f" ({lead} as engagement partner and {review} as quality reviewer count together)" if lead and review else ""
        note = "Public interest entities: 7 years in total in any key audit partner role, then 5 (engagement partner), 3 (quality reviewer) or 2 years away."
    else:
        why = ""
        if lead + review:
            most, served, away = 5, lead + review, 5
        else:
            most, served, away = 7, other, 2
        note = "SEC: lead and reviewing partner 5 years on, 5 off. Other audit partners 7 on, 2 off. Small firms can be exempt."
    left = max(0, most - served)
    return {
        "result": {"years_served": served, "most_years": most, "years_left": left, "must_stop": left == 0, "years_away": away},
        "steps": [f"Served {served} of at most {most} years: {left} left. Then {away} years away from the client{why}"],
        "assumptions": [note, "A short break does not start the count again. Only the full time away does."],
    }


# --- US single audit -------------------------------------------------------------------------------------------------


def _type_a_line(total):
    for top, line in (
        (34 * MILLION, MILLION),
        (100 * MILLION, total * Decimal("0.03")),
        (1000 * MILLION, 3 * MILLION),
        (10_000 * MILLION, total * Decimal("0.003")),
        (20_000 * MILLION, 30 * MILLION),
    ):
        if total <= top:
            return line
    return total * Decimal("0.0015")


def single_audit(programs, low_risk_auditee=False):
    total = _sum(p["spent"] for p in programs)
    if total < MILLION:
        return {
            "result": {"required": False, "total_spent": total},
            "steps": [f"Federal awards spent {total} are under 1,000,000: no single audit"],
            "assumptions": ["For years that begin on or after 1 October 2024. Before that the line was 750,000."],
        }
    line = _type_a_line(total)
    large = [p for p in programs if p["spent"] >= line]
    small = [p for p in programs if line / 4 <= p["spent"] < line]
    safe = [p for p in large if p.get("low_risk", False)]
    major = [p["name"] for p in large if not p.get("low_risk", False)]
    wanted = int((Decimal(len(safe)) / 4).to_integral_value(ROUND_CEILING))
    risky = sorted((p for p in small if p.get("high_risk", False)), key=lambda p: -p["spent"])[:wanted]
    major += [p["name"] for p in risky]
    target = total * (20 if low_risk_auditee else 40) / 100
    tested = _sum(p["spent"] for p in programs if p["name"] in major)
    added = []
    for p in sorted(programs, key=lambda p: -p["spent"]):
        if tested >= target:
            break
        if p["name"] not in major:
            added.append(p["name"])
            major.append(p["name"])
            tested += p["spent"]
    return {
        "result": {
            "required": True,
            "total_spent": total,
            "type_a_line": line,
            "type_a": [p["name"] for p in large],
            "major_programs": major,
            "added_for_coverage": added,
            "coverage_percent": tested / total * 100,
        },
        "steps": [
            f"Total {total}: type A programs spend at least {line}",
            f"Type A not low risk: {', '.join(p['name'] for p in large if p not in safe) or 'none'}",
            f"Low-risk type A: {len(safe)}, so up to {wanted} high-risk type B programs (at least {line / 4}): {', '.join(p['name'] for p in risky) or 'none'}",
            f"Coverage needed {target}, reached {tested}. Added: {', '.join(added) or 'none'}",
        ],
        "assumptions": [
            "low_risk: audited as major in one of the last two years and no serious finding in the last one. Clusters count as one program.",
            "The auditor may choose other programs to reach the coverage. Large loan programs need an adjustment that is not built in.",
        ],
    }


# --- Forensic work ---------------------------------------------------------------------------------------------------


def manipulation_score(this_year, last_year):
    def ratio(top, bottom, name):
        if not bottom:
            raise invalid(f"{name} cannot be worked out because a base figure is zero.")
        return top / bottom

    def per_sales(y, key):
        return ratio(y[key], y["sales"], key)

    def soft(y):
        return 1 - ratio(
            y["current_assets"] + y["property_plant"] + y.get("long_term_investments", ZERO), y["total_assets"], "asset quality"
        )

    def margin(y):
        return ratio(y["sales"] - y["cost_of_sales"], y["sales"], "gross margin")

    def wear(y):
        return ratio(y["depreciation"], y["depreciation"] + y["property_plant"], "depreciation")

    def debt(y):
        return ratio(y["current_liabilities"] + y["long_term_debt"], y["total_assets"], "leverage")

    now, old = this_year, last_year
    index = {
        "receivables": ratio(per_sales(now, "receivables"), per_sales(old, "receivables"), "receivables"),
        "gross_margin": ratio(margin(old), margin(now), "gross margin"),
        "asset_quality": ratio(soft(now), soft(old), "asset quality"),
        "sales_growth": ratio(now["sales"], old["sales"], "sales"),
        "depreciation": ratio(wear(old), wear(now), "depreciation"),
        "selling_and_admin": ratio(per_sales(now, "selling_and_admin"), per_sales(old, "selling_and_admin"), "selling costs"),
        "leverage": ratio(debt(now), debt(old), "leverage"),
        "accruals": ratio(now["net_income"] - now["operating_cash_flow"], now["total_assets"], "accruals"),
    }
    weights = {
        "receivables": "0.92",
        "gross_margin": "0.528",
        "asset_quality": "0.404",
        "sales_growth": "0.892",
        "depreciation": "0.115",
        "selling_and_admin": "-0.172",
        "accruals": "4.679",
        "leverage": "-0.327",
    }
    score = Decimal("-4.84") + _sum(index[k] * Decimal(w) for k, w in weights.items())
    likely = score > Decimal("-1.78")
    return {
        "result": {
            "index": index,
            "score": score,
            "warning": likely,
            "zone": "warning" if likely else "grey" if score > Decimal("-2.22") else "normal",
            "highest": max((k for k in index if k not in ("accruals", "selling_and_admin", "leverage")), key=lambda k: index[k]),
        },
        "steps": [f"{k}: {v}" for k, v in index.items()] + [f"Score = -4.84 + weights x indexes = {score}, against -1.78"],
        "assumptions": [
            "Beneish model with eight indexes, built on US industrial companies. Not for banks and insurers.",
            "It marks companies that look like past manipulators. Fast growth alone can cause a warning. It is not proof.",
        ],
    }


def unexplained_income(method, known_income, opening=None, closing=None, living_costs=ZERO, gifts_and_loans=ZERO, deposits=ZERO, transfers=ZERO, cash_spent=ZERO):  # fmt: skip
    if method == "net_worth":
        if None in (opening, closing):
            raise need("The net worth method needs assets and debts at both dates.", "opening", "closing")
        first, last = opening["assets"] - opening["debts"], closing["assets"] - closing["debts"]
        total = last - first + living_costs
        steps = [
            f"Net worth {first} to {last}: change {last - first}",
            f"Plus living costs and taxes {living_costs} = money received {total}",
        ]
    else:
        total = deposits - transfers + cash_spent
        steps = [f"Deposits {deposits} - transfers between own accounts {transfers} + cash spent {cash_spent} = {total}"]
    gap = total - gifts_and_loans - known_income
    return {
        "result": {"money_received": total, "unexplained": max(gap, ZERO), "explained": gap <= 0},
        "steps": [*steps, f"Less gifts, loans and other known sources {gifts_and_loans} and known income {known_income} = {gap}"],
        "assumptions": [
            "Assets are at cost, not market value. Cash held at the start must be proven, or it becomes the usual defence.",
            "Follow up each lead the person gives. The result is indirect evidence.",
        ],
    }


def lost_profits(periods, saved_costs_percent, extra_costs=ZERO, discount_rate_percent=ZERO, interest_rate_percent=ZERO):
    rows, steps, total = [], [], ZERO
    for p in periods:
        lost = p["expected_sales"] - p["actual_sales"]
        profit = lost * (1 - saved_costs_percent / 100)
        years = p.get("years_from_now", ZERO)
        factor = (1 + discount_rate_percent / 100) ** -years if years > 0 else 1 + interest_rate_percent / 100 * -years
        amount = money(profit * factor)
        total += amount
        rows.append({"lost_sales": lost, "lost_profit": profit, "value_now": amount})
        steps.append(f"Lost sales {lost}, less saved costs {saved_costs_percent}% = {profit}, value now {amount}")
    return {
        "result": {"periods": rows, "extra_costs": extra_costs, "damages": total + extra_costs},
        "steps": [*steps, f"Total {total} + extra costs {extra_costs} = {total + extra_costs}"],
        "assumptions": [
            "saved_costs_percent holds only costs that really fell away with the sales. Fixed costs go on.",
            "actual_sales include what was, or could have been, earned by limiting the damage.",
            "Past amounts carry simple interest if a rate is given. The law of the place decides on interest and tax.",
        ],
    }


# --- Pro forma figures -----------------------------------------------------------------------------------------------


def pro_forma_profit(company_profit, acquired_profit, company_shares, adjustments=(), new_shares=ZERO, tax_rate_percent=ZERO, sales=None):
    change, rows = ZERO, []
    for a in adjustments:
        after = a["amount"] * (1 - tax_rate_percent / 100) if a.get("taxed", True) else a["amount"]
        rows.append({"name": a["name"], "after_tax": after})
        change += after
    profit = company_profit + acquired_profit + change
    shares = company_shares + new_shares
    before, after = company_profit / company_shares, profit / shares
    result = {
        "adjustments": rows,
        "pro_forma_profit": profit,
        "pro_forma_shares": shares,
        "earnings_per_share_before": before,
        "earnings_per_share_pro_forma": after,
        "change_percent": (after / before - 1) * 100 if before else None,
    }
    if sales is not None:
        result["pro_forma_sales"] = sales["company"] + sales["acquired"] - sales.get("between_them", ZERO)
    return {
        "result": result,
        "steps": [
            f"Profit = {company_profit} + {acquired_profit} + adjustments after tax {change} = {profit}",
            f"Shares = {company_shares} + {new_shares} = {shares}. Profit per share {before} before, {after} pro forma",
        ],
        "assumptions": [
            "The deal is treated as if done on the first day of the period. Adjustments follow directly from the deal, can be supported by facts, and use the company's own policies.",
            "Hoped-for synergies are shown apart, in the notes. US filings follow Regulation S-X Article 11.",
        ],
        "checks": [check_equal("Adjustments add up", _sum(r["after_tax"] for r in rows), change)],
    }
