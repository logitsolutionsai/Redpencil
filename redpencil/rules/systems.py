"""Data, information systems and security (CAF-3)."""

from decimal import Decimal
from itertools import combinations

from redpencil.engine import invalid, money, need
from redpencil.rules import quant

ZERO, ONE, HUNDRED = Decimal(0), Decimal(1), Decimal(100)


# --- Database design -------------------------------------------------------------------------------


def _closure(start, rules):
    """Every field that follows from `start`."""
    known, grew = set(start), True
    while grew:
        grew = False
        for left, right in rules:
            if left <= known and not right <= known:
                known |= right
                grew = True
    return known


def _candidate_keys(fields, rules):
    on_right = set().union(*(r - left for left, r in rules)) if rules else set()
    on_left = set().union(*(left for left, _ in rules)) if rules else set()
    core = [f for f in fields if f not in on_right]
    middle = [f for f in fields if f in on_right and f in on_left]
    if len(middle) > 16:
        raise invalid("Too many linked fields to search every key. Split the table first.")
    keys = []
    for size in range(len(middle) + 1):
        for extra in combinations(middle, size):
            key = frozenset(core) | set(extra)
            if not any(k <= key for k in keys) and _closure(key, rules) >= set(fields):
                keys.append(key)
    return keys


def _minimal_cover(rules):
    single = [(left, a) for left, right in rules for a in sorted(right - left)]
    as_sets = lambda rs: [(left, {a}) for left, a in rs]
    for i, (left, a) in enumerate(single):
        for f in sorted(left):
            smaller = single[i][0] - {f}
            if smaller and a in _closure(smaller, as_sets(single)):
                single[i] = (smaller, a)
    single = list(dict.fromkeys(single))
    for rule in list(single):
        rest = [r for r in single if r != rule]
        if rule[1] in _closure(rule[0], as_sets(rest)):
            single = rest
    return single


def normal_form(fields, dependencies):
    if len(set(fields)) != len(fields):
        raise invalid("A field is listed twice.")
    rules = []
    for d in dependencies:
        left, right = frozenset(d["from"]), set(d["to"])
        unknown = (left | right) - set(fields)
        if unknown:
            raise invalid(f"Not in the list of fields: {', '.join(sorted(unknown))}.")
        rules.append((left, right))
    order = {f: i for i, f in enumerate(fields)}
    show = lambda s: sorted(s, key=order.get)
    keys = _candidate_keys(fields, rules)
    in_a_key = set().union(*keys)
    partial, indirect, beyond = [], [], []
    for key in keys:
        for f in show(key):
            part = key - {f}
            for a in show(_closure(part, rules) - part - in_a_key):
                text = f"{', '.join(show(part)) or 'nothing'} -> {a} (part of a key)"
                if text not in partial:
                    partial.append(text)
    for left, right in rules:
        if _closure(left, rules) >= set(fields):
            continue
        for a in show(right - left):
            text = f"{', '.join(show(left))} -> {a}"
            (beyond if a in in_a_key else indirect).append(text)
    form = "1NF" if partial else "2NF" if indirect else "3NF" if beyond else "BCNF"
    groups = {}
    for left, a in _minimal_cover(rules):
        groups.setdefault(left, set()).add(a)
    tables = [(set(left) | right, left) for left, right in groups.items()]
    if not any(_closure(t, rules) >= set(fields) for t, _ in tables):
        first = min(keys, key=lambda k: (len(k), [order[f] for f in show(k)]))
        tables.append((set(first), first))
    kept = [t for i, t in enumerate(tables) if not any(t[0] < o[0] or (t[0] == o[0] and j < i) for j, o in enumerate(tables))]
    others = lambda t, k: [
        show(o) for o in dict.fromkeys(frozenset(left) for left in groups) if o != frozenset(k) and o <= t and _closure(o, rules) >= t
    ]
    return {
        "result": {
            "candidate_keys": [show(k) for k in keys],
            "normal_form": form,
            "breaks_2nf": partial,
            "breaks_3nf": indirect,
            "breaks_bcnf": beyond,
            "third_normal_form_tables": [{"key": show(k), "other_keys": others(t, k), "fields": show(t)} for t, k in kept],
        },
        "steps": [f"Candidate keys: {'; '.join('(' + ', '.join(show(k)) + ')' for k in keys)}", f"The table is in {form}."]
        + [f"Table with key ({', '.join(show(k))}): {', '.join(show(t))}" for t, k in kept],
        "assumptions": ["Each field holds one value, so the table is at least in 1NF.", "The dependencies given are complete."],
    }


