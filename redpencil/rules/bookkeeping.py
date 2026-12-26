"""Recording, adjustments, errors, bank reconciliation and basic statements (PRC-1 A, B, C)."""

from collections import OrderedDict
from datetime import date, timedelta
from decimal import Decimal

from redpencil.engine import check_equal, cr, dr, invalid, money, need, signed_line

ZERO = Decimal(0)


def _net(lines):
    """Net debit (positive) or credit (negative) per account, in first-seen order."""
    net = OrderedDict()
    for x in lines:
        net[x["account"]] = net.get(x["account"], ZERO) + x.get("debit", ZERO) - x.get("credit", ZERO)
    return net


def _require_balanced(lines, label):
    diff = sum(_net(lines).values(), ZERO)
    if diff:
        raise invalid(f"{label} does not balance: debits minus credits = {diff}.")


def _tb(net):
    rows = [signed_line(a, v) for a, v in net.items() if v]
    return rows, sum((r["debit"] for r in rows), ZERO), sum((r["credit"] for r in rows), ZERO)


def post_journal(entries, opening_balances=()):
    lines = list(opening_balances)
    if opening_balances:
        _require_balanced(opening_balances, "The opening balances")
    for i, e in enumerate(entries, 1):
        _require_balanced(e["lines"], f"Entry {i} ({e.get('description', 'no description')})")
        lines += e["lines"]
    rows, debit, credit = _tb(_net(lines))
    return {
        "result": {"trial_balance": rows, "total_debit": debit, "total_credit": credit},
        "steps": [f"Posted {len(entries)} balanced entries and netted each account."],
        "checks": [check_equal("Trial balance agrees", debit, credit)],
    }


def adjust_trial_balance(accounts, adjustments=()):
    types, net = OrderedDict(), OrderedDict()
    for a in accounts:
        if a["account"] in types:
            raise invalid(f"{a['account']} appears twice in the trial balance.")
        types[a["account"]] = a["type"]
        net[a["account"]] = a.get("debit", ZERO) - a.get("credit", ZERO)
    opening_difference = sum(net.values(), ZERO)
    if opening_difference:
        raise invalid(
            f"The trial balance does not balance (debits minus credits = {opening_difference}). "
            "Add the difference as a suspense account, then correct the errors."
        )
    for i, adj in enumerate(adjustments, 1):
        _require_balanced(adj["lines"], f"Adjustment {i} ({adj.get('description', 'no description')})")
        for x in adj["lines"]:
            if x["account"] not in types:
                if "type" not in x:
                    raise need(f"{x['account']} is new: give its type.", f"type of {x['account']}")
                types[x["account"]] = x["type"]
            elif x.get("type", types[x["account"]]) != types[x["account"]]:
                raise invalid(f"{x['account']} is given two different types.")
            net[x["account"]] = net.get(x["account"], ZERO) + x.get("debit", ZERO) - x.get("credit", ZERO)

    by_type = {t: sum((v for a, v in net.items() if types[a] == t), ZERO) for t in types.values()}
    get = lambda t: by_type.get(t, ZERO)  # noqa: E731
    income, expenses = -get("income"), get("expense")
    profit = income - expenses
    assets, liabilities = get("asset"), -get("liability")
    closing_equity = -get("equity") - get("drawings") + profit
    rows, debit, credit = _tb(net)
    return {
        "result": {
            "trial_balance": rows,
            "total_debit": debit,
            "total_credit": credit,
            "income": income,
            "expenses": expenses,
            "profit": profit,
            "assets": assets,
            "liabilities": liabilities,
            "closing_equity": closing_equity,
        },
        "steps": [
            f"Profit = income {income} - expenses {expenses} = {profit}",
            f"Closing equity = equity {-get('equity')} - drawings {get('drawings')} + profit {profit} = {closing_equity}",
        ],
        "checks": [
            check_equal("Trial balance agrees", debit, credit),
            check_equal("Assets equal equity plus liabilities", assets, closing_equity + liabilities),
        ],
    }


