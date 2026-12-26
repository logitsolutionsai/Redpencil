"""Solve trial/problems.json with Claude, with and without the engine, and grade the answers.

Usage: uv run python trial/run.py --model haiku [--only T1 T2] [--workers 5]
Each run gets an empty folder and no file or shell tools, so the model cannot see the answers.
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).parent
ROOT = HERE.parent
FORMAT = """

Finish with one line in exactly this form, using plain numbers rounded to 2 decimals:
ANSWER: {keys}
If the problem cannot be solved because a necessary fact is missing, finish with: ANSWER: NEEDS_INFO
If the reporting framework forbids the method asked for, finish with: ANSWER: NOT_PERMITTED"""
BASE = "You solve accounting problems. Nobody can answer questions during the task."


def command(arm, model):
    cmd = [
        shutil.which("claude"),
        "-p",
        "--model",
        model,
        "--restricted",
        "--strict-mcp-config",
        "--tools",
        "",
        "--disable-slash-commands",
        "--no-session-persistence",
        "--output-format",
        "stream-json",
        "--verbose",
        "--max-budget-usd",
        "0.50",
    ]
    system = BASE
    if arm == "engine":
        config = {
            "mcpServers": {"redpencil": {"command": sys.executable, "args": ["-m", "redpencil.server"], "env": {"PYTHONPATH": str(ROOT)}}}
        }
        path = Path(tempfile.gettempdir()) / "redpencil_trial_mcp.json"
        if not path.exists() or path.read_text(encoding="utf-8") != json.dumps(config):
            path.write_text(json.dumps(config), encoding="utf-8")
        skill = (ROOT / "skills/redpencil/SKILL.md").read_text(encoding="utf-8").split("---", 2)[2]
        system += "\n" + skill
        cmd += ["--mcp-config", str(path), "--allowedTools", "mcp__redpencil"]
    return cmd + ["--system-prompt", system]


def grade(text, want):
    found = re.findall(r"ANSWER:\s*\**\s*(\{.*?\}|NEEDS_INFO|NOT_PERMITTED)", text, re.S)
    if not found:
        return False, None
    got = found[-1]
    if got.startswith("{"):
        try:
            got = json.loads(got)
        except ValueError:
            return False, got
    if isinstance(want, str) or isinstance(got, str):
        return got == want, got
    ok = all(isinstance(got.get(k), (int, float)) and abs(got[k] - v) <= 0.02 for k, v in want.items())
    return ok, got


def solve(job):
    arm, p, model = job
    keys = p.get("keys") or list(p["answer"])
    prompt = p["problem"] + FORMAT.format(keys=json.dumps({k: 0 for k in keys}))
    started = time.time()
    with tempfile.TemporaryDirectory() as empty:
        try:
            run = subprocess.run(
                command(arm, model), input=prompt, capture_output=True, text=True, encoding="utf-8", cwd=empty, timeout=400
            )
            lines, error = run.stdout.splitlines(), run.stderr[-500:]
        except subprocess.TimeoutExpired:
            lines, error = [], "timeout"
    calls, final, used = [], {}, None
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") == "system" and event.get("subtype") == "init":
            used = {"model": event.get("model"), "tools": event.get("tools"), "mcp": event.get("mcp_servers")}
        if event.get("type") in ("assistant", "user"):
            content = event["message"]["content"]
            for block in content if isinstance(content, list) else []:
                if block.get("type") == "tool_use":
                    calls.append({"tool": block["name"], "input": block["input"]})
                elif block.get("type") == "tool_result" and calls:
                    text = json.dumps(block.get("content"))
                    status = re.search(r'\\*"status\\*":\s*\\*"(\w+)', text)
                    calls[-1].setdefault("status", status.group(1) if status else text[:300])
        if event.get("type") == "result":
            final = event
    ok, got = grade(final.get("result") or "", p["answer"])
    return {
        "id": p["id"],
        "arm": arm,
        "correct": ok,
        "got": got,
        "want": p["answer"],
        "calls": calls,
        "seconds": round(time.time() - started, 1),
        "cost_usd": final.get("total_cost_usd"),
        "failed": None if final.get("subtype") == "success" else (final.get("subtype") or error or "no result"),
        "setup": used,
        "text": final.get("result"),
    }


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--model", default="haiku")
    a.add_argument("--only", nargs="*")
    a.add_argument("--workers", type=int, default=5)
    a.add_argument("--arms", nargs="*", default=["plain", "engine"])
    a.add_argument("--repeat", type=int, default=1)
    a.add_argument("--problems", default="problems.json")
    a.add_argument("--name", help="results file name")
    args = a.parse_args()
    problems = json.loads((HERE / args.problems).read_text(encoding="utf-8"))
    problems = [p for p in problems if not args.only or p["id"] in args.only]
    jobs = [(arm, p, args.model) for _ in range(args.repeat) for p in problems for arm in args.arms]
    with ThreadPoolExecutor(args.workers) as ex:
        rows = list(ex.map(solve, jobs))
    out = HERE / "results"
    out.mkdir(exist_ok=True)
    name = f"{args.model}{'-' + '-'.join(args.only) if args.only else ''}.json"
    (out / (f"{args.name}.json" if args.name else name)).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    for r in rows:
        print(
            r["id"],
            r["arm"],
            "OK" if r["correct"] else "WRONG",
            r["got"],
            f"{r['seconds']}s",
            r["cost_usd"],
            [c["tool"].split("__")[-1] + ":" + c.get("status", "?")[:14] for c in r["calls"]],
            r["failed"] or "",
        )
    for arm in args.arms:
        mine = [r for r in rows if r["arm"] == arm]
        print(
            arm,
            sum(r["correct"] for r in mine),
            "/",
            len(mine),
            "failed runs",
            sum(bool(r["failed"]) for r in mine),
            "mean seconds",
            round(sum(r["seconds"] for r in mine) / len(mine), 1),
            "cost",
            round(sum(r["cost_usd"] or 0 for r in mine), 3),
        )


if __name__ == "__main__":
    main()
