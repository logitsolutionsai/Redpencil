"""Matches a bank statement with the ledger's bank account and says why each line that is left over is left over.

A match is only called sure when nothing else could explain it. The running balance on the statement proves that no line is
missing and which way the signs go. Everything that is a guess is called one.
"""

import logging
import math
import re
import time
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from redpencil import tables
from redpencil.engine import Stop, _to_json, invalid, need
from redpencil.ledger import _cell, _free_path, _pick_sheet, read_ledger
from redpencil.tables import OPENING, SIDES, TOTAL, Unreadable, to_amount, to_key

log = logging.getLogger(__name__)
ZERO = Decimal(0)
ROLES = ["date", "text", "money_in", "money_out", "cheque", "amount", "side", "closing"]
CLOSING = re.compile(r"\b(?:closing|ending) balance\b|\bbalance carried\b|\bcarried forward\b", re.I)
REFERENCE_DAYS = 200  # a cheque can clear months later
STALE_DAYS = 180
SHOWN, SECONDS, MAX_SUMS = 15, 5, 20_000
COMMON_WORDS = set(
    "payment transfer from the and for ref reference bank card deposit withdrawal invoice inv bill cheque check chq received paid ltd llc inc".split()
)
# Wording on a statement, and what such a line usually is. A suggestion for a person to confirm.
USUAL = (
    (r"\b(?:fees?|charges?|commission|service charge|maintenance)\b", "Bank charges"),
    (r"\binterest\b", "Interest"),
    (r"\b(?:returned|bounced|dishonou?red|nsf|reversal|chargeback|unpaid)\b", "Returned or reversed item"),
    (r"\b(?:direct debit|standing order|autopay|subscription|dd|ach debit)\b", "Regular payment not recorded yet"),
    (r"\b(?:tax|irs|eftps|vat|hmrc)\b", "Tax payment"),
    (r"\b(?:payroll|salary|salaries|wages)\b", "Payroll"),
    (r"\b(?:dividend)\b", "Dividend"),
)


@dataclass(slots=True, eq=False)
class Item:
    row: int
    date: date
    text: str
    amount: Decimal  # money in positive, money out negative
    marks: frozenset  # reference numbers in the line
    balance: Decimal | None = None


# --- Reading ---------------------------------------------------------------------------------------------------------


def _marks(*parts):
    """Reference numbers: 4 or more digits, without leading zeros. Years and dates are left out."""
    found = set()
    for p in parts:
        for m in re.findall(r"(?<![\d.,/-])\d{4,}(?![\d/]|[.,-]\d)", p):
            m = m.lstrip("0")
            if len(m) >= 3 and not (len(m) == 4 and m[:2] in ("19", "20")):
                found.add(m)
    return frozenset(found)


def _is_statement(c):
    return "date" in c and (("money_in" in c and "money_out" in c) or "amount" in c)


