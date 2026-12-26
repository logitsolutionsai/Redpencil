"""Checks a worked solution line by line, whoever made it: a person, a spreadsheet or an AI model.

Each step says what it claims and how it got there: a formula over earlier figures, or a stored rule. Every step is worked
out twice, once from the right figures and once from the figures the author used. That tells the mistake itself apart from
later figures that are wrong only because of it, as an examiner does.
"""

import ast
import json
import re
from decimal import Decimal, localcontext
from fractions import Fraction
from itertools import pairwise

from redpencil import engine
from redpencil.engine import Stop, invalid
from redpencil.proof import KINDS, comparisons, parse

MAX_STEPS, MAX_TRIES = 200, 150
HALF = Fraction(1, 2)
ORDINARY = {Fraction(x) for x in (0, 1, 2, 4, 12, 52, 100, 360, 365, 1000)}  # numbers a formula may hold without a source
FUNCTIONS = ("min", "max", "abs", "sqrt", "exp", "ln", "round")


# --- Working out formulas on ranges ----------------------------------------------------------------------------------
# A figure shown as 0.33 may be anything from 0.325 to 0.335, so figures are pairs (lowest, highest).


def _long(x):
    return Decimal(x.numerator) / Decimal(x.denominator)


def _through(f, x):
    with localcontext() as c:
        c.prec = 50
        return Fraction(f(_long(x)))


def _short(x):
    """Keeps huge fractions to 60 digits."""
    if x.denominator.bit_length() < 2000 and x.numerator.bit_length() < 4000:
        return x
    with localcontext() as c:
        c.prec = 60
        return Fraction(_long(x))


def _power(a, b):
    if b[0] != b[1]:
        if a[0] <= 0:
            raise invalid("Cannot raise this figure to an uncertain power.")
        ends = [_power((x, x), (y, y))[0] for x in a for y in b]
        return min(ends), max(ends)
    n = b[0]
    if abs(n) > 5000:
        raise invalid("The power is too large.")
    if n.denominator == 1:
        if n < 0 and a[0] <= 0 <= a[1]:
            raise invalid("Division by zero.")
        ends = [_short(_long_power(x, int(n))) for x in a]
        return (Fraction(0) if n % 2 == 0 and a[0] < 0 < a[1] else min(ends)), max(ends)
    if a[0] < 0 or (a[0] == 0 and n < 0):
        raise invalid("Cannot take a root of a negative figure.")
    ends = [_through(lambda d: d ** _long(n), x) if x else x for x in a]
    return min(ends), max(ends)


def _long_power(x, n):
    if (x.numerator.bit_length() + x.denominator.bit_length()) * abs(n) < 20_000:
        return x**n
    return _through(lambda d: d**n, x)


def work_out(node, figures):
    """(lowest, highest) of a formula, given the range of each figure."""
    if isinstance(node, ast.Constant):
        return node.exact, node.exact
    if isinstance(node, ast.Name):
        if node.id not in figures:
            raise Stop("needs_input", f"No figure called {node.id!r} comes before this step.", missing=[node.id])
        return figures[node.id]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        a, b = work_out(node.operand, figures)
        return (-b, -a) if isinstance(node.op, ast.USub) else (a, b)
    if isinstance(node, ast.BinOp):
        a, b = work_out(node.left, figures), work_out(node.right, figures)
        if isinstance(node.op, ast.Add):
            return a[0] + b[0], a[1] + b[1]
        if isinstance(node.op, ast.Sub):
            return a[0] - b[1], a[1] - b[0]
        if isinstance(node.op, ast.Pow):
            return _power(a, b)
        if isinstance(node.op, ast.Div):
            if b[0] <= 0 <= b[1]:
                raise invalid("Division by zero.")
            b = (1 / b[1], 1 / b[0])
        if isinstance(node.op, (ast.Mult, ast.Div)):
            ends = [_short(x * y) for x in a for y in b]
            return min(ends), max(ends)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FUNCTIONS and node.args and not node.keywords:
        name, args = node.func.id, [work_out(x, figures) for x in node.args]
        if name in ("min", "max"):
            pick = min if name == "min" else max
            return pick(a[0] for a in args), pick(a[1] for a in args)
        low, high = args[0]
        if name == "round" and len(args) <= 2:
            digits = args[1][0] if len(args) == 2 else 0
            if abs(digits) > 12 or digits != int(digits):
                raise invalid("round takes a whole number of decimals.")
            return _round(low, int(digits)), _round(high, int(digits))
        if len(args) == 1:
            if name == "abs":
                return (max(low, -high, Fraction(0)), max(-low, high)) if low < 0 < high else tuple(sorted((abs(low), abs(high))))
            if (name == "ln" and low <= 0) or (name == "sqrt" and low < 0) or (name == "exp" and high > 500):
                raise invalid(f"{name} cannot take this figure.")
            f = {"sqrt": Decimal.sqrt, "exp": Decimal.exp, "ln": Decimal.ln}[name]
            return _through(f, low), _through(f, high)
    raise invalid(f"Use + - * / ** brackets and {', '.join(FUNCTIONS)} in a formula.")


