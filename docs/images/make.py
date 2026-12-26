"""Draw the README images from live tool output, so no figure in them is typed by hand.

Usage: uv run python docs/images/make.py <path to Chrome, Edge or Chromium>
"""

import subprocess
import sys
import tempfile
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE.parents[1] / "tests")]

import test_bank as sample  # noqa: E402

from redpencil import bank, explore, proof, work  # noqa: E402

WIDTH = 880
CSS = """
@import url('https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500&family=IBM+Plex+Sans:wght@400;500&display=block');
:root { --page:#f7f4ee; --card:#fdfbf7; --ink:#1f1b16; --second:#5e554a; --muted:#756c60; --line:rgba(31,27,22,.1); --red:#b3261e; }
* { box-sizing:border-box; margin:0 }
body { width:880px; padding:40px; background:var(--page); color:var(--ink); font:400 15px/24px 'IBM Plex Sans',sans-serif }
h1 { font-size:28px; line-height:36px; font-weight:500; max-width:720px }
.lead { margin-top:8px; color:var(--second) }
.card { margin-top:32px; padding:8px 24px; background:var(--card); border:1px solid var(--line); border-radius:12px }
.tool { margin-top:16px; font:400 13px/20px 'IBM Plex Mono',monospace; color:var(--muted) }
.num, td.n, th.n { font-family:'IBM Plex Mono',monospace; font-variant-numeric:tabular-nums; text-align:right; white-space:nowrap }
table { width:100%; border-collapse:collapse } th { font-weight:400; font-size:13px; color:var(--muted); text-align:left; height:40px }
th.n { font-family:inherit } td { height:48px; border-top:1px solid var(--line) } .second { color:var(--second) } .muted { color:var(--muted) }
.red { color:var(--red) } s { text-decoration-thickness:1.5px; text-decoration-color:var(--red) } small { font-size:13px; line-height:20px }
svg { display:block } svg text { font:400 13px 'IBM Plex Sans',sans-serif; fill:var(--second) } svg .m { paint-order:stroke; stroke:var(--card); stroke-width:6px; font-family:'IBM Plex Mono',monospace }
"""
TICK = '<svg width="16" height="16" fill="none" stroke="#5e554a" stroke-width="1.5"><path d="M2.5 9.5 6 13 13.5 3"/></svg>'
CROSS = '<svg width="16" height="16" fill="none" stroke="#b3261e" stroke-width="1.75"><path d="M3 3 13 13M13 3 3 13"/></svg>'


def money(x):
    return f"{x:,.2f}".replace("-", "\u2212")


def verify():
    names = {
        "base": "Depreciable base",
        "depreciation": "Depreciation",
        "after": "Profit after depreciation",
        "tax": "Tax",
        "net": "Net profit",
    }
    formulas = ["cost - salvage", "base / life", "profit - depreciation", "after * tax_rate", "after - tax"]
    claims = [80000, 11250, 38750, 9687.5, 29062.5]
    facts = {"cost": 90000, "salvage": 10000, "life": 8, "profit": 50000, "tax_rate": 0.25}
    out = work.verify_work(facts, [{"id": i, "claim": c, "formula": f} for i, c, f in zip(names, claims, formulas)])
    assert out["mistakes"] == ["depreciation"]
    rows, after = "", False
    for step in out["steps"]:
        wrong, right = step["verdict"] == "wrong", step.get("right_figure")
        # The margin: a tick for a proved line, a cross for the mistake, and a line from it to all that it spoiled.
        mark = TICK if step["verdict"] == "proved" else CROSS if wrong else '<i class="dot"></i>'
        last = step is out["steps"][-1]
        thread = f'<i class="thread {"start" if wrong else "end" if last else ""}"></i>' if wrong or after else ""
        after |= wrong
        note = step["possible_cause"][0].rstrip(".") if wrong else "Follows from the facts" if not after else "Carried forward"
        rows += f"""<tr class="{"hit" if wrong else ""}"><td class="margin">{thread}<b>{mark}</b></td><td>{names[step["id"]]}</td>
          <td class="{"red" if wrong else "muted"}"><small>{note[0].upper() + note[1:]}</small></td>
          <td class="n {"" if step["verdict"] == "proved" or wrong else "second"}">{f"<s>{money(step['claim'])}</s>" if wrong else money(step["claim"])}</td>
          <td class="n {"red" if wrong else ""}">{money(right) if right is not None else ""}</td></tr>"""
    return f"""<style>.margin {{ position:relative; width:40px }} .margin b {{ position:relative; display:block; width:16px; background:var(--card) }}
      .dot {{ display:block; width:8px; height:8px; margin:4px; border-radius:4px; background:var(--red) }}
      .thread {{ position:absolute; left:8.25px; width:1.5px; top:-1px; bottom:0; background:var(--red) }} .start {{ top:32px }} .end {{ bottom:24px }}
      td.n,th.n {{ width:144px }}</style>
      <h1>One line is wrong. The next three inherit it</h1>
      <p class="lead">A machine costs 90,000, is worth 10,000 after 8 years, and tax is 25%</p>
      <div class="card"><table><tr><th></th><th>Line</th><th>Finding</th><th class="n">As written</th><th class="n">Should be</th></tr>{rows}</table></div>
      <p class="tool">verify_work</p>"""