def _read(path, ours, sheet=None, columns=None, date_order=None, decimal_mark=None, swapped_dates=None):
    """A bank statement, or with ours=True a cash book, where a debit is money in."""
    table, notes = _pick_sheet(path, ROLES, sheet, columns, _is_statement)
    c, notes = table.columns, list(notes)
    split = "money_in" in c and "money_out" in c
    mark = tables.settle_mark(
        table, (["money_in", "money_out"] if split else ["amount"]) + ["closing"] * ("closing" in c), decimal_mark, notes
    )
    order, swap = tables.settle_dates(table, "date", date_order, swapped_dates, notes)
    if split and ours and tables.words(table.label("money_in")) in ("credit", "cr", "credits"):
        c["money_in"], c["money_out"] = c["money_out"], c["money_in"]
    items, unread, outs, opening = [], [], [], None
    for n, row in enumerate(table.rows[table.header + 1 :], table.header + 2):
        labels = [v.strip() for v in row if isinstance(v, str) and v.strip()]
        if not any(v != "" for v in row) or [str(v).strip() for v in row] == table.names:
            continue
        raw = _cell(row, c["date"])
        try:
            balance = to_amount(_cell(row, c["closing"]), mark) if "closing" in c else None
            if any(OPENING.search(x) for x in labels):
                if opening is None:
                    opening = balance
                continue
            if any(CLOSING.search(x) for x in labels) or (raw in ("", None) and labels and TOTAL.search(labels[0])):
                continue
            if split:
                into, out = to_amount(_cell(row, c["money_in"]), mark), to_amount(_cell(row, c["money_out"]), mark)
                amount = None if into is None and out is None else (into or ZERO) - (out or ZERO)
                if out:
                    outs.append(out)
            else:
                amount = to_amount(_cell(row, c["amount"]), mark)
                if amount is not None and "side" in c:
                    side = tables.words(_cell(row, c["side"]))
                    if side not in SIDES:
                        raise Unreadable("no debit or credit mark")
                    amount = abs(amount) * (SIDES[side] if ours else -SIDES[side])
            when = tables.to_date(raw, order)
            if swap and isinstance(raw, date):
                when = when.replace(month=when.day, day=when.month)
        except Unreadable as e:
            unread.append((n, str(e)))
            continue
        text = to_key(_cell(row, c.get("text")))
        if amount is None or when is None:
            if amount is None and when is None and items and text and not balance:
                items[-1].text += " " + text  # long descriptions run over several rows
                items[-1].marks |= _marks(text)
            elif amount is not None or (when is not None and balance is None):
                unread.append((n, "no date" if when is None else "no amount"))
            continue
        cheque = to_key(_cell(row, c.get("cheque")))
        number = cheque.lstrip("0")
        items.append(
            Item(
                n,
                when,
                f"{text} {cheque}".strip(),
                amount,
                _marks(text, cheque) | ({number} if number.isdigit() and len(number) > 2 else set()),
                balance,
            )
        )
    if not items:
        raise invalid(f"No line could be read on sheet {table.sheet!r}. First problems: {unread[:3]}")
    if outs and all(x < 0 for x in outs):  # some banks print money out with a minus in its own column
        for x in items:
            x.amount = -abs(x.amount) if x.amount > 0 and _cell(table.rows[x.row - 1], c["money_out"]) not in ("", None) else x.amount
        notes.append("Money out is printed with a minus sign in its own column. It was read as money out.")
    return SimpleNamespace(table=table, items=items, unread=unread, assumptions=notes, opening=opening, closing=None, breaks=[])


def _chain(items, sign, opening):
    """(rows whose balance does not follow from the one before, opening, closing) for lines in time order."""
    breaks, running, start = [], opening, opening
    waiting = ZERO  # amounts since the last printed balance
    for x in items:
        waiting += sign * x.amount
        if x.balance is None:
            continue
        if running is None:
            start = x.balance - waiting
        elif abs(running + waiting - x.balance) >= Decimal("0.005"):
            breaks.append((x.row, x.balance - running - waiting))
        running, waiting = x.balance, ZERO
    return breaks, start, None if running is None else running + waiting