def _round(x, digits):
    """Half away from zero, as accountants do."""
    scaled = abs(x) * Fraction(10) ** digits
    whole = (scaled + HALF).__floor__()
    return (whole if x >= 0 else -whole) / Fraction(10) ** digits


# --- Reading figures -------------------------------------------------------------------------------------------------


def read_figure(v, within=None):
    """(figure, how far the true one may be from it), judged by the decimals that are shown."""
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        raise invalid(f"{v!r} is not a figure.")
    text = repr(v) if isinstance(v, float) else str(v)
    plain = text.strip().replace("\u2212", "-").replace(",", "").strip("$€£ ")
    percent = plain.endswith("%")
    plain = plain.rstrip("% ").replace("-$", "-")
    if plain.startswith("(") and plain.endswith(")"):
        plain = "-" + plain[1:-1]
    if not re.fullmatch(r"-?(?:\d{1,30}(?:\.\d{0,30})?|\.\d{1,30})(?:e[+-]?\d{1,2})?", plain, re.I):
        raise invalid(f"{v!r} is not a figure.")
    x = Fraction(plain)
    exponent = Decimal(plain).as_tuple().exponent
    # A whole number is taken as exact to 1 in 2,000: 47,479 may be 47,479.28, but 3 is not 3.4.
    slack = Fraction(10) ** exponent / 2 if exponent < 0 else min(HALF, abs(x) / 2000)
    slack = max(slack, abs(x) / 10**13)  # spreadsheets keep about 15 digits
    if percent:
        x, slack = x / 100, slack / 100
    if within is not None:
        slack = abs(read_figure(within)[0])
    return x, slack


def _show(x):
    if isinstance(x, Fraction):
        if x.denominator == 1:
            return int(x) if abs(x) < 10**15 else str(x)
        return float(round(x, 6)) or float(f"{float(x):.6g}")
    return x


# --- Rules as steps --------------------------------------------------------------------------------------------------


def _fill(value, figures, used):
    """Puts figures into a rule's inputs: {"$from": "name"}."""
    if isinstance(value, dict):
        if set(value) == {"$from"}:
            name = str(value["$from"])
            if name not in figures:
                raise Stop("needs_input", f"No figure called {name!r} comes before this step.", missing=[name])
            used.add(name)
            x = figures[name]
            return int(x) if x.denominator == 1 else float(x)
        return {k: _fill(v, figures, used) for k, v in value.items()}
    return [_fill(v, figures, used) for v in value] if isinstance(value, list) else value


def _numbers(value, path=""):
    """Every number in a result, with its place."""
    if isinstance(value, dict):
        for k, v in value.items():
            yield from _numbers(v, f"{path}.{k}" if path else str(k))
    elif isinstance(value, list):
        for i, v in enumerate(value[:100]):
            yield from _numbers(v, f"{path}.{i}")
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        yield path, Fraction(str(value))


