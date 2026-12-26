"""Leverage, markets, costs and national income (PRC-3)."""

from decimal import Decimal

from redpencil.engine import invalid, money, need
from redpencil.rules.quant import no_solution

ZERO = Decimal(0)


def leverage(
    operating_profit, interest, contribution=None, debt=None, equity=None, tax_rate_percent=ZERO, shares=None, profit_change_percent=None
):
    before_tax = operating_profit - interest
    result = {"profit_before_tax": before_tax, "profit_after_tax": before_tax * (1 - tax_rate_percent / 100)}
    steps, notes = [f"Profit before tax = {operating_profit} - {interest} = {before_tax}"], []
    if tax_rate_percent and before_tax < 0:
        notes.append("The loss is shown with full tax relief, which may not be available.")
    if before_tax > 0:
        result["degree_of_financial_leverage"] = operating_profit / before_tax
        steps.append(f"Financial leverage = {operating_profit} / {before_tax} = {result['degree_of_financial_leverage']}")
    else:
        result["degree_of_financial_leverage"] = None
        notes.append("Financial leverage means nothing when there is no profit after interest.")
    result["interest_cover"] = operating_profit / interest if interest else None
    if contribution is not None:
        result["degree_of_operating_leverage"] = contribution / operating_profit if operating_profit > 0 else None
        if operating_profit > 0 and before_tax > 0:
            result["degree_of_total_leverage"] = contribution / before_tax
    if debt is not None and equity is not None:
        if debt + equity <= 0 or equity <= 0:
            raise invalid("Equity must be above zero to measure gearing.")
        result["debt_to_equity_percent"] = debt / equity * 100
        result["gearing_percent"] = debt / (debt + equity) * 100
        result["return_on_equity_percent"] = result["profit_after_tax"] / equity * 100
        notes.append("Gearing = debt / (debt + equity). Some texts use debt / equity instead.")
    if shares is not None:
        result["earnings_per_share"] = result["profit_after_tax"] / shares
    if profit_change_percent is not None:
        new = operating_profit * (1 + profit_change_percent / 100) - interest
        result["new_profit_before_tax"] = new
        result["change_in_profit_before_tax_percent"] = (new / before_tax - 1) * 100 if before_tax > 0 else None
        steps.append(f"Operating profit changes by {profit_change_percent}%: profit before tax becomes {new}")
    return {"result": result, "steps": steps, "assumptions": notes}


def equilibrium(demand_intercept, demand_slope, supply_intercept, supply_slope, unit_tax=ZERO, controlled_price=None):
    """Demand Q = intercept - slope x P. Supply Q = intercept + slope x P."""
    if demand_slope + supply_slope == 0:
        raise no_solution("Neither demand nor supply reacts to price, so there is no single equilibrium.")
    solve = lambda tax: (demand_intercept - supply_intercept + supply_slope * tax) / (demand_slope + supply_slope)  # noqa: E731
    demand = lambda p: max(demand_intercept - demand_slope * p, ZERO)  # noqa: E731
    supply = lambda p: max(supply_intercept + supply_slope * p, ZERO)  # noqa: E731
    price = solve(ZERO)
    quantity = demand_intercept - demand_slope * price
    if price < 0 or quantity < 0:
        raise no_solution(f"The lines cross at price {price} and quantity {quantity}, so no trade takes place.")
    result = {"price": price, "quantity": quantity}
    steps = [f"{demand_intercept} - {demand_slope}P = {supply_intercept} + {supply_slope}P, so P = {price}, Q = {quantity}"]
    if unit_tax:
        buyers = solve(unit_tax)
        traded = demand_intercept - demand_slope * buyers
        if buyers < 0 or traded < 0:
            raise no_solution("With this tax or subsidy the lines no longer cross at a positive price and quantity.")
        result["after_tax"] = {
            "buyers_pay": buyers,
            "sellers_keep": buyers - unit_tax,
            "quantity": traded,
            "tax_revenue": unit_tax * traded,
            "buyers_share_percent": (buyers - price) / unit_tax * 100,
        }
        steps.append(f"Tax {unit_tax}: buyers pay {buyers}, sellers keep {buyers - unit_tax}, quantity {traded}")
    if controlled_price is not None:
        gap = demand(controlled_price) - supply(controlled_price)
        result["at_controlled_price"] = {
            "demand": demand(controlled_price),
            "supply": supply(controlled_price),
            "shortage": max(gap, ZERO),
            "surplus": max(-gap, ZERO),
        }
        steps.append(f"At {controlled_price}: demand less supply = {gap}")
    return {
        "result": result,
        "steps": steps,
        "assumptions": [
            "Demand and supply are straight lines.",
            "A negative unit_tax is a subsidy.",
            "A price ceiling only matters below equilibrium, and a price floor only above it.",
        ],
    }


