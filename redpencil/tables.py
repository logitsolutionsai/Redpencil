"""Reads ledgers and trial balances from Excel or CSV files as people really export them.

Nothing is repaired in silence. A question that changes the answer (day or month first?) stops the
run, a row that cannot be read is reported, and every other choice is stated as an assumption.
"""

import csv
import io
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from redpencil.engine import LARGEST, invalid, need

EXCEL = (".xlsx", ".xlsm", ".xlsb", ".xls", ".ods")
TEXT = (".csv", ".tsv", ".txt")
MAX_BYTES = 200_000_000
HEADER_SEARCH = 40  # rows searched for the header

# What a column can be, and the headings that mean it, most certain first.
ROLES = {
    "entered": "entry timestamp|posting timestamp|entered at|entered on|entered date|date entered|entered|entry date|created at|created on|created date|date created|created|"
    "posted at|posted on|input date|system date|posted date|date posted|timestamp|cpudt",
    "date": "accounting date|effective date|gl date|posting date|journal date|transaction date|trans date|txn date|value date|"
    "document date|doc date|date|budat|entry date",
    "entry": "journal entry id|journal entry no|journal entry number|journal entry|journal id|journal no|journal number|je id|je no|je number|"
    "je|entry id|entry no|entry number|entry|jnl no|jnl|voucher no|voucher number|voucher|transaction id|transaction no|transaction number|"
    "trans id|trans no|trans|document number|document no|doc no|belnr|journal|reference|ref|num|no",
    "account": "account code|account no|account number|account id|gl account|gl code|account|ledger account|nominal code|acct code|acct no|acct|"
    "hkont|code|distribution account|ledger",
    "name": "account name|account description|account title|gl account name|nominal name|ledger name|account",
    "text": "line description|description|narration|narrative|memo|memo description|particulars|details|line memo|comment|remarks|text|sgtxt|bktxt",
    "debit_account": "debit account|account debited|dr account|debit account code|debit account no",
    "credit_account": "credit account|account credited|cr account|credit account code|credit account no",
    "debit": "debit|dr|debits|debit balance|closing debit",
    "credit": "credit|cr|credits|credit balance|closing credit",
    "money_in": "money in|paid in|deposits|deposit|deposit amount|received|receipts|receipt|credit|cr|credits|in",
    "money_out": "money out|paid out|withdrawals|withdrawal|withdrawal amount|spent|payments|payment|debit|dr|debits|out",
    "cheque": "cheque no|cheque number|check no|check number|chq no|chq ref no|cheque|check|bank reference|reference no|reference number|reference|ref no|ref",
    "side": "dr cr|d c|debit credit|debit credit indicator|dc|shkzg",
    "amount": "net amount|amount|net|value|signed amount|amount in local currency|movement|dmbtr",
    "opening": "opening balance|opening|beginning balance|balance brought forward|brought forward|prior balance",
    "closing": "closing balance|closing|ending balance|balance|ytd balance|year to date|final balance",
    "by": "prepared by|entered by|created by|posted by|user|user id|user name|username|preparer|usnam",
    "approved": "approved by|approver|authorised by|authorized by|reviewed by",
    "invoice": "invoice no|invoice number|invoice|invoice id|supplier invoice no|bill no|bill number|xblnr",
    "vendor": "vendor id|vendor no|vendor code|vendor|vendor name|supplier id|supplier code|supplier|supplier name|payee|lifnr",
    "source": "source|journal type|entry type|transaction type|type|journal source|blart",
    "entity": "company|company code|entity|business unit|bukrs",
    "currency": "currency|currency code|curr|waers",
}
ALIASES = {role: {name: i for i, name in enumerate(names.split("|"))} for role, names in ROLES.items()}
FILLER = re.compile(r"\b(usd|eur|gbp|pkr|inr|aed|cad|aud|amount|amt)\b")
SIDES = {"d": 1, "dr": 1, "debit": 1, "s": 1, "c": -1, "cr": -1, "credit": -1, "h": -1}
TOTAL = re.compile(r"^(?:(?:grand|sub|report|net|page)[ -]?)?totals?\b|\btotals?:?$", re.I)
OPENING = re.compile(r"\b(?:beginning|opening) balance\b|\bbalance (?:brought |b/)?f(?:orward|wd)?\b|\bbrought forward\b", re.I)
MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
NUMERIC_DATE = re.compile(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4}|\d{2})(?!\d)")
ISO_DATE = re.compile(r"(\d{4})[/.\-](\d{1,2})[/.\-](\d{1,2})(?!\d)")
WORD_DATE = re.compile(r"(?:(\d{1,2})[ \-/]?([a-z]{3})[a-z]*|([a-z]{3})[a-z]* (\d{1,2}))[ \-/,]+(\d{4}|\d{2})(?!\d)", re.I)