def _run_rule(step, figures, used):
    """(figure, the whole answer) of a stored rule."""
    out = engine.calculate(step["rule"], _fill(step.get("inputs", {}), figures, used), step.get("framework"), step.get("as_of"))
    if out["status"] not in ("ok", "check_failed"):
        raise Stop(out["status"], out["message"], **({"missing": out["missing"]} if "missing" in out else {}))
    places = dict(_numbers(out["result"]))
    take = str(step.get("take", "")).removeprefix("result.")
    if take not in places:
        if not take and len(places) == 1:
            take = next(iter(places))
        else:
            raise invalid(f"take must name one of the rule's figures: {', '.join(list(places)[:30])}.")
    return places[take], out, take


# --- Explaining a wrong figure ---------------------------------------------------------------------------------------


def _near(x, claim, slack):
    return abs(x - claim) <= slack


def _slips(right, claim, slack):
    """Slips of the pen: sign, scale, swapped digits."""
    if not right or not claim:
        return
    if _near(-right, claim, slack):
        yield "The sign is the wrong way round."
    for times, text in (
        (100, "100 times too large: a percentage was not divided by 100"),
        (Fraction(1, 100), "100 times too small"),
        (1000, "1,000 times too large"),
        (Fraction(1, 1000), "1,000 times too small"),
    ):
        if _near(right * times, claim, slack):
            yield f"The figure is {text}."
    a, b = (str(abs(round(x * 100))) for x in (right, claim))
    if len(a) == len(b) and a != b and sorted(a) == sorted(b):
        differ = [i for i in range(len(a)) if a[i] != b[i]]
        if len(differ) == 2 and differ[1] == differ[0] + 1:
            yield "Two digits next to each other were swapped."


def _formula_changes(tree, figures):
    """The same formula with one thing done wrong, and what that would be called."""
    names = list(figures)
    for node in ast.walk(tree):
        if isinstance(node, ast.BinOp):
            op, left, right = node.op, node.left, node.right
            others = {ast.Add: (ast.Sub, "added", "subtracted"), ast.Sub: (ast.Add, "subtracted", "added")}
            others |= {ast.Mult: (ast.Div, "multiplied", "divided"), ast.Div: (ast.Mult, "divided", "multiplied")}
            if type(op) in others:
                new, was, became = others[type(op)]
                node.op = new()
                yield f"{ast.unparse(right)} was {became} instead of {was}."
                node.op = op
            if isinstance(op, (ast.Sub, ast.Div)):
                node.left, node.right = right, left
                yield f"{ast.unparse(left)} and {ast.unparse(right)} are the wrong way round."
            neutral = ast.Constant(0 if isinstance(op, (ast.Add, ast.Sub)) else 1)
            neutral.exact = Fraction(neutral.value)
            node.left, node.right = left, neutral
            yield f"{ast.unparse(right)} was left out."
            if isinstance(op, (ast.Add, ast.Mult)):
                node.left, node.right = neutral, right
                yield f"{ast.unparse(left)} was left out."
            node.left, node.right = left, right
        elif isinstance(node, ast.Name) and node.id in figures:
            was = node.id
            for other in names[:60]:
                if other != was:
                    node.id = other
                    yield f"{other} was used instead of {was}."
            node.id = was


def _rule_changes(step, inputs, node):
    """The same rule with one input changed."""
    if node["framework_sensitive"]:
        other = "us_gaap" if step.get("framework") == "ifrs" else "ifrs"
        yield inputs, other, f"This is the answer under {'US GAAP' if other == 'us_gaap' else 'IFRS'}."
    schema = node["inputs"]["properties"]
    for name, v in inputs.items():
        rest = {k: x for k, x in inputs.items() if k != name}
        words = name.replace("_", " ")
        if name not in node["inputs"].get("required", []):
            yield rest, None, f"The input {words} was left out."
        spec = schema.get(name, {})
        if isinstance(v, bool):
            yield rest | {name: not v}, None, f"The input {words} was taken as {'yes' if not v else 'no'}."
        elif "enum" in spec:
            for x in spec["enum"]:
                if x != v:
                    yield rest | {name: x}, None, f"The input {words} was taken as {x} instead of {v}."
        elif isinstance(v, (int, float)):
            for f, text in (
                (lambda x: -x, "had the wrong sign"),
                (lambda x: x / 100, "was divided by 100"),
                (lambda x: x * 100, "was multiplied by 100"),
                (lambda x: x / 12, "was divided by 12"),
                (lambda x: x * 12, "was multiplied by 12"),
                (lambda x: x - 1, "was 1 too small"),
                (lambda x: x + 1, "was 1 too large"),
            ):
                x = f(v)
                yield rest | {name: int(x) if x == int(x) else x}, None, f"The input {words} {text}."
    for a, b in pairwise([k for k, v in inputs.items() if isinstance(v, (int, float)) and not isinstance(v, bool)]):
        yield inputs | {a: inputs[b], b: inputs[a]}, None, f"The inputs {a.replace('_', ' ')} and {b.replace('_', ' ')} were swapped."


