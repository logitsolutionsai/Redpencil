"""Sustainability reporting: emissions, targets, climate risk, disclosure checks and assurance (CFAP-3)."""

from decimal import Decimal

from redpencil.engine import check_equal, cr, dr, invalid, money, need

ZERO, HUNDRED, KILO, MILLION = Decimal(0), Decimal(100), Decimal(1000), Decimal(1_000_000)
D = Decimal
FIVE = Decimal(5)


def _sum(xs):
    return sum(xs, ZERO)


# --- Greenhouse gases ------------------------------------------------------------------------------

GWP = {  # 100-year values: IPCC fourth, fifth and sixth assessment reports
    "co2": ("1", "1", "1"),
    "ch4": ("25", "28", "27.0"),
    "ch4_fossil": ("25", "30", "29.8"),
    "n2o": ("298", "265", "273"),
    "sf6": ("22800", "23500", "24300"),
    "nf3": ("17200", "16100", "17400"),
    "cf4": ("7390", "6630", "7380"),
    "c2f6": ("12200", "11100", "12400"),
    "hfc_23": ("14800", "12400", "14600"),
    "hfc_32": ("675", "677", "771"),
    "hfc_125": ("3500", "3170", "3740"),
    "hfc_134a": ("1430", "1300", "1530"),
    "hfc_143a": ("4470", "4800", "5810"),
}
SETS = ("ar4", "ar5", "ar6")

# EPA emission factors hub, January 2025. Gases in kg for each unit (methane and nitrous oxide are given in grams there).
_EPA = """
natural_gas_mmbtu 53.06 1.0 0.10|natural_gas_therm 5.306 0.10 0.010|natural_gas_scf 0.05444 0.00103 0.00010|propane_gallon 5.72 0.27 0.05|lpg_gallon 5.68 0.28 0.06
fuel_oil_no_2_gallon 10.21 0.41 0.08|diesel_gallon 10.21 0.41 0.08|gasoline_gallon 8.78 0.38 0.08|jet_fuel_gallon 9.75 0.41 0.08|kerosene_gallon 10.15 0.41 0.08|residual_oil_gallon 11.27 0.45 0.09
anthracite_short_ton 2602 276 40|bituminous_coal_short_ton 2325 274 40|sub_bituminous_coal_short_ton 1676 190 28|lignite_short_ton 1389 156 23|coke_short_ton 2819 273 40|steam_mmbtu 66.33 1.250 0.125
car_mile 0.297 0.0059 0.0053|light_truck_mile 0.394 0.0109 0.0088|truck_mile 1.298 0.0115 0.0376|truck_ton_mile 0.186 0.0016 0.0054|rail_ton_mile 0.021 0.0016 0.0005|ship_ton_mile 0.077 0.0310 0.0020|air_freight_ton_mile 1.086 0 0.0334
flight_short_passenger_mile 0.207 0.0064 0.0066|flight_medium_passenger_mile 0.129 0.0006 0.0041|flight_long_passenger_mile 0.163 0.0006 0.0052|bus_passenger_mile 0.066 0.0046 0.0019|transit_rail_passenger_mile 0.093 0.0075 0.0010|commuter_rail_passenger_mile 0.133 0.0105 0.0026|intercity_rail_passenger_mile 0.096 0.0080 0.0020
"""
FACTORS = {}
for _x in _EPA.replace("\n", "|").split("|"):
    if _x:
        _n, _a, _b, _c = _x.split()
        FACTORS[_n] = {"co2": D(_a), "ch4": D(_b) / KILO, "n2o": D(_c) / KILO}
REFRIGERANTS = {  # shares by weight
    "r_404a_kg": {"hfc_125": D("0.44"), "hfc_134a": D("0.04"), "hfc_143a": D("0.52")},
    "r_407c_kg": {"hfc_32": D("0.23"), "hfc_125": D("0.25"), "hfc_134a": D("0.52")},
    "r_410a_kg": {"hfc_32": D("0.5"), "hfc_125": D("0.5")},
    "r_134a_kg": {"hfc_134a": D(1)},
    "sf6_kg": {"sf6": D(1)},
}
_GRID = """AKGD 899.0 .086 .012|AKMS 519.4 .026 .004|AZNM 740.8 .041 .006|CAMX 436.7 .025 .003|ERCT 738.0 .043 .006|FRCC 801.9 .042 .005|HIMS 1122.1 .146 .022|HIOA 1489.4 .134 .021|MROE 1402.0 .116 .017
MROW 920.0 .097 .014|NEWE 537.2 .063 .008|NWPP 631.7 .054 .008|NYCW 974.7 .025 .003|NYLI 1180.7 .140 .018|NYUP 241.0 .011 .001|PRMS 1543.0 .077 .012|RFCE 594.7 .036 .005|RFCM 962.1 .082 .011|RFCW 911.3 .071 .010
RMPA 1036.0 .090 .013|SPNO 861.9 .087 .012|SPSO 891.1 .055 .008|SRMV 739.4 .032 .004|SRMW 1238.3 .132 .019|SRSO 840.9 .055 .008|SRTV 895.7 .079 .011|SRVC 590.2 .045 .006|US 771.5 .057 .008"""
LB = D("0.45359237")
GRID = {}  # kg of each gas for one kWh
for _x in _GRID.replace("\n", "|").split("|"):
    _n, _a, _b, _c = _x.split()
    GRID[_n] = {"co2": D(_a) * LB / KILO, "ch4": D(_b) * LB / KILO, "n2o": D(_c) * LB / KILO}


