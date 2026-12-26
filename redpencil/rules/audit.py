"""Audit calculations and decisions (CAF-8)."""

import math
from collections import Counter
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from redpencil.engine import Stop, invalid, money, need

ZERO, ONE, HUNDRED = Decimal(0), Decimal(1), Decimal(100)
D = lambda x: Decimal(repr(x))


def _sum(xs):
    return sum(xs, ZERO)


def _day(text, name):
    try:
        return date.fromisoformat(text)
    except ValueError as e:
        raise invalid(f"{name} is not a real date: {text}.") from e


# --- Materiality and risk --------------------------------------------------------------------------

COMMON = {
    "profit_before_tax": (5, 10),
    "revenue": (Decimal("0.5"), 1),
    "total_assets": (1, 2),
    "equity": (2, 5),
    "expenses": (Decimal("0.5"), 2),
}


def materiality(benchmark, amount, percent=None, performance_percent=Decimal(75), trivial_percent=Decimal(5)):
    if amount <= 0:
        raise invalid(
            "The benchmark must be above zero. In a loss or a year near break-even, use revenue, assets, or a normal profit averaged over some years."
        )
    low, high = (Decimal(x) for x in COMMON[benchmark])
    notes = ["No auditing standard sets these percentages. They are common practice, and the auditor must justify the choice."]
    if percent is None:
        percent = low
        notes.append(f"No percentage was given, so the careful end of the common range ({low}% to {high}%) is used.")
    elif not low <= percent <= high:
        notes.append(f"{percent}% is outside the common range of {low}% to {high}% for this benchmark. Record why.")
    overall = amount * percent / HUNDRED
    performance = overall * performance_percent / HUNDRED
    trivial = overall * trivial_percent / HUNDRED
    return {
        "result": {
            "overall_materiality": money(overall),
            "performance_materiality": money(performance),
            "clearly_trivial": money(trivial),
            "common_range": [money(amount * low / HUNDRED), money(amount * high / HUNDRED)],
        },
        "steps": [
            f"Overall: {amount} x {percent}% = {money(overall)}",
            f"Performance: {money(overall)} x {performance_percent}% = {money(performance)}",
            f"Clearly trivial: {money(overall)} x {trivial_percent}% = {money(trivial)}",
        ],
        "assumptions": notes,
    }


LEVELS = {"low": 0, "medium": 1, "high": 2}
DETECTION = ["highest", "higher", "medium", "lower", "lowest"]


def audit_risk(acceptable_risk_percent=None, inherent_risk_percent=None, control_risk_percent=None, inherent=None, control=None):
    if inherent and control:
        level = DETECTION[LEVELS[inherent] + LEVELS[control]]
        work = {"highest": "least", "higher": "less", "medium": "normal", "lower": "more", "lowest": "most"}[level]
        return {
            "result": {"acceptable_detection_risk": level, "substantive_work": work},
            "steps": [f"Inherent risk {inherent} and control risk {control}: detection risk may be {level}, so {work} substantive work."],
            "assumptions": ["Some substantive work is always needed for each material class, balance and disclosure."],
        }
    if None in (acceptable_risk_percent, inherent_risk_percent, control_risk_percent):
        raise need(
            "Give the levels of inherent and control risk, or percentages for audit, inherent and control risk.",
            "acceptable_risk_percent",
            "inherent_risk_percent",
            "control_risk_percent",
        )
    misstatement = inherent_risk_percent * control_risk_percent / HUNDRED
    if misstatement == 0:
        raise invalid("Inherent and control risk cannot be zero.")
    detection = min(HUNDRED, acceptable_risk_percent / misstatement * 100)
    return {
        "result": {"risk_of_material_misstatement_percent": misstatement, "detection_risk_percent": detection},
        "steps": [
            f"Risk of material misstatement = {inherent_risk_percent}% x {control_risk_percent}% = {misstatement}%",
            f"Detection risk = {acceptable_risk_percent}% / {misstatement}% = {detection}%",
        ],
        "assumptions": ["Even when detection risk may be 100%, material items still need some substantive work."],
    }


# --- Sampling --------------------------------------------------------------------------------------


def _binomial_at_most(k, n, p):
    """Chance of k or fewer hits in n tries."""
    if k >= n:
        return 1.0
    if p <= 0:
        return 1.0
    if p >= 1:
        return 0.0
    a, b = math.log(p), math.log1p(-p)
    return min(
        1.0,
        math.fsum(math.exp(math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * a + (n - i) * b) for i in range(k + 1)),
    )


