"""US securities, competition, banking, insurance, bankruptcy and trust law (CFAP-2)."""

from datetime import date, timedelta
from decimal import Decimal

from redpencil.engine import Stop, check_equal, invalid, money, need
from redpencil.rules.bookkeeping import _date

ZERO, HUNDRED, MILLION = Decimal(0), Decimal(100), Decimal(1_000_000)


def _sum(xs):
    return sum(xs, ZERO)


# --- Working days ----------------------------------------------------------------------------------


def _weekday(year, month, weekday, which):
    """The first, second ... weekday of a month, or the last one if which is -1."""
    if which > 0:
        first = date(year, month, 1)
        return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (which - 1))
    last = date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def federal_holidays(year):
    fixed = [date(year, 1, 1), date(year, 6, 19), date(year, 7, 4), date(year, 11, 11), date(year, 12, 25), date(year + 1, 1, 1)]
    seen = [d - timedelta(days=1) if d.weekday() == 5 else d + timedelta(days=1) if d.weekday() == 6 else d for d in fixed]
    return {
        *seen,
        _weekday(year, 1, 0, 3),
        _weekday(year, 2, 0, 3),
        _weekday(year, 5, 0, -1),
        _weekday(year, 9, 0, 1),
        _weekday(year, 10, 0, 2),
        _weekday(year, 11, 3, 4),
    }


def is_business_day(d):
    return d.weekday() < 5 and d not in federal_holidays(d.year)


def add_business_days(d, count):
    while count:
        d += timedelta(days=1)
        count -= is_business_day(d)
    return d


def next_business_day(d):
    while not is_business_day(d):
        d += timedelta(days=1)
    return d


