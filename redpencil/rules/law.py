"""Business and company law calculations, US law (CAF-4)."""

from datetime import date
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from redpencil.engine import check_equal, invalid, money, need

ZERO, ONE, HUNDRED = Decimal(0), Decimal(1), Decimal(100)


def _sum(xs):
    return sum(xs, ZERO)


def _share(amount, weights):
    """Split to the cent. The largest weight takes the rounding."""
    total = _sum(weights)
    if total == 0:
        return [ZERO for _ in weights]
    parts = [money(amount * w / total) for w in weights]
    parts[max(range(len(weights)), key=lambda i: weights[i])] += money(amount) - _sum(parts)
    return parts


# --- Contracts -------------------------------------------------------------------------------------

MEASURES = {
    "expectation": (("loss_in_value",), "Restatement (Second) of Contracts s.347"),
    "seller_resale": (("contract_price", "resale_price"), "UCC 2-706"),
    "seller_market": (("contract_price", "market_price"), "UCC 2-708(1)"),
    "seller_lost_volume": (("lost_profit",), "UCC 2-708(2)"),
    "buyer_cover": (("contract_price", "cover_price"), "UCC 2-712"),
    "buyer_market": (("contract_price", "market_price"), "UCC 2-713"),
    "buyer_keeps_goods": (("value_as_promised", "value_as_delivered"), "UCC 2-714"),
}


def contract_damages(
    measure,
    loss_in_value=None,
    contract_price=None,
    resale_price=None,
    market_price=None,
    cover_price=None,
    lost_profit=None,
    value_as_promised=None,
    value_as_delivered=None,
    incidental_loss=ZERO,
    consequential_loss=ZERO,
    cost_saved=ZERO,
    avoidable_loss=ZERO,
    already_paid=ZERO,
):
    given = {k: v for k, v in locals().items() if k != "measure"}
    wanted, source = MEASURES[measure]
    missing = [w for w in wanted if given[w] is None]
    if missing:
        raise need(f"This measure needs: {', '.join(missing)}.", *missing)
    seller = measure.startswith("seller")
    if seller and consequential_loss:
        raise invalid("Under the UCC a seller cannot claim consequential loss. Claim incidental loss only.")
    first = given[wanted[0]]
    main = {
        "expectation": first,
        "seller_lost_volume": first,
        "seller_resale": first - (resale_price or ZERO),
        "seller_market": first - (market_price or ZERO),
        "buyer_cover": (cover_price or ZERO) - first,
        "buyer_market": (market_price or ZERO) - first,
        "buyer_keeps_goods": first - (value_as_delivered or ZERO),
    }[measure]
    total = main + incidental_loss + consequential_loss - cost_saved - avoidable_loss
    award = max(total, ZERO)
    payable = award - already_paid if seller else award + already_paid
    paid = "less the price already received" if seller else "plus the price already paid"
    notes = [
        f"Rule: {source}. Consequential loss counts only if it was foreseeable and is proved with reasonable certainty.",
        "A valid clause that fixes or limits damages comes first.",
    ]
    if total <= 0:
        notes.append("There is no loss to make good. A court may still give a token amount.")
    return {
        "result": {"main_loss": money(main), "damages": money(award), "net_amount_due": money(payable)},
        "steps": [
            f"Main loss = {money(main)}",
            f"+ incidental {incidental_loss} + consequential {consequential_loss} - cost saved {cost_saved} - loss that could have been avoided {avoidable_loss} = {money(total)}",
            f"Net, {paid}: {money(payable)}",
        ],
        "assumptions": notes,
    }


# --- Partnerships ----------------------------------------------------------------------------------