def _settle_balance(book, whose):
    """Uses the running balance to fix the order and the signs, and to find missing lines."""
    printed = sum(x.balance is not None for x in book.items)
    if not printed:
        book.opening = None
        return
    tries = []
    for back in (book.items[0].date > book.items[-1].date, book.items[0].date <= book.items[-1].date):
        for sign in (1, -1):
            lines = book.items[::-1] if back else book.items
            breaks, start, end = _chain(lines, sign, book.opening)
            tries.append((len(breaks), len(tries), sign, back, breaks, start, end))
    count, _, sign, back, breaks, start, end = min(tries, key=lambda t: t[:2])
    if count > max(1, printed // 5):
        book.breaks = [(None, f"The running balance on the {whose} does not follow from its amounts, so it was not used.")]
        return
    if sign < 0 and printed > 1:
        for x in book.items:
            x.amount = -x.amount
        book.assumptions.append(
            f"The running balance shows that amounts on the {whose} have the opposite sign (plus is money out). They were turned round."
        )
    if back:
        book.items.reverse()
    book.opening, book.closing = start, end
    book.breaks = [(row, f"{whose} row {row}: the balance is off by {gap}. A line may be missing or changed there.") for row, gap in breaks]


def _our_side(path, account, sheet, columns, date_order, decimal_mark, swapped_dates):
    """The bank account from a full ledger, or a cash book that holds nothing else."""
    try:
        ledger = read_ledger(path, sheet, columns, date_order, decimal_mark, swapped_dates)
    except Stop as s:
        if not s.payload["message"].startswith(("No ledger line", "No sheet has")):
            raise
        try:
            book = _read(path, True, sheet, columns, date_order, decimal_mark, swapped_dates)
        except Stop as other:
            raise (s if other.payload["message"].startswith("No sheet has") else other) from None
        _settle_balance(book, "cash book")
        return book, []
    names = {}
    for x in ledger.lines:
        names.setdefault(x.account, x.name)
    if account is None:
        likely = {a: n for a, n in names.items() if re.search(r"\b(?:bank|cash|checking|current account)\b", f"{a} {n}", re.I)}
        if len(names) > 1 and len(likely) != 1:
            shown = "; ".join(f"{a} {n}".strip() for a, n in list((likely or names).items())[:20])
            raise need(
                f"Which ledger account is this bank account? Give account. {'Likely' if likely else 'Accounts'}: {shown}.", "account"
            )
        account = next(iter(likely or names))
        ledger.assumptions.append(f"Account {f'{account} {names[account]}'.strip()!r} was taken as this bank account.")
    wanted = str(account).strip().lower()
    chosen = [a for a, n in names.items() if wanted in (a.lower(), n.lower())]
    if not chosen:
        raise invalid(f"No line uses account {account!r}. Accounts: {'; '.join(f'{a} {n}'.strip() for a, n in list(names.items())[:20])}.")
    lines = [x for x in ledger.lines if x.account == chosen[0]]
    items = [
        Item(x.row, x.date, " ".join(filter(None, (x.text, x.vendor))), x.amount, _marks(x.text, x.entry or "", x.invoice)) for x in lines
    ]
    return SimpleNamespace(
        table=ledger.table, items=items, unread=ledger.unread, assumptions=ledger.assumptions, opening=None, closing=None, breaks=[]
    ), lines


# --- Matching --------------------------------------------------------------------------------------------------------


def _words(item):
    """Words that can name a payee, cut to 5 letters because banks cut names short."""
    return {w[:5] for w in re.findall(r"[a-z]{3,}", item.text.lower()) if w not in COMMON_WORDS}


def _in_order(ours, theirs, days):
    """Pairs lines of one amount: as many as possible, then the smallest total of days apart. Lines in date order never cross."""
    ours, theirs = sorted(ours, key=lambda x: x.date), sorted(theirs, key=lambda x: x.date)
    n, m = len(ours), len(theirs)
    if n * m > 250_000:  # hundreds of equal amounts: next one that fits
        out, j = [], 0
        for x in ours:
            while j < m and (x.date - theirs[j].date).days > days:
                j += 1
            if j < m and abs((x.date - theirs[j].date).days) <= days:
                out.append((x, theirs[j]))
                j += 1
        return out
    best = [[(0, 0)] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            top = min(best[i + 1][j], best[i][j + 1])
            gap = abs((ours[i].date - theirs[j].date).days)
            if gap <= days:
                pairs, cost = best[i + 1][j + 1]
                top = min(top, (pairs - 1, cost + gap))
            best[i][j] = top
    out, i, j = [], 0, 0
    while i < n and j < m:
        if best[i][j] == best[i + 1][j]:
            i += 1
        elif best[i][j] == best[i][j + 1]:
            j += 1
        else:
            out.append((ours[i], theirs[j]))
            i, j = i + 1, j + 1
    return out


class _Matcher:
    def __init__(self, ours, theirs, days):
        self.days, self.groups, self.unsure = days, [], []
        self.ours, self.theirs = dict.fromkeys(ours), dict.fromkeys(theirs)  # what is still open, in order
        self.not_searched, self.unlike = 0, []
        self.words = {x: _words(x) for x in (*ours, *theirs)}
        count = Counter(w for x in self.words.values() for w in x)
        self.weight = {w: math.log(len(self.words) / n) for w, n in count.items()}  # a rare word says more
        self.known = {w for x in ours for w in self.words[x]}

    def wording(self, x, y):
        """(how much the words of two lines agree, whether the statement seems to name somebody else)."""
        a, b = self.words[x], self.words[y]
        shared = sum(self.weight[w] for w in a & b)
        other = sum(self.weight[w] for w in (b - a) & self.known)
        return shared, other > shared / 2

    def take(self, ours, theirs, how, sure):
        for x in ours:
            del self.ours[x]
        for x in theirs:
            del self.theirs[x]
        self.groups.append((ours, theirs, how, sure))

    def by_reference(self):
        """The same amount and the same number, and nobody else has both."""
        ends = []
        for side in (self.ours, self.theirs):
            index = defaultdict(list)
            for x in side:
                for m in x.marks:
                    index[x.amount, m].append(x)
            ends.append(index)
        for key, a in ends[0].items():
            b = ends[1].get(key, ())
            if len(a) == len(b) == 1 and a[0] in self.ours and b[0] in self.theirs and abs((a[0].date - b[0].date).days) <= REFERENCE_DAYS:
                self.take(a, b, "same amount and reference", True)

    def by_amount(self):
        ours, theirs = defaultdict(list), defaultdict(list)
        for side, index in ((self.ours, ours), (self.theirs, theirs)):
            for x in side:
                index[x.amount].append(x)
        for amount, a in ours.items():
            b = theirs.get(amount)
            if not b or not amount:
                continue
            if len(a) > 1 or len(b) > 1:  # let the wording decide first
                scores = []
                for i, x in enumerate(a[:60]):
                    for j, y in enumerate(b[:60]):
                        score, other = self.wording(x, y)
                        gap = abs((x.date - y.date).days)
                        if score > 0 and not other and gap <= self.days:
                            scores.append((-score, gap, i, j))
                used_a, used_b = set(), set()
                for score, _, i, j in sorted(scores):
                    if i not in used_a and j not in used_b:
                        rivals = sum(s <= score * 0.9 and (i2 == i) != (j2 == j) for s, _, i2, j2 in scores)
                        used_a.add(i)
                        used_b.add(j)
                        self.take([a[i]], [b[j]], "same amount and wording", not rivals)
                a = [x for i, x in enumerate(a) if i not in used_a]
                b = [x for j, x in enumerate(b) if j not in used_b]
            for x, y in _in_order(a, b, self.days):
                rivals = sum(abs((x.date - z.date).days) <= self.days for z in b) + sum(abs((y.date - z.date).days) <= self.days for z in a)
                if self.wording(x, y)[1]:  # somebody else's payment of the same amount: both stay open
                    self.unlike.append((x, y))
                else:
                    self.take([x], [y], "same amount" if rivals == 2 else "same amount, nearest date", rivals == 2)

    def by_sum(self, deadline):
        """One line here for several there: a deposit slip, a payment run."""
        for one, many, flip in ((self.theirs, self.ours, False), (self.ours, self.theirs, True)):
            dated = sorted(many, key=lambda x: x.date)
            days = [x.date.toordinal() for x in dated]
            for x in sorted(one, key=lambda x: -abs(x.amount)):
                if not x.amount:
                    continue
                if time.monotonic() > deadline:
                    self.not_searched += 1
                    continue
                here = x.date.toordinal()
                near = dated[bisect_left(days, here - self.days) : bisect_left(days, here + self.days + 1)]
                near = [y for y in near if y in many and y.amount * x.amount > 0 and abs(y.amount) < abs(x.amount)]
                parts, sure = self._batch(x, near)
                if parts is None:
                    parts, sure = self._subset(x, near)
                if parts:
                    self.take(*(([x], parts) if flip else (parts, [x])), "several lines add up", sure)

    @staticmethod
    def _batch(x, near):
        """All lines of one day, or of one reference, that add up exactly."""
        lots = defaultdict(list)
        for y in near:
            lots[y.date].append(y)
            for m in y.marks:
                lots[m].append(y)
        for lot in lots.values():
            if len(lot) > 1 and sum(y.amount for y in lot) == x.amount:
                return lot, True
        return None, False

    def _subset(self, x, near):
        """The only set of up to 6 lines that adds up. If chance alone could give one, or two sets fit, there is no answer."""
        target = x.amount
        near = sorted(near, key=lambda y: abs((y.date - x.date).days))[:24]
        sums, tried = {ZERO: ()}, 1
        ways = Counter({ZERO: 1})
        for y in near:
            for s, parts in list(sums.items()):
                t = s + y.amount
                if len(parts) < 6 and abs(t) <= abs(target):
                    tried += 1
                    ways[t] += ways[s]
                    sums.setdefault(t, (*parts, y))
            if len(sums) > MAX_SUMS:
                break
        if target not in sums:
            return None, False
        by_chance = tried / float(abs(target) * 100)
        if ways[target] > 1 or by_chance > 0.05:
            if ways[target] > 1:
                self.unsure.append((x, ways[target]))
            return None, False
        return list(sums[target]), by_chance < 0.001

    def slips(self):
        """Lines that are most likely the same payment with a mistake in one of them."""
        out, by_mark, by_amount = [], defaultdict(list), defaultdict(list)
        by_digits = defaultdict(list)
        for y in self.theirs:
            by_amount[y.amount].append(y)
            by_digits["".join(sorted(str(abs(y.amount * 100).normalize().to_integral_value()))), y.amount > 0].append(y)
            for m in y.marks:
                by_mark[m].append(y)
        marks = Counter(m for x in self.ours for m in x.marks)
        for x in list(self.ours):
            near = lambda y, x=x: y in self.theirs and abs((x.date - y.date).days) <= self.days  # noqa: E731
            found = [
                (y, "Same reference, different amount")
                for m in x.marks
                if marks[m] == 1 and len(by_mark[m]) == 1
                for y in by_mark[m]
                if y in self.theirs and y.amount != x.amount
            ]
            found += [(y, "Same amount, but money in on one side and money out on the other") for y in by_amount[-x.amount] if near(y)]
            key = "".join(sorted(str(abs(x.amount * 100).normalize().to_integral_value()))), x.amount > 0
            found += [(y, "Two digits swapped") for y in by_digits[key] if near(y) and _swapped(x.amount, y.amount)]
            seen = {id(y) for y, _ in found}
            if len(seen) == 1:
                y, why = found[0]
                del self.ours[x], self.theirs[y]
                out.append((x, y, why))
        return out


def _swapped(a, b):
    a, b = (str(int(abs(x) * 100)) for x in (a, b))
    if len(a) != len(b) or a == b:
        return False
    differ = [i for i in range(len(a)) if a[i] != b[i]]
    return len(differ) == 2 and differ[1] == differ[0] + 1 and a[differ[0]] == b[differ[1]] and a[differ[1]] == b[differ[0]]


# --- The answer ------------------------------------------------------------------------------------------------------


def _show(x):
    return {"row": x.row, "date": x.date, "text": x.text[:80], "amount": x.amount}


def _total(items):
    return sum((x.amount for x in items), ZERO)


def _reason(x, start, days):
    for pattern, name in USUAL:
        if re.search(pattern, x.text, re.I):
            return name
    if (x.date - start).days <= days:
        return "May belong to an entry from before this period"
    return "Money in that is not in the ledger" if x.amount > 0 else "Payment that is not in the ledger"


def _figure(value, name):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)) or value != value or abs(value) > 10**15:
        raise invalid(f"{name} must be a number.")
    return Decimal(str(value))


