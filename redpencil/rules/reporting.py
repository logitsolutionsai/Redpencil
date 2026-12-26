"""Company and non-profit statements, cash flows, ratios and non-current assets (CAF-1)."""

from datetime import timedelta
from decimal import Decimal

from redpencil.engine import Stop, check_equal, cr, dr, invalid, money, need, signed_line
from redpencil.rules.bookkeeping import _date

ZERO, HUNDRED = Decimal(0), Decimal(100)


def total(d):
    return sum((d or {}).values(), ZERO)


def ifrs_only(framework, message):
    if framework == "us_gaap":
        raise Stop("not_permitted", message)


# --- Statements ------------------------------------------------------------------------------------

CREDIT_CLASSES = {
    "revenue",
    "other_income",
    "finance_income",
    "associate_profit",
    "discontinued_profit",
    "other_comprehensive_income",
    "share_capital",
    "share_premium",
    "reserves",
    "opening_retained_earnings",
    "non_current_liability",
    "current_liability",
}
DEBIT_CLASSES = {
    "cost_of_sales",
    "distribution_costs",
    "administrative_expenses",
    "other_expenses",
    "finance_costs",
    "income_tax",
    "non_current_asset",
    "current_asset",
    "dividends",
    "treasury_shares",
}


def company_statements(accounts, adjustments=()):
    book, kind = {}, {}
    for a in accounts:
        if a["name"] in book:
            raise invalid(f"{a['name']} is listed twice.")
        if a.get("debit", ZERO) and a.get("credit", ZERO):
            raise invalid(f"{a['name']} has both a debit and a credit balance.")
        book[a["name"]], kind[a["name"]] = a.get("debit", ZERO) - a.get("credit", ZERO), a["class"]
    if sum(book.values()):
        raise invalid(f"The trial balance does not balance: debits less credits = {sum(book.values())}.")
    entries, steps = [], []
    for j in adjustments:
        for side, sign in (("debit", 1), ("credit", -1)):
            if j[side] not in book:
                raise invalid(f"{j[side]} is not in the accounts. Add it with its class and no balance.")
            book[j[side]] += sign * j["amount"]
        entries += [dr(j["debit"], j["amount"]), cr(j["credit"], j["amount"])]
        steps.append(f"Adjustment: debit {j['debit']}, credit {j['credit']}, {j['amount']}")

    amount = lambda c: sum(((-v if c in CREDIT_CLASSES else v) for n, v in book.items() if kind[n] == c), ZERO)  # noqa: E731
    lines = lambda c: {n: (-v if c in CREDIT_CLASSES else v) for n, v in book.items() if kind[n] == c and v}  # noqa: E731
    gross = amount("revenue") - amount("cost_of_sales")
    operating = gross + amount("other_income") - amount("distribution_costs") - amount("administrative_expenses") - amount("other_expenses")
    before_tax = operating + amount("finance_income") + amount("associate_profit") - amount("finance_costs")
    profit = before_tax - amount("income_tax") + amount("discontinued_profit")
    oci = amount("other_comprehensive_income")
    retained = amount("opening_retained_earnings") + profit - amount("dividends")
    equity = {
        "share_capital": amount("share_capital"),
        "share_premium": amount("share_premium"),
        "reserves": amount("reserves") + oci,
        "retained_earnings": retained,
        "treasury_shares": -amount("treasury_shares"),
    }
    nca, ca, ncl, cl = (amount(c) for c in ("non_current_asset", "current_asset", "non_current_liability", "current_liability"))
    steps += [
        f"Gross profit = {amount('revenue')} - {amount('cost_of_sales')} = {gross}",
        f"Operating profit = {operating}",
        f"Profit before tax = {before_tax}, less tax {amount('income_tax')} = profit {profit}",
        f"Retained earnings = {amount('opening_retained_earnings')} + {profit} - dividends {amount('dividends')} = {retained}",
    ]
    return {
        "result": {
            "revenue": amount("revenue"),
            "gross_profit": gross,
            "operating_profit": operating,
            "profit_before_tax": before_tax,
            "profit": profit,
            "other_comprehensive_income": oci,
            "total_comprehensive_income": profit + oci,
            "assets": {"non_current": lines("non_current_asset"), "current": lines("current_asset")},
            "liabilities": {"non_current": lines("non_current_liability"), "current": lines("current_liability")},
            "equity": {k: v for k, v in equity.items() if v},
            "total_equity": total(equity),
            "total_non_current_assets": nca,
            "total_current_assets": ca,
            "total_assets": nca + ca,
            "total_liabilities": ncl + cl,
            "total_equity_and_liabilities": total(equity) + ncl + cl,
        },
        "steps": steps,
        "entries": entries,
        "assumptions": [
            "Accumulated depreciation is given in class non_current_asset as a credit balance.",
            "Other comprehensive income is shown after tax.",
        ],
        "checks": [check_equal("Assets equal equity plus liabilities", nca + ca, total(equity) + ncl + cl)],
    }


