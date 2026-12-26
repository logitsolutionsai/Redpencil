"""Checks the engine against questions and answers this project did not write."""

import json
from pathlib import Path

import pytest

from redpencil.engine import calculate

DATA = Path(__file__).parents[1] / "datasets"
MAP = json.loads((DATA / "external_map.json").read_text(encoding="utf-8"))
SOURCE = DATA / "external" / MAP["file"]


@pytest.mark.skipif(not SOURCE.exists(), reason="run datasets/fetch_external.py first")
@pytest.mark.parametrize("case", MAP["cases"], ids=lambda c: str(c["index"]))
def test_published_answer(case):
    row = json.loads(SOURCE.read_text(encoding="utf-8"))[case["index"]]
    assert row["question"].startswith(case["starts"])
    published = float(row["choices"][row["answer"]].replace("$", "").replace(",", ""))
    assert published == case["answer"]
    total = 0
    for call in case["calls"]:
        out = calculate(call["rule"], call["inputs"], call.get("framework"))
        assert out["status"] == "ok", out
        total += out["result"][call["path"]]
    assert abs(total - published) < 0.5 if published > 100 else round(total, 2) == published
