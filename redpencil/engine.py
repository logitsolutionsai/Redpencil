"""Loads the rules graph, finds rules, runs calculations and checks results.

The graph (graph/*.json) says what a rule needs, when it applies and where it comes from.
The arithmetic lives in rules/*.py. Every call returns a dict with a `status`, so a caller
never has to guess whether a number is safe to use.
"""

import importlib
import json
import logging
import math
import re
from collections import Counter
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, DecimalException
from functools import lru_cache
from pathlib import Path

from jsonschema import Draft202012Validator

GRAPH_DIR = Path(__file__).parent / "graph"
FRAMEWORKS = ("ifrs", "us_gaap")
JURISDICTIONS = {"us_federal": "US federal law only", "us": "United States only"}
# Words that show a problem belongs to a country whose tax or company law is not stored.
ELSEWHERE = re.compile(
    r"\b(pakistani?|india|indian|uk|united kingdom|british|hmrc|fbr|canada|canadian|australian?|germany|german|france|french|china|chinese|"
    r"japan|japanese|uae|dubai|saudi|bangladesh|nigerian?|kenyan?|south africa|ireland|irish|singapore|malaysian?)\b",
    re.I,
)
ACCOUNT_TYPES = ("asset", "liability", "equity", "income", "expense", "drawings")
CENT = Decimal("0.01")
LARGEST = Decimal(10) ** 13  # above this, results could lose cents when sent as JSON numbers
MAX_STEPS = 50
log = logging.getLogger("redpencil")


class Stop(Exception):
    """Raised by a rule that must not produce a number."""

    def __init__(self, status, message, **details):
        super().__init__(message)
        self.payload = {"status": status, "message": message, **details}


def need(message, *missing):
    return Stop("needs_input", message, missing=list(missing))


def invalid(message):
    return Stop("invalid_input", message)


def money(x):
    return Decimal(x).quantize(CENT, ROUND_HALF_UP)


def dr(account, amount):
    return {"account": account, "debit": money(amount), "credit": Decimal(0)}


def cr(account, amount):
    return {"account": account, "debit": Decimal(0), "credit": money(amount)}


def signed_line(account, amount):
    """A debit when amount is positive, a credit when it is negative."""
    return dr(account, amount) if amount >= 0 else cr(account, -amount)


def _to_decimal(v):
    if isinstance(v, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", v) and not "1900" <= v[:4] <= "2200":
        raise invalid(f"The date {v} is outside the years 1900 to 2200.")
    if isinstance(v, bool) or v is None or isinstance(v, str):
        return v
    if isinstance(v, (int, float)):
        if isinstance(v, float) and not math.isfinite(v):
            raise invalid("Numbers must be finite.")
        d = Decimal(int(v) if v == int(v) else str(v))  # 1.0 is 1
        if abs(d) > LARGEST:
            raise invalid("Numbers above 10 trillion are not supported. Work in thousands or millions.")
        return d
    if isinstance(v, list):
        return [_to_decimal(i) for i in v]
    return {k: _to_decimal(i) for k, i in v.items()}


def _to_json(v):
    if isinstance(v, Decimal):
        v = v.quantize(Decimal("0.000001"), ROUND_HALF_UP)
        return int(v) if v == v.to_integral_value() else float(v)
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, (list, tuple)):
        return [_to_json(i) for i in v]
    if isinstance(v, dict):
        return {k: _to_json(i) for k, i in v.items()}
    return v