def receivables_allowance(
    gross_receivables, opening_allowance, write_offs=ZERO, specific_allowances=(), general_rate_percent=None, ageing=None, recoveries=ZERO
):
    if (general_rate_percent is None) == (ageing is None):
        raise need("Give either general_rate_percent or ageing, not both.", "general_rate_percent or ageing")
    if write_offs > gross_receivables:
        raise invalid("Write-offs exceed gross receivables.")
    after_write_offs = gross_receivables - write_offs
    specific = sum((s["amount"] for s in specific_allowances), ZERO)
    if specific > after_write_offs:
        raise invalid("Specific allowances exceed the receivables left after write-offs.")
    excluded = sum((s.get("balance", s["amount"]) for s in specific_allowances), ZERO)
    if any(s["amount"] > s.get("balance", s["amount"]) for s in specific_allowances) or excluded > after_write_offs:
        raise invalid("A specific allowance is more than the balance it covers, or the balances exceed receivables.")
    base = after_write_offs - excluded
    steps = [
        f"Receivables after write-offs = {gross_receivables} - {write_offs} = {after_write_offs}",
        f"Balance for the general allowance = {after_write_offs} - assessed separately {excluded} = {base}",
    ]
    if ageing is None:
        general = base * general_rate_percent / 100
        steps.append(f"General allowance = {base} x {general_rate_percent}% = {money(general)}")
    else:
        if sum((b["amount"] for b in ageing), ZERO) != base:
            raise invalid(f"Ageing bands must add up to {base} (receivables after write-offs and balances assessed separately).")
        general = sum((b["amount"] * b["rate_percent"] / 100 for b in ageing), ZERO)
        steps += [f"{b['amount']} x {b['rate_percent']}% = {money(b['amount'] * b['rate_percent'] / 100)}" for b in ageing]
    closing = money(specific + general)
    movement = closing - money(opening_allowance)
    expense = movement + money(write_offs) - money(recoveries)
    steps += [
        f"Change in allowance = {closing} - opening {opening_allowance} = {movement}",
        f"Expense = change {movement} + write-offs {write_offs} - recoveries {recoveries} = {expense}",
    ]
    entries = []
    if write_offs:
        entries += [dr("Bad debts expense", write_offs), cr("Trade receivables", write_offs)]
    if recoveries:
        entries += [dr("Cash", recoveries), cr("Bad debts expense", recoveries)]
    if movement:
        entries += [signed_line("Bad debts expense", movement), signed_line("Allowance for receivables", -movement)]
    return {
        "result": {
            "receivables_after_write_offs": after_write_offs,
            "closing_allowance": closing,
            "change_in_allowance": movement,
            "expense": expense,
            "net_receivables": money(after_write_offs) - closing,
        },
        "steps": steps,
        "entries": entries,
        "assumptions": [
            "Write-offs are not yet recorded in gross_receivables and are charged to expense, not to the allowance.",
            "The percentages given are taken as the entity's expected credit loss rates.",
        ],
    }


def accrual_prepayment(kind, cash, opening_accrued=ZERO, opening_prepaid=ZERO, closing_accrued=ZERO, closing_prepaid=ZERO):
    amount = cash - opening_accrued + opening_prepaid + closing_accrued - closing_prepaid
    if amount < 0:
        raise invalid(f"These figures give a negative {kind} of {amount}. Check the opening and closing balances.")
    names = {
        "expense": ("Accrued expense (liability)", "Prepaid expense (asset)"),
        "income": ("Accrued income (asset)", "Deferred income (liability)"),
    }[kind]
    return {
        "result": {
            "profit_or_loss_amount": money(amount),
            "closing_balances": {names[0]: money(closing_accrued), names[1]: money(closing_prepaid)},
        },
        "steps": [
            f"{cash} - opening accrued {opening_accrued} + opening prepaid/deferred {opening_prepaid} "
            f"+ closing accrued {closing_accrued} - closing prepaid/deferred {closing_prepaid} = {amount}"
        ],
    }


def _whole_months(start, end):
    """Months from start to end inclusive when both ends fall on the same day-of-month boundary."""
    after = end + timedelta(days=1)
    if start.day != after.day:
        return None
    return (after.year - start.year) * 12 + after.month - start.month


def _date(text, name):
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise invalid(f"{name} must be a real date written YYYY-MM-DD.") from None