def changes_in_equity(opening, changes, share_nominal_value=None):
    names = list(opening)
    for need_name in ("share_capital", "share_premium", "retained_earnings"):
        if need_name not in names:
            names.append(need_name)
    balance = {n: opening.get(n, ZERO) for n in names}
    rows, started, profit_seen = [{"line": "Opening balance", **balance}], False, ZERO

    def move(label, **by):
        for k, v in by.items():
            if k not in balance:
                raise invalid(f"{k} is not a component of equity. Add it to opening with zero.")
            balance[k] += v
        rows.append({"line": label, **{k: by.get(k, ZERO) for k in names}})

    def shares_of(c):
        if share_nominal_value is None:
            raise need("What is the nominal (par) value of one share?", "share_nominal_value")
        if "shares" in c:
            return c["shares"]
        if "new_shares" in c and "for_every" in c:
            return balance["share_capital"] / share_nominal_value * c["new_shares"] / c["for_every"]
        raise need("Give shares, or new_shares and for_every (as in 1 for every 4).", "shares")

    restating = ("prior_error", "policy_change")
    for c in changes:
        t, amount = c["type"], c.get("amount")
        if t in ("share_issue", "bonus_issue"):
            shares = shares_of(c)
            nominal = shares * share_nominal_value
            if t == "bonus_issue":
                source = c.get("from_component", "share_premium")
                if balance.get(source, ZERO) < nominal:
                    raise Stop(
                        "not_permitted", f"{source} holds {balance.get(source, ZERO)}, which is too little for a bonus issue of {nominal}."
                    )
                move(f"Bonus issue of {shares} shares", **{"share_capital": nominal, source: -nominal})
            else:
                if "price" not in c:
                    raise need("What was the issue price of one share?", "price")
                extra = shares * (c["price"] - share_nominal_value) - c.get("issue_costs", ZERO)
                if c["price"] < share_nominal_value:
                    raise Stop("not_covered", "Shares issued below nominal value depend on local company law.")
                move(f"Issue of {shares} shares at {c['price']}", share_capital=nominal, share_premium=extra)
            started = True
            continue
        if amount is None:
            raise need(f"The change of type {t} needs an amount.", "amount")
        if t in restating:
            if started:
                raise invalid("Corrections of earlier years come first: they change the opening balance.")
            move(
                "Correction of an error" if t == "prior_error" else "Change in accounting policy",
                **{c.get("component", "retained_earnings"): amount},
            )
            continue
        started = True
        if t == "profit":
            profit_seen += amount
            move("Profit for the year", retained_earnings=amount)
        elif t == "other_comprehensive_income":
            if "component" not in c:
                raise need("Which reserve does this other comprehensive income go to?", "component")
            move("Other comprehensive income", **{c["component"]: amount})
        elif t == "dividend":
            move("Dividends", retained_earnings=-amount)
        elif t == "transfer":
            if "from_component" not in c or "component" not in c:
                raise need("A transfer needs from_component and component.", "from_component", "component")
            move("Transfer between reserves", **{c["from_component"]: -amount, c["component"]: amount})
        elif t == "treasury_shares_bought":
            move("Own shares bought", treasury_shares=-amount)
        else:
            move("Other movement", **{c.get("component", "retained_earnings"): amount})
    first = next(
        (i for i, r in enumerate(rows) if i and r["line"] not in ("Correction of an error", "Change in accounting policy")), len(rows)
    )
    restated = {n: sum((r[n] for r in rows[:first]), ZERO) for n in names}
    for r in [*rows, restated, balance]:
        r["total"] = sum((r[n] for n in names), ZERO)
    return {
        "result": {
            "closing": dict(balance),
            "opening_restated": restated,
            "table": rows,
            "shares_in_issue": balance["share_capital"] / share_nominal_value if share_nominal_value else None,
        },
        "steps": [f"{r['line']}: " + ", ".join(f"{n} {r[n]}" for n in names if r[n]) for r in rows],
        "checks": [check_equal("Movements add up to closing equity", sum((r["total"] for r in rows), ZERO), balance["total"])],
        "assumptions": ["Changes are applied in the order given.", "Share issue costs reduce share premium."],
    }


def prior_period_correction(kind, years, opening_retained_earnings, tax_rate_percent=ZERO, correction_before_first_year=ZERO):
    if kind == "estimate_change":
        raise Stop(
            "not_permitted",
            "A change of estimate is not taken back to earlier years. Change this year and later years only: see ppe.revised_depreciation.",
        )
    keep = 1 - tax_rate_percent / HUNDRED
    earlier = correction_before_first_year * keep
    was, now, rows = opening_retained_earnings, opening_retained_earnings + earlier, []
    for y in years:
        change = y.get("correction_before_tax", ZERO) * keep
        row = {
            "year": y["year"],
            "opening_as_reported": was,
            "opening_restated": now,
            "profit_as_reported": y["profit_as_reported"],
            "correction_after_tax": change,
            "profit_restated": y["profit_as_reported"] + change,
            "dividends": y.get("dividends", ZERO),
        }
        was += y["profit_as_reported"] - row["dividends"]
        now += row["profit_restated"] - row["dividends"]
        rows.append(row | {"closing_as_reported": was, "closing_restated": now})
    last = rows[-1]
    return {
        "result": {
            "years": rows,
            "adjustment_to_opening_retained_earnings_of_first_year": earlier,
            "adjustment_to_opening_retained_earnings_of_last_year": last["opening_restated"] - last["opening_as_reported"],
            "closing_retained_earnings_restated": now,
        },
        "steps": [f"Correction before the first year shown, after tax: {earlier}"]
        + [
            f"{r['year']}: profit {r['profit_as_reported']} + {r['correction_after_tax']} = {r['profit_restated']}, closing {r['closing_restated']}"
            for r in rows
        ],
        "assumptions": [
            "A correction that raises profit is positive.",
            "The change can be worked out for every earlier year (it is not impracticable).",
        ],
    }


WORKING_ASSETS = ("inventories", "receivables", "prepayments", "other_current_assets")
WORKING_LIABILITIES = ("payables", "accruals", "provisions", "other_current_liabilities")