def _causes(step, tree, figures, right, claim, slack):
    """Up to three mistakes that give exactly the claimed figure. They are leads, not findings."""
    if len(str(abs(claim.numerator)).rstrip("0")) < 2 and claim.denominator == 1:
        return []  # a figure like 5 or 300 matches too much by chance
    slack = min(slack, abs(claim) / 1000)
    found = list(_slips(right, claim, slack))
    if tree is not None:
        points = {k: (v, v) for k, v in figures.items()}
        for text in _formula_changes(tree, figures):
            try:
                if _near(work_out(tree, points)[0], claim, slack):
                    found.append(text)
            except Stop:
                continue
    else:
        node = engine.load_graph()["nodes"][step["rule"]]
        inputs = _fill(step.get("inputs", {}), figures, set())
        _, out, take = _run_rule(step, figures, set())
        found += [f"This is {place}, not {take}." for place, x in _numbers(out["result"]) if x == claim and place != take][:1]
        for n, (changed, framework, text) in enumerate(_rule_changes(step, inputs, node)):
            if n >= MAX_TRIES or len(found) >= 3:
                break
            try:
                if _near(
                    _run_rule(step | {"inputs": changed, "framework": framework or step.get("framework")}, {}, set())[0], claim, slack
                ):
                    found.append(text)
            except Stop:
                continue
    return list(dict.fromkeys(found))[:3]


# --- The check -------------------------------------------------------------------------------------------------------

MEANING = {
    "proved": "Follows from the facts.",
    "rounding": "Differs from the exact figure only because earlier figures were rounded.",
    "wrong": "The mistake is in this step.",
    "carried_forward": "Worked out correctly, but from an earlier wrong figure.",
    "does_not_follow": "The right figure, but not what the figures shown give.",
    "not_supported": "Cannot be checked: a fact, an earlier step or a justification is missing.",
}


def _step(step, tree, true, shown, ranges, verdicts):
    """Judges one step. Returns the verdict and what to report; adds the right figure to `true`."""
    claim, slack = read_figure(step["claim"], step.get("within"))
    used, more = set(), {}
    if tree is not None:
        used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id not in FUNCTIONS}
        own = work_out(tree, {k: (v, v) for k, v in shown.items()})[0]
        exact = work_out(tree, {k: (v, v) for k, v in true.items()})[0] if used <= set(true) else None
        low, high = work_out(tree, ranges) if used & set(verdicts) else (own, own)
    else:
        own, out, _ = _run_rule(step, shown, used)
        if used <= set(true) and any(true[u] != shown[u] for u in used):
            exact, out, _ = _run_rule(step, true, set())
        else:
            exact = own if used <= set(true) else None
        low = high = own
        more = {"rule": step["rule"], "sources": out["sources"], "reviewed_by_accountant": out["reviewed_by_accountant"]}
        if out["status"] == "check_failed":
            more["note"] = "The rule's own checks failed on these inputs."
    follows = _near(own, claim, slack)
    in_range = low - slack <= claim <= high + slack
    if exact is None:
        verdict = "not_supported"
    else:
        true[step["id"]] = exact
        clean = all(verdicts.get(u, "proved") in ("proved", "rounding", "does_not_follow") for u in used)
        if _near(exact, claim, slack):
            verdict = "proved" if follows or in_range else "does_not_follow"
        elif clean and in_range:
            verdict = "rounding"
        else:
            verdict = "carried_forward" if follows or (in_range and not clean) else "wrong"
        if verdict != "proved":
            more["right_figure"] = _show(exact)
        if verdict == "wrong":
            if own != exact:
                more["from_the_figures_shown"] = _show(own)
            causes = _causes(step, tree, shown, own, claim, slack)
            if causes:
                more["possible_cause"] = causes
        if verdict == "carried_forward":
            more["because_of"] = sorted(u for u in used if verdicts.get(u) in ("wrong", "carried_forward"))
    return verdict, more