def ghg_emissions(activities, gwp_set="ar6", approach="operational_control", revenue_millions=None, output_units=None):
    column = SETS.index(gwp_set)

    def weigh(gases):
        return _sum(x * D(GWP[g][column]) for g, x in gases.items())

    totals = {"scope_1": ZERO, "scope_2_location": ZERO, "scope_2_market": ZERO, "scope_3": ZERO}
    biogenic, categories, rows, notes = ZERO, {}, [], []
    for a in activities:
        name, scope, amount = a.get("name") or a.get("factor") or "Activity", a["scope"], a["amount"]
        share = a.get("ownership_percent", HUNDRED) / HUNDRED if approach == "equity_share" else D(1) if a.get("controlled", True) else ZERO
        if scope == 2:
            if "kg_per_unit" in a:
                here = a["kg_per_unit"]
            elif "grid_region" in a:
                here = weigh(GRID[a["grid_region"]])
            elif "factor" in a:
                here = weigh(FACTORS.get(a["factor"]) or REFRIGERANTS[a["factor"]])
            else:
                raise need(
                    f"Which grid region does {name!r} use, or what is its emission factor in kg for each unit?",
                    "grid_region",
                    "kg_per_unit",
                )
            contracts = a.get("contracts", ())
            bought = _sum(c["amount"] for c in contracts)
            if bought > amount:
                raise invalid(f"{name}: contracts and certificates cover {bought}, more than the {amount} used.")
            location = amount * here * share / KILO
            market = (
                (_sum(c["amount"] * c["kg_per_unit"] for c in contracts) + (amount - bought) * a.get("residual_mix_kg_per_unit", here))
                * share
                / KILO
            )
            totals["scope_2_location"] += location
            totals["scope_2_market"] += market
            rows.append({"name": name, "scope": 2, "tonnes": location, "tonnes_market_based": market})
            continue
        if "kg_per_unit" in a:
            factor, bio = a["kg_per_unit"], a.get("biogenic_co2_kg_per_unit", ZERO)
        else:
            gases = (
                dict(a["gases_kg_per_unit"])
                if "gases_kg_per_unit" in a
                else FACTORS.get(a.get("factor")) or REFRIGERANTS.get(a.get("factor"))
            )
            if gases is None:
                raise need(
                    f"What is the emission factor of {name!r}? Give a stored factor, kg of CO2e, or kg of each gas for one unit.",
                    "factor",
                    "kg_per_unit",
                )
            unknown = [g for g in gases if g not in GWP]
            if unknown:
                raise invalid(f"No warming value is stored for {', '.join(unknown)}. Give kg_per_unit in CO2e instead.")
            factor, bio = weigh(gases), a.get("biogenic_co2_kg_per_unit", ZERO)
        tonnes = amount * factor * share / KILO
        biogenic += amount * bio * share / KILO
        row = {"name": name, "scope": scope, "tonnes": tonnes}
        if scope == 3:
            if "category" not in a:
                raise need(f"Which of the 15 scope 3 categories is {name!r}?", "category")
            row["category"] = a["category"]
            categories[str(a["category"])] = categories.get(str(a["category"]), ZERO) + tonnes
        totals[f"scope_{scope}"] += tonnes
        rows.append(row)
    base = totals["scope_1"] + totals["scope_3"]
    result = totals | {
        "scope_1_and_2_location": totals["scope_1"] + totals["scope_2_location"],
        "scope_1_and_2_market": totals["scope_1"] + totals["scope_2_market"],
        "total_location": base + totals["scope_2_location"],
        "total_market": base + totals["scope_2_market"],
        "scope_3_by_category": categories,
        "biogenic_co2": biogenic,
        "activities": rows,
    }
    if revenue_millions:
        result["scope_1_and_2_for_each_million_of_revenue"] = result["scope_1_and_2_location"] / revenue_millions
    if output_units:
        result["scope_1_and_2_for_each_unit"] = result["scope_1_and_2_location"] / output_units
    if gwp_set != "ar6":
        notes.append("IFRS S2 asks for the latest IPCC values (sixth report), unless a regulator requires others.")
    if any("factor" in a or "grid_region" in a for a in activities):
        notes.append(
            "Stored factors: EPA emission factors hub, January 2025, grid data of 2023. Use local and newer factors where they exist."
        )
    return {
        "result": result,
        "steps": [f"{r['name']}: scope {r['scope']}, {r['tonnes']} t CO2e" for r in rows]
        + [f"{k.replace('_', ' ')} = {v} t" for k, v in totals.items()],
        "assumptions": [
            f"Boundary: {approach.replace('_', ' ')}. Warming values: {gwp_set.upper()}, 100 years.",
            "Carbon credits are never deducted here. Show them apart.",
            *notes,
        ],
        "checks": [check_equal("Activities add up to the scopes", money(_sum(r["tonnes"] for r in rows)), money(result["total_location"]))],
    }


