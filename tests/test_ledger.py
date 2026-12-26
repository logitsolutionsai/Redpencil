"""Ledger files as people really export them: planted faults must be found, and nothing may be guessed or dropped in silence."""

import csv
import random
from datetime import date, datetime, timedelta

import pytest
import xlsxwriter
from python_calamine import CalamineWorkbook

from redpencil import engine, tables
from redpencil.ledger import check_ledger, read_ledger

HEAD = [
    "JE No",
    "Posting Date",
    "Entry Date",
    "Account Code",
    "Account Name",
    "Description",
    "Debit",
    "Credit",
    "Prepared By",
    "Approved By",
]
YEAR = {"period_start": "2025-01-01", "period_end": "2025-12-31"}


def weekday(d):
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def clean_rows(n=300, seed=1):
    """Balanced weekday entries that no test should flag."""
    rng, rows = random.Random(seed), []
    for i in range(n):
        day = weekday(date(2025, 1, 2) + timedelta(days=rng.randrange(355)))
        amount = round(rng.uniform(20, 9000), 2)
        a, b = rng.sample(range(1000, 1012), 2)
        for account, debit, credit in ((a, amount, None), (b, None, amount)):
            rows.append(
                [f"JE{i:04}", day, day, account, f"Account {account}", f"Invoice {i}", debit, credit, rng.choice("AB") and "amy", "dan"]
            )
    return rows


def write_xlsx(path, *sheets):
    book = xlsxwriter.Workbook(str(path))
    day = book.add_format({"num_format": "yyyy-mm-dd"})
    for name, rows in sheets:
        ws = book.add_worksheet(name)
        for r, row in enumerate(rows):
            for c, v in enumerate(row):
                if isinstance(v, date):
                    ws.write_datetime(r, c, v, day)
                elif v is not None:
                    ws.write(r, c, v)
    book.close()
    return str(path)


def write_csv(path, rows, delimiter=",", encoding="utf-8"):
    with open(path, "w", newline="", encoding=encoding) as f:
        csv.writer(f, delimiter=delimiter).writerows(["" if v is None else v for v in r] for r in rows)
    return str(path)


def balances(rows, opening=0):
    totals = {}
    for r in rows:
        totals[r[3]] = round(totals.get(r[3], 0) + (r[6] or 0) - (r[7] or 0), 2)
    return [["Account Code", "Account Name", "Opening Balance", "Closing Balance"]] + [
        [a, f"Account {a}", opening, round(opening + v, 2)] for a, v in sorted(totals.items())
    ]


def report(out):
    book = CalamineWorkbook.from_path(out["report"])
    return {n: book.get_sheet_by_name(n).to_python(skip_empty_area=False) for n in book.sheet_names}


def test_clean_ledger_has_no_findings(tmp_path):
    rows = clean_rows()
    path = write_xlsx(tmp_path / "gl.xlsx", ("GL", [HEAD, *rows]), ("TB", balances(rows)))
    out = check_ledger(path, path, trial_balance_sheet="TB", sheet="GL", closing_day="2026-01-15", approval_limit=50000, **YEAR)
    assert out["status"] == "ok" and out["balanced"] and out["to_review"] == 0 and out["problems"] == []
    assert out["found"] == {} and set(out["tests_not_run"]) == {"night", "same_invoice"}
    assert out["complete"] == {"agrees": True, "accounts": 12, "accounts_that_differ": 0, "largest": []}


PLANTED = {
    "unbalanced": lambda d: [("X1", d, d, 1001, 500.0, None, "Fee", "amy", "dan"), ("X1", d, d, 1002, None, 450.0, "Fee", "amy", "dan")],
    "outside_period": lambda d: _pair("X1", date(2026, 1, 5), 311.17),
    "after_closing": lambda d: _pair("X1", date(2025, 12, 31), 311.17, entered=date(2026, 1, 20)),
    "same_person": lambda d: _pair("X1", d, 311.17, approved="AMY"),
    "under_limit": lambda d: _pair("X1", d, 9800.5),
    "two_dates": lambda d: [
        ("X1", d, d, 1001, 5.5, None, "Fee", "amy", "dan"),
        ("X1", date(2025, 6, 4), d, 1002, None, 5.5, "Fee", "amy", "dan"),
    ],
    "late": lambda d: _pair("X1", d, 311.17, entered=weekday(d + timedelta(days=40))),
    "suspect_words": lambda d: _pair("X1", d, 311.17, text="Entry to balance as per CEO"),
    "rare_account": lambda d: _pair("X1", d, 311.17, account=9999),
    "rare_person": lambda d: _pair("X1", d, 311.17, by="zoe"),
    "repeated_line": lambda d: _pair("X1", d, 311.17) + _pair("X1", d, 311.17),
    "same_entry_again": lambda d: _pair("X1", d, 311.17) + _pair("X2", d + timedelta(days=1), 311.17),
}


