"""Download the external test sets into datasets/external (not committed to the repo).

Usage: uv run python datasets/fetch_external.py
"""

import io
import json
import tarfile
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

OUT = Path(__file__).parent / "external"
MMLU = [
    "professional_accounting",
    "high_school_statistics",
    "high_school_microeconomics",
    "high_school_macroeconomics",
]
RAW = "https://raw.githubusercontent.com/BUPT-Reasoning-Lab/FinanceReasoning/HEAD/data/FinanceReasoning/"

# Fixed version, so the answers cannot change under the tests. MIT licence, Column Tax. Its authors ask that the data stays
# out of training corpora, so it is downloaded and never committed.
TAX_RETURNS = "https://codeload.github.com/column-tax/tax-calc-bench/tar.gz/e4167ff1a873ff8bf8eeb79f9d7bf288a68ee58a"


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "dataset-fetch"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def mmlu(config):
    rows, offset = [], 0
    while True:
        q = urllib.parse.urlencode({"dataset": "cais/mmlu", "config": config, "split": "test", "offset": offset, "length": 100})
        page = json.loads(get("https://datasets-server.huggingface.co/rows?" + q))
        rows += [r["row"] for r in page["rows"]]
        offset += 100
        if offset >= page["num_rows_total"]:
            break
    (OUT / f"mmlu_{config}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    return config, len(rows)


def finance_reasoning(level):
    data = get(RAW + level + ".json")
    (OUT / f"financereasoning_{level}.json").write_bytes(data)
    return "financereasoning_" + level, len(json.loads(data))


def tax_returns():
    count = 0
    with tarfile.open(fileobj=io.BytesIO(get(TAX_RETURNS)), mode="r:gz") as tar:
        for member in tar:
            parts = Path(member.name).parts
            if member.isfile() and parts[1:4] == ("tax_calc_bench", "ty24", "test_data") and parts[-1] in ("input.json", "output.xml"):
                target = OUT / "taxcalcbench_ty24" / Path(parts[4]).name / parts[-1]
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(tar.extractfile(member).read())
                count += 1
    return "taxcalcbench_ty24", count // 2


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(4) as ex:
        jobs = [ex.submit(mmlu, c) for c in MMLU]
        jobs += [ex.submit(finance_reasoning, lv) for lv in ("easy", "medium", "hard")]
        jobs.append(ex.submit(tax_returns))
        for j in jobs:
            print(*j.result())
