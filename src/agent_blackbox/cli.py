"""blackbox: read what your coding agent actually did.

    blackbox ls [--agent claude-code|codex|gemini-cli] [-n 20]
    blackbox show [SESSION]            # latest if omitted; SESSION = path, id prefix or index from `ls`
    blackbox html [SESSION] [-o file]  # single-file timeline, secrets redacted
    blackbox json [SESSION]
    blackbox stats [--since 7d]        # totals across sessions
"""

from __future__ import annotations

import argparse
import sys
import tomllib
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import __version__
from .analyze import DEFAULT_PRICES, analyze, cost, merge_usage
from .parsers import detect, discover, load
from .render import _fmt_s, _n, summary, to_html, to_json


def _prices(path: str | None):
    if not path:
        return DEFAULT_PRICES
    data = tomllib.loads(Path(path).read_text())
    merged = dict(DEFAULT_PRICES)
    for k, v in data.items():
        v = list(v) + [0.0] * (4 - len(v))
        merged[k] = tuple(float(x) for x in v[:4])
    return merged


def _since(spec: str | None) -> datetime | None:
    if not spec:
        return None
    n, unit = int(spec[:-1]), spec[-1]
    return datetime.now(UTC) - {"h": timedelta(hours=n), "d": timedelta(days=n), "w": timedelta(weeks=n)}[unit]


def _resolve(ref: str | None, agent: str | None):
    if ref and Path(ref).exists():
        return load(Path(ref))
    found = [(a, p) for a, p in discover() if not agent or a == agent]
    if not found:
        raise SystemExit("no sessions found in ~/.claude/projects, ~/.codex/sessions or ~/.gemini/tmp (pass a file path)")
    if ref is None:
        return load(found[0][1], found[0][0])
    if ref.isdigit() and int(ref) < len(found):
        a, p = found[int(ref)]
        return load(p, a)
    for a, p in found:
        if p.stem.startswith(ref) or ref in p.stem:
            return load(p, a)
    raise SystemExit(f"no session matching {ref!r}")


def cmd_ls(a) -> int:
    found = [(ag, p) for ag, p in discover() if not a.agent or ag == a.agent][: a.n]
    if not found:
        print("no sessions found")
        return 0
    for i, (ag, p) in enumerate(found):
        try:
            s = load(p, ag)
        except Exception as e:  # one broken file shouldn't hide the rest
            print(f"{i:>3}  {ag:<11} {p.name}  (unreadable: {e})")
            continue
        when = s.started.astimezone().strftime("%m-%d %H:%M") if s.started else "     ?     "
        c, _ = cost(s.usage_by_model)
        print(f"{i:>3}  {ag:<11} {when}  {_fmt_s(s.duration_s):>8}  {_n(s.usage.total):>7} tok  ~${c:>6.2f}  {s.title[:60]}")
    return 0


def cmd_show(a) -> int:
    print(summary(analyze(_resolve(a.session, a.agent), _prices(a.prices))))
    return 0


def cmd_html(a) -> int:
    s = _resolve(a.session, a.agent)
    out = Path(a.o or f"blackbox-{s.agent}-{s.id[:8] or 'session'}.html")
    out.write_text(to_html(analyze(s, _prices(a.prices)), do_redact=not a.no_redact), encoding="utf-8")
    print(f"wrote {out} ({len(s.events)} events{', secrets redacted' if not a.no_redact else ''})")
    return 0


def cmd_json(a) -> int:
    print(to_json(analyze(_resolve(a.session, a.agent), _prices(a.prices)), do_redact=not a.no_redact))
    return 0


def cmd_stats(a) -> int:
    since = _since(a.since)
    sessions = []
    for ag, p in discover():
        if a.agent and ag != a.agent:
            continue
        try:
            s = load(p, ag)
        except Exception:
            continue
        if since and (not s.started or s.started < since):
            continue
        sessions.append(s)
    if not sessions:
        print("no sessions in range")
        return 0
    prices = _prices(a.prices)
    usage = merge_usage(sessions)
    total_cost, unknown = cost(usage, prices)
    tools: dict[str, int] = {}
    errors = 0
    for s in sessions:
        r = analyze(s, prices)
        errors += len(r.errors)
        for k, v in r.tools.items():
            tools[k] = tools.get(k, 0) + v.calls
    by_agent: dict[str, int] = {}
    for s in sessions:
        by_agent[s.agent] = by_agent.get(s.agent, 0) + 1
    print(f"{len(sessions)} sessions ({', '.join(f'{k} {v}' for k, v in by_agent.items())})"
          f"{' since ' + since.astimezone().strftime('%Y-%m-%d %H:%M') if since else ''}")
    print(f"time with an agent: {_fmt_s(sum(s.duration_s for s in sessions))}   errors: {errors}")
    print(f"estimated cost: ~${total_cost:.2f}" + (f"  (unpriced: {', '.join(unknown)})" if unknown else ""))
    print("\nby model:")
    for m, u in sorted(usage.items(), key=lambda kv: -kv[1].total):
        c, _ = cost({m: u}, prices)
        print(f"  {m[:34]:<34} in {_n(u.input):>7}  out {_n(u.output):>7}  cache {_n(u.cache_read + u.cache_write):>7}  ~${c:.2f}")
    print("\ntop tools:")
    for k, v in sorted(tools.items(), key=lambda kv: -kv[1])[:10]:
        print(f"  {k:<30} {v}")
    return 0


def _safe_console() -> None:
    """Windows consoles and CI pipes may not be UTF-8; never crash on a symbol."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure") and (stream.encoding or "").lower().replace("-", "") != "utf8":
            stream.reconfigure(errors="replace")


def main(argv: list[str] | None = None) -> int:
    _safe_console()
    p = argparse.ArgumentParser(prog="blackbox", description="Flight recorder for Claude Code, Codex and Gemini CLI sessions")
    p.add_argument("--version", action="version", version=f"agent-blackbox {__version__}")
    p.add_argument("--agent", choices=["claude-code", "codex", "gemini-cli"])
    p.add_argument("--prices", help="TOML of model-prefix = [in, out, cache_read, cache_write] USD per 1M tokens")
    sub = p.add_subparsers(dest="cmd", required=True)
    ls = sub.add_parser("ls", help="list sessions")
    ls.add_argument("-n", type=int, default=20)
    ls.set_defaults(fn=cmd_ls)
    for name, fn, helptext in (("show", cmd_show, "summary of one session"), ("html", cmd_html, "timeline as one HTML file"),
                               ("json", cmd_json, "session as JSON")):
        sp = sub.add_parser(name, help=helptext)
        sp.add_argument("session", nargs="?")
        if name != "show":
            sp.add_argument("--no-redact", action="store_true", help="keep secrets in the export")
        if name == "html":
            sp.add_argument("-o")
        sp.set_defaults(fn=fn)
    st = sub.add_parser("stats", help="totals across sessions")
    st.add_argument("--since", help="e.g. 24h, 7d, 4w")
    st.set_defaults(fn=cmd_stats)
    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())

__all__ = ["main", "detect"]