def words(text):
    return " ".join(re.findall(r"[a-z0-9]+", str(text).lower()))


def heading(text):
    plain = words(text)
    return " ".join(FILLER.sub(" ", plain).split()) or plain


# --- Opening files ---------------------------------------------------------------------------------------------------


def decode(raw):
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16"), "utf-16"
    try:
        return raw.decode("utf-8-sig"), "utf-8"
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace"), "cp1252"


def _delimiter(text):
    """The separator that splits the first lines into the most columns, most evenly."""

    def score(mark):
        widths = Counter(len(r) for r in csv.reader(io.StringIO(sample), delimiter=mark) if any(r))
        width, times = max(widths.items(), key=lambda w: (w[0] > 1, w[1], w[0]), default=(1, 0))
        return (width > 1, times, width)

    sample = "\n".join(text.splitlines()[:60])
    return max(",;\t|", key=score)


def open_sheets(path):
    """Returns {sheet name: rows} and notes about the file. Row 1 is index 0, as in Excel."""
    p = Path(path)
    kind = p.suffix.lower()
    if kind not in EXCEL + TEXT:
        raise invalid(f"Supported files: {', '.join(EXCEL + TEXT)}.")
    if not p.is_file():
        raise invalid(f"File not found: {path}. Use a full path.")
    if p.stat().st_size > MAX_BYTES:
        raise invalid("The file is larger than 200 MB. Split it by period.")
    if kind in TEXT:
        text, encoding = decode(p.read_bytes())
        if "\0" in text:
            raise invalid("This is not a text file.")
        mark = _delimiter(text)
        csv.field_size_limit(1_000_000)
        try:
            rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=mark))
        except csv.Error as e:
            raise invalid(f"The file cannot be read as CSV: {e}") from None
        name = {",": "comma", ";": "semicolon", "\t": "tab", "|": "bar"}[mark]
        return {p.stem: rows}, [f"Read as {encoding} text separated by {name}."]
    from python_calamine import CalamineError, CalamineWorkbook

    try:
        book = CalamineWorkbook.from_path(str(p))
        sheets = {n: book.get_sheet_by_name(n).to_python(skip_empty_area=False) for n in book.sheet_names if _is_sheet(book, n)}
    except (CalamineError, OSError, ValueError) as e:
        raise invalid(f"The workbook cannot be opened. It may be damaged or password-protected. ({e})") from None
    hidden = [m.name for m in book.sheets_metadata if "Visible." in str(m.visible) and not str(m.visible).endswith(".Visible")]
    return sheets, [f"Hidden sheets: {', '.join(hidden)}."] if hidden else []


def _is_sheet(book, name):
    return next(str(m.typ).endswith("WorkSheet") for m in book.sheets_metadata if m.name == name)


# --- Finding the columns ---------------------------------------------------------------------------------------------


def _match(headings, wanted):
    """Gives each role its best column. Returns the roles and any role that two columns claim equally."""
    found, tied, used = {}, {}, set()
    claims = sorted(
        (ALIASES[role][h], wanted.index(role), role, i) for role in wanted for i, h in enumerate(headings) if h in ALIASES[role]
    )
    for _, _, role, i in claims:
        if role in found:
            if headings[found[role]] == headings[i] and i not in used:
                tied.setdefault(role, [found[role]]).append(i)
        elif i not in used:
            found[role] = i
            used.add(i)
    for role, stand_in in (("account", "name"), ("date", "entered")):  # one column that has to serve
        if role in wanted and role not in found and stand_in in found:
            found[role] = found.pop(stand_in)
    return found, tied


@dataclass
class Table:
    sheet: str
    header: int  # index of the header row
    names: list  # headings as written
    columns: dict  # role -> column index
    rows: list
    tied: dict = field(default_factory=dict)

    def label(self, role):
        i = self.columns[role]
        return self.names[i] or f"column {i + 1}"


def find_table(sheet, rows, wanted, columns=None):
    """Looks for the row whose headings match the most roles. Returns None when nothing looks like a table."""
    best = None
    for r, row in enumerate(rows[:HEADER_SEARCH]):
        if sum(isinstance(v, str) and v.strip() != "" for v in row) < 2:
            continue
        names = [str(v).strip() for v in row]
        found, tied = _match([heading(n) for n in names], wanted)
        given = {}
        for role, name in (columns or {}).items():
            hits = [i for i, n in enumerate(names) if n.lower() == str(name).strip().lower()]
            if hits:
                given[role] = hits[0]
        score = len(found) + 10 * len(given)
        if best is None or score > best[0]:
            kept = {k: i for k, i in found.items() if k not in given and i not in given.values()}
            best = (score, Table(sheet, r, names, kept | given, rows, {k: v for k, v in tied.items() if k not in given}))
    if columns and best:
        unknown = [r for r in columns if r not in wanted]
        if unknown:
            raise invalid(f"Unknown column roles: {', '.join(unknown)}. Use: {', '.join(wanted)}.")
        lost = [
            str(n)
            for r, n in columns.items()
            if best[1].columns.get(r) is None or best[1].names[best[1].columns[r]].lower() != str(n).strip().lower()
        ]
        if lost:
            raise invalid(f"No column is headed {', '.join(lost)} on sheet {sheet!r}. Found: {', '.join(filter(None, best[1].names))}.")
    return best[1] if best and best[0] >= 2 else None


