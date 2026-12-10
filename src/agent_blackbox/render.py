"""Terminal summary, single-file HTML timeline, JSON export."""

from __future__ import annotations

import html
import json
import os
import sys
from datetime import datetime

from .analyze import Report
from .redact import redact, redact_obj


def _fmt_s(s: float) -> str:
    s = int(s)
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m {s % 60:02d}s"
    return f"{s // 3600}h {(s % 3600) // 60:02d}m"


def _n(x: int) -> str:
    return f"{x / 1e6:.2f}M" if x >= 1e6 else f"{x / 1e3:.1f}k" if x >= 1e4 else str(x)


def summary(r: Report) -> str:
    s = r.session
    color = sys.stdout.isatty() and not os.environ.get("NO_COLOR")

    def b(x: str) -> str:
        return f"\033[1m{x}\033[0m" if color else x

    u = s.usage
    when = s.started.astimezone().strftime("%Y-%m-%d %H:%M") if s.started else "?"
    lines = [
        b(f"{s.agent} · {when} · {_fmt_s(s.duration_s)}") + (f"  {s.title}" if s.title else ""),
        f"  {s.path}",
        f"  cwd {s.cwd}" if s.cwd else None,
        "",
        f"  turns {r.turns}   tool calls {sum(t.calls for t in r.tools.values())}   errors {len(r.errors)}   "
        f"longest pause {_fmt_s(r.longest_gap_s)}",
        f"  tokens  in {_n(u.input)}  out {_n(u.output)}  cache read {_n(u.cache_read)}  cache write {_n(u.cache_write)}"
        + (f"  reasoning {_n(u.reasoning)}" if u.reasoning else ""),
        f"  cost    ~${r.cost_usd:.2f}" + (f"  (no price for {', '.join(r.unpriced_models)})" if r.unpriced_models else "")
        + (f"   models {', '.join(s.models)}" if s.models else ""),
    ]
    if r.tools:
        lines += ["", b("  tools"), f"    {'tool':<24}{'calls':>7}{'errors':>8}{'avg time':>10}"]
        for name, t in sorted(r.tools.items(), key=lambda kv: -kv[1].calls)[:15]:
            lines.append(f"    {name[:23]:<24}{t.calls:>7}{t.errors:>8}{(f'{t.avg_s:.1f}s' if t.timed else '-'):>10}")
    if r.files_written:
        lines += ["", b(f"  files changed ({len(r.files_written)})")]
        lines += [f"    {n:>3}×  {f}" for f, n in r.files_written.most_common(12)]
    if r.commands:
        failed = [c for c, bad in r.commands if bad]
        lines += ["", b(f"  shell commands ({len(r.commands)}, {len(failed)} failed)")]
        lines += [f"    ✗ {c[:110]}" for c in failed[:8]]
    if r.repeated_calls:
        lines += ["", b("  repeated identical calls (possible loops)")]
        lines += [f"    {n}×  {sig}" for sig, n in r.repeated_calls[:5]]
    if r.unanswered_calls:
        lines.append(f"\n  {r.unanswered_calls} tool call(s) never got a result (interrupted?)")
    return "\n".join(x for x in lines if x is not None)


def to_json(r: Report, do_redact: bool = True) -> str:
    s = r.session
    events = [{
        "kind": e.kind, "ts": e.ts.isoformat() if e.ts else None, "text": e.text, "tool": e.tool,
        "input": e.tool_input, "call_id": e.call_id, "error": e.is_error, "model": e.model,
    } for e in s.events]
    data = {
        "agent": s.agent, "id": s.id, "path": str(s.path), "cwd": s.cwd, "title": s.title,
        "started": s.started.isoformat() if s.started else None, "duration_s": s.duration_s,
        "usage": {m: u.__dict__ for m, u in s.usage_by_model.items()}, "cost_usd": round(r.cost_usd, 4),
        "tools": {k: v.__dict__ for k, v in r.tools.items()},
        "files_written": dict(r.files_written), "commands": [{"command": c, "failed": f} for c, f in r.commands],
        "events": events,
    }
    return json.dumps(redact_obj(data) if do_redact else data, indent=2, default=str)