def _strange(step, tree, known):
    """Numbers in a step that are neither facts nor everyday constants: they may be invented."""
    if tree is not None:
        found = [n.exact for n in ast.walk(tree) if isinstance(n, ast.Constant)]
    else:
        found = [x for _, x in _numbers(step.get("inputs", {}))]
    return [_show(x) for x in dict.fromkeys(found) if abs(x) not in ORDINARY and not ({x, x / 100, x * 100} & known)]


def _read(work):
    facts, steps = work.get("facts", {}), work.get("steps", [])
    if not isinstance(facts, dict) or not isinstance(steps, list) or not steps or len(steps) > MAX_STEPS:
        raise invalid(f"Give facts as name to figure, and 1 to {MAX_STEPS} steps.")
    figures = {}
    for name, v in facts.items():
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_]\w*", name) or name in FUNCTIONS:
            raise invalid(f"{name!r} cannot be a name. Use letters, digits and _.")
        figures[name] = read_figure(v["value"] if isinstance(v, dict) and "value" in v else v)[0]
    seen, out = set(figures), []
    for n, step in enumerate(steps, 1):
        if not isinstance(step, dict):
            raise invalid(f"Step {n} must have id, claim and formula or rule.")
        extra = set(step) - {"id", "claim", "formula", "rule", "inputs", "take", "framework", "as_of", "within"}
        name = step.get("id")
        if extra or "claim" not in step or not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_]\w*", name) or name in FUNCTIONS:
            raise invalid(
                f"Step {n} needs an id of letters, digits and _, and a claim."
                + (f" Unknown: {', '.join(sorted(map(str, extra)))}." if extra else "")
            )
        if name in seen:
            raise invalid(f"The name {name!r} is used twice.")
        if "formula" in step and "rule" in step:
            raise invalid(f"Step {name!r} must have a formula or a rule, not both.")
        seen.add(name)
        out.append(step)
    return figures, out


def verify_work(facts, steps, must_hold=(), answer=None):
    """Judges every step of a solution. Returns the first mistake, what it spoiled and what was never supported."""
    try:
        return _verify({"facts": facts, "steps": steps}, must_hold, answer)
    except Stop as s:
        return dict(s.payload)
    except (RecursionError, ArithmeticError):
        return {"status": "invalid_input", "message": "These figures or formulas are too extreme to work out."}


