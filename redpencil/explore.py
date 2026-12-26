"""Asks questions about any stored rule: what input gives this answer, what if, and which input matters most.

Nothing here knows any finance. Every answer is found by running the rule itself, and a goal counts as reached only when
the rule, run again with the input that was found, gives it.
"""

import math
import time
from itertools import product

from redpencil import engine
from redpencil.engine import Stop, invalid
from redpencil.work import _numbers

MAX_ROWS, SECONDS, STEP = 200, 10, 10


def _get(inputs, path):
    for part in path.split("."):
        try:
            inputs = inputs[int(part)] if isinstance(inputs, list) else inputs[part]
        except (KeyError, IndexError, ValueError, TypeError):
            return None
    return inputs


def _put(inputs, path, value):
    """A copy of the inputs with one value changed."""
    key, _, rest = path.partition(".")
    if isinstance(inputs, list):
        if not key.isdigit() or int(key) >= len(inputs):
            raise invalid(f"There is no item {key!r} in the list.")
        return [(_put(v, rest, value) if rest else value) if i == int(key) else v for i, v in enumerate(inputs)]
    if not isinstance(inputs, dict) or (rest and key not in inputs):
        raise invalid(f"The inputs have nothing called {key!r}.")
    return inputs | {key: _put(inputs[key], rest, value) if rest else value}


def _schema(node, path):
    s = node["inputs"]
    for part in path.split("."):
        s = s.get("items", {}) if part.isdigit() else s.get("properties", {}).get(part, s.get("additionalProperties") or {})
        if not isinstance(s, dict):
            return {}
    return s


class _Rule:
    def __init__(self, rule_id, inputs, take, framework, as_of):
        self.node = engine.load_graph()["nodes"].get(rule_id)
        if self.node is None or self.node["kind"] != "calculation":
            raise Stop("unknown_rule", f"No calculation called {rule_id!r}. Use find_rules.")
        if not isinstance(inputs, dict):
            raise invalid("inputs must map names to values.")
        self.id, self.inputs, self.take = rule_id, inputs, str(take).removeprefix("result.")
        self.framework, self.as_of, self.runs = framework, as_of, 0
        self.deadline = time.monotonic() + SECONDS

    def run(self, changes):
        """(figure or None, status) with some inputs changed."""
        if time.monotonic() > self.deadline:
            raise Stop("too_large", "This rule is too slow for a search. Give a narrower range or fewer values.")
        inputs = self.inputs
        for path, v in changes.items():
            inputs = _put(inputs, path, v)
        self.runs += 1
        out = engine.calculate(self.id, inputs, self.framework, self.as_of)
        if out["status"] != "ok":
            return None, out
        places = dict(_numbers(out["result"]))
        if self.take not in places:
            return None, {"status": "invalid_input", "message": f"take must be one of: {', '.join(list(places)[:40])}."}
        return float(places[self.take]), out


def _grid(rule, path, between):
    """Where to look: the range given, or around the present value, within what the rule accepts."""
    spec, now = _schema(rule.node, path), _get(rule.inputs, path)
    if spec and spec.get("type") not in ("number", "integer", None):
        raise invalid(f"{path} is not a number.")
    low, high = spec.get("minimum", spec.get("exclusiveMinimum", -math.inf)), spec.get("maximum", spec.get("exclusiveMaximum", math.inf))
    if between is not None:
        ok = (
            isinstance(between, (list, tuple))
            and len(between) == 2
            and all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in between)
        )
        if not ok or not between[0] < between[1]:
            raise invalid("between must be [lowest, highest].")
        points = [between[0] + (between[1] - between[0]) * i / 100 for i in range(101)]
    elif isinstance(now, (int, float)) and not isinstance(now, bool) and now:
        points = [now * 10 ** (i / 25) for i in range(-50, 51)] + [-now * 10 ** (i / 5) for i in range(-10, 11)] + [0]
        if "percent" in path:
            points += [i / 2 for i in range(201)]
    elif "percent" in path:
        points = [i / 2 for i in range(-40, 201)]
    else:
        raise Stop("needs_input", f"In what range should {path} be looked for? Give between, as [lowest, highest].", missing=["between"])
    whole = spec.get("type") == "integer"
    points = {round(x) if whole else float(f"{x:.12g}") for x in points if low <= x <= high}
    return sorted(points), whole