ASSET_CLASS = {
    "listed_equity_or_bond": "enterprise value including cash",
    "business_loan_or_private_equity": "total equity and debt of the borrower",
    "project_finance": "total equity and debt of the project",
    "commercial_property": "property value at the start of the loan",
    "mortgage": "property value at the start of the loan",
    "vehicle_loan": "value of the vehicle at the start of the loan",
    "sovereign_debt": "GDP of the country at purchasing power parity",
}


def financed_emissions(positions, portfolio_total=None):
    rows, sectors = [], {}
    for p in positions:
        if p["outstanding"] > p["base_value"]:
            raise invalid(
                f"{p['name']}: the amount outstanding is above the {ASSET_CLASS[p['asset_class']]}, so the share would be over 100%."
            )
        share = p["outstanding"] / p["base_value"]
        rows.append(
            {
                "name": p["name"],
                "share_percent": share * 100,
                "financed_scope_1_and_2": share * p["scope_1_and_2"],
                "financed_scope_3": share * p.get("scope_3", ZERO),
            }
        )
        s = p.get("sector", "Other")
        sectors[s] = sectors.get(s, ZERO) + rows[-1]["financed_scope_1_and_2"] + rows[-1]["financed_scope_3"]
    lent = _sum(p["outstanding"] for p in positions)
    direct, chain = _sum(r["financed_scope_1_and_2"] for r in rows), _sum(r["financed_scope_3"] for r in rows)
    result = {
        "financed_scope_1_and_2": direct,
        "financed_scope_3": chain,
        "total": direct + chain,
        "by_sector": sectors,
        "tonnes_for_each_million_invested": (direct + chain) / lent * MILLION,
        "positions": rows,
    }
    if all("data_quality" in p for p in positions):
        result["data_quality_score"] = _sum(p["outstanding"] * p["data_quality"] for p in positions) / lent
    if all(p.get("revenue") for p in positions):
        result["weighted_average_carbon_intensity"] = _sum(
            p["outstanding"] / lent * p["scope_1_and_2"] / (p["revenue"] / MILLION) for p in positions
        )
    if portfolio_total:
        result["share_of_portfolio_covered_percent"] = lent / portfolio_total * 100
    return {
        "result": result,
        "steps": [
            f"{p['name']}: {p['outstanding']} / {p['base_value']} = {r['share_percent']}% x {p['scope_1_and_2']} t = {r['financed_scope_1_and_2']} t"
            for p, r in zip(positions, rows, strict=True)
        ],
        "assumptions": [
            "PCAF method. All amounts in one currency, in units, not millions.",
            "Base value: "
            + "; ".join(sorted({f"{p['asset_class'].replace('_', ' ')}: {ASSET_CLASS[p['asset_class']]}" for p in positions}))
            + ".",
            "Show scope 3 of the borrowers apart, because it can count the same emissions twice.",
        ],
    }


