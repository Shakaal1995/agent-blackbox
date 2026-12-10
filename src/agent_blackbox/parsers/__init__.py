"""Readers for each agent's on-disk session format.

  Claude Code  ~/.claude/projects/<project>/<session>.jsonl
               one JSON object per line: {type: user|assistant|system|summary,
               message: {role, content: [...], model, usage}, timestamp, cwd, ...}
               tool calls are `tool_use` blocks in assistant content, results are
               `tool_result` blocks in the next user message.
  Codex CLI    ~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl
               {timestamp, type: session_meta|turn_context|response_item|event_msg|..., payload}
               response_item payloads: message, function_call (arguments is a JSON
               string), function_call_output, custom_tool_call(_output), local_shell_call,
               reasoning. Token totals come from event_msg/token_count or token_usage_record.
  Gemini CLI   ~/.gemini/tmp/<project>/chats/session-*.jsonl (append-only):
               a metadata line, message records {id, timestamp, type, content,
               toolCalls, tokens, model}, plus {$patch}, {$set} and {$rewindTo} lines.
               Older versions wrote one session-*.json with {messages: [...]}.

Unknown record types are skipped, never fatal: these formats change often.
"""

from __future__ import annotations

import json
from pathlib import Path

from ..model import Session
from . import claude, codex, gemini

PARSERS = {"claude-code": claude.parse, "codex": codex.parse, "gemini-cli": gemini.parse}


def read_jsonl(path: Path) -> list[dict]:
    out = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                v = json.loads(line)
            except ValueError:
                continue  # a half-written last line is normal while the agent runs
            if isinstance(v, dict):
                out.append(v)
    return out


def detect(path: Path) -> str | None:
    """Guess the agent from the file's content (not its location)."""
    try:
        if path.suffix == ".json":
            d = json.loads(path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(d, dict) and "messages" in d and "sessionId" in d:
                return "gemini-cli"
            return None
        with open(path, encoding="utf-8", errors="replace") as fh:
            for _, line in zip(range(20), fh, strict=False):
                try:
                    v = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(v, dict):
                    continue
                if "payload" in v and v.get("type") in ("session_meta", "response_item", "event_msg", "turn_context", "compacted"):
                    return "codex"
                if "sessionId" in v and ("message" in v or v.get("type") in ("user", "assistant", "summary", "system")):
                    return "claude-code"
                if "leafUuid" in v or ("uuid" in v and "parentUuid" in v):
                    return "claude-code"
                if "projectHash" in v or "$patch" in v or "$set" in v or v.get("type") in ("gemini",):
                    return "gemini-cli"
    except OSError:
        return None
    return None


def load(path: Path, agent: str | None = None) -> Session:
    agent = agent or detect(path)
    if agent not in PARSERS:
        raise ValueError(f"{path}: not a Claude Code, Codex or Gemini CLI session file")
    return PARSERS[agent](path)


def default_roots() -> list[tuple[str, Path]]:
    home = Path.home()
    return [
        ("claude-code", home / ".claude" / "projects"),
        ("codex", Path(__import__("os").environ.get("CODEX_HOME", home / ".codex")) / "sessions"),
        ("gemini-cli", home / ".gemini" / "tmp"),
    ]


def discover(roots: list[tuple[str, Path]] | None = None) -> list[tuple[str, Path]]:
    found = []
    for agent, root in roots or default_roots():
        if not root.is_dir():
            continue
        if agent == "claude-code":
            files = root.glob("*/*.jsonl")
        elif agent == "codex":
            files = root.rglob("rollout-*.jsonl")
        else:
            files = [*root.glob("*/chats/session-*.jsonl"), *root.glob("*/chats/session-*.json")]
        found += [(agent, f) for f in files]
    return sorted(found, key=lambda af: af[1].stat().st_mtime, reverse=True)
