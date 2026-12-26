"""Starts the real MCP server as a client would, and reads problems from real files."""

import json
import sys

import anyio
from docx import Document
from mcp import Client, StdioServerParameters
from reportlab.pdfgen import canvas

from redpencil.documents import read_document


def test_server_over_stdio(tmp_path):
    pdf = tmp_path / "problem.pdf"
    page = canvas.Canvas(str(pdf))
    page.drawString(50, 800, "The cash book shows 14,500.")
    page.showPage()
    page.drawString(50, 800, "Unpresented cheques are 3,200.")
    page.save()

    async def run():
        params = StdioServerParameters(command=sys.executable, args=["-m", "redpencil.server"])
        async with Client(params) as client:
            call = lambda name, args: client.call_tool(name, args)  # noqa: E731
            tools = {t.name for t in (await client.list_tools()).tools}
            body = lambda r: r.structured_content or json.loads(r.content[0].text)  # noqa: E731
            doc = body(await call("read_document", {"path": str(pdf)}))
            found = body(await call("find_rules", {"query": "bank reconciliation unpresented cheques"}))
            rule = body(await call("get_rule", {"rule_id": found["matches"][0]["id"]}))
            answer = body(
                await call(
                    "calculate", {"rule_id": rule["id"], "inputs": {"cash_book_balance": 14500, "unpresented_cheques": [{"amount": 3200}]}}
                )
            )
            checked = body(await call("check", {"kind": "total", "data": {"parts": [1, 2], "stated_total": 3}}))
            return tools, client.instructions, doc, answer, checked

    tools, instructions, doc, answer, checked = anyio.run(run)
    assert tools == {
        "find_rules",
        "list_rules",
        "get_rule",
        "calculate",
        "calculate_steps",
        "check",
        "check_ledger",
        "explore_rule",
        "match_bank",
        "prove",
        "read_document",
        "verify_work",
    }
    assert "Never do the arithmetic yourself" in instructions
    assert [p["page"] for p in doc["pages"]] == [1, 2] and "3,200" in doc["pages"][1]["text"]
    assert answer["status"] == "ok" and answer["result"]["bank_statement_balance"] == 17700
    assert checked["status"] == "ok"


def test_word_tables_keep_their_place(tmp_path):
    doc = Document()
    doc.add_paragraph("Trial balance")
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text, table.cell(0, 1).text = "Cash", "10,000"
    doc.add_paragraph("Adjust for depreciation.")
    doc.save(str(tmp_path / "p.docx"))
    out = read_document(str(tmp_path / "p.docx"))
    assert out["pages"][0]["text"] == "Trial balance\nCash | 10,000\nAdjust for depreciation."


def test_unreadable_files_are_reported(tmp_path):
    blank = tmp_path / "scan.pdf"
    page = canvas.Canvas(str(blank))
    page.showPage()
    page.save()
    assert read_document(str(blank))["status"] == "unreadable"
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"not a pdf")
    assert read_document(str(broken))["status"] == "unreadable"
    assert read_document(str(tmp_path / "missing.pdf"))["status"] == "invalid_input"
    assert read_document(str(tmp_path / "x.exe"))["status"] == "invalid_input"


def test_long_and_old_text_files(tmp_path):
    long = tmp_path / "long.csv"
    long.write_text("1,2\n" * 60_000, encoding="utf-8")
    out = read_document(str(long))
    assert out["status"] == "truncated" and len(out["pages"][0]["text"]) == 100_000
    long.write_text("x" * 100_000, encoding="utf-8")
    assert read_document(str(long))["status"] == "ok"
    old = tmp_path / "old.csv"
    old.write_bytes("Café,10".encode("cp1252"))
    assert read_document(str(old))["pages"][0]["text"] == "Café,10"