def cash_flow_statement(
    framework,
    profit_before_tax,
    opening,
    closing,
    other_non_cash=None,
    finance_cost=ZERO,
    investment_income=ZERO,
    tax_expense=ZERO,
    tax_in_other_comprehensive_income=ZERO,
    dividends_declared=ZERO,
    property=None,
    loans_repaid=ZERO,
    shares_issued_without_cash=ZERO,
    borrowings_without_cash=ZERO,
    new_leases=ZERO,
    other_investing=None,
    other_financing=None,
    interest_paid_in=None,
    investment_income_in=None,
    ifrs_18_applied=False,
):
    o, c = (lambda k: opening.get(k, ZERO)), (lambda k: closing.get(k, ZERO))
    notes = []
    if "cash" not in closing or "cash" not in opening:
        raise need("Give the opening and closing cash balances, so that the answer can be checked.", "opening.cash", "closing.cash")
    if (o("property") or c("property")) and property is None:
        raise need("Property is in the balances. Give depreciation and disposals for the year.", "property")
    if framework == "us_gaap":
        if interest_paid_in == "financing" or investment_income_in == "investing" or ifrs_18_applied:
            raise Stop("not_permitted", "US GAAP puts interest paid, interest received and dividends received in operating activities.")
        interest_paid_in = investment_income_in = "operating"
    elif ifrs_18_applied:
        if interest_paid_in == "operating" or investment_income_in == "operating":
            raise Stop(
                "not_permitted",
                "Once IFRS 18 applies, most companies show interest paid as financing and income from investments as investing.",
            )
        interest_paid_in, investment_income_in = "financing", "investing"
        notes.append("Treated as a company whose main business is not lending or investing.")
    else:
        if interest_paid_in is None and finance_cost:
            notes.append("Interest paid is shown in operating activities. Before IFRS 18, IAS 7 also allows financing.")
        if investment_income_in is None and investment_income:
            notes.append("Interest and dividends received are shown in investing activities. Before IFRS 18, IAS 7 also allows operating.")
        interest_paid_in, investment_income_in = interest_paid_in or "operating", investment_income_in or "investing"

    p = property or {}
    get = lambda k: p.get(k, ZERO)  # noqa: E731
    loss = get("disposals_carrying_amount") - get("disposal_proceeds")
    adjust = {
        "Depreciation and amortisation": get("depreciation"),
        "Impairment": get("impairment"),
        "Loss (gain) on disposal": loss,
        **(other_non_cash or {}),
    }
    if ifrs_18_applied:
        start_label, start = "Operating profit", profit_before_tax + finance_cost - investment_income
        steps = [f"Operating profit = {profit_before_tax} + {finance_cost} - {investment_income} = {start}"]
    else:
        start_label, start, steps = "Profit before tax", profit_before_tax, []
        adjust = {"Finance cost": finance_cost, "Investment income": -investment_income, **adjust}
    before_wc = start + total(adjust)
    working = {k: o(k) - c(k) for k in WORKING_ASSETS} | {k: c(k) - o(k) for k in WORKING_LIABILITIES}
    generated = before_wc + total(working)
    tax_paid = o("tax_payable") + o("deferred_tax") + tax_expense + tax_in_other_comprehensive_income - c("tax_payable") - c("deferred_tax")
    interest_paid = o("interest_payable") + finance_cost - c("interest_payable")
    income_received = o("interest_receivable") + investment_income - c("interest_receivable")
    dividends_paid = o("dividends_payable") + dividends_declared - c("dividends_payable")
    capex = (
        c("property")
        - o("property")
        + get("depreciation")
        + get("impairment")
        + get("disposals_carrying_amount")
        - get("revaluation_gain")
        - get("additions_without_cash")
        - new_leases
    )
    shares = c("share_capital") + c("share_premium") - o("share_capital") - o("share_premium") - shares_issued_without_cash
    raised = c("borrowings") - o("borrowings") + loans_repaid - borrowings_without_cash
    lease_paid = o("lease_liabilities") + new_leases - c("lease_liabilities")
    if capex < 0:
        raise invalid(
            f"The figures imply negative purchases of property ({capex}). Check disposals, revaluation and additions without cash."
        )
    if raised < 0:
        notes.append("Borrowings fell. The fall is shown as a repayment.")

    operating = {"Cash generated from operations": generated, "Tax paid": -tax_paid}
    investing = {
        "Purchase of property, plant and equipment": -capex,
        "Proceeds of disposal": get("disposal_proceeds"),
        **(other_investing or {}),
    }
    financing = {
        "Issue of shares": shares,
        "Loans raised": max(raised, ZERO),
        "Loans repaid": -loans_repaid + min(raised, ZERO),
        "Lease payments (principal)": -lease_paid,
        "Dividends paid": -dividends_paid,
        **(other_financing or {}),
    }
    {"operating": operating, "financing": financing}[interest_paid_in]["Interest paid"] = -interest_paid
    {"operating": operating, "investing": investing}[investment_income_in]["Interest and dividends received"] = income_received
    cash = lambda f: f("cash") + f("cash_equivalents") - (f("overdraft") if framework == "ifrs" else ZERO)  # noqa: E731
    if o("overdraft") or c("overdraft"):
        if framework == "us_gaap":
            financing["Change in bank overdraft"] = c("overdraft") - o("overdraft")
            notes.append("US GAAP treats bank overdrafts as financing.")
        else:
            notes.append("The overdraft is repayable on demand and part of cash management, so it is deducted from cash.")
    tidy = lambda d: {k: v for k, v in d.items() if v}  # noqa: E731
    net = {"operating": total(operating), "investing": total(investing), "financing": total(financing)}
    change = sum(net.values())
    steps += [
        f"{start_label} {start}, adjustments {tidy_text(adjust)}: {before_wc}",
        f"Working capital changes {tidy_text(working)}: cash generated {generated}",
        f"Tax paid = opening {o('tax_payable') + o('deferred_tax')} + charge {tax_expense + tax_in_other_comprehensive_income} - closing {c('tax_payable') + c('deferred_tax')} = {tax_paid}",
        f"Interest paid = {o('interest_payable')} + {finance_cost} - {c('interest_payable')} = {interest_paid}",
        f"Purchases of property = closing {c('property')} - opening {o('property')} + depreciation and impairment {get('depreciation') + get('impairment')} "
        f"+ disposals {get('disposals_carrying_amount')} - revaluation {get('revaluation_gain')} - without cash {get('additions_without_cash') + new_leases} = {capex}",
        f"Dividends paid = {o('dividends_payable')} + {dividends_declared} - {c('dividends_payable')} = {dividends_paid}",
    ]
    result = {
        "cash_generated_from_operations": generated,
        "net_operating": net["operating"],
        "net_investing": net["investing"],
        "net_financing": net["financing"],
        "net_change_in_cash": change,
        "opening_cash": cash(o),
        "closing_cash": cash(c),
        "tax_paid": tax_paid,
        "interest_paid": interest_paid,
        "dividends_paid": dividends_paid,
        "purchase_of_property": capex,
        "operating": {
            start_label: start,
            **tidy(adjust),
            **tidy(working),
            **tidy({k: v for k, v in operating.items() if k != "Cash generated from operations"}),
        },
        "investing": tidy(investing),
        "financing": tidy(financing),
    }
    return {
        "result": result,
        "steps": steps,
        "assumptions": notes,
        "checks": [check_equal("Net cash flow equals the change in cash", change, cash(c) - cash(o))],
    }


def tidy_text(d):
    return ", ".join(f"{k} {v}" for k, v in d.items() if v) or "none"


def operating_cash_direct(
    sales,
    opening,
    closing,
    purchases=None,
    cost_of_sales=None,
    bad_debts=ZERO,
    discounts_allowed=ZERO,
    discounts_received=ZERO,
    non_cash_in_cost_of_sales=ZERO,
    operating_expenses=ZERO,
    non_cash_in_expenses=ZERO,
    interest_paid=ZERO,
    tax_paid=ZERO,
):
    o, c = (lambda k: opening.get(k, ZERO)), (lambda k: closing.get(k, ZERO))
    if (purchases is None) == (cost_of_sales is None):
        raise need("Give either purchases or cost_of_sales.", "purchases or cost_of_sales")
    received = o("receivables") + sales - bad_debts - discounts_allowed - c("receivables")
    if purchases is None:
        purchases = cost_of_sales - non_cash_in_cost_of_sales + c("inventories") - o("inventories")
    paid = o("payables") + purchases - discounts_received - c("payables")
    expenses = operating_expenses - non_cash_in_expenses + c("prepayments") - o("prepayments") + o("accruals") - c("accruals")
    generated = received - paid - expenses
    return {
        "result": {
            "received_from_customers": received,
            "paid_to_suppliers": paid,
            "paid_for_expenses": expenses,
            "cash_generated_from_operations": generated,
            "net_operating": generated - interest_paid - tax_paid,
        },
        "steps": [
            f"From customers = {o('receivables')} + {sales} - bad debts {bad_debts} - discounts {discounts_allowed} - {c('receivables')} = {received}",
            f"To suppliers = {o('payables')} + purchases {purchases} - discounts {discounts_received} - {c('payables')} = {paid}",
            f"Expenses = {operating_expenses} less non-cash {non_cash_in_expenses}, adjusted for prepayments and accruals = {expenses}",
        ],
        "assumptions": [
            "Sales are on credit or already include cash sales.",
            "operating_expenses includes bad debts only if they are also in non_cash_in_expenses.",
        ],
    }