def _pair(entry, d, amount, entered=None, text="Fee", by="amy", approved="dan", account=1001):
    e = entered or d
    return [(entry, d, e, account, amount, None, text, by, approved), (entry, d, e, 1002, None, amount, text, by, approved)]


@pytest.mark.parametrize("fault", PLANTED)
def test_each_planted_fault_is_found_and_nothing_else(tmp_path, fault):
    extra = [[e, d, n, a, f"Account {a}", t, dr, cr, by, ok] for e, d, n, a, dr, cr, t, by, ok in PLANTED[fault](date(2025, 6, 3))]
    path = write_xlsx(tmp_path / "gl.xlsx", ("GL", [HEAD, *clean_rows(), *extra]))
    out = check_ledger(path, closing_day="2026-01-15", approval_limit=10000, report=False, **YEAR)
    assert set(out["found"]) == {fault}
    assert {t["entry"] for t in out["top_entries"]} <= {"X1", "X2"} and out["top_entries"]


def test_weak_signs_are_counted_but_not_listed_alone(tmp_path):
    rows = [[e, d, n, a, "x", t, dr, cr, by, ok] for e, d, n, a, dr, cr, t, by, ok in _pair("X1", date(2025, 6, 7), 20000, text="")]
    out = check_ledger(write_xlsx(tmp_path / "gl.xlsx", ("GL", [HEAD, *clean_rows(), *rows])), report=False)
    assert set(out["found"]) == {"weekend", "round", "no_text"} and out["to_review"] == 1
    out = check_ledger(
        write_xlsx(tmp_path / "g2.xlsx", ("GL", [HEAD, *clean_rows(), *[[*r[:5], "Fee", *r[6:]] for r in rows]])), report=False
    )
    assert out["to_review"] == 1  # weekend and round together
    rows = [[*r[:5], "Fee", 311.17 if r[6] else None, 311.17 if r[7] else None, *r[8:]] for r in rows]
    out = check_ledger(write_xlsx(tmp_path / "g3.xlsx", ("GL", [HEAD, *clean_rows(), *rows])), report=False)
    assert set(out["found"]) == {"weekend"} and out["to_review"] == 0


@pytest.mark.parametrize("missing", [0, 7, 599])
def test_a_missing_line_breaks_the_agreement_with_the_trial_balance(tmp_path, missing):
    rows = clean_rows()
    tb = write_csv(tmp_path / "tb.csv", balances(rows, opening=12.34))
    gone = rows.pop(missing)
    out = check_ledger(write_xlsx(tmp_path / "gl.xlsx", ("GL", [HEAD, *rows])), tb, report=False)
    assert out["complete"]["agrees"] is False and out["complete"]["accounts_that_differ"] == 1
    assert out["complete"]["largest"][0]["account"] == str(gone[3])
    assert out["complete"]["largest"][0]["difference"] == (gone[6] or -gone[7])
    assert not out["balanced"] and out["found"]["unbalanced"]["entries"] == 1


def test_trial_balance_without_opening_balances_proves_nothing(tmp_path):
    rows = clean_rows()
    tb = [[r[0], r[1], r[3]] for r in balances(rows, opening=5)]
    out = check_ledger(write_xlsx(tmp_path / "gl.xlsx", ("GL", [HEAD, *rows])), write_csv(tmp_path / "tb.csv", tb), report=False)
    assert out["complete"]["agrees"] == "not proved"


