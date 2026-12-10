# agent-blackbox

[![CI](https://github.com/Shakaal1995/agent-blackbox/actions/workflows/ci.yml/badge.svg)](https://github.com/Shakaal1995/agent-blackbox/actions/workflows/ci.yml)

A flight recorder for coding agents. It reads the session logs that Claude Code, Codex CLI and Gemini CLI already write to disk, and shows what happened: every prompt, tool call and result, how long each step took, which files changed, which commands failed, and roughly what it cost.

You get it after the fact, with no proxy, no API key and nothing running while you work.

```text
$ blackbox ls
  0  gemini-cli  11-04 17:30       11s    17.6k tok  ~$  0.02  Slow build investigation
  1  codex       11-03 14:30    1m 13s    53.8k tok  ~$  0.04  Add a --json flag to the list command
  2  claude-code 11-02 15:30       52s    59.7k tok  ~$  0.04  Fix failing checkout test

$ blackbox show 1
codex · 2026-11-03 14:30 · 1m 13s  Add a --json flag to the list command
  ~/.codex/sessions/2026/11/03/rollout-....jsonl
  cwd /work/cli-tool

  turns 1   tool calls 3   errors 1   longest pause 45s
  tokens  in 12.0k  out 1800  cache read 40.0k  cache write 0  reasoning 600
  cost    ~$0.04   models gpt-5-codex

  tools
    tool                      calls  errors  avg time
    shell                         2       1     23.0s
    apply_patch                   1       0      1.0s

  files changed (1)
      1×  src/main.rs

  shell commands (2, 1 failed)
    ✗ cargo test
```

`blackbox html` writes the whole session as one self-contained HTML file, with search and filters by event type. It works offline and is easy to attach to a bug report:

![timeline](docs/timeline.png)

## Install

```bash
pipx install git+https://github.com/Shakaal1995/agent-blackbox
blackbox ls
```

It needs Python 3.11+ and has no dependencies.

## Commands

| | |
|---|---|
| `blackbox ls [-n 20]` | Sessions from all three agents, newest first |
| `blackbox show [SESSION]` | Summary: tokens, cost, tool table with error counts and average time, changed files, failed commands, repeated identical calls (a sign of loops), calls that never got a result |
| `blackbox html [SESSION] [-o file.html]` | Timeline as a single HTML file |
| `blackbox json [SESSION]` | Everything as JSON, for your own scripts |
| `blackbox stats [--since 7d]` | Totals across sessions: time spent, cost by model, top tools |

`SESSION` is a file path, a number from `ls`, or part of the session id. If you leave it out, you get the latest session. `--agent claude-code|codex|gemini-cli` filters any command.

## Secrets

Session logs are full of things you shouldn't share: keys the agent echoed, `.env` files it read, tokens in curl commands. `html` and `json` exports redact them by default. That covers AWS, GitHub, Anthropic, OpenAI, Google, Slack, Stripe, Hugging Face and npm keys, JWTs, private keys, `password=`/`token=` assignments, `Authorization:` headers and database URLs with passwords. Use `--no-redact` only for exports that stay on your machine.

## Where the logs are, and how they're read

| agent | location | format notes |
|---|---|---|
| Claude Code | `~/.claude/projects/<project>/<session>.jsonl` | One line per message part. An API message split over several lines repeats its `usage`, so usage is counted once per message id. `tool_use` / `tool_result` blocks are paired by id. |
| Codex CLI | `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl` (`$CODEX_HOME`) | `session_meta`, `turn_context` (model), `response_item` (messages, `function_call` with JSON-string arguments, `custom_tool_call` for `apply_patch`, outputs with exit codes), token totals from `event_msg/token_count`, or per-response `token_usage_record` when present. The context the CLI injects (`<environment_context>`, AGENTS.md) isn't shown as a user turn. |
| Gemini CLI | `~/.gemini/tmp/<project>/chats/session-*.jsonl` | Append-only. Message records plus `$patch` (tool results and edits arrive later), `$set` (title, metadata) and `$rewindTo` (drops rewound messages) are replayed in order. Older single-file `session-*.json` also works. Thinking tokens are counted as output, which is how they're billed. |

I wrote the readers from the formats in each CLI's own source code (Codex's `RolloutItem`, Gemini's `chatRecordingTypes.ts`). The test fixtures follow those schemas. These formats change between versions, so unknown record types are skipped rather than treated as errors, and a half-written last line (an agent still running) is ignored. If a new version breaks something, please open an issue with a redacted sample line.

## Cost

Token counts come straight from the logs. Cost is an estimate: tokens × a price table keyed by model-name prefix, using list prices for input, output, cache read and cache write. Prices change and I can't promise the defaults are current, so check them and override with a TOML file:

```toml
# prices.toml, USD per million tokens: [input, output, cache_read, cache_write]
"claude-sonnet-4-5" = [3.0, 15.0, 0.30, 3.75]
"my-local-model" = [0, 0]
```

```bash
blackbox --prices prices.toml stats --since 30d
```

Models without a price show up as "no price for …" instead of being silently counted as free.

## Tests

24 tests: each reader against fixtures in the real schema (including Gemini patch/rewind/remove/reorder replay, Codex per-response usage records and exit codes, Claude usage de-duplication), truncated and unknown lines, cost math, redaction, HTML/JSON output, discovery in a fake home directory, and every CLI command.

MIT licensed.

If this helped you find out where a session went wrong, a star or a follow is appreciated.