# --- Ratios ----------------------------------------------------------------------------------------

RATIOS = {  # name: (formula in words, figures needed, function)
    "gross_margin_percent": ("gross profit / revenue", ("gross_profit", "revenue"), lambda f: f["gross_profit"] / f["revenue"] * 100),
    "operating_margin_percent": (
        "operating profit / revenue",
        ("operating_profit", "revenue"),
        lambda f: f["operating_profit"] / f["revenue"] * 100,
    ),
    "net_margin_percent": (
        "profit after tax / revenue",
        ("profit_after_tax", "revenue"),
        lambda f: f["profit_after_tax"] / f["revenue"] * 100,
    ),
    "return_on_capital_employed_percent": (
        "operating profit / (equity + non-current debt)",
        ("operating_profit", "equity", "non_current_debt"),
        lambda f: f["operating_profit"] / (f["equity"] + f["non_current_debt"]) * 100,
    ),
    "return_on_equity_percent": (
        "(profit after tax - preference dividends) / ordinary equity",
        ("profit_after_tax", "equity"),
        lambda f: (f["profit_after_tax"] - f.get("preference_dividends", ZERO)) / (f["equity"] - f.get("preference_shares", ZERO)) * 100,
    ),
    "return_on_assets_percent": (
        "profit after tax / total assets",
        ("profit_after_tax", "total_assets"),
        lambda f: f["profit_after_tax"] / f["total_assets"] * 100,
    ),
    "asset_turnover_times": ("revenue / total assets", ("revenue", "total_assets"), lambda f: f["revenue"] / f["total_assets"]),
    "current_ratio": (
        "current assets / current liabilities",
        ("current_assets", "current_liabilities"),
        lambda f: f["current_assets"] / f["current_liabilities"],
    ),
    "quick_ratio": (
        "(current assets - inventories) / current liabilities",
        ("current_assets", "inventories", "current_liabilities"),
        lambda f: (f["current_assets"] - f["inventories"]) / f["current_liabilities"],
    ),
    "cash_ratio": ("cash / current liabilities", ("cash", "current_liabilities"), lambda f: f["cash"] / f["current_liabilities"]),
    "inventory_days": (
        "inventories / cost of sales x days",
        ("inventories", "cost_of_sales"),
        lambda f: f["inventories"] / f["cost_of_sales"] * f["days"],
    ),
    "inventory_turnover_times": (
        "cost of sales / inventories",
        ("inventories", "cost_of_sales"),
        lambda f: f["cost_of_sales"] / f["inventories"],
    ),
    "receivable_days": (
        "receivables / credit sales x days",
        ("receivables", "credit_sales"),
        lambda f: f["receivables"] / f["credit_sales"] * f["days"],
    ),
    "payable_days": (
        "payables / credit purchases x days",
        ("payables", "credit_purchases"),
        lambda f: f["payables"] / f["credit_purchases"] * f["days"],
    ),
    "gearing_percent": (
        "non-current debt / (non-current debt + equity)",
        ("non_current_debt", "equity"),
        lambda f: f["non_current_debt"] / (f["non_current_debt"] + f["equity"]) * 100,
    ),
    "debt_to_equity": ("non-current debt / equity", ("non_current_debt", "equity"), lambda f: f["non_current_debt"] / f["equity"]),
    "interest_cover_times": (
        "operating profit / finance cost",
        ("operating_profit", "finance_cost"),
        lambda f: f["operating_profit"] / f["finance_cost"],
    ),
    "earnings_per_share": (
        "(profit after tax - preference dividends) / ordinary shares",
        ("profit_after_tax", "ordinary_shares"),
        lambda f: (f["profit_after_tax"] - f.get("preference_dividends", ZERO)) / f["ordinary_shares"],
    ),
    "price_earnings": (
        "share price / earnings per share",
        ("share_price", "earnings_per_share"),
        lambda f: f["share_price"] / f["earnings_per_share"],
    ),
    "dividend_per_share": (
        "ordinary dividends / ordinary shares",
        ("ordinary_dividends", "ordinary_shares"),
        lambda f: f["ordinary_dividends"] / f["ordinary_shares"],
    ),
    "dividend_yield_percent": (
        "dividend per share / share price",
        ("dividend_per_share", "share_price"),
        lambda f: f["dividend_per_share"] / f["share_price"] * 100,
    ),
    "dividend_cover_times": (
        "earnings / ordinary dividends",
        ("profit_after_tax", "ordinary_dividends"),
        lambda f: (f["profit_after_tax"] - f.get("preference_dividends", ZERO)) / f["ordinary_dividends"],
    ),
    "payout_percent": (
        "ordinary dividends / earnings",
        ("profit_after_tax", "ordinary_dividends"),
        lambda f: f["ordinary_dividends"] / (f["profit_after_tax"] - f.get("preference_dividends", ZERO)) * 100,
    ),
    "book_value_per_share": (
        "ordinary equity / ordinary shares",
        ("equity", "ordinary_shares"),
        lambda f: (f["equity"] - f.get("preference_shares", ZERO)) / f["ordinary_shares"],
    ),
    "operating_cash_to_current_liabilities": (
        "operating cash flow / current liabilities",
        ("operating_cash_flow", "current_liabilities"),
        lambda f: f["operating_cash_flow"] / f["current_liabilities"],
    ),
}
AVERAGED = ("total_assets", "equity", "non_current_debt", "inventories", "receivables", "payables")


def ratios(current, previous=None, benchmark=None, average_balances=False, days_in_year=Decimal(365)):
    notes = []

    def work(figures, earlier=None):
        f = dict(figures) | {"days": days_in_year}
        if average_balances and earlier:
            for k in AVERAGED:
                if k in f and k in earlier:
                    f[k] = (f[k] + earlier[k]) / 2
        if "gross_profit" not in f and {"revenue", "cost_of_sales"} <= f.keys():
            f["gross_profit"] = f["revenue"] - f["cost_of_sales"]
        if "cost_of_sales" not in f and {"revenue", "gross_profit"} <= f.keys():
            f["cost_of_sales"] = f["revenue"] - f["gross_profit"]
        for name, stand_in in (("credit_sales", "revenue"), ("credit_purchases", "cost_of_sales")):
            if name not in f and stand_in in f:
                f[name] = f[stand_in]
                notes.append(f"{name.replace('_', ' ')} not given: {stand_in.replace('_', ' ')} used.")
        out, undefined = {}, []
        for name, (_, needs, formula) in RATIOS.items():
            if all(k in f for k in needs):
                try:
                    out[name] = f[name] = formula(f)
                except ArithmeticError:
                    undefined.append(name)
        if {"inventory_days", "receivable_days", "payable_days"} <= out.keys():
            out["cash_operating_cycle_days"] = out["inventory_days"] + out["receivable_days"] - out["payable_days"]
        return out, undefined

    if average_balances and not previous:
        raise need("Average balances need last year's figures.", "previous")
    now, undefined = work(current, previous)
    if not now:
        raise need("Too few figures for any ratio.", "current")
    before = work(previous)[0] if previous else {}
    result = {"ratios": now, "cannot_be_worked_out": undefined}
    if before:
        result["previous"], result["change"] = before, {k: now[k] - before[k] for k in now if k in before}
    if benchmark:
        result["difference_from_benchmark"] = {k: now[k] - v for k, v in benchmark.items() if k in now}
    if average_balances:
        notes.append("Balances are the average of opening and closing. Last year's ratios use closing balances.")
    return {
        "result": result,
        "assumptions": sorted(set(notes)),
        "steps": [
            f"{k} = {RATIOS[k][0]} = {v}" if k in RATIOS else f"{k} = inventory + receivable - payable days = {v}" for k, v in now.items()
        ],
    }