def partnership_settlement(
    partners, sale_proceeds, outside_debts, winding_up_costs=ZERO, book_value_of_assets=None, insolvent_loss_shared_by="profit_share"
):
    names = [p["name"] for p in partners]
    if len(set(names)) != len(names):
        raise invalid("Two partners have the same name.")
    loans, capital = {p["name"]: p.get("loan", ZERO) for p in partners}, {p["name"]: p["capital"] for p in partners}
    share = {p["name"]: p.get("profit_share", ONE) for p in partners}
    notes = [] if all("profit_share" in p for p in partners) else ["Where no share is given, partners share equally."]
    if any("profit_share" in p for p in partners) and not all("profit_share" in p for p in partners):
        raise invalid("Give a profit share for every partner or for none.")
    book = _sum(capital.values()) + _sum(loans.values()) + outside_debts
    if book_value_of_assets is not None and money(book) != money(book_value_of_assets):
        raise invalid(f"The balance sheet does not balance: assets {book_value_of_assets}, debts, loans and capital {book}.")
    result = sale_proceeds - winding_up_costs - book
    balance = {}
    for name, part in zip(names, _share(result, list(share.values()))):
        balance[name] = money(capital[name] + part)
    steps = [
        f"Book value of net claims {book}, cash {sale_proceeds} - costs {winding_up_costs}: {'gain' if result >= 0 else 'loss'} {money(abs(result))}",
        f"Capital after sharing it: {', '.join(f'{n} {b}' for n, b in balance.items())}",
    ]
    cannot = {p["name"] for p in partners if p.get("insolvent")}
    lost = {n: ZERO for n in names}
    while True:
        # A partner's own loan is set against that partner's shortfall first.
        short = [n for n in names if n in cannot and balance[n] + loans[n] < 0]
        if not short:
            break
        solvent = [n for n in names if n not in cannot or balance[n] + loans[n] > 0]
        if not solvent:
            raise invalid("Every partner is insolvent, so nobody can cover the shortfall. The creditors will not be paid in full.")
        for n in short:
            gap = -(balance[n] + loans[n])
            balance[n] = -loans[n]
            lost[n] += gap
            weights = (
                [share[s] for s in solvent] if insolvent_loss_shared_by == "profit_share" else [max(capital[s], ZERO) for s in solvent]
            )
            if _sum(weights) == 0:
                raise invalid("The other partners have no capital or share to divide the loss by.")
            for s, part in zip(solvent, _share(gap, weights)):
                balance[s] -= part
            steps.append(
                f"{n} cannot pay {gap}. The others bear it by {'profit share' if insolvent_loss_shared_by == 'profit_share' else 'capital'}."
            )
    rows = [
        {
            "name": n,
            "receives": max(money(balance[n] + loans[n]), ZERO),
            "pays_in": max(-money(balance[n] + loans[n]), ZERO),
            "shortfall_borne_by_others": money(lost[n]),
        }
        for n in names
    ]
    cash = sale_proceeds - winding_up_costs + _sum(r["pays_in"] for r in rows)
    out = outside_debts + _sum(r["receives"] for r in rows)
    return {
        "result": {"gain_or_loss": money(result), "partners": rows, "outside_creditors_paid": money(outside_debts)},
        "steps": steps,
        "assumptions": notes
        + [
            "Creditors are paid first. Partners must pay in to cover their shortfall, as in a general partnership.",
            "UPA (1997) shares an insolvent partner's shortfall by loss share. The older English rule (Garner v Murray) uses capital.",
        ],
        "checks": [check_equal("Cash in equals cash out", money(cash), money(out))],
    }


# --- Creditors -------------------------------------------------------------------------------------


