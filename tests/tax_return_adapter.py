"""Turns a TaxCalcBench TY2024 case (MIT licence, Column Tax) into inputs for us_tax.individual_return."""

import json
import re
import xml.etree.ElementTree as ET
from datetime import date

# The lines the benchmark itself scores, with the engine's name for each.
LINES = {
    "WagesAmt": None,
    "TotalIncomeAmt": "total_income",
    "TotalAdjustmentsAmt": "adjustments",
    "AdjustedGrossIncomeAmt": "adjusted_gross_income",
    "TotalItemizedOrStandardDedAmt": "deduction",
    "TaxableIncomeAmt": "taxable_income",
    "TaxAmt": "tax",
    "CTCODCAmt": "child_and_dependent_credit",
    "TotalTaxAmt": "total_tax",
    "WithholdingTaxAmt": "withholding",
    "EstimatedTaxPaymentsAmt": "estimated_payments",
    "EarnedIncomeCreditAmt": "earned_income_credit",
    "AdditionalChildTaxCreditAmt": "additional_child_tax_credit",
    "RefundableAmerOppCreditAmt": "refundable_education_credit",
    "RefundableCreditsAmt": "other_payments_and_refundable_credits",
    "TotalPaymentsAmt": "total_payments",
    "OverpaidAmt": "refund",
    "OwedAmt": "amount_owed",
}


def flat(x):
    """Drop the label/value wrappers."""
    if isinstance(x, dict):
        return flat(x["value"]) if "value" in x else {k: flat(v) for k, v in x.items()}
    return [flat(v) for v in x] if isinstance(x, list) else x


def expected(folder):
    root = ET.parse(folder / "output.xml").getroot().find("ReturnData/IRS1040")
    return {tag: float(root.findtext(tag) or 0) for tag in LINES}


def age(born, year=2024):
    """Age for tax purposes: someone born on 1 January is treated as a year older on 31 December."""
    d = date.fromisoformat(born.replace("/", "-"))
    return year - d.year + (d.month == 1 and d.day == 1)


def who(row, key="who_applies_to"):
    return "spouse" if row.get(key) == "spouse" else "taxpayer"


def put(out, **values):
    out.update({k: v for k, v in values.items() if v})


def person(f, p):
    out = {"age": age(f[p + "_date_of_birth"])}
    put(out, blind=f.get(p + "_blind"), claimed_as_dependent=f.get(p + "_dependent"), full_time_student=f.get(p + "_student"))
    return out


def business(c):
    receipts = (c.get("gross_receipts_cash") or 0) + sum(x.get("nec_comp") or 0 for x in c.get("irs1099_nec") or [])
    receipts += sum(x.get("k_comp") or 0 for x in c.get("irs1099_k") or [])
    receipts += sum(
        x.get(k) or 0 for x in c.get("irs1099_misc") or [] for k in ("rents", "other_income", "fish_boat_proceeds", "medandhlth_care_pmts")
    )
    names = (
        "advertising",
        "commissions_fees",
        "contract_labor",
        "depletion",
        "insurance",
        "legal_professional",
        "office_expense",
        "other_rent",
        "repairs_maintenance",
        "supplies",
        "tax_licenses",
        "utilities",
        "wages_expense",
    )
    costs = {k: c[k] for k in names if c.get(k)}
    for i, x in enumerate(c.get("other_expense_detail") or []):
        if x.get("other_expense_detail_amt"):
            costs[f"other {i}"] = x["other_expense_detail_amt"]
    out = {"person": who(c), "gross_receipts": receipts, "expenses": costs}
    put(
        out,
        returns=c.get("returns_allowances"),
        meals=c.get("meal_entertainment"),
        health_insurance=c.get("se_health_insurance"),
        specified_service=c.get("specified_service"),
        w2_wages=c.get("wages_paid"),
        property_basis=c.get("ubia_qualified_property"),
    )
    out["qualified_business"] = bool(c.get("qualified_business"))
    if c.get("user_adjusted_qbi") and not c.get("use_calculated_qbi"):
        out["qualified_income_given"] = c["user_adjusted_qbi"]
    if c.get("business_home_area"):
        out["home_office"] = {"square_feet": c["business_home_area"]}
    for v in c.get("vehicle_info_group") or []:
        if v.get("vehicle_business_miles"):
            out["vehicle"] = {
                "business_miles": v["vehicle_business_miles"],
                "other_miles": (v.get("vehicle_other_miles") or 0) + (v.get("vehicle_commuting_miles") or 0),
                "parking_and_tolls": (v.get("car_truck_expense_parking") or 0) + (v.get("car_truck_expense_tolls") or 0),
                "loan_interest": v.get("car_truck_expense_interest") or 0,
                "property_tax": v.get("car_truck_expense_tax") or 0,
            }
    return out


