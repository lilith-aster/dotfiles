# Harness Notes

## Dispatching the summarizer

The intent is the same everywhere: a **fresh** subagent (no inherited context), on the **lowest model tier** available, with the summarizer brief as its entire prompt. Field names below follow each harness's tool schema at the time of writing; if the live schema differs, keep the intent and adapt the fields.

| Harness you are in | Call |
|---|---|
| Claude Code | `Agent` with `subagent_type: "general-purpose"`, `model: "haiku"`, `description: "Summarize past session"`, `prompt: <brief>`. Use a fresh agent type rather than `"fork"`, since a fork inherits your context |
| Codex | `spawn_agent` with `{task_name: "summarize_session", message: <brief>, fork_turns: "none", model: "gpt-6-luna", reasoning_effort: "low"}`, then wait for its final message |
| Antigravity (agy) | `invoke_subagent` with `TypeName: "research"` (read-only), `Role: "transcript summarizer"`, `Prompt: <brief>`, `Model: "flash_lite"`. `Model` is an enum (`inherit` / `flash_lite` / `flash` / `pro`); pick the lowest tier explicitly. agy subagents can read `/tmp` and the session's `scratch/` directory, so write the dump there |

If the low tier is unavailable, tell the user before continuing and let them choose; the fallback is their call, not a silent switch to your own model.

## Codex subagent dispatches

Codex stores the dispatch message encrypted in both the parent and the subagent transcript. To recover what a subagent was asked to do, find the dispatch with `transcript.py grep <parent> '<task_name>' --role tool`, then reconstruct the task from the parent's messages around that index (`show`) together with the subagent's own transcript.

## Transcript sources

- **Claude Code**: `~/.claude/projects/*/*.jsonl`; subagents under `<session>/subagents/`.
- **Codex**: `~/.codex/sessions/**/rollout-*.jsonl` and `~/.codex/archived_sessions/`.
- **Antigravity**: `~/.gemini/antigravity*/brain/<id>/.system_generated/logs/transcript_full.jsonl`, falling back to `conversations/<id>.db`. SQLite files are queried from a temporary copy so no sidecar files appear next to the originals.

The agy DB fallback decodes protobuf by fixed field paths (documented in `_agy_events_db` in the script). If `info` reports zero events for a DB-only session that clearly has steps, those paths have likely drifted after an agy upgrade.

## Script guarantees

- Read-only on all transcripts.
- Every subcommand except `dump` prints bounded output, safe for the main context at default settings.
- `dump` never overwrites: it refuses existing paths and symlinks and creates files with mode 600, because transcripts can contain secrets.
- `files` sees only edit/write/patch tool calls. Files changed through shell commands (`sed -i`, redirects, generators) surface only via `grep <id> 'sed -i|tee|> '` and `git status`.
