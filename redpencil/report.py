"""Writes the findings as an Excel workbook."""

from datetime import date
from decimal import Decimal

import xlsxwriter

from redpencil.engine import CENT

MAX_ROWS = 1_000_000


class _Book:
    def __init__(self, path):
        self.book = xlsxwriter.Workbook(str(path), {"constant_memory": True, "strings_to_formulas": False, "strings_to_urls": False})
        add = self.book.add_format
        self.head = add({"bold": True, "bg_color": "#1F3864", "font_color": "white", "text_wrap": True, "valign": "top"})
        self.title = add({"bold": True, "font_size": 14})
        self.wrap = add({"text_wrap": True, "valign": "top"})
        self.money = add({"num_format": "#,##0.00;[Red]-#,##0.00", "valign": "top"})
        self.day = add({"num_format": "yyyy-mm-dd", "valign": "top"})
        self.bad = add({"bold": True, "font_color": "#C00000", "text_wrap": True, "valign": "top"})

    def cell(self, ws, r, c, v, style=None):
        """Writes text as text always, so that nothing in the ledger can run as a formula."""
        if isinstance(v, Decimal):
            ws.write_number(r, c, float(v), style or self.money)
        elif isinstance(v, bool):
            ws.write_string(r, c, "yes" if v else "no", style or self.wrap)
        elif isinstance(v, int):
            ws.write_number(r, c, v, style)
        elif isinstance(v, date):
            ws.write_datetime(r, c, v, style or self.day)
        elif v not in (None, ""):
            ws.write_string(r, c, str(v)[:32_000], style or self.wrap)

    def table(self, name, headings, widths, rows):
        ws = self.book.add_worksheet(name)
        for i, w in enumerate(widths):
            ws.set_column(i, i, w)
        ws.freeze_panes(1, 0)
        for i, h in enumerate(headings):
            ws.write_string(0, i, h, self.head)
        n = 0
        for n, row in enumerate(rows, 1):
            if n > MAX_ROWS:
                break
            for i, v in enumerate(row):
                self.cell(ws, n, i, v)
        ws.autofilter(0, 0, max(n, 1), len(headings) - 1)


def write_ledger_report(path, source, ledger, entries, ranked, counts, common, skipped, agreed, summary, digits):
    from redpencil.ledger import TESTS, _name

    b = _Book(path)
    try:
        ws = b.book.add_worksheet("Summary")
        ws.set_column(0, 0, 34)
        ws.set_column(1, 1, 90)
        f = summary["file"]
        ws.write_string(0, 0, "Ledger check", b.title)
        rows = [
            ("File", source),
            ("Sheet and header row", f"{f['sheet']}, row {f['header_row']}"),
            ("Lines and entries tested", f"{f['lines']:,} lines in {f['entries']:,} entries"),
            ("Dates", f"{f['first_date']} to {f['last_date']}"),
            ("Debits", summary["debits"]),
            ("Credits", summary["credits"]),
            ("Debits equal credits", summary["balanced"]),
            ("Agrees with trial balance", _complete(summary["complete"])),
            ("Entries to review", summary["to_review"]),
            ("Rows not read", len(ledger.unread)),
        ]
        r = 2
        for label, value in rows:
            b.cell(ws, r, 0, label)
            b.cell(ws, r, 1, value)
            r += 1
        for label, items, style in (
            ("Problem", summary["problems"], b.bad),
            ("Assumption", summary["assumptions"], None),
            ("Columns used", [", ".join(f"{k} = {v}" for k, v in f["columns"].items())], None),
            (
                "Note",
                [
                    "Findings are reasons to look, not proof. Entries with fewer than 2 points are counted on the Tests sheet but not listed.",
                    "No accountant has reviewed this tool.",
                ],
                None,
            ),
        ):
            for item in items:
                b.cell(ws, r, 0, label, style)
                b.cell(ws, r, 1, item, style)
                r += 1

        b.table(
            "Tests",
            ["Test", "Points", "Entries found", "Result"],
            [48, 9, 14, 80],
            (
                (
                    meaning,
                    points,
                    counts[t],
                    f"NOT RUN: {skipped[t]}" if t in skipped else "Too common to give points" if t in common else "Run on every entry",
                )
                for t, (points, meaning) in TESTS.items()
            ),
        )
        b.table(
            "Entries to review",
            ["Points", "Entry", "First row in file", "Date", "Entered", "Largest line", "Prepared by", "Description", "Why"],
            [8, 16, 10, 12, 12, 16, 16, 40, 80],
            (
                (
                    points,
                    _name(k),
                    g[0].row,
                    g[0].date,
                    g[0].entered,
                    size,
                    g[0].by,
                    next((x.text for x in g if x.text), ""),
                    "; ".join(TESTS[t][1] + (f" ({d})" if d else "") for t, d in hits.items()),
                )
                for points, size, k, g, hits in ranked
            ),
        )
        b.table(
            "Lines to review",
            ["Entry", "Row in file", "Date", "Account", "Account name", "Description", "Debit", "Credit"],
            [16, 10, 12, 18, 30, 50, 16, 16],
            (
                (
                    _name(k),
                    x.row,
                    x.date,
                    x.account,
                    x.name,
                    x.text,
                    x.amount if x.amount > 0 else None,
                    -x.amount if x.amount < 0 else None,
                )
                for _, _, k, g, _ in ranked
                for x in g
            ),
        )
        if agreed is not None:
            b.table(
                "Trial balance",
                ["Account", "Name", "Opening", "Movement in ledger", "Closing", "Difference", "Agrees", "On trial balance"],
                [18, 36, 16, 18, 16, 16, 9, 12],
                (
                    (
                        x["account"],
                        x["name"],
                        x["opening"],
                        x["movement"],
                        x["closing"],
                        x["difference"],
                        abs(x["difference"]) < CENT / 2,
                        x["on_trial_balance"],
                    )
                    for x in agreed
                ),
            )
        if digits:
            b.table(
                "First digits",
                ["First digit", "Lines found", "Expected (Benford)"],
                [12, 14, 20],
                ((d["digit"], d["found"], d["expected"]) for d in digits["first_digits"]),
            )
        b.table("Rows not read", ["Row in file", "Why"], [12, 60], ledger.unread)
        b.table("Rows left out", ["Row in file", "Why", "Text"], [12, 30, 60], ledger.left_out)
    finally:
        b.book.close()