def time_apportion(amount, period_start, period_end, year_start, year_end):
    ps, pe = _date(period_start, "period_start"), _date(period_end, "period_end")
    ys, ye = _date(year_start, "year_start"), _date(year_end, "year_end")
    if ps > pe or ys > ye:
        raise invalid("A period starts after it ends.")
    segments = {
        "before_year": (ps, min(pe, ys - timedelta(days=1))),
        "in_year": (max(ps, ys), min(pe, ye)),
        "after_year": (max(ps, ye + timedelta(days=1)), pe),
    }
    live = {k: v for k, v in segments.items() if v[0] <= v[1]}
    months = {k: _whole_months(*v) for k, v in live.items()}
    total = _whole_months(ps, pe)
    if total and all(months.values()):
        units, unit = months, "months"
    else:
        units, unit = {k: (v[1] - v[0]).days + 1 for k, v in live.items()}, "days"
        total = (pe - ps).days + 1
    result = {k: ZERO for k in segments}
    for k, n in units.items():
        result[k] = money(amount * n / total)
    last = list(units)[-1]
    result[last] = money(amount) - sum((v for k, v in result.items() if k != last), ZERO)
    return {
        "result": {**result, "unit": unit},
        "steps": [f"{k}: {amount} x {n}/{total} {unit} = {result[k]}" for k, n in units.items()],
        "assumptions": [f"The amount accrues evenly over the period and is split by {unit}."],
        "checks": [check_equal("Parts equal the amount", sum((result[k] for k in segments), ZERO), money(amount))],
    }


def _is_suspense(account):
    return account.strip().lower() in ("suspense", "suspense account", "suspense a/c")


def correct_errors(errors, account_types, draft_profit=None, suspense_balance=None):
    entries, details, effect, to_suspense = [], [], ZERO, ZERO
    for i, e in enumerate(errors, 1):
        _require_balanced(e["correct"], f"The correct entry for error {i}")
        want, had = _net(e["correct"]), _net(e.get("recorded", ()))
        delta = OrderedDict((a, want.get(a, ZERO) - had.get(a, ZERO)) for a in [*want, *had])
        delta = OrderedDict((a, v) for a, v in delta.items() if v)
        own_suspense = sum((v for a, v in delta.items() if _is_suspense(a)), ZERO)
        delta = OrderedDict((a, v) for a, v in delta.items() if not _is_suspense(a))
        unknown = [a for a in delta if a not in account_types]
        if unknown:
            raise need("Give the type of: " + ", ".join(unknown), *[f"type of {a}" for a in unknown])
        suspense = -sum(delta.values(), ZERO)  # includes own_suspense when the caller listed the line
        if own_suspense and own_suspense != suspense:
            raise invalid(f"Error {i}: list only the entry that should have been made, without a suspense line.")
        lines = [signed_line(a, v) for a, v in delta.items()]
        if suspense:
            lines.append(signed_line("Suspense", suspense))
            to_suspense += suspense
        profit_change = -sum((v for a, v in delta.items() if account_types[a] in ("income", "expense")), ZERO)
        effect += profit_change
        entries += lines
        details.append({"description": e.get("description", f"Error {i}"), "correcting_lines": lines, "effect_on_profit": profit_change})
    result = {"corrections": details, "total_effect_on_profit": effect}
    steps = [f"{d['description']}: profit changes by {d['effect_on_profit']}" for d in details]
    if draft_profit is not None:
        result["corrected_profit"] = draft_profit + effect
        steps.append(f"Corrected profit = {draft_profit} + {effect} = {draft_profit + effect}")
    checks = []
    if suspense_balance is not None:
        result["suspense_after_corrections"] = suspense_balance + to_suspense
        checks.append(check_equal("Suspense account clears to zero", suspense_balance + to_suspense, ZERO))
    return {
        "result": result,
        "steps": steps,
        "entries": entries,
        "checks": checks,
        "assumptions": ["Each correction is the difference between the correct entry and what was recorded."],
    }