_CSS = """
:root{--bg:#fbfaf8;--fg:#1d1d1b;--mut:#6b6a66;--line:#e6e3dd;--user:#2952cc;--asst:#1d1d1b;--tool:#7a5a00;--ok:#2e7d32;--err:#c62828;--think:#7b6fa8}
@media(prefers-color-scheme:dark){:root{--bg:#17171a;--fg:#e9e7e2;--mut:#9a978f;--line:#2c2c31;--user:#8fb0ff;--asst:#e9e7e2;--tool:#e0b44c;--ok:#7bc47f;--err:#ff7b72;--think:#b3a8e0}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.5 ui-sans-serif,system-ui,-apple-system,Segoe UI,sans-serif}
header{padding:20px 28px;border-bottom:1px solid var(--line);position:sticky;top:0;background:var(--bg);z-index:2}
h1{font-size:17px;margin:0 0 4px}.meta{color:var(--mut);font-size:12.5px}
.stats{display:flex;gap:22px;flex-wrap:wrap;margin-top:10px;font-size:13px}.stats b{font-variant-numeric:tabular-nums}
.bar{display:flex;gap:8px;margin-top:12px;flex-wrap:wrap}.bar #q{flex:1;min-width:200px;padding:6px 10px;border:1px solid var(--line);border-radius:6px;background:transparent;color:var(--fg)}
.bar label{font-size:12.5px;color:var(--mut);display:flex;gap:4px;align-items:center}
main{max-width:980px;margin:0 auto;padding:16px 28px 80px}
.ev{display:grid;grid-template-columns:74px 92px 1fr;gap:10px;padding:7px 0;border-bottom:1px solid var(--line)}
.t{color:var(--mut);font-size:12px;font-variant-numeric:tabular-nums}.k{font-size:12px;font-weight:600}
.user .k{color:var(--user)}.assistant .k{color:var(--asst)}.tool_call .k{color:var(--tool)}.tool_result .k{color:var(--ok)}
.thinking .k,.thinking .b{color:var(--think)}.err .k,.error .k{color:var(--err)}.system .k{color:var(--mut)}
.b{white-space:pre-wrap;word-break:break-word;overflow-wrap:anywhere}
.b.code{font:12.5px/1.45 ui-monospace,SFMono-Regular,Menlo,monospace}
details summary{cursor:pointer;color:var(--mut);font-size:12.5px}
.hide{display:none}
"""

_JS = """
const q=document.getElementById('q');const boxes=[...document.querySelectorAll('[data-kind]')];
function apply(){const s=q.value.toLowerCase();const on=new Set(boxes.filter(b=>b.checked).map(b=>b.dataset.kind));
document.querySelectorAll('.ev').forEach(e=>{const ok=on.has(e.dataset.k)&&(!s||e.textContent.toLowerCase().includes(s));e.classList.toggle('hide',!ok)})}
q.addEventListener('input',apply);boxes.forEach(b=>b.addEventListener('change',apply));
"""


def to_html(r: Report, do_redact: bool = True) -> str:
    s = r.session
    red = redact if do_redact else (lambda x: x)
    esc = lambda x: html.escape(red(x or ""))  # noqa: E731
    t0 = s.started
    u = s.usage

    def rel(ts: datetime | None) -> str:
        if not ts or not t0:
            return ""
        d = (ts - t0).total_seconds()
        return f"+{int(d // 60)}:{int(d % 60):02d}"

    rows = []
    for e in s.events:
        label = {"tool_call": e.tool or "tool", "tool_result": "result", "assistant": "assistant", "user": "you"}.get(e.kind, e.kind)
        cls = e.kind + (" err" if e.is_error else "")
        if e.kind == "tool_call":
            body = json.dumps(redact_obj(e.tool_input) if do_redact else e.tool_input, indent=2, ensure_ascii=False)
            content = f'<div class="b code">{html.escape(body[:6000])}</div>'
        elif e.kind == "tool_result":
            text = e.text or ""
            inner = f'<div class="b code">{esc(text[:20000])}</div>'
            content = inner if len(text) < 600 else f"<details><summary>{len(text):,} chars{' · error' if e.is_error else ''}</summary>{inner}</details>"
        else:
            content = f'<div class="b">{esc(e.text[:20000])}</div>'
        rows.append(f'<div class="ev {cls}" data-k="{e.kind}"><div class="t">{rel(e.ts)}</div><div class="k">{html.escape(label)}</div>{content}</div>')

    kinds = ["user", "assistant", "thinking", "tool_call", "tool_result", "error", "system"]
    checks = "".join(f'<label><input type="checkbox" data-kind="{k}" checked>{k.replace("_", " ")}</label>' for k in kinds)
    title = esc(s.title) or "session"
    stats = (f"<span>duration <b>{_fmt_s(s.duration_s)}</b></span><span>turns <b>{r.turns}</b></span>"
             f"<span>tool calls <b>{sum(t.calls for t in r.tools.values())}</b></span><span>errors <b>{len(r.errors)}</b></span>"
             f"<span>tokens in/out <b>{_n(u.input + u.cache_read + u.cache_write)}/{_n(u.output)}</b></span>"
             f"<span>cost <b>~${r.cost_usd:.2f}</b></span><span>files changed <b>{len(r.files_written)}</b></span>")
    when = s.started.astimezone().strftime("%Y-%m-%d %H:%M") if s.started else ""
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} · agent-blackbox</title><style>{_CSS}</style></head><body>
<header><h1>{title}</h1><div class="meta">{html.escape(s.agent)} · {when} · {html.escape(', '.join(s.models))} · {esc(s.cwd)}</div>
<div class="stats">{stats}</div><div class="bar"><input id="q" placeholder="filter events…">{checks}</div></header>
<main>{''.join(rows)}</main><script>{_JS}</script></body></html>"""