def elasticity(kind, old_quantity, new_quantity, old_other, new_other, method=None):
    """old_other/new_other: the product's price, income, or the other product's price."""
    change = lambda a, b: (b - a) / (a if (method or "point") == "point" else (a + b) / 2)  # noqa: E731
    if old_other == new_other:
        raise no_solution("The price or income did not change, so elasticity cannot be measured.")
    if method != "midpoint" and (old_quantity == 0 or old_other == 0):
        raise need("Percentages cannot start from zero. Use the midpoint method.", "method")
    dq, do = change(old_quantity, new_quantity), change(old_other, new_other)
    e = dq / do
    size = abs(e)
    result = {"elasticity": e, "quantity_change_percent": dq * 100, "other_change_percent": do * 100}
    if kind in ("demand", "supply"):
        result["type"] = "perfectly inelastic" if e == 0 else "inelastic" if size < 1 else "unit elastic" if size == 1 else "elastic"
    elif kind == "income":
        result["type"] = "inferior good" if e < 0 else "necessity" if e <= 1 else "luxury"
    else:
        result["type"] = "substitutes" if e > 0 else "complements" if e < 0 else "unrelated"
    if kind == "demand":
        result["revenue_before"], result["revenue_after"] = old_quantity * old_other, new_quantity * new_other
    notes = [] if method else ["Percentage changes are measured from the old values. The midpoint method gives a different figure."]
    return {"result": result, "steps": [f"{dq * 100}% / {do * 100}% = {e}"], "assumptions": notes}


def cost_table(rows, price=None):
    if any(b["quantity"] <= a["quantity"] for a, b in zip(rows, rows[1:])):
        raise invalid("List the rows in rising order of quantity.")
    if rows[0]["quantity"] != 0:
        raise need("Start with total cost at zero output: that is the fixed cost.", "total_cost at quantity 0")
    fixed, out = rows[0]["total_cost"], []
    for i, r in enumerate(rows):
        q, tc = r["quantity"], r["total_cost"]
        if tc < fixed:
            raise invalid("Total cost cannot be below fixed cost.")
        row = {"quantity": q, "total_cost": tc, "variable_cost": tc - fixed}
        if q:
            row.update(
                average_fixed_cost=fixed / q,
                average_variable_cost=(tc - fixed) / q,
                average_total_cost=tc / q,
                marginal_cost=(tc - rows[i - 1]["total_cost"]) / (q - rows[i - 1]["quantity"]),
            )
        if price is not None:
            row["profit"] = price * q - tc
        out.append(row)
    result = {"fixed_cost": fixed, "rows": out}
    if price is not None:
        best = max(r["profit"] for r in out)
        result.update(maximum_profit=best, best_quantities=[r["quantity"] for r in out if r["profit"] == best])
    return {"result": result, "steps": [f"Fixed cost = {fixed}"], "assumptions": ["This is the short run: some costs are fixed."]}


def economic_profit(revenue, explicit_costs, implicit_costs):
    accounting = revenue - explicit_costs
    return {
        "result": {"accounting_profit": accounting, "economic_profit": accounting - implicit_costs},
        "steps": [
            f"Accounting profit = {revenue} - {explicit_costs} = {accounting}",
            f"Economic profit = {accounting} - {implicit_costs} = {accounting - implicit_costs}",
        ],
        "assumptions": ["Implicit costs are what the owner's time and money could have earned elsewhere."],
    }


def national_income(
    consumption,
    investment,
    government_spending,
    exports,
    imports,
    net_factor_income_from_abroad=None,
    depreciation=None,
    indirect_taxes=ZERO,
    subsidies=ZERO,
    undistributed_profits=ZERO,
    corporate_taxes=ZERO,
    social_contributions=ZERO,
    transfer_payments=ZERO,
    personal_taxes=ZERO,
    population=None,
):
    gdp = consumption + investment + government_spending + exports - imports
    result = {"gdp": gdp}
    steps = [f"GDP = {consumption} + {investment} + {government_spending} + {exports} - {imports} = {gdp}"]
    if net_factor_income_from_abroad is not None:
        result["gnp"] = gdp + net_factor_income_from_abroad
        steps.append(f"GNP = {gdp} + {net_factor_income_from_abroad} = {result['gnp']}")
        if depreciation is not None:
            nnp = result["gnp"] - depreciation
            ni = nnp - indirect_taxes + subsidies
            personal = ni - undistributed_profits - corporate_taxes - social_contributions + transfer_payments
            result.update(nnp=nnp, national_income=ni, personal_income=personal, disposable_income=personal - personal_taxes)
            steps += [
                f"NNP = {result['gnp']} - {depreciation} = {nnp}",
                f"National income = {nnp} - indirect taxes {indirect_taxes} + subsidies {subsidies} = {ni}",
                f"Personal income = {personal}, disposable income = {personal - personal_taxes}",
            ]
    notes = [
        "GDP is at market prices, by the expenditure method. Investment is gross and includes stock changes.",
        "Transfer payments are not part of government spending in GDP.",
    ]
    if len(result) < 3:
        notes.append("GNP needs net factor income from abroad. NNP and the later measures also need depreciation.")
    if population:
        result["per_capita"] = {k: money(v / population) for k, v in result.items()}
    return {"result": result, "steps": steps, "assumptions": notes}


