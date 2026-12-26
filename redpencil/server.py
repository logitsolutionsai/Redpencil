"""MCP server. Run with: uv run python -m redpencil.server"""

import sys
import threading
from importlib.metadata import version
from typing import Any

from mcp.server import MCPServer

from redpencil import bank, documents, engine, explore, ledger, proof, work

INSTRUCTIONS = """Solves accounting (IFRS and US GAAP), US tax, VAT, audit, costing, finance, valuation, derivatives, sustainability, US business law, business maths and economics problems with stored rules and exact arithmetic.
1. Read the problem (read_document for files) and list its facts.
   For a long case with several subjects, read case.method and case.links first (get_rule).
2. find_rules, with the topic or method in accounting words. best_match holds the full first rule: inputs, sources and pitfalls. Use get_rule for any other match.
   If nothing fits, choose from list_rules before saying that no rule exists.
3. calculate with facts from the problem only. Never do the arithmetic yourself.
   For several calculations use calculate_steps once: it is faster, and later steps can use earlier figures.
   For a ledger file use check_ledger; to reconcile it with a bank statement file use match_bank. Never copy ledger rows into another tool.
4. status needs_input: ask the user, or state the assumption you make. Never invent a fact.
   applies_to names the country of a tax or law rule. Ask which country applies if the problem does not say. Tax rules need tax_year.
   To find the input that gives a wanted answer, compare cases or see which input matters most, use explore_rule.
   To check a solution use verify_work; to prove a statement or rebuild a missing figure use prove.
5. status no_solution: the problem has no answer, so explain why. Any other status except ok: do not present a number as verified.
   kind "concept" rules have no calculation: use their content to explain, in your own words.
6. Show the steps, assumptions and sources in the answer. reviewed_by_accountant=false means no accountant has checked the rule."""

server = MCPServer("redpencil", instructions=INSTRUCTIONS, version=version("redpencil"), log_level="WARNING")


@server.tool()
def find_rules(query: str) -> dict[str, Any]:
    """Find the rules that fit one task, e.g. 'bank reconciliation unpresented cheques'. Returns the best match in full
    and lists the others. Search once per task, not once for the whole problem. Name the topic or method in accounting
    words ('capital rationing'), not the story ('which projects can we afford'). If the best match does not fit, look at
    the other matches, then search again with other words."""
    return engine.find_rules(query)


@server.tool()
def list_rules() -> dict[str, Any]:
    """List every rule by area. Use it when find_rules gives nothing that fits, before saying that a topic is not covered."""
    return engine.list_rules()


@server.tool()
def get_rule(rule_id: str) -> dict[str, Any]:
    """Read one rule: its inputs (JSON Schema), sources, related rules and pitfalls."""
    return engine.get_rule(rule_id)


@server.tool()
def calculate(rule_id: str, inputs: dict[str, Any], framework: str | None = None, as_of: str | None = None) -> dict[str, Any]:
    """Run a rule. framework is 'ifrs' or 'us_gaap'; as_of (YYYY-MM-DD) is the date the rule must be in force."""
    return engine.calculate(rule_id, inputs, framework, as_of)


@server.tool()
def calculate_steps(steps: list[dict[str, Any]]) -> dict[str, Any]:
    """Run several rules in one call. Each step is {id, rule_id, inputs, framework?, as_of?}. An input can take a figure
    from an earlier step: {"$from": "lease.result.opening_liability"}, where lease is that step's id."""
    return engine.calculate_steps(steps)


@server.tool()
def explore_rule(
    rule_id: str,
    inputs: dict[str, Any],
    take: str,
    find: str | None = None,
    target: float | None = None,
    between: list[float] | None = None,
    table: dict[str, list] | None = None,
    framework: str | None = None,
    as_of: str | None = None,
) -> dict[str, Any]:
    """Ask more of any calculation. take is the result figure of interest, e.g. 'npv'. find + target: goal seek, the value of
    one input that gives that answer (all such values, each run through the rule again); between limits the search.
    table {input: [values]}: what-if for up to 3 inputs. Neither: moves every number by 10% and ranks which matters most.
    Name an input inside a list or object with dots: 'cash_flows.2'."""
    return explore.explore(rule_id, inputs, take, find, target, between, table, framework, as_of)