# --- Non-profit organisations ----------------------------------------------------------------------


def subscriptions(
    received, opening_arrears=ZERO, closing_arrears=ZERO, opening_advance=ZERO, closing_advance=ZERO, arrears_written_off=ZERO
):
    """Subscription income for the year from cash received."""
    income = received - opening_arrears + closing_arrears + opening_advance - closing_advance + arrears_written_off
    return {
        "result": {"subscription_income": income, "arrears_asset": closing_arrears, "advance_liability": closing_advance},
        "steps": [
            f"{received} - opening arrears {opening_arrears} + closing arrears {closing_arrears} + opening advance {opening_advance} "
            f"- closing advance {closing_advance} + written off {arrears_written_off} = {income}"
        ],
    }


def nonprofit_statements(method, opening_unrestricted, unrestricted_income, expenses, contributions=()):
    own, costs = total(unrestricted_income), total(expenses)
    if sum((c.get("spent", ZERO) for c in contributions if c["purpose"] == "expenses"), ZERO) > costs:
        raise invalid("More restricted money was spent than total expenses. Include that spending in expenses.")
    recognised, deferred, endowment, restricted, steps = ZERO, ZERO, ZERO, ZERO, []
    received_total = ZERO
    for c in contributions:
        opening, received = c.get("opening_balance", ZERO), c.get("received", ZERO)
        received_total += received
        if c["purpose"] == "endowment":
            endowment += opening + received
            steps.append(f"{c['name']}: {received} is kept for ever, so it goes straight to net assets, not to income")
            continue
        if c["purpose"] == "asset" and method == "deferral":
            if "asset_life_years" not in c:
                raise need(f"{c['name']}: over how many years is the asset depreciated?", "asset_life_years")
            used = min(c.get("amount_first_received", received) / c["asset_life_years"], opening + received)
        else:
            used = c.get("spent", ZERO)
        if used > opening + received:
            raise invalid(f"{c['name']}: spending of {used} is more than the {opening + received} available.")
        left = opening + received - used
        recognised += used
        deferred, restricted = deferred + left, restricted + left
        steps.append(f"{c['name']}: opening {opening} + received {received} - used {used} = {left} still restricted")
    if method == "deferral":
        surplus = own + recognised - costs
        result = {
            "contributions_recognised_as_income": recognised,
            "surplus": surplus,
            "deferred_contributions": deferred,
            "endowment_net_assets": endowment,
            "unrestricted_net_assets": opening_unrestricted + surplus,
            "total_net_assets": opening_unrestricted + surplus + endowment,
        }
    else:
        change = own + recognised - costs
        opening_restricted = sum((c.get("opening_balance", ZERO) for c in contributions), ZERO)
        result = {
            "released_from_restriction": recognised,
            "change_in_unrestricted": change,
            "change_in_restricted": received_total - recognised,
            "unrestricted_net_assets": opening_unrestricted + change,
            "restricted_net_assets": restricted + endowment,
            "total_net_assets": opening_unrestricted + change + restricted + endowment,
        }
        checks = [
            check_equal(
                "Opening net assets plus the changes equal closing net assets",
                opening_unrestricted + opening_restricted + own + received_total - costs,
                result["total_net_assets"],
            )
        ]
        return {
            "result": result,
            "steps": steps,
            "checks": checks,
            "assumptions": ["Contributions have no conditions left to meet, only limits on their use."],
        }
    return {"result": result, "steps": steps, "assumptions": ["Restricted money is matched with the cost it pays for."]}


# --- Property, plant and equipment after purchase --------------------------------------------------


def revaluation_model(
    cost, useful_life_years, years, events, framework, residual_value=ZERO, model="revaluation", transfer_excess_depreciation=False
):
    if model == "revaluation":
        ifrs_only(framework, "US GAAP does not allow assets to be revalued upwards. Use the cost model (ASC 360).")
    by_year = {}
    for e in events:
        y = int(e["at_end_of_year"])
        if not 0 <= y <= years or y in by_year:
            raise invalid("Each event needs its own year inside the schedule.")
        by_year[y] = e
    if residual_value >= cost:
        raise invalid("Residual value must be below cost.")
    # "historic" is what the asset would stand at if it had never been revalued or impaired.
    amount = historic = cost
    residual = historic_residual = residual_value
    life = historic_life = useful_life_years
    surplus, past_loss, rows, entries = ZERO, False, [], []

    def value(e, y):
        nonlocal amount, surplus, past_loss, residual, life, historic_life, historic_residual
        new = e["value"]
        change, to_profit, to_surplus = new - amount, ZERO, ZERO
        if model == "cost" and change > 0:
            if framework == "us_gaap":
                raise Stop(
                    "not_permitted", "US GAAP does not allow an impairment loss on an asset in use to be reversed (ASC 360-10-35-20)."
                )
            if not past_loss:
                change = ZERO
            change = min(change, max(historic - amount, ZERO))
        if change > 0:
            to_profit = min(change, max(historic - amount, ZERO)) if past_loss else ZERO
            to_surplus = change - to_profit
        elif change < 0:
            to_surplus = -min(-change, surplus)
            to_profit = change - to_surplus
            past_loss = past_loss or to_profit < 0
        amount += change
        surplus += to_surplus
        if amount >= historic:
            past_loss = False
        if "remaining_life_years" in e:
            life = historic_life = e["remaining_life_years"]
        if "residual_value" in e:
            residual = historic_residual = e["residual_value"]
        if change:
            entries.append(signed_line(f"Asset (year {y})", change))
            if to_surplus:
                entries.append(signed_line(f"Revaluation surplus, OCI (year {y})", -to_surplus))
            if to_profit:
                entries.append(signed_line(f"Profit or loss (year {y})", -to_profit))
        return to_profit, to_surplus

    if 0 in by_year:
        value(by_year[0], 0)
    for y in range(1, int(years) + 1):
        opening = amount
        charge = max(amount - residual, ZERO) / life if life > 0 else ZERO
        plain = max(historic - historic_residual, ZERO) / historic_life if historic_life > 0 else ZERO
        amount, historic, life, historic_life = amount - charge, historic - plain, life - 1, historic_life - 1
        moved = min(max(charge - plain, ZERO), surplus) if transfer_excess_depreciation else ZERO
        surplus -= moved
        to_profit, to_surplus = value(by_year[y], y) if y in by_year else (ZERO, ZERO)
        rows.append(
            {
                "year": y,
                "opening": money(opening),
                "depreciation": money(charge),
                "profit_or_loss_from_revaluation": money(to_profit),
                "other_comprehensive_income": money(to_surplus),
                "transfer_to_retained_earnings": money(moved),
                "closing": money(amount),
                "revaluation_surplus": money(surplus),
                "carrying_amount_without_revaluation": money(historic),
            }
        )
    return {
        "result": {"schedule": rows, "carrying_amount": money(amount), "revaluation_surplus": money(surplus)},
        "entries": entries,
        "steps": [
            f"Year {r['year']}: {r['opening']} - depreciation {r['depreciation']}, revaluation to profit {r['profit_or_loss_from_revaluation']}, "
            f"to OCI {r['other_comprehensive_income']}, closing {r['closing']}, surplus {r['revaluation_surplus']}"
            for r in rows
        ],
        "assumptions": [
            "Straight-line depreciation. The change in value happens at the end of the year, after depreciation.",
            "On disposal, any surplus left goes straight to retained earnings, never to profit.",
            "Deferred tax is ignored.",
        ],
    }


