"""Runs every problem in datasets/testset through the engine and checks syllabus coverage."""

import inspect
import json
from pathlib import Path

import pytest

from redpencil import engine

ROOT = Path(__file__).parents[1]
SETS = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((ROOT / "datasets/testset").glob("*.json"))]
CASES = [c for s in SETS for c in s["cases"]]
ROUTES = [r for s in SETS for r in s["routing"]]
OUTSIDE = [q for s in SETS for q in s["out_of_scope"]]
GRAPH = engine.load_graph()


def dig(obj, path):
    for key in path.split("."):
        obj = obj[int(key)] if isinstance(obj, list) else obj[key]
    return obj


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
def test_case(case):
    out = engine.calculate(case["rule"], case["inputs"], case.get("framework"), case.get("as_of"))
    assert out["status"] == case.get("status", "ok"), out
    for path, value in case.get("expected", {}).items():
        assert dig(out["result"], path) == value, (path, out["result"])
    if out["status"] not in ("ok", "check_failed"):
        assert "result" not in out and out["message"]
    json.dumps(out)


@pytest.mark.parametrize("route", ROUTES, ids=lambda r: r["query"])
def test_the_right_rule_is_found_first(route):
    assert engine.find_rules(route["query"])["matches"][0]["id"] == route["expect"]


@pytest.mark.parametrize("query", OUTSIDE)
def test_out_of_scope_is_flagged(query):
    out = engine.find_rules(query)
    assert out["status"] in ("no_match", "weak_match") or out.get("warning"), out


def test_every_outcome_has_a_rule_and_every_calculation_has_problems():
    tested = {c["outcome"] for c in CASES}
    used = {c["rule"] for c in CASES}
    for ref, outcome in GRAPH["outcomes"].items():
        rules = [n for n in GRAPH["nodes"].values() if ref in n["syllabus"]]
        assert rules, f"{ref} has no rule"
        if outcome["kind"] == "calculation":
            assert ref in tested, f"{ref} has no test problem"
    assert {i for i, n in GRAPH["nodes"].items() if n["kind"] == "calculation"} <= used


@pytest.mark.parametrize("node", GRAPH["nodes"].values(), ids=lambda n: n["id"])
def test_graph_node_is_sound(node):
    assert node["sources"] and node["keywords"] and node["reviewed"] in (True, False)
    assert set(node["related"]) <= set(GRAPH["nodes"])
    assert set(node["syllabus"]) <= set(GRAPH["outcomes"])
    if node["kind"] == "concept":
        assert node["content"]
        return
    engine.Draft202012Validator.check_schema(node["inputs"])
    params = inspect.signature(engine.resolve(node)).parameters
    names = set(params) - {"framework"}
    assert names == set(node["inputs"]["properties"])
    required = {n for n in names if params[n].default is inspect.Parameter.empty}
    assert required == set(node["inputs"].get("required", []))
    assert ("framework" in params) == node["framework_sensitive"]


def test_everyday_words_find_the_rule():
    """The right rule must be among those shown for nearly all problems told as a story."""
    questions = json.loads((ROOT / "datasets/search_questions.json").read_text(encoding="utf-8"))["questions"]
    missed = [q["query"] for q in questions if q["expect"] not in {m["id"] for m in engine.find_rules(q["query"])["matches"]}]
    assert len(missed) <= len(questions) * 0.1, missed


def test_every_rule_is_listed():
    listed = {f"{area}.{name}" for area, names in engine.list_rules()["rules"].items() for name in names.split(", ")}
    assert listed == set(engine.load_graph()["nodes"])