def _verify(work, must_hold, answer):
    facts, steps = _read(work)
    true, shown = dict(facts), dict(facts)
    ranges = {k: (v, v) for k, v in facts.items()}
    known, verdicts, report, strange = set(facts.values()), {}, [], {}
    for step in steps:
        name, claim, slack = step["id"], *read_figure(step["claim"], step.get("within"))
        tree = None
        try:
            if "formula" in step:
                tree = parse(step["formula"])
            elif not isinstance(step.get("rule"), str) or not isinstance(step.get("inputs", {}), dict):
                raise Stop("needs_input", "No formula or rule was given for this figure.")
            verdict, more = _step(step, tree, true, shown, ranges, verdicts)
            odd = _strange(step, tree, known)
            if odd:
                strange[name] = odd
        except Stop as s:
            verdict, more = "not_supported", {"why": s.payload["message"]}
        verdicts[name] = verdict
        shown[name], ranges[name] = claim, (claim - slack, claim + slack)
        report.append(
            {
                "id": name,
                "claim": step["claim"],
                "verdict": verdict,
                "basis": "formula" if "formula" in step else "rule" if "rule" in step else "none",
            }
            | more
        )
    holds = [_agreement(text, shown, ranges, true) for text in _texts(must_hold)]
    counts = {v: list(verdicts.values()).count(v) for v in MEANING if v in verdicts.values()}
    out = {
        "status": "ok" if not (set(counts) - {"proved", "rounding"}) and all(h["holds"] for h in holds) else "check_failed",
        "counts": counts,
        "mistakes": [r["id"] for r in report if r["verdict"] in ("wrong", "does_not_follow")],
        "steps": report,
        "meaning": {v: MEANING[v] for v in counts},
    }
    if holds:
        out["must_hold"] = holds
    if strange:
        out["numbers_not_among_the_facts"] = strange
    used = set().union(*map(_names_used, steps)) | {
        n.id for t in must_hold for a, _, b in comparisons(t) for x in (a, b) for n in ast.walk(x) if isinstance(n, ast.Name)
    }
    idle = [s["id"] for s in steps[:-1] if s["id"] not in used]
    unused = [name for name in facts if name not in used]
    if idle or unused:
        out["never_used"] = {"steps": idle, "facts": unused}
        out["never_used_means"] = (
            "Fine for a final result or a fact that does not matter. Otherwise a later line may use the wrong figure in its place: check its formula."
        )
    if answer is not None:
        out["answer_numbers_without_support"] = _unsupported(answer, facts, shown, verdicts, report)
        if out["answer_numbers_without_support"]:
            out["status"] = "check_failed"
    formulas = [r["id"] for r in report if r["basis"] == "formula"]
    if formulas:
        out["note"] = "A formula step is checked as arithmetic. Whether it is the right method is checked only for steps that name a rule."
    return json.loads(json.dumps(out))


def _names_used(step):
    """Every figure that a step leans on."""
    found = set()
    if "formula" in step:
        try:
            found = {n.id for n in ast.walk(parse(step["formula"])) if isinstance(n, ast.Name)}
        except Stop:
            pass
    stack = [step.get("inputs")]
    while stack:
        v = stack.pop()
        if isinstance(v, dict):
            if set(v) == {"$from"}:
                found.add(str(v["$from"]))
            stack += v.values()
        elif isinstance(v, list):
            stack += v
    return found


def _texts(must_hold):
    if not isinstance(must_hold, (list, tuple)) or not all(isinstance(t, str) for t in must_hold):
        raise invalid("must_hold must be a list of texts, such as ['assets == equity + liabilities'].")
    return must_hold


def _agreement(text, shown, ranges, true):
    """Whether a relation holds between the figures shown, allowing for the rounding of each."""
    good = True
    for a, kind, b in comparisons(text):
        (low, high), (low2, high2) = work_out(a, ranges), work_out(b, ranges)
        left, right = low - high2, high - low2
        good &= {"==": left <= 0 <= right, "!=": not left == right == 0, ">": right > 0, ">=": right >= 0, "<": left < 0, "<=": left <= 0}[
            kind
        ]
    out = {"relation": text, "holds": good}
    if not good and kind == "==":
        points = {k: (v, v) for k, v in shown.items()}
        out["difference"] = _show(work_out(a, points)[0] - work_out(b, points)[0])
    return out


def _unsupported(answer, facts, shown, verdicts, report):
    """Figures in the final text that match no fact and no figure that was proved."""
    if not isinstance(answer, str):
        raise invalid("answer must be text.")
    good = list(facts.values()) + [v for k, v in shown.items() if verdicts.get(k) in ("proved", "rounding")]
    out = []
    for m in re.finditer(r"(?<![\w.,/-])[-\u2212(]?[$€£]?\d[\d,]*(?:\.\d+)?%?(?![\w/]|-\d)", answer):
        text = m[0].lstrip("(").rstrip(",")
        x, slack = read_figure(text)
        bare = "%" not in text and "." not in text and "$" not in text and "," not in text
        if bare and (abs(x) <= 31 or 1900 <= x <= 2100):
            continue  # list numbers, days, years
        size = abs(x)
        if not any(abs(abs(g) - y) <= max(slack, abs(y) / 10**6) for g in good for y in (size, size * 100, size / 100)):
            out.append(text)
    return list(dict.fromkeys(out))


assert set(KINDS.values()) == {"==", "!=", ">", ">=", "<", "<="}
