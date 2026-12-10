import json
import shutil
from pathlib import Path

import pytest

from agent_blackbox.analyze import analyze, cost, price_for
from agent_blackbox.cli import main
from agent_blackbox.model import Usage
from agent_blackbox.parsers import detect, discover, load
from agent_blackbox.redact import redact
from agent_blackbox.render import to_html, to_json

FX = Path(__file__).parent / "fixtures"
CLAUDE, CODEX, GEMINI = FX / "claude_session.jsonl", FX / "codex_rollout.jsonl", FX / "gemini_session.jsonl"


def test_detect():
    assert detect(CLAUDE) == "claude-code"
    assert detect(CODEX) == "codex"
    assert detect(GEMINI) == "gemini-cli"


def test_detect_unknown(tmp_path):
    p = tmp_path / "x.jsonl"
    p.write_text('{"hello": 1}\n')
    assert detect(p) is None
    with pytest.raises(ValueError):
        load(p)


# ------------------------------------------------------------------ claude

def test_claude_events_and_usage_dedup():
    s = load(CLAUDE)
    kinds = [e.kind for e in s.events]
    assert kinds[:3] == ["user", "thinking", "tool_call"]
    assert s.title == "Fix failing checkout test"
    assert s.cwd == "/work/shop-api" and s.version == "2.1.0"
    # msg_1 is split over two lines with the same usage; counted once
    u = s.usage_by_model["claude-sonnet-4-5-20250929"]
    assert (u.input, u.output, u.cache_read, u.cache_write) == (1850, 280, 55100, 2500)
    assert s.duration_s == 52


def test_claude_analysis():
    r = analyze(load(CLAUDE))
    assert r.tools["Bash"].calls == 2 and r.tools["Bash"].errors == 1
    assert r.tools["Bash"].avg_s == pytest.approx(12.5)
    assert dict(r.files_written) == {"/work/shop-api/src/checkout.ts": 1}
    assert "/work/shop-api/src/checkout.ts" in r.files_read
    assert r.commands[0] == ("npm test -- checkout", True)
    assert r.turns == 1 and r.unanswered_calls == 0


# ------------------------------------------------------------------ codex

def test_codex_parsing():
    s = load(CODEX)
    assert s.id.startswith("0199aa00") and s.cwd == "/work/cli-tool" and s.version == "0.60.0"
    users = [e for e in s.events if e.kind == "user"]
    assert len(users) == 1 and "--json" in users[0].text  # injected environment_context skipped
    calls = [e for e in s.events if e.kind == "tool_call"]
    assert calls[0].tool_input == {"command": ["bash", "-lc", 'rg -n "fn list" src']}
    results = {e.call_id: e for e in s.events if e.kind == "tool_result"}
    assert results["call_1"].text.startswith("src/main.rs:42") and not results["call_1"].is_error
    assert results["call_3"].is_error  # exit_code 101
    u = s.usage_by_model["gpt-5-codex"]
    assert (u.input, u.cache_read, u.output, u.reasoning) == (12000, 40000, 1800, 600)


def test_codex_analysis_patch_files_and_commands():
    r = analyze(load(CODEX))
    assert dict(r.files_written) == {"src/main.rs": 1}
    assert r.commands == [('rg -n "fn list" src', False), ("cargo test", True)]


def test_codex_per_response_usage_records(tmp_path):
    p = tmp_path / "rollout-x.jsonl"
    lines = [
        {"timestamp": "2026-01-01T00:00:00Z", "type": "session_meta", "payload": {"id": "s1", "cwd": "/w"}},
        {"timestamp": "2026-01-01T00:00:01Z", "type": "token_usage_record", "payload": {"model": "gpt-5", "usage": {
            "input_tokens": 100, "cached_input_tokens": 40, "output_tokens": 10, "reasoning_output_tokens": 2}}},
        {"timestamp": "2026-01-01T00:00:02Z", "type": "token_usage_record", "payload": {"model": "gpt-5-mini", "usage": {
            "input_tokens": 50, "cached_input_tokens": 0, "output_tokens": 5}}},
        {"timestamp": "2026-01-01T00:00:03Z", "type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": {
            "input_tokens": 999999, "output_tokens": 9}}}},
    ]
    p.write_text("\n".join(json.dumps(x) for x in lines))
    s = load(p)
    assert s.usage_by_model["gpt-5"].input == 60 and s.usage_by_model["gpt-5"].cache_read == 40
    assert s.usage_by_model["gpt-5-mini"].output == 5
    assert "unknown" not in s.usage_by_model  # per-response records win over the running total


# ------------------------------------------------------------------ gemini

def test_gemini_replay_patch_rewind_set():
    s = load(GEMINI)
    assert s.title == "Slow build investigation"
    texts = [e.text for e in s.events if e.kind == "assistant"]
    assert "draft that gets rewound" not in texts
    res = [e for e in s.events if e.kind == "tool_result"]
    assert res[0].text.startswith("module.exports")  # filled in by $patch
    assert res[1].is_error
    u = s.usage_by_model["gemini-2.5-pro"]
    assert (u.input, u.cache_read, u.output, u.reasoning) == (8000, 9000, 620, 120)
    assert any(e.kind == "thinking" and "webpack" in e.text for e in s.events)