def gdp_deflator(nominal_gdp=None, real_gdp=None, deflator=None):
    facts = {"nominal_gdp": nominal_gdp, "real_gdp": real_gdp, "deflator": deflator}
    gaps = [k for k, v in facts.items() if v is None]
    if len(gaps) != 1:
        raise need("Give exactly two of nominal_gdp, real_gdp and deflator.", *(gaps or facts))
    if gaps[0] == "deflator":
        facts["deflator"] = nominal_gdp / real_gdp * 100
    elif gaps[0] == "real_gdp":
        facts["real_gdp"] = nominal_gdp / deflator * 100
    else:
        facts["nominal_gdp"] = real_gdp * deflator / 100
    return {"result": facts, "steps": ["Deflator = nominal GDP / real GDP x 100"]}


def multiplier(
    marginal_propensity_to_consume,
    spending_change=None,
    tax_rate_percent=ZERO,
    marginal_propensity_to_import=ZERO,
    lump_sum_tax_change=None,
):
    c, t, m = marginal_propensity_to_consume, tax_rate_percent / 100, marginal_propensity_to_import
    leak = 1 - c * (1 - t) + m
    if leak <= 0:
        raise no_solution("Nothing leaks out of the flow of income, so the multiplier has no limit.")
    k = 1 / leak
    result = {"multiplier": k, "marginal_propensity_to_save": 1 - c, "tax_multiplier": -c / leak}
    if spending_change is not None:
        result["change_in_income"] = k * spending_change
    if lump_sum_tax_change is not None:
        result["change_in_income_from_tax"] = -c / leak * lump_sum_tax_change
    return {
        "result": result,
        "steps": [f"Multiplier = 1 / (1 - {c} x (1 - {t}) + {m}) = {k}"],
        "assumptions": [
            "There is spare capacity, and prices and interest rates do not change.",
            "The propensity to import applies to total income.",
        ],
    }


def accelerator(capital_output_ratio, outputs, replacement_investment=ZERO):
    rows = [
        {
            "period": k,
            "output": o,
            "net_investment": capital_output_ratio * (o - outputs[k - 2]),
            "gross_investment": capital_output_ratio * (o - outputs[k - 2]) + replacement_investment,
        }
        for k, o in enumerate(outputs, 1)
        if k > 1
    ]
    return {
        "result": {"rows": rows},
        "steps": [f"Net investment = {capital_output_ratio} x change in output"],
        "assumptions": ["There is no spare capacity, and the capital-output ratio is constant."],
    }


def unemployment_rate(unemployed, employed, working_age_population=None):
    force = unemployed + employed
    if not force:
        raise invalid("The labour force is zero.")
    result = {"labour_force": force, "unemployment_rate_percent": unemployed / force * 100}
    if working_age_population is not None:
        if working_age_population < force:
            raise invalid("The working-age population is smaller than the labour force.")
        result["participation_rate_percent"] = force / working_age_population * 100
    return {
        "result": result,
        "steps": [f"{unemployed} / {force} = {result['unemployment_rate_percent']}%"],
        "assumptions": ["Only people without work who are looking for it count as unemployed."],
    }


def real_interest_rate(nominal_rate_percent, inflation_percent):
    real = ((1 + nominal_rate_percent / 100) / (1 + inflation_percent / 100) - 1) * 100
    return {
        "result": {"real_rate_percent": real, "approximate_real_rate_percent": nominal_rate_percent - inflation_percent},
        "steps": [f"(1 + {nominal_rate_percent}%) / (1 + {inflation_percent}%) - 1 = {real}%"],
    }


def balance_of_payments(
    goods_exports,
    goods_imports,
    services_net=ZERO,
    primary_income_net=ZERO,
    secondary_income_net=ZERO,
    capital_account=ZERO,
    financial_inflows_net=ZERO,
):
    trade = goods_exports - goods_imports
    current = trade + services_net + primary_income_net + secondary_income_net
    overall = current + capital_account + financial_inflows_net
    return {
        "result": {"trade_balance": trade, "current_account": current, "overall_balance": overall},
        "steps": [
            f"Trade balance = {goods_exports} - {goods_imports} = {trade}",
            f"Current account = {current}",
            f"Overall balance = {overall}, which is matched by the change in reserves and errors",
        ],
        "assumptions": ["Reserves and errors are left out of financial_inflows_net. Secondary income includes remittances."],
    }