def _gamma_at_most(shape, x):
    """Regularised lower incomplete gamma function."""
    if x <= 0:
        return 0.0
    front = math.exp(shape * math.log(x) - x - math.lgamma(shape))
    if x < shape + 1:
        term = total = 1 / shape
        i = shape
        while term > total * 1e-17:
            i += 1
            term *= x / i
            total += term
        return front * total
    b, c = x + 1 - shape, 1e300
    d = h = 1 / b
    for i in range(1, 100000):
        an = -i * (i - shape)
        b += 2
        d = 1 / (an * d + b)
        c = b + an / c
        h *= d * c
        if abs(d * c - 1) < 1e-16:
            break
    return 1 - front * h


def _solve(f, low, high):
    """Root of a rising function."""
    for _ in range(200):
        mid = (low + high) / 2
        if f(mid) < 0:
            low = mid
        else:
            high = mid
    return (low + high) / 2


def confidence_factor(risk, shape=1.0):
    return _solve(lambda x: _gamma_at_most(shape, x) - (1 - risk), 0.0, 50.0 + 10 * shape)


def control_sample_size(risk_percent, tolerable_rate_percent, expected_rate_percent=ZERO, population=None):
    if expected_rate_percent >= tolerable_rate_percent:
        raise invalid("More failures are expected than can be accepted. Do not rely on this control: do substantive work instead.")
    risk, tolerable = float(risk_percent) / 100, float(tolerable_rate_percent) / 100
    allowed, n = 0, 0
    while True:
        low, high = max(n, 1), max(n, 1)
        while _binomial_at_most(allowed, high, tolerable) > risk:
            high *= 2
        while low < high:
            mid = (low + high) // 2
            if _binomial_at_most(allowed, mid, tolerable) <= risk:
                high = mid
            else:
                low = mid + 1
        n = low
        if int((n * expected_rate_percent / HUNDRED).to_integral_value(ROUND_CEILING)) <= allowed:
            break
        allowed += 1
        if allowed > 500:
            raise Stop(
                "not_covered", "The expected rate is too close to the tolerable rate for a useful sample. Do substantive work instead."
            )
    notes = ["Binomial model for a large population, as in the usual audit tables."]
    if population is not None and n >= population:
        n = int(population)
        notes.append("The sample is as large as the population, so test every item.")
    return {
        "result": {"sample_size": n, "failures_allowed": allowed},
        "steps": [
            f"With {allowed} failure(s) in {n} items, the chance that the true rate is above {tolerable_rate_percent}% is at most {risk_percent}%."
        ],
        "assumptions": notes,
    }


def control_sample_result(sample_size, failures, risk_percent, tolerable_rate_percent):
    if failures > sample_size:
        raise invalid("There are more failures than items in the sample.")
    risk, k, n = float(risk_percent) / 100, int(failures), int(sample_size)
    upper = HUNDRED if k == n else D(_solve(lambda p: risk - _binomial_at_most(k, n, p), 0.0, 1.0)) * 100
    found, ok = Decimal(failures) / Decimal(sample_size) * 100, upper <= tolerable_rate_percent
    return {
        "result": {
            "failure_rate_percent": found,
            "upper_limit_percent": upper,
            "allowance_for_sampling_risk_percent": upper - found,
            "rely_on_control": ok,
        },
        "steps": [
            f"Found: {failures} / {sample_size} = {found}%",
            f"With {HUNDRED - risk_percent}% confidence the true rate is not above {upper}%",
            f"Tolerable rate: {tolerable_rate_percent}%",
        ],
        "assumptions": ["Ask why each failure happened. One sign of fraud matters more than the rate."]
        + ([] if ok else ["Test another control, or raise control risk and do more substantive work."]),
    }


def monetary_sample_size(book_value, tolerable_misstatement, risk_percent, expected_misstatement=ZERO):
    if expected_misstatement >= tolerable_misstatement:
        raise invalid("Expected misstatement must be below tolerable misstatement.")
    ratio = float(expected_misstatement / tolerable_misstatement)
    if ratio > 0.7:
        raise Stop(
            "not_covered",
            "Expected misstatement is too close to the tolerable amount for a useful sample. Ask for a correction first, or test more items in full.",
        )
    risk = float(risk_percent) / 100
    factor = _solve(lambda c: _gamma_at_most(1 + ratio * c, c) - (1 - risk), 0.0, 2000.0) if ratio else -math.log(risk)
    interval = tolerable_misstatement / D(factor)
    size = int((book_value / interval).to_integral_value(ROUND_CEILING))
    return {
        "result": {"confidence_factor": D(factor), "sampling_interval": money(interval), "sample_size": size},
        "steps": [
            f"Confidence factor = {D(factor)}",
            f"Interval = {tolerable_misstatement} / factor = {money(interval)}",
            f"Sample = {book_value} / {money(interval)} = {size} (rounded up)",
        ],
        "assumptions": [
            "Suits tests for overstatement. Items at or above the interval are always chosen. Test zero and negative balances apart."
        ],
    }