def match_bank(
    statement,
    ledger,
    account=None,
    statement_balance=None,
    ledger_balance=None,
    max_days=10,
    statement_options=None,
    ledger_options=None,
    output=None,
    report=True,
):
    """Reconciles a statement file with a ledger file. Returns a summary and writes every line to a workbook."""
    try:
        if isinstance(max_days, bool) or not isinstance(max_days, int) or not 0 <= max_days <= 90:
            raise invalid("max_days must be a whole number from 0 to 90.")
        allowed = {"sheet", "columns", "date_order", "decimal_mark", "swapped_dates"}
        for given in (statement_options, ledger_options):
            if given is not None and (not isinstance(given, dict) or set(given) - allowed):
                raise invalid(f"Options for a file can be {', '.join(sorted(allowed))}.")
        bank_end, book_end = _figure(statement_balance, "statement_balance"), _figure(ledger_balance, "ledger_balance")
        target = _free_path(statement, output, "matched") if report else None
        bank = _ask("statement_options", _read, statement, False, **(statement_options or {}))
        _settle_balance(bank, "statement")
        options = dict.fromkeys(allowed) | (ledger_options or {})
        book, _ = _ask("ledger_options", _our_side, ledger, account, **options)
        out, parts = _reconcile(bank, book, bank_end, book_end, max_days)
        if report:
            from redpencil.report import write_bank_report

            write_bank_report(target, Path(statement).name, Path(ledger).name, out, **parts)
            out["report"] = str(target.resolve())
        return _to_json(out)
    except Stop as s:
        return _to_json(s.payload)
    except Exception:  # never let a bug look like a clean reconciliation
        log.exception("Bank matching failed")
        return {"status": "engine_error", "message": "The matching failed on these files. This is a bug, not a result."}