def bank_reconciliation(
    cash_book_balance=None,
    bank_statement_balance=None,
    cash_book_adjustments=(),
    unpresented_cheques=(),
    outstanding_deposits=(),
    bank_errors=(),
):
    if cash_book_balance is None and bank_statement_balance is None:
        raise need("Give the cash book balance, the bank statement balance, or both.", "cash_book_balance or bank_statement_balance")
    total = lambda items: sum((i["amount"] for i in items), ZERO)  # noqa: E731
    book_adj = total(cash_book_adjustments)
    bank_adj = total(outstanding_deposits) - total(unpresented_cheques) + total(bank_errors)
    assumptions = ["Overdrafts are negative. Cash book adjustments and bank errors are signed: plus raises the balance."]
    if cash_book_balance is None:
        cash_book_balance = bank_statement_balance + bank_adj - book_adj
        assumptions.append("The cash book balance was not given; it is the figure that makes the accounts reconcile.")
    elif bank_statement_balance is None:
        bank_statement_balance = cash_book_balance + book_adj - bank_adj
        assumptions.append("The bank statement balance was not given; it is the figure that makes the accounts reconcile.")
    book, bank = cash_book_balance + book_adj, bank_statement_balance + bank_adj
    entries = []
    for i in cash_book_adjustments:
        entries += [signed_line("Bank", i["amount"]), signed_line(i["description"], -i["amount"])]
    return {
        "result": {
            "cash_book_balance": cash_book_balance,
            "bank_statement_balance": bank_statement_balance,
            "adjusted_cash_book": book,
            "adjusted_bank_balance": bank,
            "unreconciled_difference": book - bank,
        },
        "steps": [
            f"Adjusted cash book = {cash_book_balance} + ({book_adj}) = {book}",
            f"Adjusted bank = {bank_statement_balance} + deposits {total(outstanding_deposits)} "
            f"- cheques {total(unpresented_cheques)} + bank errors {total(bank_errors)} = {bank}",
        ],
        "entries": entries,
        "assumptions": assumptions,
        "checks": [check_equal("Cash book agrees with bank", book, bank)],
    }


def _split(amount, partners, key="ratio"):
    """Share amount by ratio, putting any rounding cent on the last partner."""
    total = sum((p[key] for p in partners), ZERO)
    shares = [money(amount * p[key] / total) for p in partners]
    shares[-1] += money(amount) - sum(shares, ZERO)
    return shares


def partnership_distribution(profit, partners, interest_on_capital_percent=ZERO, guarantee=None):
    names = [p["name"] for p in partners]
    if len(set(names)) != len(names):
        raise invalid("Two partners have the same name.")
    rows = []
    for p in partners:
        if interest_on_capital_percent and "capital" not in p:
            raise need(f"Capital of {p['name']} is needed for interest on capital.", f"capital of {p['name']}")
        rows.append(
            {
                "name": p["name"],
                "salary": p.get("salary", ZERO),
                "interest_on_capital": money(p.get("capital", ZERO) * interest_on_capital_percent / 100),
                "interest_on_drawings": -p.get("interest_on_drawings", ZERO),
            }
        )
    appropriated = sum((r["salary"] + r["interest_on_capital"] + r["interest_on_drawings"] for r in rows), ZERO)
    residual = money(profit) - appropriated
    for r, share in zip(rows, _split(residual, partners)):
        r["residual_share"] = share
    steps = [f"Residual = profit {profit} - net appropriations {appropriated} = {residual}"]
    total_of = lambda r: r["salary"] + r["interest_on_capital"] + r["interest_on_drawings"] + r["residual_share"]  # noqa: E731
    if guarantee:
        if guarantee["partner"] not in names:
            raise invalid(f"{guarantee['partner']} is not one of the partners.")
        g = names.index(guarantee["partner"])
        measured = total_of(rows[g]) if guarantee["basis"] == "total" else rows[g]["residual_share"]
        shortfall = max(ZERO, guarantee["minimum"] - measured)
        steps.append(f"Guarantee: minimum {guarantee['minimum']} - {measured} = shortfall {shortfall}")
        if shortfall:
            others = [i for i in range(len(rows)) if i != g]
            for i, part in zip(others, _split(shortfall, [partners[i] for i in others])):
                rows[i]["residual_share"] -= part
            rows[g]["residual_share"] += shortfall
    for r in rows:
        r["total"] = total_of(r)
    assumptions = ["Salaries and interest are appropriations of profit, given even if they exceed it."]
    if guarantee:
        assumptions.append("The other partners bear any guarantee shortfall in their profit-sharing ratio.")
    return {
        "result": {"residual": residual, "partners": rows},
        "steps": steps,
        "assumptions": assumptions,
        "checks": [check_equal("Shares add up to profit", sum((r["total"] for r in rows), ZERO), money(profit))],
    }