def creditor_priority(claims, collateral=(), other_assets=ZERO, costs=ZERO):
    names = [c["name"] for c in claims]
    if len(set(names)) != len(names):
        raise invalid("Two claims have the same name.")
    items = {c["name"]: c for c in collateral}
    unpaid, paid, steps, pool = {c["name"]: c["amount"] for c in claims}, {n: ZERO for n in names}, [], other_assets
    for c in claims:
        if c["class"] == "secured" and (c.get("collateral") not in items or "rank" not in c):
            raise need(f"{c['name']}: name the collateral and its rank (1 = first).", "collateral", "rank")
    for name, item in items.items():
        left = item["value"] - item.get("sale_costs", ZERO)
        if left < 0:
            raise invalid(f"{name}: the costs of sale are more than the value.")
        lenders = [c for c in claims if c["class"] == "secured" and c["collateral"] == name]
        for rank in sorted({c["rank"] for c in lenders}):
            same = [c for c in lenders if c["rank"] == rank]
            amount = min(left, _sum(c["amount"] for c in same))
            for c, part in zip(same, _share(amount, [c["amount"] for c in same])):
                paid[c["name"]] += part
                unpaid[c["name"]] -= part
                steps.append(f"{c['name']} gets {part} from {name}")
            left -= amount
        pool += left
    if costs > pool:
        raise invalid("The costs are more than the free assets. Decide who bears them first.")
    pool -= costs
    ranks = [("priority", [c for c in claims if c["class"] == "priority"])]
    for level in sorted({c.get("rank", 1) for c in ranks[0][1]}):
        same = [c for c in ranks[0][1] if c.get("rank", 1) == level]
        amount = min(pool, _sum(unpaid[c["name"]] for c in same))
        for c, part in zip(same, _share(amount, [unpaid[c["name"]] for c in same])):
            paid[c["name"]] += part
            unpaid[c["name"]] -= part
        pool -= amount
    general = [c for c in claims if c["class"] in ("secured", "unsecured") and unpaid[c["name"]] > 0]
    owed = _sum(unpaid[c["name"]] for c in general)
    amount = min(pool, owed)
    steps.append(f"Left for unsecured claims of {owed}: {money(pool)}")
    rate = amount / owed * 100 if owed else None
    for c, part in zip(general, _share(amount, [unpaid[c["name"]] for c in general])):
        paid[c["name"]] += part
        unpaid[c["name"]] -= part
    pool -= amount
    return {
        "result": {
            "claims": [{"name": n, "paid": money(paid[n]), "unpaid": money(unpaid[n])} for n in names],
            "unsecured_percent": rate,
            "left_for_owners": money(pool),
        },
        "steps": steps,
        "assumptions": [
            "Security interests are valid and perfected, and the ranks are right.",
            "Any part of a secured debt that the collateral does not cover ranks as unsecured.",
            "US bankruptcy law sets the priority classes and caps some of them (11 USC 507).",
        ],
    }


# --- Companies -------------------------------------------------------------------------------------


def dividend_limit(
    law,
    assets,
    liabilities,
    can_pay_debts_after=None,
    proposed=None,
    capital=None,
    preferred_on_liquidation=ZERO,
    profit_this_year=ZERO,
    profit_last_year=ZERO,
):
    net, steps, notes = assets - liabilities, [], []
    if law == "mbca":
        if can_pay_debts_after is None:
            raise need("After the dividend, can the company still pay its debts as they fall due?", "can_pay_debts_after")
        limit = max(net - preferred_on_liquidation, ZERO)
        steps.append(f"Balance sheet test: {assets} - {liabilities} - {preferred_on_liquidation} = {money(net - preferred_on_liquidation)}")
        if not can_pay_debts_after:
            limit = ZERO
            steps.append("Cash test failed: the company could not pay its debts as they fall due, so no dividend is allowed.")
        notes.append("Model Business Corporation Act s.6.40. Both tests must be met. Assets may be at fair value if that is reasonable.")
        source = "both tests"
    else:
        if capital is None:
            raise need("What is the company's legal capital (at least the total par value of issued shares)?", "capital")
        surplus = net - capital
        source = "surplus"
        limit = max(surplus, ZERO)
        steps.append(f"Surplus = {assets} - {liabilities} - {capital} = {money(surplus)}")
        if surplus <= 0:
            profits = max(profit_this_year + profit_last_year, ZERO)
            blocked = net < preferred_on_liquidation
            limit, source = (ZERO, "none") if blocked or not profits else (profits, "profits of this and last year")
            steps.append(
                "Net assets are below the capital of preferred shares, so nothing can be paid from profits."
                if blocked
                else f"No surplus, so only net profits of this and last year: {money(profits)}"
            )
        notes.append(
            "Delaware General Corporation Law s.154 and 170. The board may value assets at current value if it acts in good faith. A dividend that leaves the company insolvent can still be undone under fraudulent transfer law."
        )
        if can_pay_debts_after is False:
            limit, source = ZERO, "none"
            steps.append("The company could not pay its debts afterwards. Treat the dividend as not allowed.")
    out = {"most_that_can_be_paid": money(limit), "source": source}
    if proposed is not None:
        out |= {"allowed": proposed <= limit, "excess": money(max(proposed - limit, ZERO))}
        steps.append(f"Proposed {proposed}: {'allowed' if proposed <= limit else 'not allowed'}")
    notes.append(
        "Directors who vote for an unlawful dividend can be personally liable. The articles and loan contracts may set lower limits."
    )
    return {"result": out, "steps": steps, "assumptions": notes}


