"""Bank statements against ledgers: planted differences must be found, and a guess must never pass as a fact."""

import random
from datetime import date, timedelta
from decimal import Decimal

import pytest
from python_calamine import CalamineWorkbook
from test_ledger import write_csv, write_xlsx

from redpencil.bank import Item, _marks, _Matcher, match_bank

HEAD = ["Date", "Description", "Money Out", "Money In", "Balance"]
BOOK = ["Date", "JE No", "Account Code", "Account Name", "Description", "Debit", "Credit"]
START = date(2025, 3, 1)


def month(seed=1, n=80):
    """Lines that agree: [(ledger date, bank date, text, amount)]."""
    rng, out = random.Random(seed), []
    for i in range(n):
        d = START + timedelta(rng.randrange(1, 24))
        amount = Decimal(rng.randint(1000, 900000)) / 100 * rng.choice((1, -1))
        out.append((d, d + timedelta(rng.randrange(0, 4)), f"Customer {i}" if amount > 0 else f"Supplier {i}", amount))
    return out


def statement(lines, opening=Decimal(5000)):
    rows, balance = [HEAD], opening
    for d, text, amount in sorted(lines, key=lambda x: x[0]):
        balance += amount
        rows.append([d, text, float(-amount) if amount < 0 else None, float(amount) if amount > 0 else None, float(balance)])
    return rows, balance


def ledger(lines):
    rows = [BOOK]
    for i, (d, text, amount) in enumerate(lines):
        dr, cr = (float(amount), None) if amount > 0 else (None, float(-amount))
        rows += [[d, f"JV{i}", 1010, "Bank", text, dr, cr], [d, f"JV{i}", 4000, "Other", text, cr, dr]]
    return rows


def run(tmp_path, bank_lines, book_lines, opening=Decimal(5000), book_balance=True, **options):
    rows, end = statement(bank_lines, opening)
    last = max(x[0] for x in bank_lines)
    if book_balance:
        options.setdefault("ledger_balance", float(opening + sum(a for d, _, a in book_lines if d <= last)))
    out = match_bank(
        write_xlsx(tmp_path / "bank.xlsx", ("Stmt", rows)), write_xlsx(tmp_path / "gl.xlsx", ("GL", ledger(book_lines))), **options
    )
    return out, end


def split(lines):
    return [(b, t, a) for _, b, t, a in lines], [(d, t, a) for d, _, t, a in lines]


def test_two_books_that_agree(tmp_path):
    out, _ = run(tmp_path, *split(month()))
    assert out["status"] == "ok" and out["reconciled"] is True and out["matched"]["statement_lines"] == 80
    assert out["not_in_the_ledger"]["count"] == out["not_on_the_statement"]["count"] == 0
    sheets = CalamineWorkbook.from_path(out["report"]).sheet_names
    assert sheets[:3] == ["Summary", "Not in the ledger", "Not on the statement"]


def test_planted_differences(tmp_path):
    bank, book = split(month())
    d = START + timedelta(26)
    bank += [
        (d, "MONTHLY SERVICE CHARGE", Decimal("-25.00")),
        (d, "Interest paid", Decimal("3.17")),
        (d, "Card payment ACME", Decimal("-5400.10")),
    ]
    bank += [(d, "Cheque deposit slip", Decimal("7777.77"))]
    book += [(d, "Slip a", Decimal("3333.33")), (d, "Slip b", Decimal("4444.44"))]
    book += [(d, "Acme", Decimal("-4500.10")), (d, "Cheque 20311 to Bolt", Decimal("-812.40"))]
    out, _ = run(tmp_path, bank, book)
    assert out["reconciled"] is True, out
    assert {x["likely"] for x in out["not_in_the_ledger"]["largest"]} == {"Bank charges", "Interest"}
    assert [x["amount"] for x in out["not_on_the_statement"]["largest"]] == [-812.4]
    assert out["mistakes_to_correct"][0]["why"] == "Two digits swapped" and out["mistakes_count"] == 1
    assert out["matched"]["how"]["several lines add up"] == 1


def test_a_missing_statement_line_is_noticed(tmp_path):
    bank, book = split(month())
    rows, _ = statement(bank)
    del rows[30]
    out = match_bank(write_xlsx(tmp_path / "b.xlsx", ("S", rows)), write_xlsx(tmp_path / "g.xlsx", ("G", ledger(book))), report=False)
    assert out["status"] == "incomplete" and "row 31" in out["problems"][0] and "missing" in out["problems"][0]


def test_an_old_difference_is_not_hidden(tmp_path):
    bank, book = split(month())
    out, _ = run(tmp_path, bank, book, ledger_balance=float(5000 + sum(a for *_, a in book) - 100))
    assert out["reconciled"] is False and out["balances"]["still_unexplained"] == 100 and out["status"] == "incomplete"
    out, _ = run(tmp_path, bank, book, book_balance=False, output=str(tmp_path / "x.xlsx"))
    assert out["reconciled"] is None and "ledger_balance" in out["to_finish"]