def test_gemini_patch_remove_and_order(tmp_path):
    p = tmp_path / "session-x.jsonl"
    recs = [
        {"sessionId": "s", "projectHash": "h"},
        {"id": "a", "type": "user", "content": "one", "timestamp": "2026-01-01T00:00:01Z"},
        {"id": "b", "type": "user", "content": "two", "timestamp": "2026-01-01T00:00:02Z"},
        {"id": "c", "type": "user", "content": "three", "timestamp": "2026-01-01T00:00:03Z"},
        {"$patch": {"removeIds": ["b"], "orderIds": ["c", "a"]}},
        {"$patch": {"updates": [{"id": "a", "content": [{"text": "one (edited)"}]}]}},
    ]
    p.write_text("\n".join(json.dumps(r) for r in recs))
    assert [e.text for e in load(p).events] == ["three", "one (edited)"]


def test_gemini_legacy_json(tmp_path):
    p = tmp_path / "session-old.json"
    p.write_text(json.dumps({"sessionId": "old", "projectHash": "h", "startTime": "x", "messages": [
        {"id": "1", "type": "user", "content": "hi", "timestamp": "2026-01-01T00:00:00Z"},
        {"id": "2", "type": "gemini", "content": "hello", "model": "gemini-2.5-flash", "timestamp": "2026-01-01T00:00:01Z",
         "tokens": {"input": 10, "output": 2, "cached": 0, "total": 12}}]}))
    s = load(p)
    assert s.agent == "gemini-cli" and [e.kind for e in s.events] == ["user", "assistant"]


# ------------------------------------------------------------------ robustness

def test_truncated_and_unknown_lines_are_skipped(tmp_path):
    p = tmp_path / "c.jsonl"
    text = CLAUDE.read_text() + '{"type":"brand_new_record_type","sessionId":"x"}\n{"type": "assistant", "mess'
    p.write_text(text)
    assert len(load(p, "claude-code").events) == len(load(CLAUDE).events)


def test_empty_file(tmp_path):
    p = tmp_path / "e.jsonl"
    p.write_text("")
    s = load(p, "codex")
    assert s.events == [] and analyze(s).cost_usd == 0


# ------------------------------------------------------------------ cost / redaction / render

def test_prices_longest_prefix_wins():
    assert price_for("claude-opus-4-5-20251101", {"claude-opus-4": (15, 75, 1.5, 18.75), "claude-opus-4-5": (5, 25, 0.5, 6.25)})[0] == 5
    total, unknown = cost({"mystery-model": Usage(100, 100)})
    assert total == 0 and unknown == ["mystery-model"]


def test_cost_math():
    c, _ = cost({"m": Usage(1_000_000, 1_000_000, 1_000_000, 1_000_000)}, {"m": (1.0, 2.0, 0.1, 1.25)})
    assert c == pytest.approx(4.35)


@pytest.mark.parametrize("secret", [
    "sk-ant-api03-" + "x" * 40, "ghp_" + "a" * 36, "AKIA" + "B" * 16, "xoxb-1234567890-abcdef",
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.c2lnbmF0dXJlLXZhbHVl",
])
def test_redact(secret):
    assert secret not in redact(f"key: {secret} end")


def test_redact_keeps_structure():
    assert redact("postgres://app:s3cretpass@db:5432/x") == "postgres://app:[REDACTED]@db:5432/x"
    assert redact('password="hunter2hunter2"') == 'password="[REDACTED]"'
    assert redact("nothing secret here") == "nothing secret here"


def test_html_and_json_redact_by_default():
    r = analyze(load(CLAUDE))
    assert "sk-ant-api03" not in to_html(r) and "sk-ant-api03" not in to_json(r)
    assert "sk-ant-api03" in to_html(r, do_redact=False)
    html = to_html(r)
    assert html.startswith("<!doctype html>") and 'data-k="tool_call"' in html and "<script>" in html


# ------------------------------------------------------------------ discovery + cli

@pytest.fixture
def fake_home(tmp_path, monkeypatch):
    (tmp_path / ".claude/projects/-work-shop").mkdir(parents=True)
    shutil.copy(CLAUDE, tmp_path / ".claude/projects/-work-shop/5f2c1e0a.jsonl")
    (tmp_path / ".codex/sessions/2026/11/03").mkdir(parents=True)
    shutil.copy(CODEX, tmp_path / ".codex/sessions/2026/11/03/rollout-2026-11-03T09-00-00-0199aa00.jsonl")
    (tmp_path / ".gemini/tmp/abc123/chats").mkdir(parents=True)
    shutil.copy(GEMINI, tmp_path / ".gemini/tmp/abc123/chats/session-2026-11-04.jsonl")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    return tmp_path


def test_discover_finds_all_three(fake_home):
    assert sorted(a for a, _ in discover()) == ["claude-code", "codex", "gemini-cli"]


def test_cli(fake_home, capsys, tmp_path):
    assert main(["ls"]) == 0
    out = capsys.readouterr().out
    assert "claude-code" in out and "codex" in out and "gemini-cli" in out
    assert main(["--agent", "codex", "show"]) == 0
    assert "cargo test" in capsys.readouterr().out
    out_file = tmp_path / "t.html"
    assert main(["html", "5f2c", "-o", str(out_file)]) == 0
    assert "Fix failing checkout test" in out_file.read_text()
    capsys.readouterr()
    assert main(["json", str(GEMINI)]) == 0
    assert json.loads(capsys.readouterr().out)["agent"] == "gemini-cli"
    assert main(["stats"]) == 0
    out = capsys.readouterr().out
    assert "3 sessions" in out and "gpt-5-codex" in out


def test_custom_prices(fake_home, tmp_path, capsys):
    pf = tmp_path / "prices.toml"
    pf.write_text('"claude-sonnet-4-5" = [100.0, 100.0]\n')
    main(["--prices", str(pf), "--agent", "claude-code", "show"])
    out = capsys.readouterr().out
    assert "~$0.21" in out  # (1850 + 280) * 100 / 1e6, cache priced at 0