def impairment(
    framework,
    carrying_amount,
    fair_value_less_costs=None,
    value_in_use=None,
    cash_flows=None,
    discount_rate_percent=None,
    revaluation_surplus=ZERO,
    carrying_amount_without_impairment=None,
    held_for_sale=False,
):
    steps = []
    if framework == "us_gaap" and not held_for_sale and (carrying_amount_without_impairment or ZERO) > carrying_amount:
        raise Stop("not_permitted", "US GAAP does not allow an impairment loss on an asset in use to be reversed (ASC 360-10-35-20).")
    if cash_flows is not None and framework == "ifrs":
        if value_in_use is not None:
            raise invalid("Give value_in_use or the cash flows, not both.")
        if discount_rate_percent is None:
            raise need("What pre-tax discount rate applies to the cash flows?", "discount_rate_percent")
        value_in_use = sum((x / (1 + discount_rate_percent / HUNDRED) ** t for t, x in enumerate(cash_flows, 1)), ZERO)
        steps.append(f"Value in use = present value of the cash flows at {discount_rate_percent}% = {money(value_in_use)}")
    if framework == "us_gaap" and not held_for_sale:
        if cash_flows is None:
            raise need("US GAAP first compares the carrying amount with the undiscounted cash flows.", "cash_flows")
        undiscounted = sum(cash_flows, ZERO)
        if carrying_amount <= undiscounted:
            return {
                "result": {"impairment_loss": ZERO, "carrying_amount": carrying_amount, "recoverable": True},
                "steps": [
                    f"Undiscounted cash flows {undiscounted} cover the carrying amount {carrying_amount}: no loss, even if fair value is lower"
                ],
            }
        if fair_value_less_costs is None:
            raise need("The asset fails the recoverability test, so its fair value is needed.", "fair_value_less_costs")
        steps.append(f"Undiscounted cash flows {undiscounted} are below the carrying amount {carrying_amount}, so write down to fair value")
        target = fair_value_less_costs
    else:
        options = [x for x in (fair_value_less_costs, None if held_for_sale else value_in_use) if x is not None]
        if not options:
            raise need(
                "Give fair value less costs of disposal, value in use, or cash flows with a rate.", "fair_value_less_costs", "value_in_use"
            )
        if len(options) == 1 and not held_for_sale and options[0] < carrying_amount:
            steps.append("Only one of the two measures was given, so it is taken as the recoverable amount.")
        target = max(options)
        steps.append(f"Recoverable amount = {money(target)}")
    loss, reversal, notes = max(carrying_amount - target, ZERO), ZERO, []
    if target > carrying_amount and carrying_amount_without_impairment is not None:
        reversal = max(min(target, carrying_amount_without_impairment) - carrying_amount, ZERO)
        steps.append(f"Reversal is limited to the amount without impairment {carrying_amount_without_impairment}: {money(reversal)}")
    loss, reversal = money(loss), money(reversal)
    from_surplus = min(loss, revaluation_surplus) if framework == "ifrs" else ZERO
    entries = []
    if loss:
        steps.append(f"Loss = {carrying_amount} - {money(target)} = {loss}")
        entries = [
            x
            for x in (dr("Impairment loss (profit or loss)", loss - from_surplus), dr("Revaluation surplus (OCI)", from_surplus))
            if x["debit"]
        ]
        entries.append(cr("Asset", loss))
    elif reversal:
        entries = [dr("Asset", reversal), cr("Reversal of impairment (profit or loss)", reversal)]
        notes.append("If the asset is carried at a revalued amount, treat the reversal as a revaluation increase.")
    return {
        "result": {
            "recoverable_amount": money(target),
            "impairment_loss": loss,
            "to_profit_or_loss": loss - from_surplus,
            "to_revaluation_surplus": from_surplus,
            "reversal": reversal,
            "carrying_amount": carrying_amount - loss + reversal,
        },
        "steps": steps,
        "entries": entries,
        "assumptions": notes + ["One asset on its own. Goodwill and groups of assets are not covered here."],
    }


def _span(a, b, basis):
    """Share of a year between two dates, the second not included."""
    if basis == "days":
        return Decimal((b - a).days) / 365
    return Decimal((b.year - a.year) * 360 + (b.month - a.month) * 30 + min(b.day, 30) - min(a.day, 30)) / 360