def target_progress(
    base_year,
    base_emissions,
    target_year,
    target_reduction_percent,
    current_year,
    current_emissions,
    structural_changes=(),
    recalculation_threshold_percent=FIVE,
    base_output=None,
    current_output=None,
    needed_yearly_percent=None,
):
    if not base_year < target_year or not base_year < current_year:
        raise invalid("The base year must come before the target year and the current year.")
    steps, moved = [], _sum(x["base_year_emissions"] for x in structural_changes)
    size = _sum(abs(x["base_year_emissions"]) for x in structural_changes)
    base, changed = base_emissions, False
    if structural_changes:
        changed = size / base_emissions * 100 >= recalculation_threshold_percent
        steps.append(
            f"Companies bought and sold move the base year by {size / base_emissions * 100}% against a limit of {recalculation_threshold_percent}%: {'recalculate' if changed else 'no change'}"
        )
        if changed:
            base += moved
    unit = "tonnes"
    now, start = current_emissions, base
    if base_output or current_output:
        if not (base_output and current_output):
            raise need("An intensity target needs the output of both years.", "base_output", "current_output")
        now, start, unit = current_emissions / current_output, base / base_output, "tonnes for each unit"
    goal = start * (1 - target_reduction_percent / HUNDRED)
    years = target_year - base_year
    passed = min(current_year - base_year, years)
    path = start - (start - goal) * passed / years
    done = (start - now) / start * 100
    left = target_year - current_year
    result = {
        "base": start, "target": goal, "base_year_recalculated": changed, "reduction_so_far_percent": done, "expected_now": path, "on_track": now <= path, "gap": now - path,
        "share_of_target_reached_percent": done / target_reduction_percent * 100, "yearly_reduction_in_plan_percent_of_base": target_reduction_percent / years,
    }  # fmt: skip
    steps += [
        f"Target = {start} x (1 - {target_reduction_percent}%) = {goal} {unit}",
        f"Straight line in {current_year} = {path}, actual {now}: {'on track' if now <= path else 'behind'}",
    ]
    if left > 0:
        result["needed_each_year_from_now"] = max(now - goal, ZERO) / left
        steps.append(f"Still to cut {max(now - goal, ZERO)} in {left} years = {result['needed_each_year_from_now']} a year")
    if needed_yearly_percent is not None:
        result["as_ambitious_as_pathway"] = target_reduction_percent / years >= needed_yearly_percent
        steps.append(f"Plan {target_reduction_percent / years}% of the base a year against {needed_yearly_percent}% in the pathway")
    if unit != "tonnes":
        result["absolute_change_percent"] = (current_emissions - base) / base * 100
    return {
        "result": result,
        "steps": steps,
        "assumptions": [
            "The path is a straight line. Targets are before carbon credits.",
            *(["An intensity can fall while total emissions rise, so show both."] if unit != "tonnes" else []),
        ],
    }


# --- Carbon costs and climate risk -----------------------------------------------------------------


def emission_obligation(emissions, credits_held=(), market_price=None, penalty_per_unit=None):
    left, funded, steps, used = emissions, ZERO, [], []
    for c in credits_held:
        take = min(left, c["quantity"])
        if take:
            funded += take * c["carrying_amount_each"]
            used.append({"name": c.get("name", "Credits"), "quantity": take, "amount": take * c["carrying_amount_each"]})
            steps.append(f"{c.get('name', 'Credits')}: {take} x {c['carrying_amount_each']} = {take * c['carrying_amount_each']}")
        left -= take
    open_part = ZERO
    if left > 0:
        if market_price is None:
            raise need(f"{left} units are not covered by credits. What is the market price on the reporting date?", "market_price")
        open_part = left * market_price
        steps.append(f"Not covered: {left} x {market_price} = {open_part}")
    asset = _sum(c["quantity"] * c["carrying_amount_each"] for c in credits_held)
    result = {
        "liability": funded + open_part,
        "covered_part": funded,
        "uncovered_units": left,
        "uncovered_part": open_part,
        "credits_asset": asset,
        "credits_used": used,
    }
    if penalty_per_unit is not None:
        result["cost_if_not_settled"] = left * (penalty_per_unit + (market_price or ZERO))
    return {
        "result": result,
        "steps": [*steps, f"Liability = {funded} + {open_part} = {funded + open_part}"],
        "entries": [dr("Emission cost", funded + open_part), cr("Environmental credit obligation", funded + open_part)]
        if funded + open_part
        else [],
        "assumptions": [
            "US GAAP: Topic 818 (ASU 2026-02), required for public companies from years beginning after 15 December 2027, one year later for others, early use allowed. Credits given free by the regulator have a cost of nil or only the transaction cost.",
            "IFRS has no own standard. This is the common net approach under IAS 37 with free allowances at nil. A company may instead record free allowances at fair value as a grant (IAS 20).",
            "Credits are used in the order listed. List only those kept for settlement.",
        ],
    }


