"""The common shape every agent's log is turned into."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path


def parse_ts(s) -> datetime | None:
    if not s:
        return None
    if isinstance(s, (int, float)):
        return datetime.fromtimestamp(s / 1000 if s > 1e12 else s, tz=UTC)
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None


@dataclass
class Usage:
    input: int = 0
    output: int = 0
    cache_read: int = 0
    cache_write: int = 0
    reasoning: int = 0

    def __iadd__(self, o: Usage) -> Usage:
        self.input += o.input
        self.output += o.output
        self.cache_read += o.cache_read
        self.cache_write += o.cache_write
        self.reasoning += o.reasoning
        return self

    @property
    def total(self) -> int:
        return self.input + self.output + self.cache_read + self.cache_write


@dataclass
class Event:
    kind: str  # user | assistant | thinking | tool_call | tool_result | system | error
    ts: datetime | None = None
    text: str = ""
    tool: str = ""
    tool_input: dict = field(default_factory=dict)
    call_id: str = ""
    is_error: bool = False
    model: str = ""
    usage: Usage | None = None


@dataclass
class Session:
    agent: str  # claude-code | codex | gemini-cli
    path: Path
    id: str = ""
    cwd: str = ""
    title: str = ""
    events: list[Event] = field(default_factory=list)
    usage_by_model: dict[str, Usage] = field(default_factory=dict)
    version: str = ""

    @property
    def started(self) -> datetime | None:
        return next((e.ts for e in self.events if e.ts), None)

    @property
    def ended(self) -> datetime | None:
        return next((e.ts for e in reversed(self.events) if e.ts), None)

    @property
    def duration_s(self) -> float:
        if self.started and self.ended:
            return (self.ended - self.started).total_seconds()
        return 0.0

    @property
    def usage(self) -> Usage:
        u = Usage()
        for m in self.usage_by_model.values():
            u += m
        return u

    def add_usage(self, model: str, u: Usage) -> None:
        self.usage_by_model.setdefault(model or "unknown", Usage())
        self.usage_by_model[model or "unknown"] += u

    @property
    def models(self) -> list[str]:
        return [m for m in self.usage_by_model if m != "unknown"] or sorted({e.model for e in self.events if e.model})