def test_equal_amounts_are_not_called_certain(tmp_path):
    d = START + timedelta(5)
    bank = [(d + timedelta(3), "TRANSFER 1", Decimal("-100")), (d + timedelta(20), "X", Decimal("-1"))]
    book = [(d, "Rent A", Decimal("-100")), (d + timedelta(1), "Rent B", Decimal("-100"))]
    out, _ = run(tmp_path, bank, book)
    assert out["matched"]["please_check"] == 1 and out["not_on_the_statement"]["count"] == 1
    # Wording decides when it can.
    bank[0] = (d + timedelta(3), "TRANSFER RENT A LANDLORD", Decimal("-100"))
    book = [(d, "Landlord", Decimal("-100")), (d + timedelta(3), "Cleaner", Decimal("-100"))]
    out, _ = run(tmp_path, bank, book, output=str(tmp_path / "y.xlsx"))
    assert out["not_on_the_statement"]["largest"][0]["text"] == "Cleaner" and out["matched"]["please_check"] == 0


def test_two_combinations_are_no_answer(tmp_path):
    d = START + timedelta(5)
    book = [(d + timedelta(i), f"p{i}", Decimal(x)) for i, x in enumerate((-100, -200, -150, -150, -999))]
    out, _ = run(tmp_path, [(d + timedelta(8), "BULK", Decimal(-300))], book)
    assert out["matched"]["statement_lines"] == 0 and out["several_combinations_fit"][0]["amount"] == -300


def test_a_cheque_that_clears_late(tmp_path):
    book = [(START, "Cheque 100245 Bolt", Decimal("-640.00")), (START + timedelta(3), "Cheque 100246 Nut", Decimal("-640.00"))]
    bank = [(START + timedelta(60), "CHQ 100246", Decimal("-640.00"))]
    out, _ = run(tmp_path, bank, book)
    assert out["matched"]["how"] == {"same amount and reference": 1}


@pytest.mark.parametrize("newest_first", [False, True])
@pytest.mark.parametrize("sign", [1, -1])
def test_one_amount_column_and_any_order(tmp_path, newest_first, sign):
    """The running balance tells which way the signs go, as on card and loan statements."""
    bank, book = split(month(3))
    rows, _ = statement(bank)
    body = [[str(r[0]), r[1], f"{sign * ((r[3] or 0) - (r[2] or 0)):,.2f}", f"{r[4]:,.2f}"] for r in rows[1:]]
    path = write_csv(tmp_path / "b.csv", [["Date", "Details", "Amount", "Balance"], *(body[::-1] if newest_first else body)])
    out = match_bank(
        path, write_xlsx(tmp_path / "g.xlsx", ("G", ledger(book))), ledger_balance=float(5000 + sum(a for *_, a in book)), report=False
    )
    assert out["reconciled"] is True and any("opposite sign" in a for a in out["assumptions"]) == (sign < 0)


def test_bank_debit_is_money_out_and_book_debit_is_money_in(tmp_path):
    bank, book = split(month(4))
    rows, _ = statement(bank)
    rows[0] = ["Date", "Description", "Debit", "Credit", "Balance"]
    balance, cash = Decimal(5000), [["Date", "Details", "Receipts", "Payments", "Balance"]]
    for d, t, a in sorted(book, key=lambda x: x[0]):
        balance += a
        cash.append([d, t, float(a) if a > 0 else None, float(-a) if a < 0 else None, float(balance)])
    path = write_xlsx(tmp_path / "b.xlsx", ("S", rows))
    for head in (cash[0], ["Date", "Details", "Debit", "Credit", "Balance"]):
        cash[0] = head
        out = match_bank(path, write_xlsx(tmp_path / f"c{head[2]}.xlsx", ("Cash", cash)), report=False)
        assert out["reconciled"] is True, out


def test_questions_and_bad_input(tmp_path):
    bank, book = split(month())
    rows, _ = statement(bank)
    good = write_xlsx(tmp_path / "b.xlsx", ("S", rows))
    two = ledger(book) + [[START, "Z", 1020, "Bank savings", "t", 5, None], [START, "Z", 4000, "Other", "t", None, 5]]
    path = write_xlsx(tmp_path / "g.xlsx", ("G", two))
    out = match_bank(good, path, report=False)
    assert out["status"] == "needs_input" and out["missing"] == ["account"] and "1020 Bank savings" in out["message"]
    assert match_bank(good, path, "1010", report=False)["matched"]["statement_lines"] == 80
    assert match_bank(good, path, "9", report=False)["status"] == "invalid_input"
    text = write_csv(tmp_path / "t.csv", [["Date", "Details", "Amount"], ["03/04/2025", "a", "5.00"], ["05/04/2025", "b", "6.00"]])
    out = match_bank(text, path, "1010", report=False)
    assert out["missing"] == ["date_order"] and "statement_options" in out["message"]
    assert match_bank(text, path, "1010", statement_options={"date_order": "mdy"}, report=False)["status"] in ("ok", "incomplete")
    for bad in (
        {"max_days": -1},
        {"max_days": True},
        {"statement_balance": "5"},
        {"statement_options": {"x": 1}},
        {"ledger_balance": float("nan")},
    ):
        assert match_bank(good, path, "1010", report=False, **bad)["status"] == "invalid_input"
    assert match_bank("C:/none.csv", path)["status"] == "invalid_input"