def monetary_sample_result(sampling_interval, risk_percent, tolerable_misstatement, misstatements=()):
    risk = float(risk_percent) / 100
    whole, under, taints = ZERO, ZERO, []
    for m in misstatements:
        gap = m["book"] - m["audited"]
        if gap > m["book"]:
            raise Stop("not_covered", "An item overstated by more than its book value needs another method.")
        if m["book"] >= sampling_interval:
            whole += gap
        elif gap >= 0:
            taints.append(gap / m["book"])
        else:
            under += gap / m["book"] * sampling_interval
    taints.sort(reverse=True)
    projected = _sum(t * sampling_interval for t in taints)
    factors = [confidence_factor(risk, i + 1.0) for i in range(len(taints) + 1)]
    basic = sampling_interval * D(factors[0])
    widened = _sum(t * sampling_interval * D(factors[i + 1] - factors[i]) for i, t in enumerate(taints))
    upper = basic + widened + whole
    ok = upper <= tolerable_misstatement
    notes = ["Errors in items at or above the interval are known in full and are not projected."]
    if under:
        notes.append(
            f"Understatements project to {money(-under)}. They are not taken off the upper limit, because this method is not built for them."
        )
    return {
        "result": {
            "projected_misstatement": money(projected + whole),
            "basic_precision": money(basic),
            "upper_limit": money(upper),
            "projected_understatement": money(-under),
            "accept": ok,
        },
        "steps": [
            f"Projected: {' + '.join(f'{t * 100}% x {sampling_interval}' for t in taints) or 0} + known {whole} = {money(projected + whole)}",
            f"Basic precision = {sampling_interval} x {D(factors[0])} = {money(basic)}",
            f"Upper limit = {money(upper)} against tolerable {tolerable_misstatement}",
        ],
        "assumptions": notes,
    }


def project_misstatement(method, strata, tested_in_full=ZERO, tolerable_misstatement=None):
    rows = []
    for s in strata:
        big, small = ("population_value", "sample_value") if method == "ratio" else ("population_count", "sample_count")
        if s.get(big) is None or s.get(small) is None:
            raise need(f"{s['name']}: the {method} method needs {big} and {small}.", big, small)
        if not 0 < s[small] <= s[big]:
            raise invalid(f"{s['name']}: the sample must be above zero and not larger than the population.")
        rows.append({"name": s["name"], "projected": money(s["misstatement"] * s[big] / s[small])})
    total = _sum(r["projected"] for r in rows) + tested_in_full
    out = {"strata": rows, "projected_misstatement": money(total)}
    notes = ["The projection has no allowance for sampling risk. If it is near the tolerable amount, test more."]
    if tolerable_misstatement is not None:
        out["above_tolerable"] = abs(total) > tolerable_misstatement
        out["room_for_sampling_risk"] = money(tolerable_misstatement - abs(total))
    return {
        "result": out,
        "steps": [f"{r['name']}: {r['projected']}" for r in rows]
        + [f"Total with {tested_in_full} from items tested in full: {money(total)}"],
        "assumptions": notes,
    }


# --- Concluding ------------------------------------------------------------------------------------


def misstatements(items, materiality, trivial=ZERO):
    left = [i for i in items if not i.get("corrected", False)]
    small = [i for i in left if abs(i["closing_effect"]) <= trivial]
    counted = [i for i in left if abs(i["closing_effect"]) > trivial]
    closing = _sum(i["closing_effect"] for i in counted)
    year = _sum(i["closing_effect"] - i.get("opening_effect", ZERO) for i in counted)
    largest = max((abs(i["closing_effect"]) for i in counted), default=ZERO)
    material = max(abs(closing), abs(year), largest) >= materiality
    notes = [
        "Size is not all. A smaller error is material if, for example, it hides fraud, turns a loss into a profit, breaks a loan condition or raises managers' pay."
    ]
    if small:
        notes.append(f"Clearly trivial and left out: {', '.join(i['name'] for i in small)}. Check that together they are still trivial.")
    if abs(closing) < materiality <= largest:
        notes.append("Errors that offset each other in total are still material one by one.")
    return {
        "result": {
            "uncorrected_total": money(closing),
            "effect_on_this_year": money(year),
            "largest_single": money(largest),
            "material": material,
            "room_left": money(materiality - max(abs(closing), abs(year))),
        },
        "steps": [
            f"All errors in the closing balance sheet: {money(closing)}",
            f"Part that arose this year: {money(year)}",
            f"Materiality: {materiality}",
        ],
        "assumptions": [
            "Ask management to correct every misstatement above the trivial level, and tell those charged with governance about the rest."
        ]
        + notes,
    }


