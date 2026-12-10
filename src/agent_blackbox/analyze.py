"""Numbers about a session: tools, files, commands, errors, cost."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from .model import Event, Session, Usage

# USD per million tokens: (input, output, cache read, cache write).
# List prices as published by each vendor; they change, so check them and
# override with `--prices prices.toml`. Matching is by prefix of the model id.
DEFAULT_PRICES: dict[str, tuple[float, float, float, float]] = {
    "claude-opus-4-5": (5.0, 25.0, 0.50, 6.25),
    "claude-opus-4": (15.0, 75.0, 1.50, 18.75),
    "claude-sonnet-4": (3.0, 15.0, 0.30, 3.75),
    "claude-haiku-4": (1.0, 5.0, 0.10, 1.25),
    "claude-3-5-haiku": (0.8, 4.0, 0.08, 1.0),
    "gpt-5-mini": (0.25, 2.0, 0.025, 0.0),
    "gpt-5": (1.25, 10.0, 0.125, 0.0),
    "gpt-4.1-mini": (0.4, 1.6, 0.1, 0.0),
    "gpt-4.1": (2.0, 8.0, 0.5, 0.0),
    "gemini-2.5-pro": (1.25, 10.0, 0.31, 0.0),
    "gemini-2.5-flash": (0.30, 2.50, 0.075, 0.0),
}


def price_for(model: str, prices: dict[str, tuple[float, float, float, float]]) -> tuple[float, float, float, float] | None:
    best = None
    for prefix, p in prices.items():
        if model.startswith(prefix) and (best is None or len(prefix) > len(best[0])):
            best = (prefix, p)
    return best[1] if best else None


def cost(usage_by_model: dict[str, Usage], prices=None) -> tuple[float, list[str]]:
    prices = prices or DEFAULT_PRICES
    total, unknown = 0.0, []
    for model, u in usage_by_model.items():
        p = price_for(model, prices)
        if not p:
            if u.total:
                unknown.append(model)
            continue
        # reasoning tokens are billed as output and are already included in output counts
        total += (u.input * p[0] + u.output * p[1] + u.cache_read * p[2] + u.cache_write * p[3]) / 1e6
    return total, unknown


_PATCH_FILE = re.compile(r"^\*\*\* (?:Add|Update|Delete) File: (.+)$", re.M)
FILE_KEYS = ("file_path", "path", "absolute_path", "notebook_path", "filePath", "target_file")
WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit", "write_file", "replace", "edit", "apply_patch", "create_file", "str_replace_editor"}
SHELL_TOOLS = {"Bash", "shell", "run_shell_command", "exec_command", "local_shell", "container.exec"}


@dataclass
class ToolStat:
    calls: int = 0
    errors: int = 0
    total_s: float = 0.0
    timed: int = 0

    @property
    def avg_s(self) -> float:
        return self.total_s / self.timed if self.timed else 0.0


@dataclass
class Report:
    session: Session
    tools: dict[str, ToolStat] = field(default_factory=dict)
    files_written: Counter = field(default_factory=Counter)
    files_read: Counter = field(default_factory=Counter)
    commands: list[tuple[str, bool]] = field(default_factory=list)  # (command, failed)
    errors: list[Event] = field(default_factory=list)
    repeated_calls: list[tuple[str, int]] = field(default_factory=list)
    unanswered_calls: int = 0
    turns: int = 0
    cost_usd: float = 0.0
    unpriced_models: list[str] = field(default_factory=list)
    longest_gap_s: float = 0.0


def _files_of(e: Event) -> list[str]:
    out = [str(e.tool_input[k]) for k in FILE_KEYS if isinstance(e.tool_input.get(k), str)]
    for k in ("input", "patch"):
        v = e.tool_input.get(k)
        if isinstance(v, str) and "*** " in v:
            out += _PATCH_FILE.findall(v)
    for ed in e.tool_input.get("edits") or []:
        if isinstance(ed, dict) and isinstance(ed.get("file_path"), str):
            out.append(ed["file_path"])
    return out


def _command_of(e: Event) -> str | None:
    c = e.tool_input.get("command") or e.tool_input.get("cmd")
    if isinstance(c, list):
        c = " ".join(map(str, c))
        if c.startswith(("bash -lc ", "bash -c ")):
            c = c.split(" ", 2)[2]
    return c if isinstance(c, str) else None


def analyze(s: Session, prices=None) -> Report:
    r = Report(s)
    results = {e.call_id: e for e in s.events if e.kind == "tool_result" and e.call_id}
    signatures: Counter = Counter()
    for e in s.events:
        if e.kind == "user":
            r.turns += 1
        elif e.kind == "error":
            r.errors.append(e)
        elif e.kind == "tool_call":
            st = r.tools.setdefault(e.tool or "?", ToolStat())
            st.calls += 1
            res = results.get(e.call_id)
            if res is None:
                r.unanswered_calls += 1
            else:
                if res.is_error:
                    st.errors += 1
                    r.errors.append(res)
                if e.ts and res.ts and res.ts >= e.ts:
                    st.total_s += (res.ts - e.ts).total_seconds()
                    st.timed += 1
            files = _files_of(e)
            patch = e.tool_input.get("input")
            is_write = e.tool in WRITE_TOOLS or (isinstance(patch, str) and patch.lstrip().startswith("*** Begin Patch"))
            target = r.files_written if is_write else r.files_read
            for f in files:
                target[f] += 1
            cmd = _command_of(e)
            if cmd and (e.tool in SHELL_TOOLS or "command" in e.tool_input):
                r.commands.append((cmd, bool(res and res.is_error)))
            signatures[(e.tool, repr(sorted(e.tool_input.items()))[:500])] += 1
    r.repeated_calls = [(f"{tool}({sig[:80]})", n) for (tool, sig), n in signatures.most_common() if n >= 3][:10]
    r.cost_usd, r.unpriced_models = cost(s.usage_by_model, prices)
    stamps = [e.ts for e in s.events if e.ts]
    r.longest_gap_s = max(((b - a).total_seconds() for a, b in zip(stamps, stamps[1:], strict=False)), default=0.0)
    return r


def merge_usage(sessions: list[Session]) -> dict[str, Usage]:
    out: dict[str, Usage] = {}
    for s in sessions:
        for m, u in s.usage_by_model.items():
            out.setdefault(m, Usage())
            out[m] += u
    return out
