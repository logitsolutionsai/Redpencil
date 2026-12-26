"""US tax checked against outside answers: 51 complete returns, IRS printed tables and depreciation percentages.

The returns come from TaxCalcBench (Column Tax, MIT licence). They are not in this repository:
run `uv run python datasets/fetch_external.py` first, or those tests are skipped.
"""

import json
from decimal import Decimal
from pathlib import Path

import pytest
from tax_return_adapter import LINES, expected, inputs

from redpencil.engine import calculate
from redpencil.rules import us_business, us_tax

ROOT = Path(__file__).parent.parent
RETURNS = ROOT / "datasets/external/taxcalcbench_ty24"
FOLDERS = sorted(p for p in RETURNS.iterdir() if (p / "input.json").exists()) if RETURNS.exists() else []

# Lines where the engine differs from the published answer on purpose, with the engine's figures.
DIFFERENT = {
    # The published answer does not apply the limit on excess business losses, IRC 461(l). Tax and refund are the same.
    "hoh-w2-1099g-unemployment-schedulec-loss": {"TotalIncomeAmt", "AdjustedGrossIncomeAmt"},
    # The published answer denies the credit because the taxpayer does not support the child. IRC 32 has no support test.
    "single-eic-non-dependent-child": {"EarnedIncomeCreditAmt", "RefundableCreditsAmt", "TotalPaymentsAmt", "OverpaidAmt", "OwedAmt"},
    # Three dollars: the published answer rounds the business share of the car to 46.8%. The engine uses the exact share.
    "single-senior-blind-over-65": {"TotalIncomeAmt", "AdjustedGrossIncomeAmt", "TaxableIncomeAmt"},
    # One dollar, from rounding on Form 8995-A instead of Form 8995.
    "mfj-multiple-w2-schedule-c-qbi-income": {"TaxableIncomeAmt", "TaxAmt", "TotalTaxAmt", "OverpaidAmt", "OwedAmt"},
}


@pytest.mark.skipif(not FOLDERS, reason="TaxCalcBench not downloaded")
@pytest.mark.parametrize("folder", FOLDERS, ids=lambda p: p.name)
def test_whole_return(folder):
    given = inputs(folder)
    out = calculate("us_tax.individual_return", given)
    assert out["status"] == "ok", out
    want, wages = expected(folder), sum(w["wages"] for w in given["w2s"])
    differs = {tag for tag, name in LINES.items() if want[tag] != (out["result"][name] if name else wages)}
    allowed = DIFFERENT.get(folder.name, set())
    assert differs <= allowed, {t: (want[t], out["result"][LINES[t]] if LINES[t] else wages) for t in differs}
    assert bool(differs) == bool(allowed), "an exception is listed but no longer needed"


PRINTED = json.loads((ROOT / "datasets/irs_tables.json").read_text(encoding="utf-8"))["years"]


@pytest.mark.parametrize("year", [y for y in PRINTED if "tax" in PRINTED[y]])
def test_printed_tax_table(year):
    for low, _high, *taxes in PRINTED[year]["tax"]:
        for status, tax in zip(("single", "married_joint", "married_separate", "head_of_household"), taxes, strict=True):
            got = us_tax.income_tax(int(year), status, Decimal(low))["result"]["tax"]
            assert got == tax, (year, low, status)


@pytest.mark.parametrize("year", [y for y in PRINTED if "eic" in PRINTED[y]])
def test_printed_earned_income_table(year):
    for low, _high, *credits in PRINTED[year]["eic"]:
        for i, want in enumerate(credits):
            status = "single" if i < 4 else "married_joint"
            got = us_tax.earned_income_credit(int(year), status, i % 4, Decimal(low), Decimal(low), taxpayer_age=30)["result"]["credit"]
            assert got == want, (year, low, i)


# IRS Publication 946, table A-1 (half-year convention), percent of cost.
MACRS = {
    "3_year": "33.33 44.45 14.81 7.41",
    "5_year": "20 32 19.2 11.52 11.52 5.76",
    "7_year": "14.29 24.49 17.49 12.49 8.93 8.92 8.93 4.46",
    "10_year": "10 18 14.4 11.52 9.22 7.37 6.55 6.55 6.56 6.55 3.28",
    "15_year": "5 9.5 8.55 7.7 6.93 6.23 5.9 5.9 5.91 5.9 5.91 5.9 5.91 5.9 5.91 2.95",
}


@pytest.mark.parametrize("asset_class", MACRS)
def test_depreciation_percentages(asset_class):
    rows = us_business.depreciation(Decimal(1000000), asset_class, "2024-03-01")["result"]["schedule"]
    percents = [r["macrs"] / 10000 for r in rows]
    for got, want in zip(percents, MACRS[asset_class].split(), strict=True):
        assert abs(got - Decimal(want)) <= Decimal("0.015")
    assert sum(percents) == 100


TABLES = json.loads((ROOT / "redpencil/tables/us_federal.json").read_text(encoding="utf-8"), parse_float=Decimal)["years"]


@pytest.mark.parametrize("year", PRINTED)
def test_printed_bracket_amounts(year):
    """The IRS prints the tax already due at the start of each bracket."""
    for status, amounts in PRINTED[year]["bracket_tax"].items():
        starts = [Decimal(row[0]) for row in TABLES[year]["brackets"][status][1:]]
        for start, want in zip(starts, amounts, strict=True):
            got = us_tax.income_tax(int(year), status, start, exact=True)["result"]["tax"]
            assert abs(got - Decimal(str(want))) <= Decimal("0.5"), (year, status, start, got, want)