def _find(rule, path, target, between):
    if isinstance(target, bool) or not isinstance(target, (int, float)) or not math.isfinite(target):
        raise invalid("target must be a number.")
    points, whole = _grid(rule, path, between)
    slack = max(abs(target) * 1e-6, 2e-6)
    seen, found, jumps, failed = [], [], [], None
    for x in points:
        v, out = rule.run({path: x})
        if v is None:
            failed = out
        seen.append((x, v))
    if all(v is None for _, v in seen):
        return {k: failed[k] for k in ("status", "message", "missing") if k in failed}
    for (a, fa), (b, fb) in zip(seen, [*seen[1:], (None, None)]):
        if fa is None:
            continue
        if abs(fa - target) <= slack:
            if not found or found[-1][1] != a:
                found.append((a, a))
            continue
        if fb is None or abs(fb - target) <= slack or (fa > target) == (fb > target):
            continue
        for _ in range(80):  # between a and b the answer passes the target
            m = (a + b) // 2 if whole else (a + b) / 2
            if m in (a, b):
                break
            fm, _ = rule.run({path: m})
            if fm is None:
                break
            if abs(fm - target) <= slack / 100:
                a = b = m
                fa = fb = fm
                break
            a, fa, b, fb = (m, fm, b, fb) if (fm > target) == (fa > target) else (a, fa, m, fm)
        best, value = min(((a, fa), (b, fb)), key=lambda p: abs(p[1] - target))
        if abs(value - target) <= slack:
            found.append((best, best))
        else:
            jumps.append({"from": {path: a, rule.take: fa}, "to": {path: b, rule.take: fb}})
    out = {"status": "ok" if found else "no_solution", "find": path, "target": target, "looked_between": [points[0], points[-1]]}
    if found:
        answers = []
        for x, _ in found:
            x = float(f"{x:.10g}") if not whole else x
            answers.append({path: x, rule.take: rule.run({path: x})[0]})
        out["answers"] = answers[:20]
        if len(answers) > 1:
            out["note"] = "More than one value gives this answer. Choose the one that makes sense, and say that there are others."
    else:
        values = [v for _, v in seen if v is not None]
        out["message"] = f"No value of {path} in this range gives {target}. {rule.take} runs from {min(values)} to {max(values)}."
    if jumps:
        out["passes_without_reaching"] = jumps[:5]
        if whole:
            out["message"] = f"No whole number gives exactly {target}. passes_without_reaching shows the two on either side."
    return out


def _table(rule, table):
    if not isinstance(table, dict) or not 1 <= len(table) <= 3 or not all(isinstance(v, list) and v for v in table.values()):
        raise invalid("table must map 1 to 3 inputs to lists of values, such as {'rate_percent': [4, 5, 6]}.")
    if math.prod(len(v) for v in table.values()) > MAX_ROWS:
        raise invalid(f"At most {MAX_ROWS} combinations.")
    rows = []
    for values in product(*table.values()):
        change = dict(zip(table, values))
        v, out = rule.run(change)
        rows.append(change | ({rule.take: v} if v is not None else {"status": out["status"], "why": out.get("message", "")[:200]}))
    good = [r for r in rows if rule.take in r]
    return {"status": "ok" if len(good) == len(rows) else "incomplete" if good else rows[0]["status"], "rows": rows}


def _what_matters(rule, base):
    """Moves every number by 10% each way and ranks the effect."""
    rows, skipped = [], []
    for path, x in list(_numbers(rule.inputs))[:60]:
        spec = _schema(rule.node, path)
        x = float(x)
        if not x or "enum" in spec:
            continue
        step = max(1, round(abs(x) * STEP / 100)) if spec.get("type") == "integer" else abs(x) * STEP / 100
        ends = [rule.run({path: round(v) if spec.get("type") == "integer" else v})[0] for v in (x - step, x + step)]
        if None in ends:
            skipped.append(path)
            continue
        rows.append({"input": path, "value": x, "if_lower": ends[0], "if_higher": ends[1], "effect": max(abs(e - base) for e in ends)})
    rows.sort(key=lambda r: -r["effect"])
    out = {"status": "ok", rule.take: base, "moved_by_percent": STEP, "most_important_first": rows[:20]}
    if skipped:
        out["not_tested"] = skipped
    return out


def explore(rule_id, inputs, take, find=None, target=None, between=None, table=None, framework=None, as_of=None):
    """find and target: goal seek. table: what if. Neither: which input matters most."""
    try:
        rule = _Rule(rule_id, inputs, take, framework, as_of)
        if (find is None) != (target is None) or (find is not None and table is not None):
            raise invalid("Give find with target, or table, or neither.")
        if find is not None:
            if not isinstance(find, str):
                raise invalid("find must name one input.")
            out = _find(rule, find, target, between)
        elif table is not None:
            out = _table(rule, table)
        else:
            base, first = rule.run({})
            if base is None:
                return first
            out = _what_matters(rule, base)
        return {"rule": rule_id, **out, "times_the_rule_was_run": rule.runs, "reviewed_by_accountant": rule.node["reviewed"]}
    except Stop as s:
        return dict(s.payload)