def profit_or_loss(
    sales,
    sales_returns=ZERO,
    cost_of_sales=None,
    opening_inventory=None,
    purchases=None,
    purchase_returns=ZERO,
    carriage_inwards=ZERO,
    closing_inventory=None,
    other_income=None,
    expenses=None,
    finance_costs=ZERO,
    tax=ZERO,
):
    build = {"opening_inventory": opening_inventory, "purchases": purchases, "closing_inventory": closing_inventory}
    steps = []
    if cost_of_sales is None:
        missing = [k for k, v in build.items() if v is None]
        if missing:
            raise need("Give cost_of_sales, or all of: " + ", ".join(build), *missing)
        cost_of_sales = opening_inventory + purchases - purchase_returns + carriage_inwards - closing_inventory
        steps.append(
            f"Cost of sales = {opening_inventory} + {purchases} - returns {purchase_returns} "
            f"+ carriage in {carriage_inwards} - closing {closing_inventory} = {cost_of_sales}"
        )
        if cost_of_sales < 0:
            raise invalid("Cost of sales is negative. Check the inventory figures.")
    elif any(v is not None for v in build.values()) or purchase_returns or carriage_inwards:
        raise invalid("Give either cost_of_sales or the figures it is built from, not both.")
    revenue = sales - sales_returns
    gross = revenue - cost_of_sales
    income, costs = sum((other_income or {}).values(), ZERO), sum((expenses or {}).values(), ZERO)
    operating = gross + income - costs
    before_tax = operating - finance_costs
    profit = before_tax - tax
    steps += [
        f"Gross profit = revenue {revenue} - cost of sales {cost_of_sales} = {gross}",
        f"Operating profit = {gross} + other income {income} - expenses {costs} = {operating}",
        f"Profit = {operating} - finance costs {finance_costs} - tax {tax} = {profit}",
    ]
    return {
        "result": {
            "revenue": revenue,
            "cost_of_sales": cost_of_sales,
            "gross_profit": gross,
            "other_income": income,
            "expenses": costs,
            "operating_profit": operating,
            "profit_before_tax": before_tax,
            "profit": profit,
        },
        "steps": steps,
        "assumptions": ["Carriage outwards belongs in expenses, not in cost of sales."],
    }


def financial_position(
    non_current_assets,
    current_assets,
    opening_capital,
    profit,
    non_current_liabilities=None,
    current_liabilities=None,
    capital_introduced=ZERO,
    drawings=ZERO,
):
    nca = OrderedDict()
    for a in non_current_assets:
        if a.get("accumulated_depreciation", ZERO) > a["cost"]:
            raise invalid(f"{a['name']}: accumulated depreciation exceeds cost.")
        nca[a["name"]] = a["cost"] - a.get("accumulated_depreciation", ZERO)
    total = lambda d: sum((d or {}).values(), ZERO)  # noqa: E731
    total_nca, total_ca = sum(nca.values(), ZERO), total(current_assets)
    ncl, cl = total(non_current_liabilities), total(current_liabilities)
    capital = opening_capital + capital_introduced + profit - drawings
    return {
        "result": {
            "non_current_assets": dict(nca),
            "total_non_current_assets": total_nca,
            "total_current_assets": total_ca,
            "total_assets": total_nca + total_ca,
            "closing_capital": capital,
            "total_non_current_liabilities": ncl,
            "total_current_liabilities": cl,
            "total_equity_and_liabilities": capital + ncl + cl,
        },
        "steps": [
            f"Total assets = {total_nca} + {total_ca} = {total_nca + total_ca}",
            f"Closing capital = {opening_capital} + introduced {capital_introduced} + profit {profit} - drawings {drawings} = {capital}",
        ],
        "checks": [check_equal("Assets equal equity plus liabilities", total_nca + total_ca, capital + ncl + cl)],
    }