def test_leading_zeros_lost_by_excel(tmp_path):
    rows = [["1", date(2025, 6, 3), 100, "x", 5, None], ["1", date(2025, 6, 3), 200, "x", None, 5]]
    gl = write_xlsx(tmp_path / "gl.xlsx", ("GL", [["Entry No", "Date", "Account No", "Memo", "Debit", "Credit"], *rows]))
    tb = write_csv(tmp_path / "tb.csv", [["Account No", "Opening", "Closing"], ["0100", 0, 5], ["0200", 0, -5]])
    out = check_ledger(gl, tb, report=False)
    assert out["complete"]["agrees"] is True and any("leading zeros" in a for a in out["assumptions"])


def messy(rows, order="%d/%m/%Y"):
    """Title lines, text amounts, blank rows, subtotals, a repeated heading and a grand total."""
    out = [
        ["ACME Ltd"],
        ["General ledger 2025"],
        [],
        [
            " JE No",
            "Posting Date ",
            "Entry Date",
            "Account Code",
            "Account Name",
            "Description",
            "Debit ($)",
            "Credit ($)",
            "Prepared By",
            "Approved By",
        ],
    ]
    for i, r in enumerate(rows):
        dr, cr = (f"{v:,.2f}" if v else "-" for v in r[6:8])
        out.append(
            [
                r[0],
                r[1].strftime(order),
                r[2].strftime(order),
                f" {r[3]}",
                r[4],
                r[5],
                f"${dr}" if i % 3 == 0 and dr != "-" else dr,
                cr,
                r[8],
                r[9],
            ]
        )
        if i % 100 == 99:
            out += [[], ["Subtotal", "", "", "", "", "", "9,999.00", "9,999.00"], list(out[3])]
    return [*out, ["Grand Total", "", "", "", "", "", "1.00", "1.00"]]


@pytest.mark.parametrize("delimiter,encoding", [(",", "utf-8"), (";", "utf-8-sig"), ("\t", "utf-16"), ("|", "cp1252")])
def test_messy_csv_gives_the_same_answer_as_the_clean_file(tmp_path, delimiter, encoding):
    rows = clean_rows()
    rows[0][5] = "Café"
    clean = check_ledger(write_xlsx(tmp_path / "gl.xlsx", ("GL", [HEAD, *rows])), report=False)
    out = check_ledger(write_csv(tmp_path / "gl.csv", messy(rows), delimiter, encoding), report=False)
    for key in ("status", "debits", "credits", "balanced", "found", "to_review"):
        assert out[key] == clean[key]
    assert out["file"]["header_row"] == 4 and out["file"]["lines"] == 600
    assert out["file"]["rows_left_out"] == {"total line": 7, "heading repeated": 6}


def simple(dates, amounts=("5.00", "5.00")):
    rows = [["Entry No", "Date", "Account", "Memo", "Debit", "Credit"]]
    for i, d in enumerate(dates):
        rows += [[i, d, "Cash", "x", amounts[0], ""], [i, d, "Sales", "x", "", amounts[1]]]
    return rows


def test_unclear_dates_are_asked_not_guessed(tmp_path):
    path = write_csv(tmp_path / "gl.csv", simple(["03/04/2025", "05/06/2025"]))
    out = check_ledger(path, report=False)
    assert out["status"] == "needs_input" and out["missing"] == ["date_order"]
    assert check_ledger(path, report=False, date_order="dmy")["file"]["first_date"] == "2025-04-03"
    assert check_ledger(path, report=False, date_order="mdy")["file"]["first_date"] == "2025-03-04"


def test_mixed_date_orders_are_refused(tmp_path):
    out = check_ledger(write_csv(tmp_path / "gl.csv", simple(["25/04/2025", "04/25/2025"])), report=False)
    assert out["status"] == "invalid_input" and "mix" in out["message"]
    out = check_ledger(write_csv(tmp_path / "g2.csv", simple(["25/04/2025"])), report=False, date_order="mdy")
    assert out["status"] == "invalid_input"