def reconcile():
    statement, book = sample.split(sample.month(9))
    day = sample.START + timedelta(26)
    statement += [(day, "MONTHLY SERVICE CHARGE", Decimal("-25.00")), (day, "Card payment ACME", Decimal("-5400.10"))]
    book += [(day, "Acme", Decimal("-4500.10")), (day, "Cheque 20311 to Bolt", Decimal("-812.40"))]
    with tempfile.TemporaryDirectory() as folder:
        files = [("s.xlsx", ("Statement", sample.statement(statement)[0])), ("g.xlsx", ("Ledger", sample.ledger(book)))]
        paths = [sample.write_xlsx(Path(folder) / name, sheet) for name, sheet in files]
        out = bank.match_bank(*paths, ledger_balance=float(5000 + sum(a for *_, a in book)))
    b, charge = out["balances"], out["not_in_the_ledger"]["largest"][0]
    cheque, slip = out["not_on_the_statement"]["largest"][0], out["mistakes_to_correct"][0]
    wrong, true = slip["ledger"]["amount"], slip["statement"]["amount"]
    end = b["balance_after_these"]
    assert out["reconciled"] and end == b["ledger_balance_after_these"] and out["matched"]["statement_lines"] == 80
    assert round(b["ledger_balance"] + charge["amount"] + true - wrong, 2) == end

    def side(title, start, items):
        lines = "".join(
            f'<div class="row"><span>{n}<br><small class="{c}">{d}</small></span><span class="num">{money(a)}</span></div>'
            for n, d, a, c in items
        )
        return f"""<div class="side"><div class="row"><span>{title}</span><span class="num">{money(start)}</span></div>{lines}</div>"""

    left = side("Bank statement", b["statement_balance"], [(cheque["text"], "Not yet cleared", cheque["amount"], "muted")])
    fix = f"Entered as {money(-wrong)}, paid {money(-true)}"
    right = side(
        "Ledger",
        b["ledger_balance"],
        [("Service charge", "Not in the ledger", charge["amount"], "muted"), ("Acme, digits swapped", fix, true - wrong, "red")],
    )
    return f"""<style>.two {{ display:grid; grid-template-columns:1fr 1fr; padding:0 }} .side {{ padding:16px 24px; min-height:216px }} .side + .side {{ border-left:1px solid var(--line) }}
      .row {{ display:flex; justify-content:space-between; padding:8px 0 }} .row + .row {{ margin-top:4px }}
      .meet {{ grid-column:1/3; border-top:1px solid var(--line); padding:20px 24px 24px; text-align:center }}
      .meet .num {{ display:inline-block; font-size:28px; line-height:40px; font-weight:500; border-bottom:4px double var(--ink) }}</style>
      <h1>{out["matched"]["statement_lines"]} lines match, and three explain the difference</h1>
      <p class="lead">A month of bank lines against the ledger, each side corrected until both agree</p>
      <div class="card two">{left}{right}<div class="meet"><p class="second">Both sides come to</p><span class="num">{money(end)}</span></div></div>
      <p class="tool">match_bank</p>"""