def test_unreadable_rows_are_reported(tmp_path):
    bank, book = split(month())
    rows, _ = statement(bank)
    rows[5][0] = "31/31/2025"
    out = match_bank(write_xlsx(tmp_path / "b.xlsx", ("S", rows)), write_xlsx(tmp_path / "g.xlsx", ("G", ledger(book))), report=False)
    assert out["status"] == "incomplete" and any("row 6" in p for p in out["problems"])


@pytest.mark.parametrize("seed", range(25))
def test_random_months_always_add_up(tmp_path, seed):
    """Whatever is missing on either side, the balances must close to the cent and no planted line may vanish."""
    rng = random.Random(seed)
    lines = month(seed, 120)
    bank, book = split(lines)
    lost = set(rng.sample(range(120), 12))
    only_bank, only_book = set(list(lost)[:6]), set(list(lost)[6:])
    bank = [x for i, x in enumerate(bank) if i not in only_book]
    book = [x for i, x in enumerate(book) if i not in only_bank]
    out, _ = run(tmp_path, bank, book, report=False)
    assert out["balances"]["still_unexplained"] == 0
    named = {x["text"] for x in out["not_in_the_ledger"]["largest"]}
    assert len(named & {lines[i][2] for i in only_bank}) >= 5, (named, only_bank)
    wrong = out["not_in_the_ledger"]["count"] - 6
    assert wrong <= 0 and out["matched"]["statement_lines"] >= 108


def test_large_files(tmp_path):
    import time

    rng, book, bank = random.Random(5), [], []
    for i in range(20000):
        d, a = START + timedelta(rng.randrange(300)), Decimal(rng.randint(100, 5000000)) / 100 * rng.choice((1, -1))
        if i % 50:
            book.append((d, f"n{i}", a))
        if i % 53:
            bank.append((d + timedelta(rng.randrange(3)), f"n{i}", a))
    rows, _ = statement(bank)
    b, g = write_xlsx(tmp_path / "b.xlsx", ("S", rows)), write_xlsx(tmp_path / "g.xlsx", ("G", ledger(book)))
    t = time.monotonic()
    out = match_bank(b, g)
    assert out["matched"]["statement_lines"] > 19000 and time.monotonic() - t < 40


def test_certain_matches_are_right():
    """Messy months whose truth is known: round amounts, repeated payees, payment runs, cheques, lines missing on either side.

    A match called certain may be wrong only where nothing in the files could tell two payments apart."""
    names = [f"{a} {b}" for a in "Acme Bolt Cedar Delta Eagle Falcon Garnet Harbor".split() for b in "Supplies Foods Motors".split()]
    right = wrong = asked = 0
    for seed in range(30):
        r, ours, theirs, truth = random.Random(seed), [], [], {}

        def add(side, day, text, amount, group, truth=truth):
            x = Item(len(truth), day, text, amount, _marks(text))
            truth[x] = group
            side.append(x)

        for g in range(200):
            d, who, k = START + timedelta(r.randrange(80)), r.choice(names), r.random()
            a = (Decimal(r.choice((50, 100, 250, 500, 1000))) if r.random() < 0.3 else Decimal(r.randint(500, 900000)) / 100) * r.choice(
                (1, -1)
            )
            later, says = d + timedelta(r.randrange(5)), who.upper()[:12] if r.random() < 0.6 else "TRANSFER"
            if k < 0.08:
                parts = [Decimal(r.randint(500, 90000)) / 100 for _ in range(r.randint(2, 5))]
                for p in parts:
                    add(ours, d, who, p, g)
                add(theirs, later, "BULK", sum(parts), g)
            elif k < 0.14:
                add(ours, d, f"Cheque {70000 + g} {who}", -abs(a), g)
                add(theirs, d + timedelta(r.randrange(40)), f"CHQ {70000 + g}", -abs(a), g)
            else:
                if k < 0.93:
                    add(ours, d, who, a, g)
                if not 0.86 < k < 0.93:
                    add(theirs, later, says, a, g)
        m = _Matcher(ours, theirs, 10)
        m.by_reference()
        m.by_amount()
        m.by_sum(float("inf"))
        for a, b, _, sure in m.groups:
            good = len({truth[x] for x in a + b}) == 1
            right, wrong, asked = right + (sure and good), wrong + (sure and not good), asked + (not sure)
    assert right > 4500 and wrong / right < 0.004 and asked / right < 0.12, (right, wrong, asked)
