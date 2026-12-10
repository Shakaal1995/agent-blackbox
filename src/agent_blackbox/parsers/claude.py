from __future__ import annotations

from pathlib import Path

from ..model import Event, Session, Usage, parse_ts


def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for b in content:
            if isinstance(b, dict):
                if b.get("type") == "text":
                    parts.append(b.get("text", ""))
                elif b.get("type") == "image":
                    parts.append("[image]")
            elif isinstance(b, str):
                parts.append(b)
        return "\n".join(parts)
    return ""


def parse(path: Path) -> Session:
    from . import read_jsonl

    s = Session("claude-code", path, id=path.stem)
    seen_msg_ids: set[str] = set()
    for rec in read_jsonl(path):
        t = rec.get("type")
        ts = parse_ts(rec.get("timestamp"))
        s.cwd = s.cwd or rec.get("cwd", "")
        s.version = s.version or rec.get("version", "")
        s.id = rec.get("sessionId", s.id)
        if t == "summary":
            s.title = s.title or rec.get("summary", "")
            continue
        if t == "system":
            if rec.get("content"):
                s.events.append(Event("system", ts, str(rec.get("content"))[:2000]))
            continue
        msg = rec.get("message") or {}
        content = msg.get("content")
        if t == "user":
            if rec.get("isMeta"):
                continue
            blocks = content if isinstance(content, list) else [{"type": "text", "text": content or ""}]
            for b in blocks:
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "tool_result":
                    s.events.append(Event("tool_result", ts, _text_of(b.get("content")), call_id=b.get("tool_use_id", ""),
                                          is_error=bool(b.get("is_error"))))
                elif b.get("type") == "text" and b.get("text", "").strip():
                    s.events.append(Event("user", ts, b["text"]))
        elif t == "assistant":
            model = msg.get("model", "")
            # Claude Code writes one line per content block of the same API
            # message; usage is repeated on each, so count it once per id.
            mid = msg.get("id") or rec.get("requestId") or rec.get("uuid", "")
            u = msg.get("usage")
            if u and mid not in seen_msg_ids and model != "<synthetic>":
                seen_msg_ids.add(mid)
                s.add_usage(model, Usage(u.get("input_tokens", 0) or 0, u.get("output_tokens", 0) or 0,
                                         u.get("cache_read_input_tokens", 0) or 0, u.get("cache_creation_input_tokens", 0) or 0))
            for b in content if isinstance(content, list) else []:
                if not isinstance(b, dict):
                    continue
                bt = b.get("type")
                if bt == "text" and b.get("text", "").strip():
                    s.events.append(Event("assistant", ts, b["text"], model=model))
                elif bt == "thinking":
                    s.events.append(Event("thinking", ts, b.get("thinking", ""), model=model))
                elif bt == "tool_use":
                    s.events.append(Event("tool_call", ts, tool=b.get("name", ""), tool_input=b.get("input") or {},
                                          call_id=b.get("id", ""), model=model))
            if rec.get("isApiErrorMessage") or (rec.get("error") and not content):
                s.events.append(Event("error", ts, _text_of(content) or str(rec.get("error"))))
    if not s.title:
        first = next((e.text for e in s.events if e.kind == "user"), "")
        s.title = first.strip().splitlines()[0][:100] if first.strip() else ""
    return s
