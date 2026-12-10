from __future__ import annotations

import json
from pathlib import Path

from ..model import Event, Session, Usage, parse_ts


def _content_text(content) -> str:
    if isinstance(content, str):
        return content
    out = []
    for c in content or []:
        if isinstance(c, dict) and c.get("type") in ("input_text", "output_text", "text"):
            out.append(c.get("text", ""))
    return "\n".join(out)


def _usage(u: dict) -> Usage:
    cached = u.get("cached_input_tokens", 0) or 0
    # Codex reports input_tokens including cached ones; split them out
    return Usage(max(0, (u.get("input_tokens", 0) or 0) - cached), u.get("output_tokens", 0) or 0, cached,
                 u.get("cache_write_input_tokens", 0) or 0, u.get("reasoning_output_tokens", 0) or 0)


def parse(path: Path) -> Session:
    from . import read_jsonl

    s = Session("codex", path, id=path.stem.replace("rollout-", ""))
    model = ""
    totals: dict | None = None
    per_response: list[tuple[str, dict]] = []
    for rec in read_jsonl(path):
        t = rec.get("type")
        p = rec.get("payload") or {}
        ts = parse_ts(rec.get("timestamp"))
        if t == "session_meta":
            meta = p.get("meta", p)
            s.id = str(meta.get("id") or meta.get("session_id") or s.id)
            s.cwd = meta.get("cwd", s.cwd)
            s.version = meta.get("cli_version", s.version)
        elif t == "turn_context":
            model = p.get("model", model)
            s.cwd = s.cwd or p.get("cwd", "")
        elif t == "response_item":
            pt = p.get("type")
            if pt == "message":
                text = _content_text(p.get("content"))
                role = p.get("role")
                if not text.strip() or role in ("developer", "system"):
                    continue
                if role == "user" and text.lstrip().startswith(("<environment_context>", "<user_instructions>", "# AGENTS.md")):
                    continue  # context the CLI injects, not something the user typed
                s.events.append(Event("user" if role == "user" else "assistant", ts, text, model=model if role != "user" else ""))
            elif pt in ("function_call", "custom_tool_call"):
                raw = p.get("arguments") if pt == "function_call" else p.get("input")
                try:
                    args = json.loads(raw) if isinstance(raw, str) and raw.strip().startswith("{") else {"input": raw}
                except ValueError:
                    args = {"input": raw}
                s.events.append(Event("tool_call", ts, tool=p.get("name", ""), tool_input=args, call_id=p.get("call_id", ""), model=model))
            elif pt == "local_shell_call":
                action = p.get("action") or {}
                s.events.append(Event("tool_call", ts, tool="shell", tool_input={"command": action.get("command")},
                                      call_id=p.get("call_id", ""), model=model))
            elif pt in ("function_call_output", "custom_tool_call_output", "mcp_tool_call_output"):
                out = p.get("output")
                if isinstance(out, dict):
                    text = out.get("content") if isinstance(out.get("content"), str) else json.dumps(out)[:4000]
                    is_err = out.get("success") is False
                else:
                    text, is_err = str(out or ""), False
                if isinstance(text, str) and text.startswith("{") and '"exit_code"' in text:
                    try:
                        d = json.loads(text)
                        is_err = is_err or (d.get("metadata", {}).get("exit_code", 0) not in (0, None))
                        text = d.get("output", text)
                    except ValueError:
                        pass
                s.events.append(Event("tool_result", ts, str(text), call_id=p.get("call_id", ""), is_error=is_err))
            elif pt == "reasoning":
                summ = " ".join(x.get("text", "") for x in p.get("summary") or [] if isinstance(x, dict))
                if summ.strip():
                    s.events.append(Event("thinking", ts, summ, model=model))
        elif t == "event_msg":
            if p.get("type") == "token_count" and p.get("info"):
                totals = (p["info"] or {}).get("total_token_usage") or totals
            elif p.get("type") == "error":
                s.events.append(Event("error", ts, p.get("message", "")))
        elif t == "token_usage_record":
            per_response.append((p.get("model") or model, p.get("usage") or {}))
    if per_response:
        for m, u in per_response:
            s.add_usage(m, _usage(u))
    elif totals:
        s.add_usage(model, _usage(totals))
    first = next((e.text for e in s.events if e.kind == "user"), "")
    s.title = first.strip().splitlines()[0][:100] if first.strip() else ""
    return s