# --- Reading cells ---------------------------------------------------------------------------------------------------


class Unreadable(ValueError):
    pass


def decimal_mark(values):
    """'.' or ',' from the evidence in a column, 'both' if it conflicts, None if no value has a mark.

    'thousands': every mark is a comma before three digits. 'unclear': 1.234 may be 1234 or 1 and a bit."""
    point = comma = False
    doubt = set()
    for v in values:
        if not isinstance(v, str) or not ("," in v or "." in v):
            continue
        s = re.sub(r"[^\d.,]", "", v).rstrip(".,")
        c, d = s.rfind(","), s.rfind(".")
        if c >= 0 and d >= 0:
            point, comma = point or d > c, comma or c > d
        elif c >= 0:
            if s.count(",") > 1:
                point = True
            elif len(s) - c != 4:
                comma = True
            else:
                doubt.add(",")
        elif d >= 0:
            if s.count(".") > 1:
                comma = True
            elif len(s) - d != 4:
                point = True
            else:
                doubt.add(".")
    if point and comma:
        return "both"
    if point or comma or not doubt:
        return "." if point else "," if comma else None
    return "thousands" if doubt == {","} else "unclear"


def to_amount(v, mark="."):
    """A Decimal, or None for an empty cell."""
    if isinstance(v, bool):
        raise Unreadable("true/false instead of an amount")
    if isinstance(v, (int, float)):
        if not abs(v) <= LARGEST:
            raise Unreadable("amount too large")
        return Decimal(repr(round(v, 6)))
    if not isinstance(v, str):
        raise Unreadable("a date instead of an amount")
    s = v.strip().replace("\u2212", "-").replace("\u2013", "-")
    if s in ("", "-", "--"):
        return None
    sign = 1
    side = re.search(r"\s*\b(dr|cr)\.?$", s, re.I)
    if side:
        s, sign = s[: side.start()], -1 if side[1].lower() == "cr" else 1
    if s.startswith("(") and s.endswith(")"):
        s, sign = s[1:-1], -sign
    s = re.sub(r"^(-?)\s*(?:[$€£¥₹]|rs\.?|usd|eur|gbp|pkr|inr)\s*|\s*(?:[$€£¥₹]|usd|eur|gbp|pkr|inr)$", r"\1", s, flags=re.I).strip()
    if s.endswith("-"):
        s, sign = s[:-1], -sign
    if s[:1] in "+-" and s:
        s, sign = s[1:], -sign if s[0] == "-" else sign
    group = "," if mark == "." else "."
    s = re.sub(r"[\s\u00a0\u202f']", "", s)
    if not re.fullmatch(
        rf"(?:\d+|\d{{1,3}}(?:{re.escape(group)}\d{{2,3}})*{re.escape(group)}\d{{3}})?(?:{re.escape(mark)}\d*)?", s
    ) or not re.search(r"\d", s):
        raise Unreadable("not an amount")
    d = Decimal(s.replace(group, "").replace(mark, "."))
    if d > LARGEST:
        raise Unreadable("amount too large")
    return d * sign


def date_order(values):
    """'dmy' or 'mdy' from the evidence in a column, 'both' if it conflicts, 'unclear' if every date reads both ways."""
    dmy = mdy = seen = False
    for v in values:
        m = NUMERIC_DATE.match(v.strip()) if isinstance(v, str) else None
        if m and not (int(m[1]) > 12 and int(m[2]) > 12):  # 31/31/2025 is a slip, not evidence
            seen = True
            dmy, mdy = dmy or int(m[1]) > 12, mdy or int(m[2]) > 12
    if dmy and mdy:
        return "both"
    return "dmy" if dmy else "mdy" if mdy else "unclear" if seen else None


def _year(text):
    y = int(text)
    return y if y > 99 else 2000 + y if y < 70 else 1900 + y