def shareholder_vote(rule, votes_outstanding, votes_present, votes_for, votes_against, quorum_percent=None):
    if votes_present > votes_outstanding or votes_for + votes_against > votes_present:
        raise invalid("The votes do not fit: for and against cannot be above votes present, nor votes present above votes outstanding.")
    if quorum_percent is None:
        quorum, met = votes_outstanding / 2, votes_present > votes_outstanding / 2
        words = "more than half"
    else:
        quorum = votes_outstanding * quorum_percent / HUNDRED
        met, words = votes_present >= quorum, f"at least {quorum_percent}%"
    needed = {
        "more_for_than_against": votes_against,
        "majority_of_present": votes_present / 2,
        "majority_of_outstanding": votes_outstanding / 2,
        "two_thirds_of_outstanding": votes_outstanding * 2 / 3,
    }[rule]
    enough = votes_for >= needed if rule == "two_thirds_of_outstanding" else votes_for > needed
    return {
        "result": {
            "quorum_met": met,
            "passed": met and enough,
            "abstained": votes_present - votes_for - votes_against,
            "votes_for_percent_of_outstanding": votes_for / votes_outstanding * 100 if votes_outstanding else ZERO,
        },
        "steps": [f"Quorum: {words} of {votes_outstanding}, present {votes_present}", f"For {votes_for} against a line of {needed}"],
        "assumptions": ["The articles or bylaws may set another quorum or majority. Classes may have to vote apart."],
    }


def cumulative_voting(votes_present, directors, seats_wanted=None, own_shares=None):
    if seats_wanted is None and own_shares is None:
        raise need("Give the seats wanted or the shares you hold.", "seats_wanted", "own_shares")
    out, steps = {}, []
    if seats_wanted is not None:
        if seats_wanted > directors:
            raise invalid("More seats are wanted than there are to fill.")
        needed = (votes_present * seats_wanted / (directors + 1)).to_integral_value(ROUND_FLOOR) + 1
        out["shares_needed"] = needed
        steps.append(f"{votes_present} x {seats_wanted} / ({directors} + 1), then the next whole share = {needed}")
    if own_shares is not None:
        if own_shares > votes_present:
            raise invalid("You cannot hold more shares than are voted.")
        seats = max((own_shares * (directors + 1) / votes_present).to_integral_value(ROUND_CEILING) - 1, ZERO)
        out["seats_certain"] = min(seats, Decimal(directors))
        steps.append(f"{own_shares} shares are enough for {out['seats_certain']} of {directors} seats whatever the others do")
    return {
        "result": out,
        "steps": steps,
        "assumptions": [
            "Each share has as many votes as there are seats, and they can be put on one person. This must be allowed by the articles in most states."
        ],
    }


def meeting_dates(law, meeting_date, notice_date, record_date=None, merger_vote=False):
    def day(text):
        try:
            return date.fromisoformat(text)
        except ValueError as e:
            raise invalid(f"Not a real date: {text}.") from e

    meeting, notice = day(meeting_date), day(notice_date)
    low, high = (20 if merger_vote and law == "delaware" else 10), 60
    ahead = (meeting - notice).days
    ok = low <= ahead <= high
    steps, out = [f"Notice {ahead} days before the meeting. Allowed: {low} to {high}."], {"notice_days": ahead, "notice_ok": ok}
    if record_date:
        gap = (meeting - day(record_date)).days
        low_r, high_r = (10, 60) if law == "delaware" else (0, 70)
        out |= {"record_days": gap, "record_ok": low_r <= gap <= high_r}
        steps.append(f"Record date {gap} days before the meeting. Allowed: {low_r} to {high_r}.")
    out["valid"] = all(v for k, v in out.items() if k.endswith("_ok"))
    return {
        "result": out,
        "steps": steps,
        "assumptions": [
            "Delaware General Corporation Law s.213, 222 and 251(c), or Model Business Corporation Act s.7.05 and 7.07. SEC proxy rules may ask for more. A shareholder can waive notice."
        ],
    }