GOING = {
    "isa": "Material Uncertainty Related to Going Concern",
    "us_private": "Substantial Doubt About the Entity's Ability to Continue as a Going Concern",
    "us_public": "Going concern explanatory paragraph",
}


def opinion(standards, issues=(), going_concern=None, listed=False, emphasis=(), other_matters=()):
    found, sections, steps = set(), [], []

    def add(kind, pervasive, name):
        result = ("adverse" if kind == "misstatement" else "disclaimer") if pervasive else "qualified"
        found.add(result)
        steps.append(
            f"{name}: {'misstatement' if kind == 'misstatement' else 'not enough evidence'}, material{' and pervasive' if pervasive else ''} -> {result}"
        )

    for i in issues:
        if not i["material"]:
            steps.append(f"{i['name']}: not material -> no effect")
        else:
            add(i["kind"], i.get("pervasive", False), i["name"])
    if going_concern:
        g = going_concern
        if g.get("assessment_refused"):
            if "gap_pervasive" not in g:
                raise need("Is the missing evidence on going concern pervasive?", "going_concern.gap_pervasive")
            add("no_evidence", g["gap_pervasive"], "Management will not make or extend its going concern assessment")
        elif not g["basis_appropriate"]:
            add("misstatement", True, "Accounts wrongly prepared as a going concern")
        elif g["material_uncertainty"]:
            if g.get("disclosed_adequately") is None:
                raise need("Is the uncertainty properly disclosed in the notes?", "going_concern.disclosed_adequately")
            if g["disclosed_adequately"]:
                sections.append(GOING[standards])
                steps.append("Going concern uncertainty is properly disclosed -> opinion not changed, separate section added")
            else:
                if "gap_pervasive" not in g:
                    raise need("Is the missing disclosure pervasive?", "going_concern.gap_pervasive")
                add("misstatement", g["gap_pervasive"], "Going concern uncertainty not properly disclosed")
    if {"adverse", "disclaimer"} <= found:
        raise Stop(
            "not_covered",
            "There is both a pervasive misstatement and a pervasive lack of evidence. The auditor must judge which opinion fits, usually with a second partner.",
        )
    final = next((o for o in ("disclaimer", "adverse", "qualified") if o in found), "unmodified")
    if listed and final != "disclaimer":
        if standards == "us_public":
            if final != "adverse":
                sections.append("Critical Audit Matters")
        else:
            sections.append("Key Audit Matters")
    sections += [f"Emphasis of Matter: {e}" for e in emphasis] + [f"Other Matter: {o}" for o in other_matters]
    heading = {
        "unmodified": "Basis for Opinion",
        "qualified": "Basis for Qualified Opinion",
        "adverse": "Basis for Adverse Opinion",
        "disclaimer": "Basis for Disclaimer of Opinion",
    }[final]
    notes = []
    if standards == "us_public" and final != "unmodified":
        notes.append(
            "The SEC does not accept a report changed for a departure from GAAP or a limit on the audit. The problem must be fixed first."
        )
    if final == "disclaimer":
        notes.append(
            "If management itself caused the limit, first ask to remove it, tell those charged with governance, and consider resigning where the law allows."
        )
    if emphasis and final != "unmodified":
        notes.append(
            "Emphasis of matter must not take the place of a modified opinion, and must be on a matter that is properly disclosed."
        )
    return {
        "result": {"opinion": final, "basis_heading": heading, "extra_sections": sections},
        "steps": steps or ["Nothing material was found -> unmodified"],
        "assumptions": notes,
    }