def test_dates_swapped_by_excel_are_noticed(tmp_path):
    """Opening a day-first CSV in US Excel turns 03/04 into 4 March and leaves 25/04 as text."""
    true = [date(2025, 4, d) for d in (3, 4, 5, 6, 7, 21, 22, 23, 24, 25)]
    seen = [d.replace(month=d.day, day=d.month) if d.day <= 12 else d.strftime("%d/%m/%Y") for d in true]
    path = write_xlsx(tmp_path / "gl.xlsx", ("GL", simple(seen, (5, 5))))
    out = check_ledger(path, report=False)
    assert out["status"] == "needs_input" and out["missing"] == ["swapped_dates"]
    fixed = check_ledger(path, report=False, swapped_dates=True)
    assert (fixed["file"]["first_date"], fixed["file"]["last_date"]) == ("2025-04-03", "2025-04-25")


def test_european_amounts(tmp_path):
    out = check_ledger(write_csv(tmp_path / "gl.csv", simple(["2025-01-03"], ("1.234,56", "1.234,56")), ";"), report=False)
    assert out["debits"] == 1234.56 and out["balanced"]
    out = check_ledger(write_csv(tmp_path / "g2.csv", simple(["2025-01-03"], ("1.234", "1.234")), ";"), report=False)
    assert out["status"] == "needs_input" and out["missing"] == ["decimal_mark"]
    out = check_ledger(write_csv(tmp_path / "g3.csv", simple(["2025-01-03"], ("1.234,56", "1,234.56")), ";"), report=False)
    assert out["status"] == "needs_input"


def test_rows_that_cannot_be_read_are_never_hidden(tmp_path):
    rows = simple(["2025-01-03", "2025-01-06"], (5, 5))
    rows[1][4] = "abc"
    rows[4][1] = "someday"
    out = check_ledger(write_csv(tmp_path / "gl.csv", rows), report=False)
    assert out["status"] == "incomplete" and "2 rows could not be read" in out["problems"][0]
    assert "row 2" in out["problems"][0] and "row 5" in out["problems"][0]


def test_formula_errors_are_reported(tmp_path):
    book = xlsxwriter.Workbook(str(tmp_path / "gl.xlsx"))
    ws = book.add_worksheet()
    for r, row in enumerate(simple(["2025-01-03", "2025-01-06"], (5, 5))):
        ws.write_row(r, 0, row)
    ws.write_formula(1, 4, "=1/0", None, "#DIV/0!")
    book.close()
    out = check_ledger(str(tmp_path / "gl.xlsx"), report=False)
    assert out["status"] == "incomplete" and "formula error" in out["problems"][0]


def test_date_and_number_on_the_first_line_only(tmp_path):
    """QuickBooks journal layout: details once per entry, then an unlabelled total."""
    rows = [["Date", "Transaction Type", "Num", "Name", "Memo", "Account", "Debit", "Credit"]]
    for i in range(1, 31):
        rows += [[f"01/{i:02}/2025", "Journal Entry", i, "", "Fee", "Cash", "10.00", ""], ["", "", "", "", "", "Sales", "", "10.00"]]
        rows += [["", "", "", "", "", "", "$10.00", "$10.00"], []]
    out = check_ledger(write_csv(tmp_path / "j.csv", rows), report=False)
    assert out["status"] == "ok" and out["file"]["entries"] == 30 and out["file"]["lines"] == 60 and out["debits"] == 300
    assert "unbalanced" not in out["found"] and out["file"]["rows_left_out"] == {"total line without a label": 30}


def test_accounts_as_headings(tmp_path):
    """QuickBooks general ledger layout: the account is a heading above its lines."""
    rows = [["", "Date", "Transaction Type", "Num", "Memo/Description", "Split", "Debit", "Credit", "Balance"]]
    rows += [
        ["Bank"],
        ["Checking"],
        ["", "Beginning Balance", "", "", "", "", "", "", "50.00"],
        ["", "01/15/2025", "Deposit", "7", "Sale", "Sales", "10.00", "", "60.00"],
    ]
    rows += [["Total for Checking", "", "", "", "", "", "$10.00", ""], ["Total for Bank", "", "", "", "", "", "$10.00", ""]]
    rows += [
        ["Sales"],
        ["", "01/15/2025", "Deposit", "7", "Sale", "Checking", "", "10.00", "10.00"],
        ["Total for Sales", "", "", "", "", "", "", "$10.00"],
    ]
    tb = write_csv(tmp_path / "tb.csv", [["Account", "Opening", "Closing"], ["Checking", 50, 60], ["Sales", 0, -10]])
    out = check_ledger(write_csv(tmp_path / "gl.csv", rows), tb, report=False)
    assert out["status"] == "ok" and out["file"]["lines"] == 2 and out["balanced"] and out["complete"]["agrees"] is True