def carbon_cost_scenarios(scenarios, discount_rate_percent, pass_on_percent=ZERO, tax_rate_percent=ZERO):
    rate, rows, steps = 1 + discount_rate_percent / HUNDRED, [], []
    for s in scenarios:
        n = len(s["emissions"])
        free = s.get("free_allowances", [ZERO] * n)
        if len(s["prices"]) != n or len(free) != n:
            raise invalid(f"{s['name']}: give one price and one free allowance for each year of emissions.")
        yearly = [
            max(e - f, ZERO) * p * (1 - pass_on_percent / HUNDRED) * (1 - tax_rate_percent / HUNDRED)
            for e, f, p in zip(s["emissions"], free, s["prices"], strict=True)
        ]
        value = _sum(c / rate**t for t, c in enumerate(yearly, 1))
        rows.append({"name": s["name"], "yearly_cost": yearly, "present_value": value})
        steps.append(f"{s['name']}: present value of the net carbon cost = {value}")
    result = {"scenarios": rows}
    if all("probability_percent" in s for s in scenarios):
        if _sum(s["probability_percent"] for s in scenarios) != 100:
            raise invalid("The probabilities must add up to 100%.")
        result["expected_present_value"] = _sum(
            s["probability_percent"] / HUNDRED * r["present_value"] for s, r in zip(scenarios, rows, strict=True)
        )
        steps.append(f"Expected value = {result['expected_present_value']}")
    return {
        "result": result,
        "steps": steps,
        "assumptions": [
            "Costs fall at the end of each year.",
            "Scenarios are not forecasts. Published sets come from the IEA and the NGFS.",
        ],
    }


def abatement_costs(measures, discount_rate_percent, tonnes_wanted=None, carbon_price=None):
    r, rows = discount_rate_percent / HUNDRED, []
    for m in measures:
        factor = (1 - (1 + r) ** -m["years"]) / r if r else D(m["years"])
        yearly = m["investment"] / factor + m.get("yearly_cost", ZERO) - m.get("yearly_saving", ZERO)
        rows.append(
            {
                "name": m["name"],
                "yearly_net_cost": yearly,
                "tonnes": m["tonnes_each_year"],
                "cost_for_each_tonne": yearly / m["tonnes_each_year"],
            }
        )
    rows.sort(key=lambda x: x["cost_for_each_tonne"])
    chosen, left = [], tonnes_wanted
    for x in rows:
        if tonnes_wanted is not None:
            if left <= 0:
                break
            left -= x["tonnes"]
        elif carbon_price is None or x["cost_for_each_tonne"] > carbon_price:
            continue
        chosen.append(x)
    result = {"ranking": rows}
    if tonnes_wanted is not None or carbon_price is not None:
        result |= {
            "chosen": [x["name"] for x in chosen],
            "tonnes_cut": _sum(x["tonnes"] for x in chosen),
            "yearly_net_cost": _sum(x["yearly_net_cost"] for x in chosen),
        }
    if tonnes_wanted is not None:
        result["target_reached"] = left <= 0
    return {
        "result": result,
        "steps": [f"{x['name']}: {x['yearly_net_cost']} a year / {x['tonnes']} t = {x['cost_for_each_tonne']} a tonne" for x in rows],
        "assumptions": [
            "The investment is spread as an equal yearly payment over the life. A negative cost means that the measure pays for itself.",
            "Measures are taken whole and do not affect each other.",
        ],
    }


def physical_risk_loss(sites, years, discount_rate_percent=ZERO):
    rate, rows, steps = 1 + discount_rate_percent / HUNDRED, [], []
    for s in sites:
        hit = s["value"] * s["damage_percent"] / HUNDRED + s.get("lost_profit", ZERO)
        kept = hit * (1 - s.get("insured_percent", ZERO) / HUNDRED)
        grow = s.get("probability_multiplier_at_end", D(1))
        chances = [min(s["yearly_probability_percent"] / HUNDRED * (1 + (grow - 1) * t / years), D(1)) for t in range(1, int(years) + 1)]
        value = _sum(p * kept / rate**t for t, p in enumerate(chances, 1))
        rows.append(
            {
                "name": s["name"],
                "loss_if_it_happens": hit,
                "expected_yearly_loss_today": s["yearly_probability_percent"] / HUNDRED * kept,
                "expected_loss_in_last_year": chances[-1] * kept,
                "present_value": value,
            }
        )
        steps.append(
            f"{s['name']}: loss {hit}, after insurance {kept}, chance {s['yearly_probability_percent']}% rising to {chances[-1] * 100}%: present value {value}"
        )
    whole = _sum(s["value"] for s in sites)
    return {
        "result": {
            "present_value": _sum(r["present_value"] for r in rows),
            "expected_yearly_loss_today": _sum(r["expected_yearly_loss_today"] for r in rows),
            "value_exposed": whole,
            "sites": rows,
        },
        "steps": steps,
        "assumptions": [
            "The chance rises in a straight line to its last-year level. Insurance keeps the same cover, which may not hold.",
            "Losses at different sites are added, so their timing does not matter for the expected value.",
        ],
    }


