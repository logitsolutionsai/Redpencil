# Redpencil

**Checks and solves accounting, tax and finance work, and shows why each figure is right or wrong.**

It is an MCP server, so any AI app that supports MCP can use it. It also has a command that works with your own API key, and a plain Python library. The AI reads the problem and picks the method. The engine supplies the rule and does the arithmetic, so the numbers come from tested code instead of a language model's guess.

![A worked solution with five lines. Depreciation of 11,250.00 is marked wrong because cost was used instead of base, and should be 10,000.00. Three later lines are marked as carried forward](https://raw.githubusercontent.com/logitsolutionsai/Redpencil/main/docs/images/verify.png)

- **681 rules**, 411 of them calculations, with 875 source references
- **12 tools** for calculating, checking, proving, reconciling and testing ledgers
- **Runs on your computer.** The engine itself needs no API key and sends nothing anywhere. Your AI app, or the provider you choose for `ask`, sees what you ask it
- **Says no** when a fact is missing, a method is not allowed or a problem has no answer

> [!WARNING]
> No accountant has reviewed the rules yet. Use it to learn, build and double-check. Don't rely on it for real filings or advice.

[Start](#start) · [What it does](#what-it-does) · [Tools](#tools) · [Coverage](#coverage) · [How it works](#how-it-works) · [Testing](#testing) · [Limits](#limits) · [Contribute](#contribute)

## Start

You need [uv](https://docs.astral.sh/uv/). It installs Python 3.12 or later if you don't have it.

**Claude Code:**

```bash
claude mcp add redpencil -- uvx redpencil
```

**Any other MCP app.** Add this to its MCP settings:

```json
{
  "mcpServers": {
    "redpencil": { "command": "uvx", "args": ["redpencil"] }
  }
}
```

`npx -y redpencil` works too. It is a small launcher that needs both Node.js and uv.

The optional skill teaches the AI to use the tools well. For Claude Code, copy [`skills/redpencil`](https://github.com/logitsolutionsai/Redpencil/tree/main/skills/redpencil) to `.claude/skills/`.

Then ask in plain words:

- "Here is my depreciation working. Is it right, and if not, where is the mistake?"
- "What is the federal income tax for a single person with wages of $90,000 in 2026?"
- "Reconcile this bank statement with our ledger."
- "What would year 3 have to return for this project to break even?"

**Your own API key, without an MCP app.** Set the key of one provider and ask from a terminal:

```bash
export OPENAI_API_KEY=...        # PowerShell: $env:OPENAI_API_KEY = "..."
uvx redpencil ask 'What is the federal income tax for a single person with wages of $90,000 in 2026?'
uvx redpencil ask "Is this working right?" --file working.pdf
```

| `--provider` | Key | Default model |
| --- | --- | --- |
| `anthropic` | `ANTHROPIC_API_KEY`, or [`ant auth login`](https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart) with `--provider anthropic` | `claude-opus-5-6` |
| `openai` | `OPENAI_API_KEY` | `gpt-6.2-sol` |
| `gemini` | `GEMINI_API_KEY` | `gemini-helium` |
| `openrouter` | `OPENROUTER_API_KEY` | `anthropic/claude-opus-5.6` |
| `huggingface` | `HF_TOKEN` | `zai-org/GLM-5.4` |

`--model` takes any other model of that provider that can call tools. `--provider` is only needed when you have several keys. The provider receives your question, the figures and the text of the files you name with `--file`, and charges you for its use. The model can't open any other file. Claude Opus 5.6 needs 30-day data retention at Anthropic.

**Python, without any AI.** Run `pip install redpencil`, then:

```python
from redpencil.engine import calculate

out = calculate("appraisal.npv", {"rate_percent": 10, "cash_flows": [-1000, 300, 400, 500]})
out["status"], out["result"]["npv"]  # ("ok", -21.04)
```

## What it does

### Finds the first wrong line

`verify_work` checks a solution line by line, whoever wrote it. It separates the real mistake from the lines that are wrong only because of it, and suggests the cause. That is the picture at the top of this page:

```python
from redpencil.work import verify_work

out = verify_work(
    {"cost": 90000, "salvage": 10000, "life": 8, "profit": 50000},
    [
        {"id": "base", "claim": 80000, "formula": "cost - salvage"},
        {"id": "depreciation", "claim": 11250, "formula": "base / life"},
        {"id": "after", "claim": 38750, "formula": "profit - depreciation"},
    ],
)
out["mistakes"]  # ["depreciation"]
out["steps"][1]["possible_cause"]  # ["cost was used instead of base."]
out["steps"][2]["verdict"]  # "carried_forward"
```

A step can name a stored rule instead of a formula. Then the method is checked too, not only the arithmetic.

### Rebuilds missing figures and proves statements

![Purchases worked out from incomplete records: exactly 62,000 if closing stock is 7,000, between 61,000 and 64,000 if closing stock is between 6,000 and 9,000, and not determined if it was not counted](https://raw.githubusercontent.com/logitsolutionsai/Redpencil/main/docs/images/prove.png)

`prove` tells you whether the facts allow one answer, a range or no conclusion, and which figure would settle it. It also proves statements for every possible value, or gives an example where they fail, and names facts that contradict each other.

```python
from redpencil.proof import prove

facts = ["assets == equity + liabilities", "assets == 500", "liabilities <= 300"]
prove(facts, "equity >= 200")["verdict"]  # "proved"
prove(facts, "equity >= 250")["claim_is_false_when"]  # {"equity": 249, "liabilities": 251, "assets": 500}
```

It works like a small proof assistant: a search suggests a proof, and a separate checker multiplies it out again in exact fractions and accepts nothing else. See [Limits](#limits) for how it differs from Lean.

### Reconciles a bank statement

![A bank statement of 41,030.20 and a ledger of 41,142.80. After an uncleared cheque, a missing service charge and a payment entered with two digits swapped, both sides come to 40,217.80](https://raw.githubusercontent.com/logitsolutionsai/Redpencil/main/docs/images/bank.png)

`match_bank` matches a statement file with a ledger file, both Excel or CSV, and explains what is left over.

```python
from redpencil.bank import match_bank

out = match_bank("statement.csv", "gl.xlsx", account="1010", ledger_balance=48210.55)
out["reconciled"], out["problems"], out["not_in_the_ledger"], out["not_on_the_statement"], out["mistakes_to_correct"]
```

- The running balance on the statement shows missing lines and which way the signs go.
- With the ledger balance too, whatever is not explained is reported.
- Lines match by reference, amount, wording and date, and one payment can match several lines.
- A match that something else could also explain is marked `please_check`.

In simulated messy months, about 1 in 700 of the matches it called certain was wrong, mostly equal round amounts to payees the bank did not name.

### Answers "what would it take?"

![Net present value of minus 21.04. Moving each figure by 10% shows that the cost today matters most, followed by the returns of years 3, 2 and 1 and the discount rate. Year 3 must return 528.01 to break even](https://raw.githubusercontent.com/logitsolutionsai/Redpencil/main/docs/images/explore.png)

`explore_rule` works on any calculation. It finds the input that gives a wanted answer, runs what-if tables and ranks which input matters most.

### Tests a whole ledger

`check_ledger` tests every entry of an Excel or CSV ledger, agrees it with the trial balance and writes the findings to a new workbook.

```python
from redpencil.ledger import check_ledger

out = check_ledger("gl.xlsx", trial_balance="tb.xlsx", period_start="2025-01-01", period_end="2025-12-31")
out["status"], out["problems"], out["top_entries"], out["report"]
```

- It needs a date and debit and credit columns, or an amount.
- It copes with title rows, subtotals, amounts stored as text, European formats, accounts as headings and one-row entries.
- It never guesses. Unclear dates or amounts return `needs_input`, rows it cannot read are listed, and tests that could not run are named.
- Your file is never changed.
- 100,000 lines take about 3 seconds, or 6 with the workbook, on the developer's PC.

A finding is a reason to look, not proof of an error or fraud.

## Tools

| Tool | Use it to |
|---|---|
| `find_rules` | Find the rule for a task in plain or accounting words |
| `list_rules` | See every rule by area |
| `get_rule` | Read a rule's inputs, sources and pitfalls |
| `calculate` | Run one rule |
| `calculate_steps` | Run several rules, where later ones use earlier results |
| `explore_rule` | Goal seek, what-if tables and sensitivity |
| `verify_work` | Check a worked solution line by line |
| `prove` | Prove a statement or rebuild a missing figure |
| `check` | Check a journal, a statement of financial position or a total |
| `check_ledger` | Test a general ledger or journal file |
| `match_bank` | Reconcile a bank statement file with a ledger file |
| `read_document` | Read a PDF, Word, Excel, CSV or text file |

Every reply has a `status`, so an app never has to guess whether a number is safe to show:

| Status | Meaning |
|---|---|
| `ok` | The result can be used, with the assumptions listed |
| `needs_input` | A necessary fact is missing. The reply says which |
| `invalid_input` | A figure or file is not possible or not readable |
| `not_permitted` | The chosen framework forbids this method |
| `not_covered`, `not_in_force` | Outside the stored rules, or outside their dates |
| `no_solution` | The problem has no answer, for example no break-even point |
| `check_failed` | A check found a mistake |

## Coverage

The topic checklist was the 17-paper syllabus of a chartered accountancy body (ICAP), then extended with finance topics beyond it. Accounting follows IFRS and US GAAP. Tax and law are US federal only.

| Area | Includes |
|---|---|
| Financial reporting | Bookkeeping, statements, cash flows, complex and foreign groups, leases, revenue, deferred tax, financial instruments, hedge accounting, pensions, share-based payment, insurance contracts, earnings per share |
| US federal tax, 2024 to 2026 | Individual returns, small businesses, corporations, payroll, depreciation, cross-border income, planning, credits, penalties and interest |
| Indirect tax | VAT, sales tax nexus, state apportionment, excise duties |
| Costing and corporate finance | Variances, process costs, budgets, cost of capital, project appraisal, valuation, mergers, working capital, hedging |
| Markets and risk | Bonds, options, swaps, credit default swaps, mortgage pools, volatility models, portfolios, factor models, bank liquidity |
| Loans, property, funds and insurance | APR, refinancing, retirement, rental property, project debt, funding rounds, exit waterfalls, carried interest, claims reserves |
| Audit and assurance | Materiality, risk, sampling, misstatements, opinions, group audits, journal tests, forensic work |
| Sustainability | Greenhouse gases, climate scenarios, IFRS S1 and S2, SASB topics |
| US business and company law | Contracts, partnerships, directors, securities filings, competition, trusts, bankruptcy |
| Maths, economics, data and systems | Statistics, probability, economics, database design, availability, cyber risk |

Topics with no arithmetic are stored as notes that the AI uses to explain.

## How it works

```mermaid
flowchart LR
    A[Question or file] --> B[AI reads it and lists the facts]
    B --> C[find_rules]
    C --> D[(Rules graph: inputs, sources, dates, pitfalls)]
    D --> E[calculate]
    E --> F{Status}
    F -->|ok| G[Result, steps and sources]
    F -->|needs_input| B
    G --> H[verify_work]
    H --> I[Answer]
```

The AI never does the arithmetic. The engine never reads the story. Each rule says what it needs, when it applies and where it comes from, and its Python function refuses to guess. The rules use decimal arithmetic. The prover and the solution checker use exact fractions.

| Path | Holds |
|---|---|
| `redpencil/graph/` | Rules: inputs, sources, dates, links and pitfalls |
| `redpencil/rules/` | The calculations |
| `redpencil/tables/` | Tax rates and limits by year |
| `redpencil/server.py`, `engine.py` | The MCP server, search and calculation |
| `redpencil/proof.py`, `work.py`, `explore.py` | Proving, checking solutions, goal seek |
| `redpencil/tables.py`, `ledger.py`, `bank.py`, `report.py` | Reading messy files, testing ledgers, matching banks, writing the workbook |
| `skills/redpencil/` | The skill that teaches an AI to use the tools |
| `datasets/` | Problems with answers, search questions, and IRS tables to compare with |
| `trial/` | Compares an AI with and without the engine |
| `docs/images/make.py` | Draws the pictures on this page from live tool output |

## Testing

Clone the repository, then in its folder:

```bash
uv sync
uv run python datasets/fetch_external.py   # optional, once, about 9 MB
uv run ruff check
uv run pytest -n auto
```

There are about 3,900 tests: problems worked out by hand, the printed IRS tax tables, comparisons with SciPy, random inputs, and public exam questions and tax returns. The last two are downloaded by the first command and skipped without it. GitHub runs the linter and tests on every change, on Linux and Windows.

The downloaded data stays in `datasets/external/`, which git ignores. Don't publish it: FinanceReasoning states no licence, and the authors of TaxCalcBench ask that their data stays out of training sets.

### Does it help an AI?

We gave the same problems to a small model, Claude Haiku 5.5, with and without the engine:

| Problems | Runs | Alone | With the engine |
|---|---:|---:|---:|
| Everyday accounting | 40 | 37 | 40 |
| Advanced topics | 81 | 75 | 76 |
| New problems in the same style | 15 | 8 | 15 |
| Long cases joining several subjects | 18 | 12 | 16 |
| Recent tax and accounting rules | 21 | 16 | 21 |
| **Total right** | **175** | **148** | **168** |

Read this with care:

- We wrote the problems ourselves, and most were run two or three times.
- The everyday set was used to improve the engine first. Before that, both sides scored 18 of 20.
- With the engine, runs took about twice as long and cost about 2.6 times as much.
- The larger Claude Sonnet 5.6 got 39 of 40 either way. For a strong model, the gain is the proof, sources and file tools, not the score.

The problems, answers and raw results are in `trial/`.

## Limits

- **Not reviewed.** Every rule says `"reviewed_by_accountant": false` until an accountant has checked it.
- **Not covered:** US state returns of individuals, estate and gift tax, and tax and company law of other countries. The engine warns when a question looks outside its scope.
- **The AI can still misread the problem.** The engine checks the arithmetic and method it is given. It cannot know that a fact was copied wrongly.
- **`prove` is not Lean.** It handles `+ - * / **` and comparisons over real numbers. It has no induction, no "for all periods" and no functions such as logarithms, and `not_proved` can mean that it found no proof. It proves what follows from the facts, not that the facts are right.
- **Files.** `read_document`, `check_ledger` and `match_bank` can open any document or spreadsheet your user account can read, and the last two write a new workbook. They never overwrite a file. Connect the server only to AI apps you trust, because what a tool returns goes to that app's AI model.
- **`ask` is new.** It is tested against stand-ins for each provider's API, not yet against the real services. If a provider refuses a request, please open an issue.

## Contribute

Corrections from accountants are the most useful thing you can add. Open an issue with the rule's id, a source and an example.

To add a rule:

1. Write the function in `rules/`. Return `result` and `steps`, and raise `need`, `invalid` or `no_solution` rather than guessing.
2. Add its node to `graph/`, with a source and `"reviewed": false`. `keywords` are the professional terms, and `everyday` (optional) holds the words a layperson would use.
3. Add problems to `datasets/testset/`, with answers worked out by hand. The tests fail if a calculation has none.

Describe standards in your own words. Don't paste text from IFRS, FASB, SASB or exam papers.

## Licence

[Apache 2.0](https://github.com/logitsolutionsai/Redpencil/blob/main/LICENSE). You can use, change and sell it, if you keep the notices. It comes with no warranty.