def test_amount_with_side_column_and_signed_amount(tmp_path):
    rows = [["Doc No", "Date", "GL Account", "D/C", "Amount"], [1, "2025-01-03", 100, "S", 5], [1, "2025-01-03", 200, "H", 5]]
    out = check_ledger(write_csv(tmp_path / "a.csv", rows), report=False)
    assert out["balanced"] and out["debits"] == 5
    rows = [["Doc No", "Date", "GL Account", "Amount"], [1, "2025-01-03", 100, "5.00"], [1, "2025-01-03", 200, "(5.00)"]]
    assert check_ledger(write_csv(tmp_path / "b.csv", rows), report=False)["balanced"]


def test_unsigned_amounts_do_not_accuse_every_entry(tmp_path):
    rows = [["Doc No", "Date", "GL Account", "Amount"]] + [[i // 2, "2025-01-03", 100 + i % 2, 5] for i in range(40)]
    out = check_ledger(write_csv(tmp_path / "a.csv", rows), report=False)
    assert "unbalanced" not in out["found"] and "debit and credit" in out["tests_not_run"]["unbalanced"] and not out["balanced"]


def test_choice_of_sheet_and_columns_is_asked(tmp_path):
    rows = simple(["2025-01-03"], (5, 5))
    path = write_xlsx(tmp_path / "gl.xlsx", ("Jan", rows), ("Feb", rows))
    out = check_ledger(path, report=False)
    assert out["status"] == "needs_input" and "Jan, Feb" in out["message"]
    assert check_ledger(path, sheet="Feb", report=False)["status"] == "ok"
    odd = [["Id", "When", "Where", "In", "Out"], [1, "2025-01-03", "Cash", 5, ""], [1, "2025-01-03", "Sales", "", 5]]
    path = write_csv(tmp_path / "odd.csv", odd)
    assert check_ledger(path, report=False)["status"] == "needs_input"
    out = check_ledger(path, columns={"entry": "Id", "date": "when", "account": "Where", "debit": "In", "credit": "Out"}, report=False)
    assert out["status"] == "ok" and out["balanced"]
    two = [["Entry No", "Date", "Account", "Debit USD", "Credit USD", "Debit EUR", "Credit EUR"], [1, "2025-01-03", "a", 5, "", 4, ""]]
    out = check_ledger(write_csv(tmp_path / "two.csv", two), report=False)
    assert out["status"] == "needs_input" and "Debit USD" in out["message"]


def test_report_is_safe_and_never_overwrites(tmp_path):
    rows = clean_rows(20) + [
        ["X1", date(2025, 6, 3), date(2025, 6, 3), 1001, "=1+1", '=HYPERLINK("http://x","suspense")', 700.0, None, "amy", "amy"]
    ]
    path = write_xlsx(tmp_path / "gl.xlsx", ("GL", [HEAD]))
    write_csv(tmp_path / "gl.csv", [HEAD, *rows])
    path = str(tmp_path / "gl.csv")
    first, second = check_ledger(path), check_ledger(path)
    assert first["report"] != second["report"] and check_ledger(path, output=first["report"])["status"] == "invalid_input"
    sheets = report(first)
    line = next(r for r in sheets["Lines to review"] if r[0] == "X1")
    assert line[4] == "=1+1" and line[5].startswith("=HYPERLINK") and line[6] == 700
    assert any(r[1] == "X1" and r[0] >= 5 for r in sheets["Entries to review"][1:])
    book = CalamineWorkbook.from_path(first["report"])
    assert (
        not any(v for r in book.get_sheet_by_name("Lines to review").to_formula() for v in r)
        if hasattr(book.get_sheet_by_name("Summary"), "to_formula")
        else True
    )


@pytest.mark.parametrize("content", [b"", b"\n\n", b"a", b"\x00\x01\x02", b"Date,Account,Debit,Credit\n", b"PK\x03\x04broken"])
@pytest.mark.parametrize("kind", ["csv", "xlsx"])
def test_broken_files_get_a_plain_answer(tmp_path, content, kind):
    p = tmp_path / f"x.{kind}"
    p.write_bytes(content)
    assert check_ledger(str(p), report=False)["status"] in ("invalid_input", "needs_input")


@pytest.mark.parametrize(
    "options",
    [
        {"date_order": "ymd"},
        {"decimal_mark": ";"},
        {"approval_limit": -1},
        {"approval_limit": True},
        {"period_end": "31/12/2025"},
        {"sheet": "nope"},
    ]
    + [
        {"period_start": "2026-01-01", "period_end": "2025-01-01"},
        {"columns": {"date": "nope"}},
        {"columns": {"colour": "Date"}},
        {"columns": [1]},
    ],
)
def test_wrong_options_are_refused(tmp_path, options):
    path = write_csv(tmp_path / "gl.csv", simple(["2025-01-03"]))
    assert check_ledger(path, report=False, **options)["status"] == "invalid_input"


@pytest.mark.parametrize(
    "text,mark,value",
    [
        ("1,234.50", ".", "1234.50"),
        ("$5", ".", "5"),
        ("(12.00)", ".", "-12.00"),
        ("12.00-", ".", "-12.00"),
        ("-$1,000", ".", "-1000"),
        ("12.5 CR", ".", "-12.5"),
    ]
    + [
        ("1.234,5", ",", "1234.5"),
        ("1 234,5", ",", "1234.5"),
        ("12,34,567.00", ".", "1234567.00"),
        ("\u22125", ".", "-5"),
        ("-", ".", None),
        (" ", ".", None),
    ]
    + [(".5", ".", "0.5"), ("USD 7", ".", "7"), ("($1.00)", ".", "-1.00")],
)
def test_amounts(text, mark, value):
    got = tables.to_amount(text, mark)
    assert got is None if value is None else got == engine.Decimal(value)


@pytest.mark.parametrize("text", ["abc", "1,23.4", "1.2.3", "12/1", "5 apples", "#REF!", "1e5", ",", "--5"])
def test_things_that_are_not_amounts(text):
    with pytest.raises(tables.Unreadable):
        tables.to_amount(text)


@pytest.mark.parametrize(
    "value,order,want",
    [
        ("2025-01-03", "mdy", date(2025, 1, 3)),
        ("2025-01-03T10:00:00Z", "mdy", date(2025, 1, 3)),
        ("3-Jan-25", "mdy", date(2025, 1, 3)),
        ("Jan 3, 2025", "dmy", date(2025, 1, 3)),
    ]
    + [
        ("3/1/25 14:22", "dmy", date(2025, 1, 3)),
        (20250103.0, "mdy", date(2025, 1, 3)),
        (45660.0, "mdy", date(2025, 1, 3)),
        (datetime(2025, 1, 3, 9), "mdy", date(2025, 1, 3)),
    ]
    + [("03.01.2025", "dmy", date(2025, 1, 3)), ("", "mdy", None)],
)
def test_dates(value, order, want):
    assert tables.to_date(value, order) == want


@pytest.mark.parametrize("value", ["31/02/2025", "2025-13-01", "soon", 5.0, True, "3-Foo-25", "0001-01-01"])
def test_things_that_are_not_dates(value):
    with pytest.raises(tables.Unreadable):
        tables.to_date(value, "dmy")


def test_steps_pass_figures_on():
    first = {
        "id": "bank",
        "rule_id": "bank.reconciliation",
        "inputs": {"cash_book_balance": 14500, "unpresented_cheques": [{"amount": 3200}]},
    }
    second = {
        "id": "back",
        "rule_id": "bank.reconciliation",
        "inputs": {"bank_statement_balance": {"$from": "bank.result.bank_statement_balance"}},
    }
    out = engine.calculate_steps([first, second])
    assert out["status"] == "ok" and out["steps"]["bank"] == engine.calculate(first["rule_id"], first["inputs"])
    assert out["steps"]["back"] == engine.calculate("bank.reconciliation", {"bank_statement_balance": 17700})
    out = engine.calculate_steps([second, first])
    assert out["status"] == "incomplete" and out["not_ok"] == ["back"] and out["steps"]["bank"]["status"] == "ok"
    first["inputs"] = {"nonsense": 1}
    out = engine.calculate_steps([first, second])
    assert out["steps"]["back"]["status"] == "not_run" and out["not_ok"] == ["bank", "back"]
    second["inputs"] = {"bank_statement_balance": {"$from": "bank.result.nothing"}}
    first["inputs"] = {"cash_book_balance": 1}
    assert "There is:" in engine.calculate_steps([first, second])["steps"]["back"]["message"]
    for bad in ([], "x", [1], [{"rule_id": "x"}], [first, first], [{**first, "id": "a.b"}], [{**first, "colour": 1}]):
        assert engine.calculate_steps(bad)["status"] == "invalid_input"


def test_one_row_per_entry_with_two_account_columns(tmp_path):
    head = ["JE ID", "Date", "Entry Timestamp", "Debit Account", "Credit Account", "Amount", "Vendor", "Invoice No", "Preparer", "Approver"]
    rows = [[f"J{i}", "2025-01-06", "2025-01-06 09:00:00", 500 + i, 200, 10 + i, "Acme", f"INV-{i}", "SYSTEM", "SYSTEM"] for i in range(30)]
    rows += [["K1", "2025-03-04", "2025-03-04 23:15", 501, 200, 77, "ACME", "INV-0007", "amy", "amy"]]
    rows += [["K2", "2025-06-04", "2025-06-04 11:15", 501, 200, 77, "Acme", "inv 7a", "amy", "bob"]]
    out = check_ledger(write_csv(tmp_path / "gl.csv", [head, *rows]), report=False)
    assert out["balanced"] and out["file"]["lines"] == 64 and out["file"]["entries"] == 32
    assert {k: v["entries"] for k, v in out["found"].items()} == {"same_invoice": 2, "same_person": 1, "night": 1}


def test_trial_balance_with_credits_shown_as_positive(tmp_path):
    rows = [
        ["1", "2025-01-03", "Cash", "x", 5, ""],
        ["1", "2025-01-03", "Sales", "x", "", 5],
        ["2", "2025-01-03", "Rent", "x", 2, ""],
        ["2", "2025-01-03", "Cash", "x", "", 2],
    ]
    gl = write_csv(tmp_path / "gl.csv", [["Entry No", "Date", "Account", "Memo", "Debit", "Credit"], *rows])
    tb = [["Account", "Opening Balance", "Closing Balance"], ["Cash", 10, 13], ["Sales", 0, 5], ["Rent", 0, 2], ["Capital", 10, 10]]
    out = check_ledger(gl, write_csv(tmp_path / "tb.csv", tb), report=False)
    assert out["complete"]["agrees"] is True and any("without a minus" in a for a in out["assumptions"])
    tb[2][2] = 6
    out = check_ledger(gl, write_csv(tmp_path / "t2.csv", tb), report=False)
    assert out["complete"]["agrees"] is False and out["complete"]["largest"][0]["account"] == "Sales"


@pytest.mark.parametrize("seed", range(60))
def test_every_row_is_accounted_for_however_broken(tmp_path, seed):
    """Tested, unreadable or left out with a reason: the three must add up to the rows in the file."""
    rng, rows = random.Random(seed), messy(clean_rows(25, seed))
    for _ in range(rng.randrange(1, 40)):
        row = rng.choice(rows[4:])
        if row:
            row[rng.randrange(len(row))] = rng.choice(
                ["", "abc", "#REF!", "1e9", "-", "=1+1", "(5)", "12/13/2025", "\n", "Total", "Opening balance", "\u202e", "9" * 40, 0, None]
            )
    if seed % 3 == 0:
        rng.shuffle(rows)
    path = write_csv(tmp_path / "gl.csv", rows)
    try:
        ledger = read_ledger(path, date_order="dmy", decimal_mark=".")
    except engine.Stop:
        return
    below = [r for r in ledger.table.rows[ledger.table.header + 1 :] if any(v.strip() for v in r)]
    assert len(ledger.lines) + len(ledger.unread) + len(ledger.left_out) == len(below)
    assert check_ledger(path, date_order="dmy", decimal_mark=".", report=seed % 10 == 0)["status"] in ("ok", "incomplete")