# --- People and operating measures -----------------------------------------------------------------


def workforce_metrics(
    hours_worked=None,
    recordable_injuries=None,
    lost_time_injuries=None,
    lost_days=None,
    deaths=None,
    average_staff=None,
    leavers=None,
    leavers_by_choice=None,
    pay_men=None,
    pay_women=None,
    women=None,
    staff_total=None,
    highest_pay=None,
    median_pay=None,
    trained_hours=None,
):
    result, steps = {}, []

    def put(name, value, text):
        result[name] = value
        steps.append(f"{text} = {value}")

    if hours_worked:
        for name, count in (
            ("recordable_injury_rate", recordable_injuries),
            ("lost_time_rate", lost_time_injuries),
            ("severity_rate", lost_days),
        ):
            if count is not None:
                put(name, D(count) * 200000 / hours_worked, f"{name.replace('_', ' ')}: {count} x 200,000 / {hours_worked}")
        if lost_time_injuries is not None:
            put(
                "lost_time_frequency_per_million_hours",
                D(lost_time_injuries) * MILLION / hours_worked,
                f"lost time injuries x 1,000,000 / {hours_worked}",
            )
        if deaths is not None:
            put("fatality_rate", D(deaths) * 200000 / hours_worked, f"deaths x 200,000 / {hours_worked}")
    if average_staff:
        if leavers is not None:
            put("turnover_percent", D(leavers) / average_staff * 100, f"{leavers} / {average_staff}")
        if leavers_by_choice is not None:
            put("voluntary_turnover_percent", D(leavers_by_choice) / average_staff * 100, f"{leavers_by_choice} / {average_staff}")
        if trained_hours is not None:
            put("training_hours_each", D(trained_hours) / average_staff, f"{trained_hours} / {average_staff}")
    if pay_men and pay_women is not None:
        put("gender_pay_gap_percent", (pay_men - pay_women) / pay_men * 100, f"({pay_men} - {pay_women}) / {pay_men}")
    if women is not None and staff_total:
        put("women_percent", D(women) / staff_total * 100, f"{women} / {staff_total}")
    if highest_pay and median_pay:
        put("pay_ratio", highest_pay / median_pay, f"{highest_pay} / {median_pay}")
    if not result:
        raise need("Give both parts of at least one measure, such as hours worked and injuries.", "hours_worked", "recordable_injuries")
    return {
        "result": result,
        "steps": steps,
        "assumptions": [
            "Injury rates are for 200,000 hours, about 100 full-time workers in a year (OSHA and SASB). GRI and the EU often use one million hours.",
            "The pay gap is unadjusted: it does not compare equal jobs.",
        ],
    }