@lru_cache
def load_graph():
    nodes, not_covered, outcomes = {}, [], {}
    for path in sorted(GRAPH_DIR.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        for node in data["nodes"]:
            if node["id"] in nodes:
                raise ValueError(f"Duplicate rule id {node['id']}")
            nodes[node["id"]] = node
        not_covered += data.get("not_covered", [])
        outcomes.update(data.get("outcomes", {}))
    return {"nodes": nodes, "not_covered": not_covered, "outcomes": outcomes}


def resolve(node):
    module, name = node["function"].split(":")
    return getattr(importlib.import_module(f"redpencil.rules.{module}"), name)


ENDINGS = (("ies", "y"), ("ing", ""), ("ed", ""), ("s", ""), ("e", ""))


def _stem(word):
    """Cuts common endings, so that 'leases', 'leased' and 'leasing' match."""
    for end, new in ENDINGS:
        if word.endswith(end) and len(word) - len(end) >= 3 and not word.endswith("ss"):
            word = word[: -len(end)] + new
            if len(word) > 4 and word[-1] == word[-2] and word[-1] not in "ls":
                word = word[:-1]
    return word


def _tokens(text):
    """Words and form numbers. Amounts and small numbers say nothing about the topic."""
    text = re.sub(r"\d+(?:[,.]\d+)+|\b\d{1,2}\b|\b\d{5,}\b", " ", text.lower())
    return {_stem(w) for w in re.findall(r"[a-z0-9]+", text)}


STOPWORDS = _tokens(
    "a an and are as at be by calculate compute find for from how in is it its of on or prepare "
    "should show that the to under using was what when which with year company business account accounts "
    "i do did does much many this these we our my per"
)


# How much a word counts against one in the keywords: everyday words, the description, the notes.
W_EVERYDAY, W_NEAR, W_FAR = 0.7, 0.5, 0.3


def _texts(value):
    """All the words in a rule's notes and input descriptions."""
    if isinstance(value, dict):
        return " ".join(_texts(v) + " " + k.replace("_", " ") for k, v in value.items() if k not in ("type", "pattern", "required"))
    if isinstance(value, list):
        return " ".join(map(_texts, value))
    return value.replace("_", " ") if isinstance(value, str) else ""


@lru_cache
def _search_index():
    nodes = list(load_graph()["nodes"].values())
    strong = {n["id"]: _tokens(" ".join(n["keywords"]) + " " + n["title"]) for n in nodes}
    layers = [
        ({n["id"]: _tokens(_texts([n.get("content"), n.get("pitfalls"), n.get("inputs")])) for n in nodes}, W_FAR),
        ({n["id"]: _tokens(n["description"]) for n in nodes}, W_NEAR),
        ({n["id"]: _tokens(n.get("everyday", "")) for n in nodes}, W_EVERYDAY),
        (strong, 1),
    ]
    seen = Counter(w for i in strong for w in set().union(*(words[i] for words, _ in layers)))
    weights = {i: {w: part * math.log(1 + len(nodes) / seen[w]) for words, part in layers for w in words[i]} for i in strong}
    phrases = {n["id"]: [f" {p} " for p in map(_plain, n["keywords"]) if " " in p] for n in nodes}
    return strong, weights, phrases


def _plain(text):
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def find_rules(query, limit=8):
    graph = load_graph()
    strong, weights, phrases_of = _search_index()
    text = f" {_plain(query)} "
    wanted = _tokens(query) - STOPWORDS
    outside = [n["topic"] for n in graph["not_covered"] if any(f" {_plain(k)} " in text for k in n["keywords"])]
    scored = []
    for node in graph["nodes"].values():
        i = node["id"]
        phrases = sum(p in text for p in phrases_of[i])
        score = 3 * phrases + sum(weights[i].get(w, 0) for w in wanted)
        if score > 1:
            scored.append((round(score, 2), node, len(wanted & strong[i]) + phrases))
    scored.sort(key=lambda s: (-s[0], s[1]["id"]))
    matches = [
        {"id": n["id"], "title": n["title"], "kind": n["kind"], "description": n["description"], "score": s} for s, n, _ in scored[:limit]
    ]
    out = {"status": "ok" if matches else "no_match", "matches": matches}
    if matches:  # saves a get_rule call when the first match is the right one
        out["best_match"] = {k: v for k, v in scored[0][1].items() if k not in ("function", "keywords", "everyday")}
    place = matches and scored[0][1].get("jurisdiction")
    if place:
        out["applies_to"] = JURISDICTIONS[place] + ". Ask which country applies if the problem does not say."
        if ELSEWHERE.search(query):
            outside.append("law of countries other than the United States")
    if outside:
        out["not_covered"] = outside
        out["warning"] = (
            "The query mentions topics this engine has no rules for: "
            + ", ".join(outside)
            + ". Do not present an answer on them as verified by the engine."
        )
    elif matches and scored[0][2] < 2 and len(wanted) > 1:
        out["status"] = "weak_match"
        out["message"] = "Only one word matched. Read the rule and use it only if it really fits. Otherwise pick one from list_rules."
    elif not matches:
        out["message"] = "Nothing matched. Look through list_rules. If nothing there fits, say that no rule covers this."
    return out


def list_rules():
    areas = {}
    for i in sorted(load_graph()["nodes"]):
        area, name = i.split(".", 1)
        areas.setdefault(area, []).append(name)
    return {
        "status": "ok",
        "rules": {a: ", ".join(names) for a, names in areas.items()},
        "message": "A rule id is area.name, such as leases.lessee. Read it with get_rule.",
    }


def get_rule(rule_id):
    node = load_graph()["nodes"].get(rule_id)
    if node is None:
        return {"status": "unknown_rule", "message": f"No rule called {rule_id!r}. Use find_rules."}
    return {"status": "ok", **{k: v for k, v in node.items() if k not in ("function", "everyday")}}


def _pick_source(node, framework, as_of):
    sources = [s for s in node["sources"] if framework is None or s["framework"] == framework or s["framework"] not in FRAMEWORKS]
    live = [s for s in sources if s.get("valid_from", "0001-01-01") <= as_of <= s.get("valid_to", "9999-12-31")]
    if sources and not live:
        raise Stop("not_in_force", f"The stored version of this rule was not in force on {as_of}.", sources=sources)
    return live


def calculate(rule_id, inputs, framework=None, as_of=None):
    node = load_graph()["nodes"].get(rule_id)
    if node is None:
        return {"status": "unknown_rule", "message": f"No rule called {rule_id!r}. Use find_rules."}
    if node["kind"] != "calculation":
        return {"status": "invalid_input", "message": "This is a concept, not a calculation. Use get_rule to read it."}
    try:
        if framework is not None and framework not in FRAMEWORKS:
            raise Stop("not_covered", f"Framework {framework!r} is not covered. Available: {', '.join(FRAMEWORKS)}.")
        if node["framework_sensitive"] and framework is None:
            raise need("The answer depends on the reporting framework: ifrs or us_gaap?", "framework")
        try:
            as_of = date.fromisoformat(as_of).isoformat() if as_of else date.today().isoformat()
        except ValueError:
            raise invalid("as_of must be a date written YYYY-MM-DD.") from None
        sources = _pick_source(node, framework, as_of)

        errors = sorted(Draft202012Validator(node["inputs"]).iter_errors(inputs), key=lambda e: list(e.path))
        missing = [n for n in node["inputs"].get("required", []) if isinstance(inputs, dict) and n not in inputs]
        if missing:
            raise need("Missing facts: " + ", ".join(missing), *missing)
        if errors:
            raise invalid("; ".join(f"{'.'.join(map(str, e.path)) or 'inputs'}: {e.message}" for e in errors[:5]))

        args = _to_decimal(inputs)
        if node["framework_sensitive"]:
            args["framework"] = framework
        try:
            out = resolve(node)(**args)
        except KeyError as e:  # an optional fact, left out of a list, that this problem does need
            if e.args[0] not in _fields(node["inputs"]):
                raise
            raise need(f"Missing facts: {e.args[0]}", e.args[0]) from None
        checks = out.get("checks", [])
        if out.get("entries"):
            balance = _check("Debits equal credits", *_totals(out["entries"]))
            gap = abs(balance["difference"])
            if not balance["passed"] and gap <= CENT / 2 * len(out["entries"]) and _finer_than_cents(args):
                balance["passed"] = True
                out["assumptions"] = [*out.get("assumptions", []), f"The entries differ by {gap} because each line is rounded to cents."]
            checks.append(balance)
        return _to_json(
            {
                "status": "ok" if all(c["passed"] for c in checks) else "check_failed",
                "rule": rule_id,
                "framework": framework or "not needed for this rule",
                **({"applies_to": JURISDICTIONS[node["jurisdiction"]]} if "jurisdiction" in node else {}),
                "result": out["result"],
                "steps": [_short(x) for x in out.get("steps", [])],
                "entries": out.get("entries", []),
                "assumptions": out.get("assumptions", []),
                "checks": checks,
                "sources": sources,
                "reviewed_by_accountant": node["reviewed"],
            }
        )
    except Stop as s:
        return _to_json({"rule": rule_id, **s.payload})
    except (DecimalException, ZeroDivisionError, OverflowError):
        return {
            "status": "invalid_input",
            "rule": rule_id,
            "message": "These figures lead to a division by zero or a number too large to handle.",
        }
    except Exception:  # never let a bug in one rule look like an answer, or stop the server
        log.exception("Rule %s failed", rule_id)
        return {
            "status": "engine_error",
            "rule": rule_id,
            "message": "The engine failed on this problem. This is a bug, not an answer. Report the rule and the inputs.",
        }


def warm():
    """Builds the index ahead of the first question."""
    _search_index()


def _fill(value, done):
    """Replaces {"$from": "step.result.name"} by the figure an earlier step produced."""
    if isinstance(value, list):
        return [_fill(v, done) for v in value]
    if not isinstance(value, dict):
        return value
    if set(value) != {"$from"}:
        return {k: _fill(v, done) for k, v in value.items()}
    step, *path = str(value["$from"]).split(".")
    if step not in done:
        raise invalid(f"$from names step {step!r}, which has not run before this one.")
    found = done[step]
    if found["status"] != "ok":
        raise Stop("not_run", f"Step {step!r} gave no verified result, so this step was not run.")
    for part in path:
        try:
            found = found[int(part)] if isinstance(found, list) else found[part]
        except (KeyError, IndexError, ValueError, TypeError):
            has = (
                ", ".join(map(str, found)) if isinstance(found, dict) else f"{len(found)} items" if isinstance(found, list) else "one value"
            )
            raise invalid(f"{value['$from']!r}: nothing called {part!r}. There is: {has}.") from None
    return found


def calculate_steps(steps):
    """Runs several rules in order. A later step can use a figure of an earlier one, so nobody has to retype it."""
    if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_STEPS:
        return {"status": "invalid_input", "message": f"Give a list of 1 to {MAX_STEPS} steps."}
    done = {}
    for n, step in enumerate(steps, 1):
        if not isinstance(step, dict) or not isinstance(step.get("rule_id"), str) or not isinstance(step.get("inputs"), dict):
            return {"status": "invalid_input", "message": f"Step {n} needs rule_id and inputs."}
        extra = set(step) - {"id", "rule_id", "inputs", "framework", "as_of"}
        name = str(step.get("id", n))
        if extra or name in done or "." in name:
            why = f"has unknown fields: {', '.join(sorted(map(str, extra)))}" if extra else "needs its own id, without a dot"
            return {"status": "invalid_input", "message": f"Step {n} {why}."}
        try:
            inputs = _fill(step["inputs"], done)
        except Stop as s:
            done[name] = {"rule": step["rule_id"], **s.payload}
            continue
        done[name] = calculate(step["rule_id"], inputs, step.get("framework"), step.get("as_of"))
    bad = [name for name, out in done.items() if out["status"] != "ok"]
    return {"status": "ok" if not bad else "incomplete", **({"not_ok": bad} if bad else {}), "steps": done}


def _finer_than_cents(v):
    if isinstance(v, Decimal):
        return v != money(v)
    return any(map(_finer_than_cents, v.values() if isinstance(v, dict) else v)) if isinstance(v, (dict, list)) else False


def _fields(schema):
    """Names of all inputs, at any depth."""
    if isinstance(schema, list):
        return set().union(*map(_fields, schema))
    if not isinstance(schema, dict):
        return set()
    props = schema.get("properties", {})
    return set(props) | set().union(*map(_fields, [*props.values(), schema.get("items")]))


def _short(text):
    """Cut long decimals in explanations to 6 places. The result itself keeps its own precision."""
    return re.sub(
        r"\d+\.\d{7,}(?:E[+-]?\d+)?|\d+(?:\.\d+)?E[+-]?\d+",
        lambda m: format(Decimal(m[0]).quantize(Decimal("0.000001"), ROUND_HALF_UP).normalize(), "f"),
        text,
    )


def _totals(lines):
    return sum(x.get("debit", 0) for x in lines), sum(x.get("credit", 0) for x in lines)


def _check(name, left, right):
    return {"name": name, "passed": abs(left - right) < CENT / 2, "left": left, "right": right, "difference": left - right}


check_equal = _check


_LINES = {
    "type": "array",
    "minItems": 1,
    "items": {
        "type": "object",
        "required": ["account"],
        "additionalProperties": False,
        "properties": {
            "account": {"type": "string", "minLength": 1},
            "debit": {"type": "number", "minimum": 0},
            "credit": {"type": "number", "minimum": 0},
        },
    },
}
_AMOUNTS = {"type": "object", "additionalProperties": {"type": "number"}}
CHECKS = {
    "journal": {"type": "object", "required": ["lines"], "additionalProperties": False, "properties": {"lines": _LINES}},
    "financial_position": {
        "type": "object",
        "required": ["assets", "equity", "liabilities"],
        "additionalProperties": False,
        "properties": {"assets": _AMOUNTS, "equity": _AMOUNTS, "liabilities": _AMOUNTS},
    },
    "total": {
        "type": "object",
        "required": ["parts", "stated_total"],
        "additionalProperties": False,
        "properties": {"parts": {"type": "array", "items": {"type": "number"}}, "stated_total": {"type": "number"}},
    },
}


def check(kind, data):
    """Check figures that did not come from `calculate`, such as a statement the model drafted."""
    if kind not in CHECKS:
        return {"status": "invalid_input", "message": f"kind must be one of: {', '.join(CHECKS)}"}
    errors = list(Draft202012Validator(CHECKS[kind]).iter_errors(data))
    if errors:
        return {"status": "invalid_input", "message": "; ".join(e.message for e in errors[:5])}
    try:
        d = _to_decimal(data)
    except Stop as s:
        return s.payload
    if kind == "journal":
        result = _check("Debits equal credits", *_totals(d["lines"]))
    elif kind == "financial_position":
        result = _check(
            "Assets equal equity plus liabilities",
            sum(d["assets"].values()),
            sum(d["equity"].values()) + sum(d["liabilities"].values()),
        )
    else:
        result = _check("Parts add up to the stated total", sum(d["parts"]), d["stated_total"])
    return _to_json({"status": "ok" if result["passed"] else "check_failed", **result})
