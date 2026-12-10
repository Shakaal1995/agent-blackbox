from __future__ import annotations

import json
from pathlib import Path

from ..model import Event, Session, Usage, parse_ts


def _parts_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        content = [content]
    out = []
    for p in content or []:
        if isinstance(p, str):
            out.append(p)
        elif isinstance(p, dict):
            if "text" in p:
                out.append(p["text"])
            elif "functionResponse" in p:
                resp = (p["functionResponse"] or {}).get("response", {})
                out.append(resp.get("output") if isinstance(resp.get("output"), str) else json.dumps(resp)[:4000])
    return "\n".join(x for x in out if x)


def _replay(records: list[dict]) -> tuple[dict, list[dict]]:
    """Apply the append-only log: messages, $patch, $set and $rewindTo."""
    meta: dict = {}
    order: list[str] = []
    msgs: dict[str, dict] = {}
    for r in records:
        if "$rewindTo" in r:
            target = r["$rewindTo"]
            if target in order:
                cut = order.index(target)
                for mid in order[cut:]:
                    msgs.pop(mid, None)
                order = order[:cut]
            continue
        if "$set" in r:
            st = dict(r["$set"] or {})
            legacy = st.pop("messages", None)
            meta.update(st)
            if legacy:
                order = [m.get("id", str(i)) for i, m in enumerate(legacy)]
                msgs = {m.get("id", str(i)): dict(m) for i, m in enumerate(legacy)}
            continue
        if "$patch" in r:
            pt = r["$patch"] or {}
            updates = list(pt.get("updates") or [])
            if pt.get("id"):
                updates.append({k: pt[k] for k in ("id", "content", "toolCalls") if k in pt})
            for up in updates:
                m = msgs.get(up.get("id"))
                if not m:
                    continue
                if "content" in up:
                    m["content"] = up["content"]
                for tcp in up.get("toolCalls") or []:
                    for tc in m.setdefault("toolCalls", []):
                        if tc.get("id") == tcp.get("id"):
                            tc.update({k: v for k, v in tcp.items() if k != "id"})
            for rid in pt.get("removeIds") or []:
                msgs.pop(rid, None)
                if rid in order:
                    order.remove(rid)
            if pt.get("orderIds"):
                order = [i for i in pt["orderIds"] if i in msgs] + [i for i in order if i not in pt["orderIds"]]
            continue
        if "type" in r and "id" in r:
            if r["id"] not in msgs:
                order.append(r["id"])
            msgs[r["id"]] = dict(r)
            continue
        if "sessionId" in r or "projectHash" in r:
            meta.update(r)
    return meta, [msgs[i] for i in order if i in msgs]


def parse(path: Path) -> Session:
    from . import read_jsonl

    if path.suffix == ".json":
        d = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        meta, messages = {k: v for k, v in d.items() if k != "messages"}, d.get("messages", [])
    else:
        meta, messages = _replay(read_jsonl(path))
    s = Session("gemini-cli", path, id=str(meta.get("sessionId", path.stem)), title=meta.get("summary", "") or "")
    for m in messages:
        ts = parse_ts(m.get("timestamp"))
        t = m.get("type")
        text = _parts_text(m.get("displayContent") or m.get("content"))
        if t == "user":
            if text.strip():
                s.events.append(Event("user", ts, text))
        elif t == "gemini":
            model = m.get("model", "")
            for th in m.get("thoughts") or []:
                desc = (th.get("subject", "") + ": " + th.get("description", "")).strip(": ")
                if desc:
                    s.events.append(Event("thinking", parse_ts(th.get("timestamp")) or ts, desc, model=model))
            if text.strip():
                s.events.append(Event("assistant", ts, text, model=model))
            for tc in m.get("toolCalls") or []:
                tts = parse_ts(tc.get("timestamp")) or ts
                s.events.append(Event("tool_call", tts, tool=tc.get("name", ""), tool_input=tc.get("args") or {},
                                      call_id=tc.get("id", ""), model=model))
                if "result" in tc or tc.get("status") in ("error", "cancelled", "success"):
                    s.events.append(Event("tool_result", tts, _parts_text(tc.get("result")) or str(tc.get("resultDisplay") or ""),
                                          call_id=tc.get("id", ""), is_error=tc.get("status") in ("error", "cancelled")))
            tok = m.get("tokens")
            if tok:
                cached = tok.get("cached", 0) or 0
                thoughts = tok.get("thoughts", 0) or 0
                # candidatesTokenCount excludes thinking, but thinking is billed as
                # output, so fold it in (and keep it visible as `reasoning`)
                s.add_usage(model, Usage(max(0, (tok.get("input", 0) or 0) - cached), (tok.get("output", 0) or 0) + thoughts,
                                         cached, 0, thoughts))
        elif t in ("error", "warning"):
            s.events.append(Event("error" if t == "error" else "system", ts, text))
        elif t == "info" and text.strip():
            s.events.append(Event("system", ts, text))
    if not s.title:
        first = next((e.text for e in s.events if e.kind == "user"), "")
        s.title = first.strip().splitlines()[0][:100] if first.strip() else ""
    return s