def operating_metrics(
    energy_gj=None,
    renewable_energy_gj=None,
    grid_energy_gj=None,
    output_units=None,
    water_withdrawn=None,
    water_returned=None,
    water_from_stressed_areas=None,
    waste_total=None,
    waste_recycled=None,
    hazardous_waste=None,
    data_centre_energy=None,
    data_centre_computer_energy=None,
    customers=None,
    customer_minutes_lost=None,
    customer_interruptions=None,
    vehicle_sales=(),
    reserves=(),
):
    result, steps = {}, []

    def share(name, part, whole):
        if part is not None and whole:
            if part > whole:
                raise invalid(f"{name.replace('_', ' ')}: the part {part} is more than the total {whole}.")
            result[name] = part / whole * 100
            steps.append(f"{name.replace('_', ' ')} = {part} / {whole} = {result[name]}%")

    def rate(name, top, below, text=""):
        if top is not None and below:
            result[name] = top / below
            steps.append(f"{name.replace('_', ' ')} = {top} / {below} = {result[name]}{text}")

    share("renewable_energy_percent", renewable_energy_gj, energy_gj)
    share("grid_energy_percent", grid_energy_gj, energy_gj)
    rate("energy_for_each_unit", energy_gj, output_units, " GJ")
    share("water_from_stressed_areas_percent", water_from_stressed_areas, water_withdrawn)
    if water_withdrawn is not None and water_returned is not None:
        result["water_consumed"] = water_withdrawn - water_returned
        steps.append(f"water consumed = {water_withdrawn} - {water_returned}")
    rate("water_for_each_unit", water_withdrawn, output_units)
    share("waste_recycled_percent", waste_recycled, waste_total)
    share("hazardous_waste_percent", hazardous_waste, waste_total)
    rate("power_usage_effectiveness", data_centre_energy, data_centre_computer_energy, " (1.0 is perfect)")
    rate("saidi_minutes_for_each_customer", customer_minutes_lost, customers)
    rate("saifi_interruptions_for_each_customer", customer_interruptions, customers)
    rate("caidi_minutes_for_each_interruption", customer_minutes_lost, customer_interruptions)
    if vehicle_sales:
        sold = _sum(v["sold"] for v in vehicle_sales)
        clean = _sum(v["sold"] for v in vehicle_sales if v.get("zero_emission"))
        result["zero_emission_sales_percent"] = clean / sold * 100
        with_mpg = [v for v in vehicle_sales if "miles_per_gallon" in v]
        if with_mpg:
            result["fleet_miles_per_gallon"] = _sum(v["sold"] for v in with_mpg) / _sum(v["sold"] / v["miles_per_gallon"] for v in with_mpg)
            steps.append(f"fleet economy = cars sold / sum of (sold / miles per gallon) = {result['fleet_miles_per_gallon']}")
        with_g = [v for v in vehicle_sales if "grams_co2_per_km" in v]
        if with_g:
            result["fleet_grams_co2_per_km"] = _sum(v["sold"] * v["grams_co2_per_km"] for v in with_g) / _sum(v["sold"] for v in with_g)
    if reserves:
        result["co2_in_reserves_tonnes"] = _sum(x["quantity"] * x["tonnes_co2_per_unit"] for x in reserves)
        steps.append(f"carbon in reserves = {result['co2_in_reserves_tonnes']} t")
    if not result:
        raise need("Give both parts of at least one measure, such as total and renewable energy.", "energy_gj", "renewable_energy_gj")
    return {
        "result": result,
        "steps": steps,
        "assumptions": [
            "Definitions follow the SASB Standards in outline. Read the metric of the right industry before you publish.",
            "Fleet miles per gallon is an average of consumption (harmonic), not of the figures.",
        ],
    }


# --- Disclosure check and assurance ----------------------------------------------------------------

ITEMS = {  # code: what is asked, reference, standard
    "s1_entity": ("Same reporting entity and period as the accounts", "IFRS S1.20, 64", "s1"),
    "s1_risks_identified": (
        "Sustainability risks and opportunities that could affect prospects, with SASB topics considered",
        "IFRS S1.17, 54-55",
        "s1",
    ),
    "s1_governance": ("Who oversees sustainability, how often, skills and pay link", "IFRS S1.27", "s1"),
    "s1_strategy": ("Effects on business model, decisions, finances and resilience", "IFRS S1.29-42", "s1"),
    "s1_risk_management": ("How risks are found, ranked and watched", "IFRS S1.44", "s1"),
    "s1_metrics": ("Metrics and targets for each topic", "IFRS S1.46-53", "s1"),
    "s1_connected": ("Links between the topics and to the accounts", "IFRS S1.21-24", "s1"),
    "s1_comparatives": ("Figures and useful text for last year", "IFRS S1.70-71", "s1"),
    "s1_judgements": ("Main judgements", "IFRS S1.74-76", "s1"),
    "s1_uncertainty": ("Figures with high uncertainty and why", "IFRS S1.77-82", "s1"),
    "s1_errors": ("Correction of earlier errors, if any", "IFRS S1.83-86", "s1"),
    "s1_statement": ("Clear statement of compliance, only if everything is met", "IFRS S1.72", "s1"),
    "s2_governance": ("Oversight of climate matters by the board and managers", "IFRS S2.6", "s2"),
    "s2_risks": ("Physical and transition risks and opportunities, with time horizons", "IFRS S2.10-12", "s2"),
    "s2_business_model": ("Where in the business and value chain they sit", "IFRS S2.13", "s2"),
    "s2_transition_plan": ("Response, transition plan and resources", "IFRS S2.14", "s2"),
    "s2_financial_effects": ("Effects on position, profit and cash flow, now and later", "IFRS S2.15-21", "s2"),
    "s2_resilience": ("Climate resilience with scenario analysis", "IFRS S2.22", "s2"),
    "s2_risk_management": ("Process for climate risks", "IFRS S2.25", "s2"),
    "s2_scope_1_2": ("Scope 1 and scope 2 (location-based) emissions, split between the group and others", "IFRS S2.29(a)", "s2"),
    "s2_scope_3": ("Scope 3 emissions and the categories included", "IFRS S2.29(a)(vi)", "s2"),
    "s2_exposed_assets": (
        "Amount and percent of assets or activities open to transition and physical risks and to opportunities",
        "IFRS S2.29(b)-(d)",
        "s2",
    ),
    "s2_capital": ("Money spent on climate matters", "IFRS S2.29(e)", "s2"),
    "s2_carbon_price": ("Internal carbon price", "IFRS S2.29(f)", "s2"),
    "s2_pay": ("Share of leaders' pay tied to climate", "IFRS S2.29(g)", "s2"),
    "s2_industry_metrics": ("Metrics of the industry", "IFRS S2.32", "s2"),
    "s2_targets": ("Climate targets, how set and checked, progress, planned use of carbon credits", "IFRS S2.33-37", "s2"),
}