def _complete(value):
    if isinstance(value, str):
        return value
    agrees = value["agrees"]
    word = agrees if isinstance(agrees, str) else "yes" if agrees else "NO"
    return f"{word}: {value['accounts_that_differ']} of {value['accounts']} accounts differ. {value.get('message', '')}".strip()


def write_bank_report(path, statement, ledger, summary, groups, open_ours, reasons, slips, before, copies, end):
    from redpencil.bank import stale

    b = _Book(path)
    try:
        ws = b.book.add_worksheet("Summary")
        ws.set_column(0, 0, 44)
        ws.set_column(1, 1, 90)
        ws.write_string(0, 0, "Bank reconciliation", b.title)
        done = summary["reconciled"]
        rows = [("Statement", statement), ("Ledger", ledger), ("Period", f"{summary['period']['from']} to {summary['period']['to']}")]
        rows += [(k.replace("_", " ").capitalize(), v) for k, v in summary["balances"].items()]
        rows.append(("Reconciled", "not proved: " + summary["to_finish"] if done is None else done))
        rows += [("Statement lines matched", f"{summary['matched']['statement_lines']:,} of {summary['lines']['statement']:,}")]
        rows += [("Problem", p) for p in summary["problems"]] + [("Assumption", a) for a in summary["assumptions"]]
        for r, (name, v) in enumerate(rows, 2):
            bad = name == "Problem" or (name == "Reconciled" and done is not True)
            b.cell(ws, r, 0, name, b.bad if bad else None)
            b.cell(ws, r, 1, v)
        head, wide = ["Row", "Date", "Text", "Amount"], [8, 12, 60, 15]
        line = lambda x: (x.row, x.date, x.text, x.amount)  # noqa: E731
        b.table("Not in the ledger", [*head, "Likely"], [*wide, 48], ((*line(x), why) for x, why in reasons))
        notes = lambda x: "; ".join(  # noqa: E731
            t
            for t, on in (("Twice in the ledger", copies[x.date, x.amount, x.text.lower()] > 1), ("Older than 180 days", stale(x, end)))
            if on
        )
        b.table("Not on the statement", [*head, "Note"], [*wide, 40], ((*line(x), notes(x)) for x in open_ours))
        b.table(
            "Mistakes to correct",
            [*(f"Ledger {h.lower()}" for h in head), *(f"Statement {h.lower()}" for h in head), "Why"],
            [*wide, *wide, 50],
            ((*line(x), *line(y), why) for x, y, why in slips),
        )
        b.table(
            "Matched",
            ["Match", "Side", *head, "How", "Certain"],
            [8, 12, *wide, 30, 10],
            (
                (n, side, *line(x), how, "yes" if sure else "please check")
                for n, (ours, theirs, how, sure) in enumerate(groups, 1)
                for side, items in (("Ledger", ours), ("Statement", theirs))
                for x in items
            ),
        )
        b.table("Before the period", head, wide, (line(x) for x in before))
    finally:
        b.book.close()