def to_date(v, order="mdy"):
    """A date, or None for an empty cell."""
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, bool):
        raise Unreadable("true/false instead of a date")
    if isinstance(v, (int, float)):
        if v == int(v) and 19000101 <= v <= 22001231:
            v = str(int(v))
        elif 20000 <= v < 80000:  # Excel's day number, 1954 to 2119
            return date(1899, 12, 30) + timedelta(days=int(v))
        else:
            raise Unreadable("not a date")
    if not isinstance(v, str):
        raise Unreadable("not a date")
    s = v.strip()
    if not s:
        return None
    try:
        if re.fullmatch(r"\d{8}", s):
            d = date(int(s[:4]), int(s[4:6]), int(s[6:]))
        elif m := ISO_DATE.match(s):
            d = date(int(m[1]), int(m[2]), int(m[3]))
        elif m := NUMERIC_DATE.match(s):
            a, b = int(m[1]), int(m[2])
            d = date(_year(m[3]), b, a) if order == "dmy" else date(_year(m[3]), a, b)
        elif m := WORD_DATE.match(s):
            d = date(_year(m[5]), MONTHS[(m[2] or m[3]).lower()], int(m[1] or m[4]))
        else:
            raise Unreadable("not a date")
    except (KeyError, ValueError):
        raise Unreadable("not a date") from None
    if not 1900 <= d.year <= 2200:
        raise Unreadable("year out of range")
    return d


def to_hour(v):
    """The hour of a time stamp, or None."""
    if isinstance(v, datetime):
        return v.hour
    m = re.search(r"[T ](\d{1,2}):\d{2}(?::\d{2}(?:\.\d+)?)?\s*([ap]m)?", v, re.I) if isinstance(v, str) else None
    if not m or int(m[1]) > 23:
        return None
    return int(m[1]) % 12 + 12 * (m[2].lower() == "pm") if m[2] else int(m[1])


def to_key(v):
    """An account or entry number as text. Excel often stores 1000 as 1000.0."""
    if isinstance(v, float) and v == int(v):
        return str(int(v))
    return " ".join(str(v).split())


# --- Settling the format of a column ---------------------------------------------------------------------------------


def settle_dates(table, role, order, swapped, notes):
    """Chooses day-first or month-first for one column, or asks."""
    i = table.columns[role]
    values = [r[i] for r in table.rows[table.header + 1 :] if i < len(r)]
    found = date_order(values)
    where = f"column {table.label(role)!r}"
    if order:
        if found not in (order, None, "unclear"):
            raise invalid(f"Dates in {where} do not all fit date_order {order!r}. Some have a month above 12.")
    elif found == "both":
        raise invalid(f"Dates in {where} mix day-first and month-first. Correct the file: the right date cannot be known.")
    elif found == "unclear":
        example = next(v for v in values if isinstance(v, str) and NUMERIC_DATE.match(v.strip()))
        raise need(f"Is {example!r} in {where} day first or month first? Give date_order 'dmy' or 'mdy'.", "date_order")
    elif found:
        notes.append(f"Dates in {where} read as {'day/month/year' if found == 'dmy' else 'month/day/year'}: some days are above 12.")
    texts = [v for v in values if isinstance(v, str) and NUMERIC_DATE.match(v.strip())]
    real = [v for v in values if isinstance(v, date)]
    # Excel turns 03/04 into a date by its own order and leaves 25/04 as text. Then every true date has a day up to 12.
    if len(texts) >= 5 and len(real) >= 5 and all(v.day <= 12 for v in real) and date_order(texts) in ("dmy", "mdy"):
        if swapped is None:
            raise need(
                f"{where} mixes {len(texts)} text dates with {len(real)} Excel dates, and no Excel date has a day above 12. Excel has probably "
                "swapped day and month in those. Compare one with the original, then give swapped_dates true or false.",
                "swapped_dates",
            )
        if swapped:
            notes.append(f"Day and month changed back in {len(real)} Excel dates in {where}, as you confirmed.")
            return found or order or "mdy", True
    return order or found or "mdy", False


def settle_mark(table, roles, given, notes):
    values = (r[i] for r in table.rows[table.header + 1 :] for i in (table.columns[x] for x in roles) if i < len(r))
    if given:
        return given
    found = decimal_mark(values)
    if found == "both":
        raise need("Amounts mix 1,234.56 and 1.234,56. Which sign marks the decimals? Give decimal_mark '.' or ','.", "decimal_mark")
    if found == "thousands":
        notes.append("The comma in amounts such as 1,234 read as a thousands separator.")
        return "."
    if found == "unclear":
        raise need(
            "Amounts such as 1.234 can be read two ways. Which sign marks the decimals? Give decimal_mark '.' or ','.",
            "decimal_mark",
        )
    if found == ",":
        notes.append("Amounts read with a decimal comma (1.234,56).")
    return found or "."