def missing():
    facts = ["sales == 80000", "gross_profit == 0.25 * sales", "cost_of_sales == sales - gross_profit", "opening == 5000"]
    facts += ["cost_of_sales == opening + purchases - closing"]
    ask = lambda *more: proof.prove(facts + list(more), find="purchases")
    exact, span, unknown = ask("closing == 7000"), ask("closing >= 6000", "closing <= 9000"), ask()
    assert (exact["verdict"], span["verdict"], unknown["verdict"]) == ("determined", "range", "not_determined")
    whole = lambda v: f"{v:,.0f}"
    x = lambda v: 304 + (v - 60000) / 5000 * 424
    grid = "".join(
        f'<path d="M{x(v)} 8V208" stroke="rgba(31,27,22,.1)"/><text class="m" x="{x(v)}" y="232" text-anchor="middle">{whole(v)}</text>'
        for v in range(60000, 65001, 1000)
    )
    label = lambda y, a, b: f'<text x="0" y="{y}" style="fill:#1f1b16;font-size:15px">{a}</text><text x="0" y="{y + 20}">{b}</text>'
    low, high, value = span["lowest"], span["highest"], exact["value"]
    need = unknown["would_settle_it"][0]
    return f"""<h1>Purchases were never recorded, but can be proved</h1>
      <p class="lead">Sales 80,000 at a 25% margin, opening stock 5,000</p>
      <div class="card" style="padding:24px"><svg width="752" height="240">{grid}
      {label(36, "Closing stock is 7,000", "One possible answer")}{label(104, "Between 6,000 and 9,000", "A proved range")}{label(172, "Not counted", f"Asks for {need} stock")}
      <circle cx="{x(value)}" cy="40" r="6" fill="#b3261e"/><text class="m" x="{x(value) + 16}" y="45" style="fill:#b3261e;font-size:15px;font-weight:500">{whole(value)}</text>
      <path d="M{x(low)} 108H{x(high)}M{x(low)} 100v16M{x(high)} 100v16" stroke="#1f1b16" stroke-width="2"/>
      <text class="m" x="{x(low)}" y="92" text-anchor="middle" style="fill:#1f1b16">{whole(low)}</text><text class="m" x="{x(high)}" y="92" text-anchor="middle" style="fill:#1f1b16">{whole(high)}</text>
      <path d="M304 176H728" stroke="#756c60" stroke-width="2" stroke-dasharray="2 8" stroke-linecap="round"/></svg></div>
      <p class="tool">prove</p>"""


def sensitivity():
    inputs = {"rate_percent": 10, "cash_flows": [-1000, 300, 400, 500]}
    ranked = explore.explore("appraisal.npv", inputs, "npv")
    even = explore.explore("appraisal.npv", inputs, "npv", find="cash_flows.3", target=0)["answers"][0]["cash_flows.3"]
    names = {
        "cash_flows.0": "Cost today",
        "cash_flows.3": "Year 3 return",
        "cash_flows.2": "Year 2 return",
        "cash_flows.1": "Year 1 return",
    }
    names["rate_percent"] = "Discount rate"
    values = {k: f"{abs(v):,.0f}" for k, v in zip(["cash_flows.0", "cash_flows.1", "cash_flows.2", "cash_flows.3"], inputs["cash_flows"])}
    values["rate_percent"] = "10%"
    x = lambda v: 264 + (v + 150) / 250 * 440
    base, bars = ranked["npv"], ""
    for i, r in enumerate(ranked["most_important_first"]):
        y, (low, high) = 36 + i * 44, sorted((r["if_lower"], r["if_higher"]))
        color, ink = ("#b3261e", "#b3261e") if i == 0 else ("#b9afa1", "#5e554a")
        bars += f"""<text x="0" y="{y + 15}" style="fill:#1f1b16;font-size:15px">{names[r["input"]]}</text><text class="m" x="184" y="{y + 15}" text-anchor="end">{values[r["input"]]}</text>
          <rect x="{x(low)}" y="{y}" width="{x(high) - x(low)}" height="20" rx="2" fill="{color}"/>
          <text class="m" x="{x(low) - 8}" y="{y + 15}" text-anchor="end" style="fill:{ink}">{money(low)}</text><text class="m" x="{x(high) + 8}" y="{y + 15}" style="fill:{ink}">{money(high)}</text>"""
    marks = f"""<path d="M{x(0)} 24V256" stroke="#756c60" stroke-dasharray="3 4"/><path d="M{x(base)} 24V256" stroke="#1f1b16"/>
      <text x="{x(base) - 8}" y="14" text-anchor="end">Now {money(base)}</text><text x="{x(0) + 8}" y="14">Break-even</text>"""
    return f"""<h1>This project loses {money(-base)}. Its cost matters most</h1>
      <p class="lead">Net present value when each figure moves 10% either way. To break even, year 3 must return {money(even)}</p>
      <div class="card" style="padding:24px"><svg width="752" height="264">{bars}{marks}</svg></div>
      <p class="tool">explore_rule</p>"""


def main(browser):
    for name, draw, height in (("verify", verify, 516), ("bank", reconcile, 548), ("prove", missing, 508), ("explore", sensitivity, 532)):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            page = Path(folder) / "page.html"
            page.write_text(f"<!doctype html><meta charset=utf-8><style>{CSS}</style>{draw()}", encoding="utf-8")
            flags = [
                "--headless",
                "--hide-scrollbars",
                "--force-device-scale-factor=2",
                "--virtual-time-budget=8000",
                f"--user-data-dir={folder}/p",
            ]
            shot = [f"--window-size={WIDTH},{height}", f"--screenshot={HERE / name}.png", page.as_uri()]
            subprocess.run([browser, *flags, *shot], check=True, capture_output=True, timeout=60)


if __name__ == "__main__":
    main(sys.argv[1])