def _ask(where, f, *args, **options):
    """Says which file a question is about."""
    try:
        return f(*args, **options)
    except Stop as s:
        missing = s.payload.get("missing", [])
        if s.payload["status"] == "needs_input" and "account" not in missing:
            s.payload["message"] += f" (About the {where.split('_')[0]}: give it in {where}.)"
        raise


def _reconcile(bank, book, bank_end, book_end, days):
    start, end = min(x.date for x in bank.items), max(x.date for x in bank.items)
    later = [x for x in book.items if x.date > end]
    ours = [x for x in book.items if x.date <= end]
    m = _Matcher([x for x in book.items if (x.date - end).days <= days], bank.items, days)
    m.by_reference()
    m.by_amount()
    m.by_sum(time.monotonic() + SECONDS)
    slips = m.slips()
    after = set(later)
    waiting = [x for x in m.ours if x not in after]
    # Most lines from before the statement cleared on earlier ones. A first bank line on the 4th still means a statement from the 1st.
    first = start.replace(day=1) if start.day <= days else start
    before = [x for x in waiting if x.date < first]
    open_ours, open_bank = [x for x in waiting if x.date >= first], list(m.theirs)
    early = [x for a, _, _, _ in m.groups for x in a if x in after] + [
        a for a, _, _ in slips if a in after
    ]  # on the bank before the ledger
    problems = [text for _, text in bank.breaks + book.breaks]
    for name, side in (("statement", bank), ("ledger", book)):
        if side.unread:
            first = "; ".join(f"row {n}: {why}" for n, why in side.unread[:5])
            problems.append(f"{len(side.unread)} rows of the {name} could not be read and were NOT matched ({first}).")
    if not ours:
        problems.append("No ledger line is dated on or before the end of the statement. Are these files for the same period?")
    if bank_end is not None and bank.closing is not None and abs(bank_end - bank.closing) >= Decimal("0.005"):
        problems.append(f"The statement's own last balance is {bank.closing}, not {bank_end}.")
    bank_end = bank_end if bank_end is not None else bank.closing
    if book_end is None and book.closing is not None:
        book_end = book.closing - _total(later)
    fixes = sum((y.amount - x.amount for x, y, _ in slips), ZERO)
    result = {}
    if bank_end is not None:
        result["statement_balance"] = bank_end
        result["add_ledger_lines_not_on_the_statement"] = _total(open_ours)
        result["balance_after_these"] = bank_end + _total(open_ours)
    if book_end is not None:
        result |= {"ledger_balance": book_end, "add_statement_lines_not_in_the_ledger": _total(open_bank) + fixes + _total(early)}
        result["ledger_balance_after_these"] = result["ledger_balance"] + result["add_statement_lines_not_in_the_ledger"]
    left = None
    if bank_end is not None and book_end is not None:
        left = result["balance_after_these"] - result["ledger_balance_after_these"]
        late, more = sorted((x for x in open_ours if x.date < start), key=lambda x: x.date), ZERO
        for n, x in enumerate(late if abs(left) >= Decimal("0.005") else (), 1):  # unless the balances say that the oldest did clear
            more += x.amount
            if more == left:
                before, open_ours = before + late[:n], [x for x in open_ours if x not in late[:n]]
                result["add_ledger_lines_not_on_the_statement"] -= more
                result["balance_after_these"] -= more
                left = ZERO
                break
        result["still_unexplained"] = left
        if abs(left) >= Decimal("0.005"):
            text = f"{left} is still unexplained. It was there before this period, or a line is missing in a file."
            old = [x for x in before if x.amount == left]
            if len(old) == 1 or (before and _total(before) == left):
                text += (
                    " It equals "
                    + (f"ledger row {old[0].row}" if len(old) == 1 else "all ledger lines from before the period that match nothing")
                    + "."
                )
            problems.append(text)
    if m.not_searched:
        problems.append(f"Time ran out: {m.not_searched} lines were not tested for combinations of several lines.")
    unsure = [g for g in m.groups if not g[3]]
    reasons = [(x, _reason(x, start, days)) for x in open_bank]
    copies = Counter((x.date, x.amount, x.text.lower()) for x in book.items)
    notes = [f"Statement: {n}" for n in bank.assumptions] + [f"Ledger: {n}" for n in book.assumptions]
    notes.append(f"Lines up to {days} days apart can match, or {REFERENCE_DAYS} days with the same reference.")
    if before:
        notes.append(
            f"{len(before)} ledger lines from before {start} match nothing here. They were taken as cleared on earlier statements."
        )
    complete = not problems and not bank.unread and not book.unread
    out = {
        "status": "ok" if complete else "incomplete",
        "reconciled": None if left is None else abs(left) < Decimal("0.005") and complete,
        "period": {"from": start, "to": end},
        "lines": {"statement": len(bank.items), "ledger": len(ours), "ledger_after_the_statement_ends": len(later) - len(early)},
        "matched": {
            "statement_lines": sum(len(b) for _, b, _, _ in m.groups),
            "ledger_lines": sum(len(a) for a, _, _, _ in m.groups),
            "how": dict(Counter(how for _, _, how, _ in m.groups)),
            "please_check": len(unsure),
        },
        "problems": problems,
        "balances": result,
        "not_in_the_ledger": {
            "count": len(open_bank),
            "total": _total(open_bank),
            "largest": [_show(x) | {"likely": why} for x, why in sorted(reasons, key=lambda r: -abs(r[0].amount))[:SHOWN]],
        },
        "not_on_the_statement": {
            "count": len(open_ours),
            "total": _total(open_ours),
            "largest": [
                _show(x) | ({"note": "The same line is in the ledger twice"} if copies[x.date, x.amount, x.text.lower()] > 1 else {})
                for x in sorted(open_ours, key=lambda x: -abs(x.amount))[:SHOWN]
            ],
        },
        "mistakes_to_correct": [{"ledger": _show(x), "statement": _show(y), "why": why} for x, y, why in slips[:SHOWN]],
        "mistakes_count": len(slips),
        "assumptions": notes,
    }
    if unsure:
        out["please_check"] = [
            {"ledger_rows": [x.row for x in a], "statement_rows": [x.row for x in b], "why": how} for a, b, how, _ in unsure[:SHOWN]
        ]
    alike = [(x, y) for x, y in m.unlike if x in m.ours and y in m.theirs]
    if alike:
        out["same_amount_but_other_name"] = [{"ledger": _show(x), "statement": _show(y)} for x, y in alike[:SHOWN]]
    if m.unsure:
        out["several_combinations_fit"] = [_show(x) for x, _ in m.unsure if x in m.ours or x in m.theirs][:SHOWN]
    if left is None:
        need_ = [n for n, v in (("statement_balance", bank_end), ("ledger_balance", book_end)) if v is None]
        out["to_finish"] = f"Give {' and '.join(need_)} at {end} to prove that nothing is missing."
    parts = {"groups": m.groups, "open_ours": open_ours, "reasons": reasons, "slips": slips, "before": before, "copies": copies, "end": end}
    return out, parts


def stale(x, end):
    return (end - x.date).days > STALE_DAYS
