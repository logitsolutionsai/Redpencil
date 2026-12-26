"""The ask command against a local stand-in for each provider's API. The real providers are not called."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from redpencil import ask

NPV = {"rule_id": "appraisal.npv", "inputs": {"rate_percent": 10, "cash_flows": [-1000, 300, 400, 500]}}
MODELS = {"openai": "responses", "gemini": "chat", "openrouter": "chat", "huggingface": "chat", "anthropic": "messages"}


def reply(kind, text=None, call=None):
    """One model turn in the provider's own format: a tool call or a text."""
    name, inputs = call or (None, None)
    if kind == "responses":
        item = (
            {"type": "function_call", "call_id": "c1", "name": name, "arguments": inputs if isinstance(inputs, str) else json.dumps(inputs)}
            if call
            else {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": text}]}
        )
        return {"status": "completed", "output": [{"type": "reasoning", "id": "r1", "encrypted_content": "secret"}, item]}
    if kind == "chat":
        function = {"name": name, "arguments": inputs if isinstance(inputs, str) else json.dumps(inputs)}
        calls = [{"id": "c1", "type": "function", "function": function, "extra_content": {"google": {"thought_signature": "secret"}}}]
        message = {"role": "assistant", "content": text} | ({"tool_calls": calls} if call else {})
        return {"choices": [{"finish_reason": "tool_calls" if call else "stop", "message": message}]}
    block = {"type": "tool_use", "id": "c1", "name": name, "input": inputs} if call else {"type": "text", "text": text}
    return {
        "id": "m1",
        "type": "message",
        "role": "assistant",
        "model": "claude",
        "content": [{"type": "thinking", "thinking": "", "signature": "secret"}, block],
        "stop_reason": "tool_use" if call else "end_turn",
        "stop_sequence": None,
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }


@pytest.fixture
def api(monkeypatch):
    """Answers with the queued replies and keeps the requests."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            http.seen.append((dict(self.headers), body))
            status, data = http.replies.pop(0)
            data = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_):
            pass

    http = HTTPServer(("127.0.0.1", 0), Handler)
    http.seen, http.replies = [], []
    threading.Thread(target=http.serve_forever, daemon=True).start()
    for name, p in ask.PROVIDERS.items():
        for key in p.keys:
            monkeypatch.delenv(key, raising=False)
        monkeypatch.setitem(ask.PROVIDERS, name, p._replace(url=f"http://127.0.0.1:{http.server_port}"))
    yield http
    http.shutdown()
    http.server_close()


@pytest.mark.parametrize("provider", ask.PROVIDERS)
def test_each_provider_uses_the_engine(provider, api, monkeypatch, capsys):
    kind = MODELS[provider]
    monkeypatch.setenv(ask.PROVIDERS[provider].keys[0], "test-key")
    api.replies = [(200, reply(kind, call=("calculate", NPV))), (200, reply(kind, text="NPV is −21.04"))]
    assert ask.main(["What is the NPV?"]) == 0
    out = capsys.readouterr()
    assert out.out.strip() == "NPV is −21.04"
    assert "calculate appraisal.npv" in out.err and "test-key" not in out.err
    (headers, first), (_, second) = api.seen
    headers = {k.lower(): v for k, v in headers.items()}
    assert "test-key" in (headers.get("authorization", "") + headers.get("x-api-key", ""))
    assert first["model"] == ask.PROVIDERS[provider].model and len(first["tools"]) == 12
    sent = json.dumps(second)
    assert "-21.04" in sent  # the engine's figure went back to the model
    assert "secret" in sent  # with the model's own turn unchanged


@pytest.mark.parametrize("provider", ["openai", "gemini"])
def test_bad_arguments_go_back_to_the_model(provider, api, monkeypatch, capsys):
    kind = MODELS[provider]
    monkeypatch.setenv(ask.PROVIDERS[provider].keys[0], "k")
    api.replies = [(200, reply(kind, call=("calculate", "{broken"))), (200, reply(kind, text="done"))]
    assert ask.main(["q"]) == 0
    assert "not a JSON object" in json.dumps(api.seen[1][1])


def test_only_named_files_are_opened(api, monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    given, private = tmp_path / "given.txt", tmp_path / "private.txt"
    given.write_text("Cash is 14,500.")
    private.write_text("hidden words")
    read = lambda p: (200, reply("responses", call=("read_document", {"path": str(p)})))
    api.replies = [read(given), read(private), (200, reply("responses", text="done"))]
    assert ask.main(["q", "--file", str(given)]) == 0
    sent = json.dumps(api.seen[2][1])
    assert "14,500" in sent and "hidden words" not in sent and "was not given with --file" in sent


@pytest.mark.parametrize("provider", ask.PROVIDERS)
def test_refused_key(provider, api, monkeypatch, capsys):
    monkeypatch.setenv(ask.PROVIDERS[provider].keys[0], "k")
    api.replies = [(401, {"error": {"type": "authentication_error", "message": "invalid key"}})]
    assert ask.main(["q"]) == 1
    err = capsys.readouterr().err
    assert "401" in err and "invalid key" in err


def test_retry_then_answer(api, monkeypatch, capsys):
    monkeypatch.setenv("HF_TOKEN", "k")
    monkeypatch.setattr(ask.anyio, "sleep", lambda _: ask.anyio.lowlevel.checkpoint())
    api.replies = [(503, {}), (200, reply("chat", text="done"))]
    assert ask.main(["q"]) == 0


def test_cut_off_answer_is_an_error(api, monkeypatch, capsys):
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    api.replies = [(200, {"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}, "output": []})]
    assert ask.main(["q"]) == 1
    assert "max_output_tokens" in capsys.readouterr().err


def test_never_ending_calls_stop(api, monkeypatch, capsys):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setattr(ask, "MAX_ROUNDS", 3)
    api.replies = [(200, reply("chat", call=("list_rules", {}))) for _ in range(5)]
    assert ask.main(["q"]) == 1
    assert len(api.seen) == 3


def test_choice_of_provider(api, monkeypatch, capsys):
    assert ask.main(["q"]) == 1
    assert "OPENAI_API_KEY" in capsys.readouterr().err
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.setenv("HF_TOKEN", "k")
    assert ask.main(["q"]) == 1
    assert "--provider" in capsys.readouterr().err
    assert ask.main(["q", "--file", "no-such-file.pdf"]) == 1
    assert "File not found" in capsys.readouterr().err