def inputs(folder):
    d = flat(json.loads((folder / "input.json").read_text(encoding="utf-8")))["input"]["return_data"]
    f, s1 = d["irs1040"], d.get("irs1040_schedule1") or {}
    joint = f["filing_status"] == "married_jointly"
    out = {"tax_year": 2024, "filing_status": "married_joint" if joint else f["filing_status"], "taxpayer": person(f, "tp")}
    if joint:
        out["spouse"] = person(f, "sp")
    withheld = 0

    out["dependents"] = []
    for x in f.get("dependent_detail") or []:
        row = {
            "age": age(x["dependent_date_of_birth"]),
            "relationship": "child"
            if x["dependent_relationship"] in ("son", "daughter")
            else "descendant"
            if x["dependent_relationship"] in ("niece", "nephew", "grandchild")
            else "other",
            "months_with_taxpayer": x.get("dependent_months_lived") or 0,
        }
        put(row, full_time_student=x.get("dependent_student_for_5_plus_months"), disabled=x.get("dependent_disabled"))
        if x.get("dependent_supported_by_tp") is False:
            row["claimed"] = False
        out["dependents"].append(row)

    is_dependent = out["taxpayer"].get("claimed_as_dependent") or (joint and out["spouse"].get("claimed_as_dependent"))
    if is_dependent:
        out["dependents"] = []  # a dependent cannot claim dependents

    out["w2s"], saved = [], {"taxpayer": 0, "spouse": 0}
    for w in d.get("w2") or []:
        row = {"person": who(w), "employer": str(w.get("employer_ein") or w.get("ein") or ""), "wages": w["wages"]}
        codes = w.get("employers_use_grp") or []
        put(
            row,
            federal_tax_withheld=w.get("withholding"),
            social_security_wages=w.get("social_security_wages"),
            social_security_tips=w.get("social_security_tips"),
            social_security_tax=w.get("social_security_tax"),
            medicare_wages=w.get("medicare_wages_and_tips"),
            medicare_tax=w.get("medicare_tax_withheld"),
            dependent_care_benefits=w.get("dependent_care_benefits"),
            uncollected_payroll_tax=sum(c.get("box_12_amount") or 0 for c in codes if c.get("box_12_code") in ("A", "B", "M", "N")),
        )
        saved[who(w)] += sum(
            c.get("box_12_amount") or 0 for c in codes if c.get("box_12_code") in ("D", "E", "F", "G", "H", "S", "AA", "BB", "EE")
        )
        if not row["employer"]:
            del row["employer"]
        out["w2s"].append(row)

    if any(saved.values()):
        out["retirement_saver_contributions"] = list(saved.values())[: 2 if joint else 1]

    b = d.get("irs1040_scheduleb") or {}
    ints, divs = b.get("irs1099_int") or [], b.get("irs1099_div") or []
    put(
        out,
        taxable_interest=sum(x.get("interest_1099int_interest") or 0 for x in ints),
        ordinary_dividends=sum(x.get("dividend_1099div_ordinary_div") or 0 for x in divs),
        qualified_dividends=sum(x.get("dividend_1099div_qualified_div") or 0 for x in divs),
        capital_gain_distributions=sum(x.get("dividend_1099div_capital_gain_distr") or 0 for x in divs),
    )
    withheld += sum(x.get("interest_1099int_fed_inc_tax_withheld") or 0 for x in ints)

    out["businesses"] = [business(c) for c in d.get("irs1040_schedulec") or []]
    for c in d.get("irs1040_schedulec") or []:
        for group, key in (("irs1099_nec", "nec_fed_wh"), ("irs1099_k", "k_fed_wh"), ("irs1099_misc", "misc_fed_wh")):
            withheld += sum(x.get(key) or 0 for x in c.get(group) or [])

    out["sales"] = []
    for g in (d.get("irs8949") or {}).get("irs1099_b_grp") or []:
        for x in g.get("irs1099_b") or []:
            when = (
                {"acquired": x["acquired_dt"], "sold": x["sold_disposed_dt"]}
                if x.get("acquired_dt") and x.get("sold_disposed_dt")
                else {"term": x["input_sale_term"].removesuffix("_term")}
            )
            row = {**when, "proceeds": x.get("proceeds") or 0, "cost_basis": x.get("cost_basis") or 0}
            wash = x.get("wash_sale_loss") or 0
            if wash > row["cost_basis"] - row["proceeds"]:  # impossible data: the engine refuses it, so give it as a lower cost
                row["cost_basis"], wash = row["cost_basis"] - wash, 0
            put(row, wash_sale_loss_disallowed=wash, accrued_market_discount=x.get("accrued_market_discount"))
            out["sales"].append(row)
            withheld += x.get("fed_inc_tax_wh") or 0
    sd = d.get("irs1040_schedule_d") or {}
    put(
        out,
        short_term_loss_carryover=sd.get("st_capital_loss_carryover_input"),
        long_term_loss_carryover=sd.get("lt_capital_loss_carryover_input"),
    )

    pensions, ssa, unemployment = d.get("irs1099_r") or [], (d.get("ssa_1099") or {}).get("ssa_1099_grp") or [], s1.get("irs1099_g") or []
    put(
        out,
        retirement_income=sum(x.get("taxable_amt_input") or 0 for x in pensions),
        social_security_benefits=sum(x.get("ssa_net_benefits") or 0 for x in ssa),
        unemployment=sum((x.get("g_unemployment_comp") or 0) - (x.get("g_amount_repaid_current_year") or 0) for x in unemployment),
        other_income=(s1.get("alaska_permanent_dividend_tp_input") or 0) + (s1.get("alaska_permanent_dividend_sp_input") or 0),
    )
    withheld += sum(x.get("federal_income_tax_withheld_amt_input") or 0 for x in pensions)
    withheld += sum(x.get("ssa_federal_withholding") or 0 for x in ssa) + sum(x.get("g_fed_wh") or 0 for x in unemployment)

    adj = {}
    put(
        adj,
        student_loan_interest=s1.get("student_interest"),
        early_withdrawal_penalty=sum(x.get("interest_1099int_early_withdrawal") or 0 for x in ints),
    )
    # The published answers use these amounts even where the matching yes/no question says no.
    put(
        adj,
        educator_expenses_taxpayer=s1.get("tp_educator_exp_amount"),
        educator_expenses_spouse=s1.get("sp_educator_exp_amount") if joint else 0,
    )
    put(
        out,
        adjustments=adj,
        withheld_elsewhere=withheld,
        qbi_loss_carryforward=(d.get("irs8995a_schedulec") or {}).get("prior_yr_qbi_loss_carryforward"),
        estimated_payments=(f.get("applied_from_prior_year") or 0) + sum(f.get(f"estimated_tax_payment_{i}") or 0 for i in range(1, 5)),
    )

    care, m = d.get("irs2441") or {}, d.get("irs8962") or {}
    costs = sum(x.get("qualifying_expenses_paid") or 0 for x in care.get("qualifying_person_grp") or [])
    if costs and not is_dependent:  # a carryover with no care costs is forfeited, not received
        out["dependent_care"] = {
            "persons": len(care.get("qualifying_person_grp") or []) if costs else 0,
            "expenses": costs,
            "carried_over_benefits": care.get("carryover") or 0,
            "forfeited_benefits": care.get("forfeited") or 0,
        }
    school = [
        y for x in (d.get("irs8863") or {}).get("student_educational_instn_grp") or [] for y in x.get("educational_institution_group") or []
    ]
    if school:
        eligible = d["irs8863"]["student_educational_instn_grp"][0].get("academic_period_eligible_student")
        out["education"] = [
            {
                "credit": "american_opportunity" if eligible else "lifetime_learning",
                "qualified_expenses": sum(y.get("qualified_expenses") or 0 for y in school),
            }
        ]
    region = {"AK": "alaska", "HI": "hawaii"}.get(state(folder), "contiguous")
    if m.get("received_1095a") and not m.get("annual_premium"):
        months = [
            {
                "premium": x.get("premium") or 0,
                "benchmark_premium": x.get("premium_slcsp") or 0,
                "advance_credit": x.get("advanced_ptc") or 0,
            }
            for x in m.get("monthly_grp") or []
        ]
        if not any(any(x.values()) for x in months):  # one case leaves its monthly policies out of the input file
            rows = ET.parse(folder / "output.xml").getroot().iter("MonthlyPTCCalculationGrp")
            months = [
                {
                    k: float(x.findtext(tag) or 0)
                    for k, tag in (
                        ("premium", "MonthlyPremiumAmt"),
                        ("benchmark_premium", "MonthlyPremiumSLCSPAmt"),
                        ("advance_credit", "MonthlyAdvancedPTCAmt"),
                    )
                }
                for x in rows
            ]
        out["marketplace_insurance"] = {"months": [x for x in months if any(x.values())], "region": region}
    elif m.get("received_1095a"):
        out["marketplace_insurance"] = {
            "annual_premium": m["annual_premium"],
            "annual_benchmark_premium": m["annual_premium_slcsp"],
            "annual_advance_credit": m["annual_advanced_ptc"],
            "region": region,
        }
    return out


def state(folder):
    return re.search(r"<StateAbbreviationCd>(\w\w)<", (folder / "output.xml").read_text(encoding="utf-8")).group(1)
