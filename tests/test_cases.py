"""Long problems: the result of one rule feeds the next."""

import json
import re
from pathlib import Path

import pytest

from redpencil import engine

CASES = json.loads((Path(__file__).parents[1] / "datasets/cases.json").read_text(encoding="utf-8"))["cases"]


def dig(obj, path):
    for key in path.split("."):
        obj = obj[int(key)] if isinstance(obj, list) else obj[key]
    return obj


def fill(value, results):
    if isinstance(value, dict):
        return dig(results, value["from"]) if set(value) == {"from"} else {k: fill(v, results) for k, v in value.items()}
    return [fill(v, results) for v in value] if isinstance(value, list) else value


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
def test_long_problem(case):
    results = {}
    for step in case["steps"]:
        out = engine.calculate(step["rule"], fill(step["inputs"], results), step.get("framework"))
        assert out["status"] == "ok", (step["step"], out)
        results[step["step"]] = out["result"]
        for path, value in step["expected"].items():
            assert dig(out["result"], path) == value, (step["step"], path, out["result"])


def test_event_map_names_real_rules():
    nodes = engine.load_graph()["nodes"]
    text = " ".join(line for i, n in nodes.items() if i.startswith("case.") for line in n["content"])
    named = set(re.findall(r"\b[a-z_]+\.[a-z_]+\b", text))
    assert len(named) > 50 and named <= set(nodes), named - set(nodes)