def _month_end(d, months=0):
    index = d.year * 12 + d.month + months
    return date(index // 12, index % 12 + 1, 1) - timedelta(days=1)


def _quarter_end(d):
    return _month_end(d, (3 - d.month % 3) % 3)


def _add_months(d, months):
    index = d.year * 12 + d.month - 1 + months
    last = _month_end(date(index // 12, index % 12 + 1, 1))
    return min(date(index // 12, index % 12 + 1, 1) + timedelta(days=d.day - 1), last)


DAYS_NOTE = "Weekends and federal holidays are left out. Check the SEC's own closing days, such as one-off closures by presidential order."

# --- Securities reports ----------------------------------------------------------------------------

PERIODIC = {
    "form_10_k": {"large_accelerated": 60, "accelerated": 75, "non_accelerated": 90},
    "form_10_q": {"large_accelerated": 40, "accelerated": 40, "non_accelerated": 45},
}
BUSINESS = {"form_8_k": 4, "form_4": 2, "tender_offer_shortest": 20, "tender_offer_after_price_change": 10, "form_1_u": 4}
CALENDAR = {"form_3": 10, "form_d": 15, "form_5": 45}


def filing_deadline(kind, start_date, filer_status=None):
    d = _date(start_date, "start_date")
    if kind in PERIODIC:
        if filer_status is None:
            raise need("Is the company a large accelerated, accelerated or non-accelerated filer?", "filer_status")
        days = PERIODIC[kind][filer_status]
        due = next_business_day(d + timedelta(days=days))
        extra = 15 if kind == "form_10_k" else 5
        late = next_business_day(due + timedelta(days=extra))
        return {
            "result": {"due": due, "due_with_form_12b_25": late},
            "steps": [
                f"{days} days after {d} = {d + timedelta(days=days)}, moved to the next working day if needed: {due}",
                f"Form 12b-25, filed within one working day after the due date, gives {extra} more days: {late}",
            ],
            "assumptions": [DAYS_NOTE, "No Form 10-Q is due for the last quarter of the year."],
        }
    if kind in BUSINESS:
        days, due = BUSINESS[kind], add_business_days(d, BUSINESS[kind])
        text = f"{days} working days after {d} = {due}"
    else:
        days, due = CALENDAR[kind], next_business_day(d + timedelta(days=CALENDAR[kind]))
        text = f"{days} days after {d}, moved to the next working day if needed = {due}"
    if kind.startswith("tender"):
        # the day the offer starts counts as the first working day
        due = add_business_days(d, days - 1) if is_business_day(d) else due
        text = f"{days} working days, counting {d} as the first = {due}. The offer may end at the end of that day"
    return {"result": {"due": due}, "steps": [text], "assumptions": [DAYS_NOTE]}


def ownership_report(percent, holder, event_date, event="crossed_5"):
    d, steps = _date(event_date, "event_date"), []
    if percent <= 5 and event in ("crossed_5", "crossed_10"):
        return {"result": {"form": "none"}, "steps": [f"{percent}% is not more than 5%, so no report is due"]}
    if event == "crossed_10" and percent <= 10:
        raise invalid("The event says that 10% was passed, but the percent is not above 10.")
    too_big = holder == "passive" and percent >= 20
    if holder == "active" or too_big or event == "no_longer_passive":
        first = event in ("crossed_5", "no_longer_passive") or too_big
        form, days = ("Schedule 13D", 5) if first else ("Schedule 13D amendment", 2)
        due = add_business_days(d, days)
        if too_big:
            steps.append("A passive investor with 20% or more must use Schedule 13D")
        steps.append(f"{form}: {days} working days after {d} = {due}")
    else:
        form = "Schedule 13G" if event == "crossed_5" else "Schedule 13G amendment"
        if holder == "passive" and event != "important_change":
            days = 5 if event == "crossed_5" else 2
            due = add_business_days(d, days)
            steps.append(f"{form}: {days} working days after {d} = {due}")
        elif holder == "institution" and percent > 10 and event != "important_change":
            end = _month_end(d)
            due = add_business_days(end, 5)
            steps.append(f"{form}, above 10%: 5 working days after the month end {end} = {due}")
        else:
            end = _quarter_end(d)
            due = next_business_day(end + timedelta(days=45))
            steps.append(f"{form}: 45 days after the quarter end {end} = {due}")
    if percent > 10:
        steps.append("Above 10% the holder is also an insider under section 16: Form 3, Form 4 and the short-swing rule")
    return {
        "result": {"form": form, "due": due},
        "steps": steps,
        "assumptions": [
            "The percent counts all shares the holder can vote or sell, alone or in a group, and options that can be used within 60 days.",
            "crossed_10 also stands for later moves of more than 5% by a holder above 10%.",
            DAYS_NOTE,
        ],
    }


def short_swing_profit(trades):
    buys = [t | {"day": _date(t["date"], "date")} for t in trades if t["type"] == "buy"]
    sells = [t | {"day": _date(t["date"], "date")} for t in trades if t["type"] == "sell"]
    border = []

    def match(b, s):
        early, late = sorted((b["day"], s["day"]))
        end = _add_months(early, 6)
        if late in (end - timedelta(days=1), end):
            border.append(f"{early} and {late}")
        return late <= end - timedelta(days=2)

    # Largest total profit: send shares along the best path until no path adds profit (min-cost flow).
    left_b, left_s = [b["shares"] for b in buys], [s["shares"] for s in sells]
    flow = {}
    gain = {
        (i, j): s["price"] - b["price"] for i, b in enumerate(buys) for j, s in enumerate(sells) if match(b, s) and s["price"] > b["price"]
    }
    while True:
        best = {("b", i): (ZERO, None) for i, x in enumerate(left_b) if x > 0}
        changed = True
        while changed:
            changed = False
            for (i, j), g in gain.items():
                if ("b", i) in best and best[("b", i)][0] + g > best.get(("s", j), (Decimal(-1), None))[0]:
                    best[("s", j)], changed = (best[("b", i)][0] + g, ("b", i)), True
                if (
                    flow.get((i, j), ZERO) > 0
                    and ("s", j) in best
                    and best[("s", j)][0] - g > best.get(("b", i), (Decimal("-Infinity"), None))[0]
                ):
                    best[("b", i)], changed = (best[("s", j)][0] - g, ("s", j)), True
        ends = [(v[0], k) for k, v in best.items() if k[0] == "s" and left_s[k[1]] > 0]
        if not ends or max(ends)[0] <= 0:
            break
        node, path = max(ends)[1], []
        while best[node][1] is not None:
            path.append((best[node][1], node))
            node = best[node][1]
        size = min([left_b[node[1]], left_s[path[0][1][1]]] + [flow[(b[1], a[1])] for a, b in path if a[0] == "s"])
        for a, b in path:
            key = (a[1], b[1]) if a[0] == "b" else (b[1], a[1])
            flow[key] = flow.get(key, ZERO) + (size if a[0] == "b" else -size)
        left_b[node[1]] -= size
        left_s[path[0][1][1]] -= size
    rows = [
        {"bought": buys[i]["date"], "sold": sells[j]["date"], "shares": x, "profit": x * gain[(i, j)]}
        for (i, j), x in sorted(flow.items())
        if x > 0
    ]
    notes = [
        "Applies to directors, officers and holders of more than 10%. A 10% holder must own that much just before both trades.",
        "Losses are not set off. Exempt deals, such as grants approved by the board, must be left out.",
    ]
    if border:
        notes.append(
            f"Trades almost exactly six months apart were not matched ({'; '.join(sorted(set(border)))}). 'Less than six months' is read as ending one day before the six months are over. Ask a lawyer."
        )
    return {
        "result": {"profit_to_company": _sum(r["profit"] for r in rows), "matches": rows},
        "steps": [f"{r['shares']} shares bought {r['bought']} and sold {r['sold']}: {r['profit']}" for r in rows]
        or ["No purchase and sale at a profit within six months"],
        "assumptions": notes,
    }


def resale_limit(
    affiliate,
    restricted,
    months_held=None,
    company_reports=True,
    shares_outstanding=None,
    average_weekly_volume=None,
    listed=True,
    sold_in_last_three_months=ZERO,
    planned_shares=None,
    share_price=None,
):
    steps, wait = [], 6 if company_reports else 12
    if restricted:
        if months_held is None:
            raise need("How many months have the shares been held since they were fully paid?", "months_held")
        if months_held < wait:
            return {
                "result": {"may_sell_now": False, "months_to_wait": wait - months_held},
                "steps": [f"Restricted shares must be held for {wait} months. {months_held} have passed"],
                "assumptions": ["Rule 144 (17 CFR 230.144). A sale may still fit another exemption."],
            }
        steps.append(f"Held {months_held} months, at least the {wait} needed")
    if not affiliate:
        return {
            "result": {"may_sell_now": True, "limit": None, "form_144_needed": False},
            "steps": [*steps, "A person who has not been an insider for three months has no volume limit"],
            "assumptions": ["Until one year has passed the company must be up to date with its reports."],
        }
    if shares_outstanding is None or (listed and average_weekly_volume is None):
        raise need(
            "Give the shares outstanding and, for listed shares, the average weekly volume of the last four weeks.",
            "shares_outstanding",
            "average_weekly_volume",
        )
    one = shares_outstanding / 100
    cap = max(one, average_weekly_volume) if listed else one
    left = max(cap - sold_in_last_three_months, ZERO)
    steps.append(
        f"Limit in three months = {'the larger of ' if listed else ''}1% of shares {one}"
        + (f" and weekly volume {average_weekly_volume}" if listed else "")
        + f" = {cap}, less sold {sold_in_last_three_months} = {left}"
    )
    result = {"may_sell_now": left > 0, "limit": left}
    if planned_shares is not None:
        whole = planned_shares + sold_in_last_three_months
        result["plan_fits"] = planned_shares <= left
        if whole <= 5000 and share_price is None:
            raise need("What is the share price? Form 144 is needed above 5,000 shares or $50,000.", "share_price")
        result["form_144_needed"] = whole > 5000 or whole * share_price > 50000
    return {
        "result": result,
        "steps": steps,
        "assumptions": ["Sales must go through a broker in the ordinary way, and the company must be up to date with its reports."],
    }


def crowdfunding_limit(annual_income, net_worth, accredited=False, invested_in_last_12_months=ZERO):
    if accredited:
        return {"result": {"limit": None}, "steps": ["Accredited investors have no limit"]}
    low, high, base = Decimal(2500), Decimal(124000), max(annual_income, net_worth)
    if min(annual_income, net_worth) < high:
        limit, why = max(low, base * 5 / HUNDRED), f"income or net worth is below {high}: the larger of {low} and 5% of {base}"
    else:
        limit, why = min(base / 10, high), f"both are at least {high}: 10% of {base}, at most {high}"
    return {
        "result": {"limit": limit, "still_free": max(limit - invested_in_last_12_months, ZERO)},
        "steps": [f"{why} = {limit}", f"Less invested in the last 12 months {invested_in_last_12_months}"],
        "assumptions": [
            "Limits of 17 CFR 227.100 as adjusted in September 2022. The next adjustment is due around 2027, so check.",
            "Net worth leaves out the main home. Spouses may count income and net worth together.",
        ],
    }


# --- Boards of listed companies --------------------------------------------------------------------


def director_independence(
    exchange,
    employee_in_last_3_years=False,
    highest_pay_in_12_months=ZERO,
    audit_link_in_last_3_years=False,
    interlocking_pay_committee=False,
    payments_to_other_company=ZERO,
    other_company_revenue=None,
    recipient_revenue=None,
    on_audit_committee=False,
    other_fees_from_company=False,
    holds_over_10_percent=False,
    board_finds_material_link=False,
):
    fails = [
        t
        for t, yes in (
            ("employee, or family member of an executive officer, in the last three years", employee_in_last_3_years),
            (
                f"received {highest_pay_in_12_months}, more than $120,000 in 12 months, besides board fees",
                highest_pay_in_12_months > 120000,
            ),
            ("link to the company's auditor in the last three years", audit_link_in_last_3_years),
            ("an executive of the company sits on the pay committee of the director's employer", interlocking_pay_committee),
            ("the board finds another important link", board_finds_material_link),
        )
        if yes
    ]
    steps = []
    if payments_to_other_company:
        revenue = other_company_revenue if exchange == "nyse" else recipient_revenue
        if revenue is None:
            raise need(
                "What is the yearly revenue of the " + ("other company?" if exchange == "nyse" else "company that received the payments?"),
                "other_company_revenue" if exchange == "nyse" else "recipient_revenue",
            )
        cap = max(MILLION, revenue * 2 / HUNDRED) if exchange == "nyse" else max(Decimal(200000), revenue * 5 / HUNDRED)
        steps.append(f"Payments of {payments_to_other_company} against a limit of {cap}")
        if payments_to_other_company > cap:
            fails.append("payments to or from the director's company are above the limit")
    if on_audit_committee:
        if other_fees_from_company:
            fails.append("audit committee: takes other fees from the company (Rule 10A-3)")
        if holds_over_10_percent:
            steps.append("Holds more than 10%: outside the safe harbour for audit committee members, so look closer")
    return {
        "result": {"independent": not fails, "reasons": fails},
        "steps": [*steps, *(fails or ["None of the tests is failed"])],
        "assumptions": ["The board must still decide and disclose that no important link exists. The tests also cover close family."],
    }


def board_check(exchange, directors, controlled_company=False):
    count, free = len(directors), [d for d in directors if d["independent"]]
    tests = []

    def test(name, ok, why):
        tests.append({"test": name, "passed": bool(ok), "detail": why})

    if not controlled_company:
        test("Most directors are independent", len(free) * 2 > count, f"{len(free)} of {count}")
    audit = [d for d in directors if d.get("audit_committee")]
    test("Audit committee has at least three members", len(audit) >= 3, f"{len(audit)}")
    test(
        "Audit committee is fully independent",
        audit and all(d["independent"] for d in audit),
        f"{sum(d['independent'] for d in audit)} of {len(audit)}",
    )
    test(
        "Audit committee has a financial expert", any(d.get("financial_expert") for d in audit), "accounting or financial management skill"
    )
    if not controlled_company:
        pay = [d for d in directors if d.get("compensation_committee")]
        least = 2 if exchange == "nasdaq" else 1
        test(
            f"Pay committee: at least {least}, all independent",
            len(pay) >= least and all(d["independent"] for d in pay),
            f"{len(pay)} members",
        )
        if exchange == "nyse":
            pick = [d for d in directors if d.get("nominating_committee")]
            test("Nominating committee is fully independent", pick and all(d["independent"] for d in pick), f"{len(pick)} members")
    return {
        "result": {"complies": all(t["passed"] for t in tests), "tests": tests},
        "steps": [f"{t['test']}: {'yes' if t['passed'] else 'NO'} ({t['detail']})" for t in tests],
        "assumptions": [
            "New listings have up to one year to comply, and small companies on Nasdaq have lighter rules. Foreign companies may follow home rules, except for the audit committee."
        ]
        + (
            [
                "A controlled company (over 50% of votes with one holder) need not have a mostly independent board or independent pay and nominating committees."
            ]
            if controlled_company
            else []
        )
        + (["On Nasdaq independent directors may choose nominees without a committee."] if exchange == "nasdaq" else []),
    }


# --- Competition -----------------------------------------------------------------------------------

HSR = [  # in force from, thresholds in millions, fees by size of deal in millions
    (
        date(2025, 2, 21),
        {"small": "25.3", "deal": "126.4", "large": "252.9", "always": "505.8"},
        [("179.4", 30000), ("555.5", 105000), ("1111", 265000), ("2222", 425000), ("5555", 850000), (None, 2390000)],
    ),
    (
        date(2026, 2, 17),
        {"small": "26.8", "deal": "133.9", "large": "267.8", "always": "535.5"},
        [("189.6", 35000), ("586.9", 110000), ("1174", 275000), ("2347", 440000), ("5869", 875000), (None, 2460000)],
    ),
]


def merger_notification(
    deal_value,
    closing_date,
    buyer_sales=None,
    buyer_assets=None,
    target_sales=None,
    target_assets=None,
    target_makes_goods=True,
    cash_tender_or_bankruptcy=False,
):
    d = _date(closing_date, "closing_date")
    live = [x for x in HSR if x[0] <= d]
    if not live:
        raise Stop("not_covered", "Only the thresholds in force since 21 February 2025 are stored.")
    begins, raw, fees = live[-1]
    if d >= date(begins.year + 1, 2, 1) and begins == HSR[-1][0]:
        raise Stop("not_covered", f"The thresholds change each February. Those for {d.year} are not stored, so look them up at ftc.gov.")
    t = {k: Decimal(v) * MILLION for k, v in raw.items()}
    steps = [f"Limits in force from {begins}: deal {t['deal']}, always above {t['always']}"]
    if deal_value <= t["deal"]:
        need_it, why = False, f"{deal_value} is not above {t['deal']}"
    elif deal_value > t["always"]:
        need_it, why = True, f"{deal_value} is above {t['always']}, whatever the size of the parties"
    else:
        if None in (buyer_sales, buyer_assets, target_sales, target_assets):
            raise need(
                "The deal is in the middle band, so the size of the parties matters. Give yearly sales and total assets of both groups.",
                "buyer_sales",
                "buyer_assets",
                "target_sales",
                "target_assets",
            )
        buyer, target = max(buyer_sales, buyer_assets), max(target_sales, target_assets)
        small_target = target if target_makes_goods else target_assets
        need_it = (buyer >= t["large"] and small_target >= t["small"]) or (target >= t["large"] and buyer >= t["small"])
        why = f"buyer {buyer}, target {target}: one side must reach {t['large']} and the other {t['small']}"
    steps.append(why)
    result = {"filing_needed": need_it}
    if need_it:
        fee = next(f for top, f in fees if top is None or deal_value < Decimal(top) * MILLION)
        result |= {"filing_fee": fee, "waiting_period_days": 15 if cash_tender_or_bankruptcy else 30}
        steps.append(
            f"Fee {fee}. The parties must wait {result['waiting_period_days']} days before closing, longer if the agency asks for more papers"
        )
    return {
        "result": result,
        "steps": steps,
        "assumptions": [
            "Exemptions exist, for example for ordinary goods, some land, and up to 10% held only as an investment.",
            "The limits depend on the closing date and the fee on the date of filing. Both are taken as the same period.",
            "The longer filing form of 2025 was struck down by a court in February 2026. Check which form the FTC accepts.",
        ],
    }


def market_concentration(shares, merging=()):
    whole = _sum(s["percent"] for s in shares)
    if whole > 100:
        raise invalid(f"The shares add up to {whole}%.")
    by = {s["name"]: s["percent"] for s in shares}
    before = _sum(p * p for p in by.values())
    result, steps = {"hhi": before}, [f"HHI = sum of squared shares = {before}"]
    if merging:
        if len(merging) < 2 or any(m not in by for m in merging):
            raise invalid("Name at least two companies from the list that merge.")
        joint = _sum(by[m] for m in merging)
        after = before - _sum(by[m] ** 2 for m in merging) + joint**2
        change = after - before
        flagged = change > 100 and (after > 1800 or joint > 30)
        result |= {"hhi_after": after, "change": change, "merged_share_percent": joint, "presumed_harmful": flagged}
        steps += [
            f"After the merger = {after}, a change of {change}",
            "Presumed harmful: " + (f"yes, change above 100 and HHI above 1,800 or share above 30% ({joint}%)" if flagged else "no"),
        ]
    level = result.get("hhi_after", before)
    result["market"] = "highly concentrated" if level > 1800 else "moderately concentrated" if level >= 1000 else "not concentrated"
    notes = ["Merger Guidelines of December 2023. The presumption can be answered with evidence on entry, buyers' power or a failing firm."]
    if whole < 100:
        notes.append(f"{100 - whole}% of the market is not listed. Small companies add little, but the true HHI is a bit higher.")
    return {"result": result, "steps": steps, "assumptions": notes}


# --- Banks and insurers ----------------------------------------------------------------------------


def bank_capital(
    common_equity_tier_1,
    average_assets,
    additional_tier_1=ZERO,
    tier_2=ZERO,
    risk_weighted_assets=None,
    exposures=(),
    tangible_equity=None,
    buffer_percent=Decimal("2.5"),
):
    steps = []
    if risk_weighted_assets is None:
        if not exposures:
            raise need("Give the risk-weighted assets, or the exposures with their risk weights.", "risk_weighted_assets", "exposures")
        risk_weighted_assets = _sum(
            x["amount"] * x.get("conversion_percent", HUNDRED) / HUNDRED * x["risk_weight_percent"] / HUNDRED for x in exposures
        )
        steps.append(f"Risk-weighted assets = {risk_weighted_assets}")
    tier1 = common_equity_tier_1 + additional_tier_1
    whole = tier1 + tier_2
    ratio = {
        "common_equity_tier_1": common_equity_tier_1 / risk_weighted_assets * 100,
        "tier_1": tier1 / risk_weighted_assets * 100,
        "total": whole / risk_weighted_assets * 100,
        "leverage": tier1 / average_assets * 100,
    }
    steps += [f"{k.replace('_', ' ')} ratio = {v}%" for k, v in ratio.items()]
    limits = (
        ("well capitalised", {"common_equity_tier_1": "6.5", "tier_1": "8", "total": "10", "leverage": "5"}),
        ("adequately capitalised", {"common_equity_tier_1": "4.5", "tier_1": "6", "total": "8", "leverage": "4"}),
        ("undercapitalised", {"common_equity_tier_1": "3", "tier_1": "4", "total": "6", "leverage": "3"}),
    )
    category = next((name for name, low in limits if all(ratio[k] >= Decimal(v) for k, v in low.items())), "significantly undercapitalised")
    if tangible_equity is not None and tangible_equity / average_assets * 100 <= 2:
        category = "critically undercapitalised"
    spare = min(ratio["common_equity_tier_1"] - Decimal("4.5"), ratio["tier_1"] - 6, ratio["total"] - 8)
    part = spare / buffer_percent if buffer_percent else Decimal(2)
    payout = None if part > 1 else 60 if part > Decimal("0.75") else 40 if part > Decimal("0.5") else 20 if part > Decimal("0.25") else 0
    steps += [
        f"Category: {category}",
        f"Buffer above the minimums = {max(spare, ZERO)}% against {buffer_percent}%: "
        + (
            "no limit on dividends and bonuses"
            if payout is None
            else f"dividends, buybacks and bonuses at most {payout}% of eligible income"
        ),
    ]
    return {
        "result": {
            "ratios_percent": ratio,
            "risk_weighted_assets": risk_weighted_assets,
            "category": category,
            "capital_buffer_percent": spare,
            "payout_limit_percent": payout,
        },
        "steps": steps,
        "assumptions": [
            "US rules for insured banks. Large groups also have stress test, surcharge and supplementary leverage requirements.",
            "Small banks that opt in only need a leverage ratio above 8% (9% before 1 July 2026).",
            "New capital rules adopted on 10 December 2026 change risk weights from 1 January 2028.",
        ],
    }


def deposit_insurance(accounts, limit=Decimal(250000)):
    groups, steps = {}, []
    for a in accounts:
        kind, owners = a["category"], a["owners"]
        if kind == "joint" and len(owners) < 2:
            raise invalid("A joint account needs at least two owners.")
        if kind == "trust" and not a.get("beneficiaries"):
            raise need("Who are the beneficiaries of the trust or payable-on-death account?", "beneficiaries")
        for o in owners:
            g = groups.setdefault((o, kind), {"amount": ZERO, "beneficiaries": set()})
            g["amount"] += a["amount"] / len(owners)
            g["beneficiaries"] |= set(a.get("beneficiaries", ()))
    rows = []
    for (owner, kind), g in groups.items():
        cap = limit * min(len(g["beneficiaries"]), 5) if kind == "trust" else limit
        safe = min(g["amount"], cap)
        rows.append(
            {"owner": owner, "category": kind, "amount": g["amount"], "limit": cap, "insured": safe, "not_insured": g["amount"] - safe}
        )
        steps.append(f"{owner}, {kind}: {g['amount']} against {cap}")
    return {
        "result": {"insured": _sum(r["insured"] for r in rows), "not_insured": _sum(r["not_insured"] for r in rows), "groups": rows},
        "steps": steps,
        "assumptions": [
            "All accounts are at one FDIC-insured bank. Shares, funds, bonds, crypto and safe deposit boxes are not covered.",
            "Trust accounts: the limit for each owner is $250,000 for each beneficiary, at most five.",
        ],
        "checks": [
            check_equal("All deposits are counted", money(_sum(r["amount"] for r in rows)), money(_sum(a["amount"] for a in accounts)))
        ],
    }


def insurer_capital(total_adjusted_capital, authorized_control_level=None, risk_charges=None, combined_ratio_percent=None):
    steps = []
    if authorized_control_level is None:
        if risk_charges is None:
            raise need("Give the authorized control level, or the risk charges.", "authorized_control_level", "risk_charges")
        whole = risk_charges.get("affiliates", ZERO) + _sum(x * x for k, x in risk_charges.items() if k != "affiliates").sqrt()
        authorized_control_level = whole / 2
        steps.append(
            f"Risk-based capital = affiliates {risk_charges.get('affiliates', ZERO)} + square root of the squared other charges = {whole}. Half of it is the authorized control level"
        )
    ratio = total_adjusted_capital / authorized_control_level * 100
    trend = 200 <= ratio < 300 and combined_ratio_percent is not None and combined_ratio_percent > 120
    level = (
        "company action level" if trend
        else "no action" if ratio >= 200
        else "company action level" if ratio >= 150
        else "regulatory action level" if ratio >= 100
        else "authorized control level" if ratio >= 70
        else "mandatory control level"
    )  # fmt: skip
    does = {
        "no action": "nothing is required",
        "company action level": "the insurer must send a plan to the regulator",
        "regulatory action level": "a plan, and the regulator examines and can give orders",
        "authorized control level": "the regulator may take control",
        "mandatory control level": "the regulator must take control",
    }[level]
    steps.append(f"Ratio = {total_adjusted_capital} / {authorized_control_level} = {ratio}%: {level}, {does}")
    return {
        "result": {"ratio_percent": ratio, "level": level, "authorized_control_level": authorized_control_level, "consequence": does},
        "steps": steps,
        "assumptions": [
            "NAIC model law on risk-based capital, as adopted by the states. The trend test here is the one for property insurers (combined ratio above 120%)."
        ],
    }


# --- Bankruptcy ------------------------------------------------------------------------------------


def reorganisation_plan(classes, small_business=False):
    rows, steps = [], []
    for c in classes:
        name, paid = c["name"], c["paid_percent"]
        if not c.get("impaired", True):
            rows.append({"name": name, "accepted": True, "by": "not impaired"})
            continue
        if paid == 0:
            rows.append({"name": name, "accepted": False, "by": "gets nothing"})
            continue
        voted = c.get("amount_for", ZERO) + c.get("amount_against", ZERO)
        if not voted:
            raise need(f"How did the class {name!r} vote (amounts and numbers of claims for and against)?", "amount_for", "amount_against")
        amount_ok = c.get("amount_for", ZERO) * 3 >= voted * 2
        people = c.get("number_for", ZERO) + c.get("number_against", ZERO)
        if c["kind"] != "equity" and not people:
            raise need(f"How many creditors in {name!r} voted for and against?", "number_for", "number_against")
        number_ok = c["kind"] == "equity" or c.get("number_for", ZERO) * 2 > people
        rows.append({"name": name, "accepted": amount_ok and number_ok, "by": "vote"})
        steps.append(
            f"{name}: {c.get('amount_for', ZERO)} of {voted} by amount"
            + ("" if c["kind"] == "equity" else f", {c.get('number_for', ZERO)} of {people} by number")
            + f": {'accepted' if amount_ok and number_ok else 'rejected'}"
        )
    problems = []
    for c, r in zip(classes, rows):
        if not r["accepted"] or c.get("amount_against"):
            if "liquidation_percent" not in c and c.get("impaired", True):
                raise need(f"What would {c['name']!r} get if the company were wound up, in percent?", "liquidation_percent")
            if c.get("impaired", True) and c["paid_percent"] < c["liquidation_percent"]:
                problems.append(
                    f"{c['name']} gets {c['paid_percent']}%, less than the {c['liquidation_percent']}% from winding up (best interests test)"
                )
    refused = [i for i, r in enumerate(rows) if not r["accepted"]]
    way = "all classes accept"
    if refused:
        way = "against the will of some classes (cramdown)"
        if not small_business and not any(
            r["accepted"] and r["by"] == "vote" and not c.get("only_insiders") for c, r in zip(classes, rows)
        ):
            problems.append("no impaired class of outsiders has accepted")
        for i in refused:
            c = classes[i]
            if c["paid_percent"] > 100:
                problems.append(f"{c['name']} would get more than it is owed")
            if c["kind"] == "secured" and c["paid_percent"] < 100:
                problems.append(f"{c['name']}: secured creditors must keep their lien and get the full value of it")
            lower = [x["name"] for x in classes[i + 1 :] if x["paid_percent"] > 0]
            if c["kind"] != "secured" and c["paid_percent"] < 100 and lower and not small_business:
                problems.append(
                    f"{c['name']} is not paid in full while lower classes get something: {', '.join(lower)} (absolute priority)"
                )
            if c["kind"] != "secured":
                above = [x for x in classes[:i] if x["paid_percent"] > 100]
                problems += [f"{x['name']} would get more than it is owed" for x in above]
    return {
        "result": {"can_be_confirmed": not problems, "way": way, "classes": rows, "problems": problems},
        "steps": steps + ([f"Problem: {p}" for p in problems] or ["No problem found with these tests"]),
        "assumptions": [
            "List the classes from the highest rank to the lowest. A class accepts with two thirds of the amount and more than half of the number that vote.",
            "The court also checks good faith, that the plan can work, and that administrative and tax claims are paid.",
            *(
                [
                    "In subchapter V the owners may keep their shares if all spare income of three to five years goes to creditors. Debts may be up to $7.5 million in cases filed from 10 November 2026 ($3,424,000 before)."
                ]
                if small_business
                else []
            ),
        ],
    }


# --- Investment funds and trusts -------------------------------------------------------------------


def fund_limits(total_assets, holdings, bank_debt=ZERO, other_liabilities=ZERO, qualifying_income_percent=None):
    big, tests, used = [], [], ZERO
    for h in holdings:
        share = h["value"] / total_assets * 100
        safe = h.get("cash_or_government", False)
        fits = safe or (share <= 5 and h.get("percent_of_votes", ZERO) <= 10)
        used += h["value"] if fits else ZERO
        if not safe:
            big.append((share, h, fits))
    held = _sum(h["value"] for h in holdings)
    if held > total_assets:
        raise invalid("The holdings are worth more than the total assets.")
    ok_part = used / total_assets * 100

    def test(name, ok, why):
        tests.append({"test": name, "passed": bool(ok), "detail": why})

    test("Diversified fund: 75% of assets in small holdings, cash or government bonds", ok_part >= 75, f"{ok_part}%")
    test("Tax: 50% of assets in small holdings, cash or government bonds", ok_part >= 50, f"{ok_part}%")
    top = max((s for s, _, _ in big), default=ZERO)
    test("Tax: no more than 25% in one company", top <= 25, f"largest {top}%")
    illiquid = _sum(h["value"] for h in holdings if h.get("illiquid")) / (total_assets - other_liabilities - bank_debt) * 100
    test("At most 15% of net assets hard to sell", illiquid <= 15, f"{illiquid}%")
    if bank_debt:
        cover = (total_assets - other_liabilities) / bank_debt * 100
        test("Assets cover bank debt three times", cover >= 300, f"{cover}%")
    if qualifying_income_percent is not None:
        test("Tax: 90% of income from investments", qualifying_income_percent >= 90, f"{qualifying_income_percent}%")
    return {
        "result": {"all_passed": all(t["passed"] for t in tests), "tests": tests},
        "steps": [f"{t['test']}: {'yes' if t['passed'] else 'NO'} ({t['detail']})" for t in tests],
        "assumptions": [
            "Small holding: at most 5% of the fund's assets and 10% of the company's votes. US open-end fund (1940 Act s.5(b) and 18(f), Rule 22e-4, tax code s.851).",
            "A fund may choose to be non-diversified, but the tax tests still apply each quarter.",
        ],
    }


TRUST = {  # where each item goes: share of income
    "interest": 1, "cash_dividend": 1, "rent": 1, "business_income": 1, "sale_of_asset": 0, "stock_split_or_stock_dividend": 0, "insurance_on_principal": 0, "liquidating_distribution": 0,
    "ordinary_repairs": 1, "property_tax": 1, "insurance_premium": 1, "interest_paid": 1, "capital_improvement": 0, "loan_principal_paid": 0, "estate_tax": 0, "tax_on_gains": 0, "tax_on_income": 1,
    "trustee_fee": Decimal("0.5"), "accounting_and_court_costs": Decimal("0.5"),
}  # fmt: skip
TRUST_RECEIPTS = {
    "interest",
    "cash_dividend",
    "rent",
    "business_income",
    "sale_of_asset",
    "stock_split_or_stock_dividend",
    "insurance_on_principal",
    "liquidating_distribution",
    "royalty",
}


def trust_accounts(
    items, opening_principal=ZERO, royalty_income_percent=None, unitrust_percent=None, average_value=None, paid_to_income_beneficiary=ZERO
):
    income, principal, rows = ZERO, ZERO, []
    for x in items:
        kind = x["kind"]
        if "income_percent" in x:
            part = x["income_percent"] / HUNDRED
        elif kind == "royalty":
            if royalty_income_percent is None:
                raise need(
                    "How much of the royalty is income? The deed or state law decides (the older uniform act says 10%).",
                    "royalty_income_percent",
                )
            part = royalty_income_percent / HUNDRED
        else:
            part = Decimal(TRUST[kind])
        sign = 1 if kind in TRUST_RECEIPTS else -1
        a, b = money(sign * x["amount"] * part), sign * x["amount"] - money(sign * x["amount"] * part)
        income, principal = income + a, principal + b
        rows.append({"name": x.get("name", kind), "income": a, "principal": b})
    due, steps = income, [f"{r['name']}: income {r['income']}, principal {r['principal']}" for r in rows]
    if unitrust_percent is not None:
        if average_value is None:
            raise need("What is the average value of the trust, usually over three years?", "average_value")
        due = average_value * unitrust_percent / HUNDRED
        steps.append(f"Unitrust: {unitrust_percent}% x {average_value} = {due} goes to the income beneficiary, whatever the income is")
        principal, income = principal + income - due, due
    return {
        "result": {
            "net_income": income,
            "change_in_principal": principal,
            "closing_principal": opening_principal + principal,
            "due_to_income_beneficiary": due - paid_to_income_beneficiary,
            "items": rows,
        },
        "steps": steps,
        "assumptions": [
            "The trust deed comes first. Without it, the uniform acts on principal and income apply as adopted by the state.",
            "Put a sale at its full price only if the asset sold leaves principal at its old value outside these items. Otherwise give just the gain.",
        ],
    }