@server.tool()
def check_ledger(
    path: str,
    trial_balance: str | None = None,
    period_start: str | None = None,
    period_end: str | None = None,
    closing_day: str | None = None,
    approval_limit: float | None = None,
    sheet: str | None = None,
    columns: dict[str, str] | None = None,
    date_order: str | None = None,
    decimal_mark: str | None = None,
    swapped_dates: bool | None = None,
    trial_balance_sheet: str | None = None,
    trial_balance_columns: dict[str, str] | None = None,
    output: str | None = None,
) -> dict[str, Any]:
    """Test every entry of a general ledger or journal file (Excel or CSV) on this computer and write the findings to a new
    workbook beside it. trial_balance (a file, or the same workbook with trial_balance_sheet) proves that no entry is
    missing. Dates are YYYY-MM-DD; closing_day is when the books closed. Leave the rest out at first: status needs_input
    says what to ask the user. Do not guess date_order, decimal_mark or swapped_dates. Report the problems, tests_not_run
    and assumptions, not only the findings."""
    return ledger.check_ledger(
        path,
        trial_balance,
        period_start,
        period_end,
        closing_day,
        approval_limit,
        sheet,
        columns,
        date_order,
        decimal_mark,
        swapped_dates,
        trial_balance_sheet,
        trial_balance_columns,
        output,
    )


@server.tool()
def match_bank(
    statement: str,
    ledger: str,
    account: str | None = None,
    statement_balance: float | None = None,
    ledger_balance: float | None = None,
    max_days: int = 10,
    statement_options: dict[str, Any] | None = None,
    ledger_options: dict[str, Any] | None = None,
    output: str | None = None,
) -> dict[str, Any]:
    """Reconcile a bank statement file with a ledger or cash book file (Excel or CSV) on this computer, and write every line
    to a new workbook beside the statement. account is the bank's account in the ledger. The balances are those at the end of
    the statement: with both, the result is proved, not only matched. Options for a file: {sheet, columns, date_order,
    decimal_mark, swapped_dates}. Leave them out at first: status needs_input says what to ask the user. "likely" and
    please_check are suggestions for the user to confirm, not facts."""
    return bank.match_bank(
        statement, ledger, account, statement_balance, ledger_balance, max_days, statement_options, ledger_options, output
    )


@server.tool()
def verify_work(
    facts: dict[str, Any], steps: list[dict[str, Any]], must_hold: list[str] | None = None, answer: str | None = None
) -> dict[str, Any]:
    """Check a worked solution line by line: yours before you send it, or one the user gives you. It finds the step with the
    mistake, tells it apart from later steps that are wrong only because of it, and suggests what went wrong.
    facts: {name: figure}, as given in the problem. steps, in order: {id, claim, formula: 'cost - residual'} or {id, claim, rule,
    inputs, take: 'total_depreciation', framework?, as_of?}, where an input can be {"$from": "name"}. claim is the
    number as written, right or wrong. The formula or rule is how the figure SHOULD be worked out, never how a wrong one
    seems to have come about: that would hide the mistake. Prefer a rule, which checks the method too.
    must_hold: relations such as 'assets == equity + liabilities'. answer: the final text, whose figures must all be supported."""
    return work.verify_work(facts, steps, must_hold or (), answer)


@server.tool()
def prove(facts: list[str], claim: str | None = None, find: str | None = None) -> dict[str, Any]:
    """Prove a statement from facts for every possible value, or find a missing figure. Exact, with + - * / ** only.
    facts: ['assets == equity + liabilities', 'liabilities <= 300']. claim: 'equity >= 200' gives proved, refuted, not_proved
    (with an example of each case) or facts_conflict (with the facts that contradict each other).
    find: 'purchases' gives the only possible value, or its range and which other figure would settle it: use it for
    incomplete records. It proves what follows from the facts, not that the facts are right."""
    return proof.prove(facts, claim, find)


@server.tool()
def check(kind: str, data: dict[str, Any]) -> dict[str, Any]:
    """Check figures. kind 'journal': {lines: [{account, debit, credit}]}; 'financial_position': {assets, equity,
    liabilities} as name-to-amount maps; 'total': {parts: [...], stated_total}."""
    return engine.check(kind, data)


@server.tool()
def read_document(path: str) -> dict[str, Any]:
    """Read the text of a local PDF, Word (.docx), Excel, text, Markdown or CSV file, with page numbers for PDFs."""
    return documents.read_document(path)


def main() -> None:
    if sys.argv[1:2] == ["ask"]:
        from redpencil.ask import main as ask

        sys.exit(ask(sys.argv[2:]))
    threading.Thread(target=engine.warm, daemon=True).start()  # while the client connects
    server.run()


if __name__ == "__main__":
    main()