def subsequent_event(period_end, report_date, issue_date, known_date, condition_existed_at_period_end, material=True, management_acts=True):
    end, report, issue, known = (
        _day(d, n)
        for d, n in (
            (period_end, "Period end"),
            (report_date, "Report date"),
            (issue_date, "Issue date"),
            (known_date, "Date it became known"),
        )
    )
    if not end <= report <= issue:
        raise invalid("The dates must run: period end, auditor's report, issue of the accounts.")
    if known <= end:
        raise invalid("This was known by the period end, so it is not a subsequent event.")
    account = (
        "none: not material"
        if not material
        else "adjust the figures"
        if condition_existed_at_period_end
        else "disclose in the notes, do not adjust"
    )
    if known <= report:
        stage, duty = (
            "before the report",
            [
                "Look for such events up to the report date: minutes, later accounts, legal letters, questions to management.",
                "Check that the accounts deal with it properly. If not, modify the opinion.",
            ],
        )
    elif known <= issue:
        stage = "after the report, before issue"
        duty = [
            "There is no duty to search, but act on what you learn.",
            "Discuss with management. Ask whether the accounts need a change.",
        ]
        if material:
            duty.append(
                "Extend work to the new date and give a new report, or date only the change (dual dating)."
                if management_acts
                else "If the report is not yet handed over, modify it. If it is, tell them not to issue, and act to stop reliance on the report if they do."
            )
    else:
        stage = "after issue"
        duty = ["There is no duty to search. Act only if the fact existed at the report date and would have changed the report."]
        if material:
            duty.append(
                "Audit the changes and give a new report that points to the note on the reissue."
                if management_acts
                else "Tell management and those charged with governance that you will act to stop reliance on your report. Take legal advice."
            )
    return {
        "result": {"stage": stage, "accounts": account, "auditor_actions": duty},
        "steps": [f"Known on {known}, report {report}, issued {issue}: {stage}"],
        "assumptions": [],
    }


def file_deadline(standards, start_date):
    start = _day(start_date, "Start date")
    days, years = {"isa": (60, 5), "us_private": (60, 5), "us_public": (14, 7)}[standards]
    try:
        keep = start.replace(year=start.year + years)
    except ValueError:
        keep = date(start.year + years, 3, 1)
    begins = "the date of the auditor's report" if standards == "isa" else "the date the report is released"
    return {
        "result": {"complete_file_by": (start + timedelta(days=days)).isoformat(), "keep_at_least_until": keep.isoformat()},
        "steps": [f"{days} days and {years} years from {begins}"],
        "assumptions": [
            "Local law or firm policy may ask for longer.",
            "After completion nothing may be removed. Additions need a reason, a name and a date.",
        ],
    }


def data_tests(amounts=None, document_numbers=None):
    if not amounts and not document_numbers:
        raise need("Give amounts, document numbers or both.", "amounts")
    out, steps, notes = {}, [], []
    if amounts:
        digits = [int(str(abs(a).normalize().scaleb(-a.adjusted()).to_integral_value(ROUND_FLOOR))) for a in amounts if a != 0]
        if not digits:
            raise invalid("All amounts are zero.")
        n, counts = len(digits), Counter(digits)
        expected = {d: math.log10(1 + 1 / d) for d in range(1, 10)}
        chi = math.fsum((counts[d] - n * e) ** 2 / (n * e) for d, e in expected.items())
        mad = math.fsum(abs(counts[d] / n - e) for d, e in expected.items()) / 9
        same = Counter(amounts)
        out |= {
            "first_digits": [{"digit": d, "found": counts[d], "expected": D(round(n * e, 6))} for d, e in expected.items()],
            "chi_square": D(chi),
            "unusual_at_5_percent": chi > 15.507313,
            "mean_absolute_deviation": D(mad),
            "repeated_amounts": [{"amount": a, "times": t} for a, t in sorted(same.items(), key=lambda x: (-x[1], x[0])) if t > 1][:50],
        }
        steps.append(f"Chi-square over 8 degrees of freedom = {D(round(chi, 6))} against 15.507")
        notes.append(
            "Benford's law suits large sets that spread over several sizes, such as payments. It does not suit fixed prices, limits or assigned numbers. A deviation is a question, not proof."
        )
        if n < 300:
            notes.append(f"With only {n} amounts the digit test is weak.")
    if document_numbers:
        numbers = Counter(int(x) for x in document_numbers)
        low, high = min(numbers), max(numbers)
        gaps, last = [], None
        for x in sorted(numbers):
            if last is not None and x > last + 1:
                gaps.append({"from": last + 1, "to": x - 1})
            last = x
        out |= {
            "missing_numbers": gaps,
            "missing_count": high - low + 1 - len(numbers),
            "duplicate_numbers": sorted(x for x, t in numbers.items() if t > 1),
        }
        steps.append(f"Numbers {low} to {high}: {high - low + 1 - len(numbers)} missing")
    return {"result": out, "steps": steps, "assumptions": notes}