def borrowing_costs(
    framework,
    capitalisation_start,
    capitalisation_end,
    payments,
    specific_loans=(),
    general_loans=(),
    suspended=(),
    investment_income=ZERO,
    count="months",
):
    def start_of(text, name):  # a payment on the last day of a month counts from the next month
        d = _date(text, name)
        return d + timedelta(days=1) if count == "months" and (d + timedelta(days=1)).day == 1 else d

    begin, end = _date(capitalisation_start, "capitalisation_start"), _date(capitalisation_end, "capitalisation_end") + timedelta(days=1)
    if end <= begin:
        raise invalid("The end of capitalisation must be after its start.")
    if (end - begin).days > 366:
        raise invalid("Work out one financial year at a time.")
    paid = [(max(start_of(p["date"], "payment date"), begin), p["amount"]) for p in payments]
    loans = [
        (
            max(start_of(x["drawn"], "loan date"), begin) if "drawn" in x else begin,
            min(start_of(x["repaid"], "repayment date"), end) if "repaid" in x else end,
            x["amount"],
            x["rate_percent"],
        )
        for x in specific_loans
    ]
    gaps = [(_date(s["from"], "suspended from"), _date(s["to"], "suspended to") + timedelta(days=1)) for s in suspended]
    interest_general = sum((x["amount"] * x["rate_percent"] / HUNDRED * x.get("months", Decimal(12)) / 12 for x in general_loans), ZERO)
    weight = sum((x["amount"] * x.get("months", Decimal(12)) / 12 for x in general_loans), ZERO)
    rate = interest_general / weight * HUNDRED if weight else ZERO
    points = sorted(
        {
            begin,
            end,
            *(d for d, _ in paid if d < end),
            *(d for a, b, *_ in loans for d in (a, b) if begin <= d < end),
            *(d for a, b in gaps for d in (a, b) if begin < d < end),
        }
    )
    own, average, uncovered, steps = ZERO, ZERO, ZERO, []
    for a, b in zip(points, points[1:]):
        if any(s <= a < e for s, e in gaps):
            steps.append(f"{a} to {b - timedelta(days=1)}: work was stopped, nothing capitalised")
            continue
        part = _span(a, b, count)
        spent = sum((x for d, x in paid if d <= a), ZERO)
        live = [(x, r) for s, e, x, r in loans if s <= a < e]
        borrowed = sum((x for x, _ in live), ZERO)
        average += spent * part
        if framework == "ifrs":
            own += sum((x * r / HUNDRED for x, r in live), ZERO) * part
        elif borrowed:  # US GAAP uses the loan's rate only on the money already spent
            own += sum((x * r / HUNDRED for x, r in live), ZERO) / borrowed * min(spent, borrowed) * part
        uncovered += max(spent - borrowed, ZERO) * part
    from_general = uncovered * rate / HUNDRED
    if uncovered and not general_loans:
        steps.append("No general loans were given: spending above the specific loans is taken as paid from the company's own money.")
    if from_general > interest_general:
        steps.append(f"Limited to the interest actually paid on general loans: {money(interest_general)}")
        from_general = interest_general
    netted = investment_income if framework == "ifrs" else ZERO
    if investment_income and framework == "us_gaap":
        steps.append("US GAAP does not deduct income from investing the loan for a while.")
    capital = own - netted + from_general
    if capital < 0:
        raise invalid("Investment income is higher than the interest.")
    steps += [
        f"Interest on specific loans {money(own)} less investment income {netted}",
        f"Rate on general loans = {interest_general} / {weight} = {rate}%" if weight else "No general loans",
        f"Average spending not covered by specific loans = {money(uncovered)}, interest {money(from_general)}",
        f"Capitalised = {money(capital)}",
    ]
    return {
        "result": {
            "capitalised": money(capital),
            "from_specific_loans": money(own - netted),
            "from_general_loans": money(from_general),
            "general_rate_percent": rate,
            "average_spending": money(average),
        },
        "steps": steps,
        "entries": [dr("Asset under construction", money(capital)), cr("Interest payable or cash", money(capital))] if capital else [],
        "assumptions": [
            f"Time is counted in {'months of 30 days' if count == 'months' else 'days of a 365-day year'}.",
            "The asset takes a long time to get ready, and work is under way during the period.",
        ],
    }


def investment_property(
    framework,
    event,
    carrying_amount,
    fair_value,
    model="fair_value",
    transfer_from=None,
    transfer_to=None,
    revaluation_surplus=ZERO,
    earlier_loss_in_profit=ZERO,
    selling_costs=ZERO,
):
    if framework == "us_gaap":
        raise Stop(
            "not_permitted",
            "US GAAP has no separate rules for investment property. Most companies carry it at cost less depreciation (ASC 360).",
        )
    if model == "cost":
        if event == "disposal":
            gain = fair_value - selling_costs - carrying_amount
            return {
                "result": {"to_profit_or_loss": gain},
                "steps": [f"{fair_value} - {selling_costs} - {carrying_amount} = {gain}"],
                "assumptions": ["Under the cost model, depreciation is charged up to the sale."],
            }
        return {
            "result": {
                "carrying_amount": carrying_amount,
                "to_profit_or_loss": ZERO,
                "to_other_comprehensive_income": ZERO,
                "fair_value_to_disclose": fair_value,
            },
            "steps": [
                "Under the cost model the carrying amount does not change with fair value or on a transfer. Fair value is still disclosed."
            ],
        }
    gain = fair_value - carrying_amount
    if event == "year_end":
        entries = [signed_line("Investment property", gain), signed_line("Fair value gain or loss (profit or loss)", -gain)] if gain else []
        return {
            "result": {"carrying_amount": fair_value, "to_profit_or_loss": gain, "to_other_comprehensive_income": ZERO},
            "entries": entries,
            "steps": [f"{fair_value} - {carrying_amount} = {gain}, all in profit or loss. No depreciation is charged."],
        }
    if event == "disposal":
        gain -= selling_costs
        return {
            "result": {"to_profit_or_loss": gain},
            "steps": [f"{fair_value} - selling costs {selling_costs} - {carrying_amount} = {gain}"],
        }
    if (
        transfer_from is None
        or transfer_to is None
        or "investment_property" not in (transfer_from, transfer_to)
        or transfer_from == transfer_to
    ):
        raise need(
            "Say what the property was used as before and after. One of them must be investment_property.", "transfer_from", "transfer_to"
        )
    if transfer_from == "owner_occupied":  # as a revaluation under IAS 16 on that date
        if gain >= 0:
            profit = min(gain, earlier_loss_in_profit)
            other = gain - profit
        else:
            other = -min(-gain, revaluation_surplus)
            profit = gain - other
        why = "The difference is treated as a revaluation of the property"
    else:
        profit, other = gain, ZERO
        why = (
            "The difference goes to profit or loss, and fair value becomes the cost in its new use"
            if transfer_from == "investment_property"
            else "The difference goes to profit or loss"
        )
    entries = [
        x
        for x in (signed_line("Property", gain), signed_line("Profit or loss", -profit), signed_line("Revaluation surplus (OCI)", -other))
        if x["debit"] or x["credit"]
    ]
    return {
        "result": {"carrying_amount": fair_value, "to_profit_or_loss": profit, "to_other_comprehensive_income": other},
        "entries": entries,
        "steps": [f"{fair_value} - {carrying_amount} = {gain}", why],
        "assumptions": ["Depreciation was charged up to the date of change."],
    }