def disclosure_gaps(provided, first_year=False, climate_only_in_first_year=False, has_borrowed_or_invested_for_others=False):
    skip = {}
    if first_year:
        skip |= {"s1_comparatives": "no comparatives in the first year", "s2_scope_3": "scope 3 may wait one year"}
        if climate_only_in_first_year:
            skip |= {
                k: "only climate in the first year"
                for k in ("s1_risks_identified", "s1_strategy", "s1_risk_management", "s1_metrics", "s1_governance")
            }
    elif climate_only_in_first_year:
        raise invalid("The climate-only relief is for the first year of reporting.")
    asked = {k: v for k, v in ITEMS.items() if k not in skip}
    if has_borrowed_or_invested_for_others:
        asked["s2_financed_emissions"] = ("Financed emissions of banks, insurers and asset managers", "IFRS S2.B58-B63", "s2")
    missing = [{"item": k, "asked": v[0], "reference": v[1]} for k, v in asked.items() if k not in provided]
    done = len(asked) - len(missing)
    return {
        "result": {
            "complete": not missing,
            "items_asked": len(asked),
            "items_present": done,
            "percent": D(done) / len(asked) * 100,
            "missing": missing,
            "not_needed_this_year": [{"item": k, "why": w} for k, w in skip.items()],
        },
        "steps": [f"Missing: {m['asked']} ({m['reference']})" for m in missing] or ["Every item is present"],
        "assumptions": [
            "This checks presence, not quality. Items that are not material can be left out.",
            "First-year reliefs also allow a later publication date and the earlier method for measuring emissions.",
        ],
    }


def assurance_conclusion(level, topics, pervasive=None):
    rows, wrong, blocked = [], [], []
    for t in topics:
        limit = t["materiality"] if "materiality" in t else t.get("amount", ZERO) * t.get("materiality_percent", ZERO) / HUNDRED
        if not limit:
            raise need(f"What is the materiality of {t['name']!r}, as an amount or percent?", "materiality", "materiality_percent")
        bad = abs(t.get("misstatement", ZERO)) >= limit
        stopped = t.get("evidence_missing", False)
        rows.append(
            {
                "name": t["name"],
                "materiality": limit,
                "misstatement": t.get("misstatement", ZERO),
                "material": bad,
                "evidence_missing": stopped,
            }
        )
        wrong += [t["name"]] if bad else []
        blocked += [t["name"]] if stopped else []
    kind = "unmodified"
    if wrong or blocked:
        if pervasive is None:
            raise need("Is the problem pervasive, so that it affects the report as a whole?", "pervasive")
        kind = ("adverse" if wrong else "disclaimer") if pervasive else "qualified"
    words = {
        "reasonable": "In our opinion, the information is prepared, in all material respects, in line with the criteria",
        "limited": "Nothing has come to our attention that causes us to believe that the information is not prepared, in all material respects, in line with the criteria",
    }[level]
    if kind == "qualified":
        words = "Except for the matter described, " + words[0].lower() + words[1:]
    elif kind == "adverse":
        words = "Because of the matter described, the information is not prepared in line with the criteria"
    elif kind == "disclaimer":
        words = "We could not get enough evidence, so we give no conclusion"
    return {
        "result": {"conclusion": kind, "wording": words, "topics": rows},
        "steps": [
            f"{r['name']}: misstatement {r['misstatement']} against {r['materiality']}"
            + (", evidence missing" if r["evidence_missing"] else "")
            for r in rows
        ]
        + [f"Conclusion: {kind}"],
        "assumptions": [
            "Materiality is set for each disclosure. Amounts in different units are never added.",
            "First ask management to correct every misstatement. For words, judge whether readers would decide differently.",
            "ISSA 5000 and ISAE 3000.",
        ],
    }