def model_quality(true_positive, false_positive, false_negative, true_negative):
    total = true_positive + false_positive + false_negative + true_negative
    if total == 0:
        raise invalid("There are no cases.")
    share = lambda a, b: None if b == 0 else a / b * 100
    precision, recall = share(true_positive, true_positive + false_positive), share(true_positive, true_positive + false_negative)
    f1 = share(2 * true_positive, 2 * true_positive + false_positive + false_negative)
    majority = max(true_positive + false_negative, true_negative + false_positive) / total * 100
    accuracy = (true_positive + true_negative) / total * 100
    notes = ["A blank measure cannot be worked out, because there are no such cases."] if None in (precision, recall, f1) else []
    if accuracy <= majority:
        notes.append(f"Always guessing the larger group would be right {money(majority)}% of the time, so accuracy says little here.")
    return {
        "result": {
            "accuracy_percent": accuracy,
            "precision_percent": precision,
            "recall_percent": recall,
            "specificity_percent": share(true_negative, true_negative + false_positive),
            "f1_percent": f1,
            "always_guess_larger_group_percent": majority,
        },
        "steps": [
            f"Accuracy = ({true_positive} + {true_negative}) / {total}",
            f"Precision = {true_positive} / {true_positive + false_positive}",
            f"Recall = {true_positive} / {true_positive + false_negative}",
        ],
        "assumptions": notes,
    }


# --- Systems ---------------------------------------------------------------------------------------


def investment_return(costs, benefits, discount_rate_percent=None):
    if len(costs) != len(benefits):
        raise invalid("Give costs and benefits for the same periods, starting with time 0.")
    cost, benefit = sum(costs, ZERO), sum(benefits, ZERO)
    if cost <= 0:
        raise invalid("Total cost must be above zero.")
    flows = [b - c for b, c in zip(benefits, costs)]
    out = {
        "total_cost_of_ownership": money(cost),
        "total_benefits": money(benefit),
        "net_benefit": money(benefit - cost),
        "return_on_investment_percent": (benefit - cost) / cost * 100,
        "net_flows": [money(f) for f in flows],
    }
    steps = [f"ROI = ({benefit} - {cost}) / {cost} = {out['return_on_investment_percent']}%"]
    running = ZERO
    out["payback_years"] = None
    for year, flow in enumerate(flows):
        if running < 0 <= running + flow:
            out["payback_years"] = year - 1 + -running / flow
        running += flow
        if running < 0:
            out["payback_years"] = None
    if flows[0] >= 0 and min(sum(flows[: i + 1], ZERO) for i in range(len(flows))) >= 0:
        out["payback_years"] = ZERO
    if discount_rate_percent is not None:
        out["npv"] = quant.npv(discount_rate_percent, flows)["result"]["npv"]
        steps.append(f"NPV at {discount_rate_percent}% = {out['npv']}")
    return {
        "result": out,
        "steps": steps,
        "assumptions": ["Period 0 is now, then one figure for each year. Benefits that cannot be measured in money are left out."],
    }


def availability(parts, hours_in_period=Decimal(8760)):
    whole, rows = ONE, []
    for p in parts:
        percent, up, repair, copies = (
            p.get("availability_percent"),
            p.get("hours_between_failures"),
            p.get("hours_to_repair"),
            p.get("copies", 1),
        )
        if (percent is None) == (up is None or repair is None):
            raise need(
                f"{p['name']}: give either the availability or both the hours between failures and the hours to repair.",
                "availability_percent",
            )
        one = percent / HUNDRED if percent is not None else up / (up + repair)
        together = 1 - (1 - one) ** copies
        whole *= together
        rows.append({"name": p["name"], "one_copy_percent": one * 100, "with_copies_percent": together * 100})
    return {
        "result": {"parts": rows, "system_availability_percent": whole * 100, "expected_downtime_hours": (1 - whole) * hours_in_period},
        "steps": [f"{r['name']}: {r['with_copies_percent']}%" for r in rows] + [f"All parts are needed, so multiply: {whole * 100}%"],
        "assumptions": ["Failures are independent. One working copy of a part is enough, and switching over takes no time."],
    }


def loss_expectancy(asset_value, exposure_percent, times_a_year, control=None):
    single = asset_value * exposure_percent / HUNDRED
    yearly = single * times_a_year
    out = {"single_loss": money(single), "yearly_loss": money(yearly)}
    steps = [
        f"One event: {asset_value} x {exposure_percent}% = {money(single)}",
        f"A year: {money(single)} x {times_a_year} = {money(yearly)}",
    ]
    if control:
        after = asset_value * control.get("exposure_percent", exposure_percent) / HUNDRED * control.get("times_a_year", times_a_year)
        value = yearly - after - control["yearly_cost"]
        out |= {"yearly_loss_with_control": money(after), "yearly_value_of_control": money(value), "worth_buying": value > 0}
        steps.append(f"Value of the control = {money(yearly)} - {money(after)} - {control['yearly_cost']} = {money(value)}")
    return {
        "result": out,
        "steps": steps,
        "assumptions": ["Loss of reputation and legal duties can justify a control that does not pay in money."] if control else [],
    }