def asset_grant(
    asset_cost, grant, useful_life_years, presentation, years, residual_value=ZERO, repaid_at_end_of_year=None, amount_repaid=None
):
    if grant > asset_cost:
        raise invalid("The grant is larger than the cost of the asset.")
    net = presentation == "deduct_from_asset"
    if net and grant > asset_cost - residual_value:
        raise invalid("The grant is larger than the amount to depreciate.")
    book, deferred, rows, entries = asset_cost - grant if net else asset_cost, ZERO if net else grant, [], []
    if amount_repaid is not None and repaid_at_end_of_year is None:
        raise need("At the end of which year was the grant repaid?", "repaid_at_end_of_year")
    charge, release, repay_loss = (book - residual_value) / useful_life_years, deferred / useful_life_years, ZERO
    for y in range(1, int(years) + 1):
        d, r = min(charge, book - residual_value), min(release, deferred)
        book, deferred, extra = book - d, deferred - r, ZERO
        if repaid_at_end_of_year is not None and y == repaid_at_end_of_year:
            back = grant if amount_repaid is None else amount_repaid
            if back > grant:
                raise invalid("The repayment is larger than the grant.")
            if net:  # depreciation that would have been charged without this part of the grant
                extra = back * y / useful_life_years
                book += back - extra
                charge = (book - residual_value) / (useful_life_years - y) if y < useful_life_years else ZERO
                entries = [dr("Asset", back), cr("Cash", back)] + (
                    [dr("Depreciation (profit or loss)", extra), cr("Accumulated depreciation", extra)] if extra else []
                )
            else:
                used = min(back, deferred)
                extra = back - used
                deferred -= used
                release = deferred / (useful_life_years - y) if y < useful_life_years else ZERO
                entries = [x for x in (dr("Deferred income", used), dr("Repayment of grant (profit or loss)", extra)) if x["debit"]] + [
                    cr("Cash", back)
                ]
            repay_loss = extra
        rows.append(
            {
                "year": y,
                "depreciation": money(d),
                "grant_income": money(r),
                "repayment_charge": money(extra),
                "net_charge": money(d - r + extra),
                "carrying_amount": money(book),
                "deferred_income": money(deferred),
            }
        )
    return {
        "result": {
            "schedule": rows,
            "carrying_amount": money(book),
            "deferred_income": money(deferred),
            "charge_on_repayment": money(repay_loss),
        },
        "steps": [
            f"Year {r['year']}: depreciation {r['depreciation']} - grant income {r['grant_income']} + repayment {r['repayment_charge']} = {r['net_charge']}"
            for r in rows
        ],
        "entries": entries,
        "assumptions": [
            "Straight-line. The asset and grant are in place for full years.",
            "It is reasonably certain that the conditions are met.",
        ],
    }


def income_grant(grant, costs_by_year, costs_already_incurred=ZERO):
    whole = sum(costs_by_year, ZERO) + costs_already_incurred
    if not whole:
        raise invalid("There are no costs to match the grant with.")
    rows, done = [], ZERO
    for i, x in enumerate(costs_by_year, 1):
        done += x
        upto = money(grant * (costs_already_incurred + done) / whole)
        rows.append(
            {
                "year": i,
                "cost": x,
                "income": upto - (rows[-1]["income_to_date"] if rows else ZERO),
                "income_to_date": upto,
                "deferred_income": grant - upto,
            }
        )
    return {
        "result": {"schedule": rows},
        "steps": [f"Year {r['year']}: {grant} x {r['cost']} / {whole} = {r['income']}" for r in rows]
        + ([f"Year 1 also includes the grant for costs of {costs_already_incurred} already incurred"] if costs_already_incurred else []),
        "assumptions": ["The grant pays for all these costs in the same proportion."],
    }


def government_loan(framework, amount, rate_percent, market_rate_percent, years, repayment="at_end", forgivable=False):
    if forgivable:
        return {
            "result": {"loan_fair_value": ZERO, "grant": amount, "schedule": []},
            "steps": ["It is reasonably certain that the conditions for not repaying are met, so the whole loan is a grant."],
            "assumptions": ["If that is not reasonably certain, treat it as a loan."],
        }
    if framework == "us_gaap":
        raise Stop(
            "not_covered",
            "US GAAP has no matching rule for the benefit of a cheap government loan: it is normally carried as ordinary debt (ASC 470).",
        )
    n, r, m = int(years), rate_percent / HUNDRED, market_rate_percent / HUNDRED
    paid, left = [], amount
    for t in range(1, n + 1):
        principal = amount / n if repayment == "equal_principal" else (amount if t == n else ZERO)
        paid.append(left * r + principal)
        left -= principal
    fair = money(sum((x / (1 + m) ** t for t, x in enumerate(paid, 1)), ZERO))
    grant, balance, rows = amount - fair, fair, []
    for t, x in enumerate(paid, 1):
        interest = money(balance * m) if t < n else money(x) - balance
        balance += interest - money(x)
        rows.append({"year": t, "interest_at_market_rate": interest, "payment": money(x), "balance": balance})
    return {
        "result": {"loan_fair_value": fair, "grant": grant, "schedule": rows},
        "steps": [f"Present value of the payments at {market_rate_percent}% = {fair}", f"Grant = {amount} - {fair} = {grant}"],
        "entries": [dr("Cash", amount), cr("Loan", fair), signed_line("Deferred income (government grant)", -grant)]
        if grant
        else [dr("Cash", amount), cr("Loan", fair)],
        "assumptions": ["Payments fall at the end of each year.", "The grant is taken to income as the costs it supports are charged."],
    }


def biological_assets(
    framework, opening_value, groups, purchases=ZERO, sales_carrying_amount=ZERO, harvested=ZERO, deaths_carrying_amount=ZERO
):
    ifrs_only(framework, "US GAAP mostly carries farm animals and crops at cost (ASC 905), not at fair value. IAS 41 does not apply.")
    closing, physical, price, split = ZERO, ZERO, ZERO, True
    for g in groups:
        value = g["units"] * (g["fair_value_per_unit"] - g.get("costs_to_sell_per_unit", ZERO))
        closing += value
        keys, born = ("first_price", "closing_price_at_first_age"), g.get("born_this_year", False)
        if all(k in g for k in keys):  # first price: at the start of the year, or when bought or born
            price += g["units"] * (g[keys[1]] - g[keys[0]])
            physical += value - g["units"] * (g[keys[1]] - (g[keys[0]] if born else ZERO))
        elif born:
            physical += value
        else:
            split = False
    gain = closing - (opening_value + purchases - sales_carrying_amount - harvested - deaths_carrying_amount)
    result = {"closing_value": closing, "gain": gain}
    if split and groups:
        result |= {"gain_from_price": price, "gain_from_physical_change": physical}
    return {
        "result": result,
        "steps": [
            f"Closing value at fair value less costs to sell = {closing}",
            f"Expected without gains = {opening_value} + purchases {purchases} - sales {sales_carrying_amount} "
            f"- harvest {harvested} - deaths {deaths_carrying_amount}",
            f"Gain in profit or loss = {gain}",
        ],
        "assumptions": [
            "Prices in the price and growth split are already net of costs to sell.",
            "Produce is measured at fair value less costs to sell when harvested, and that becomes its inventory cost.",
            "Bearer plants such as fruit trees are property, plant and equipment, not biological assets.",
        ],
    }
