---
name: sync-agent-config
description: >-
  Use when modifying user-level agent instructions or skills, or when asked by
  the user to sync configuration. Explains the management approach and
  architecture for local agent instructions and skills, as well as the workflow
  for editing and syncing them.
---

# File Architecture

`~/.agents/` is the shared source of truth for cross-harness user-level configuration:

- `~/.agents/AGENTS.md`: Generic (de-specialized) user-level agent instructions.
- `~/.agents/skills/`: Shared user-level skills, mapped into each harness's global skills directory via symlinks.

Whenever you create, edit, or delete user-level instructions or skills, or are asked to sync configuration, perform a **bidirectional sync** between `~/.agents/` and **the current harness only**.
Unless requested by the user, you do not need to proactively edit other harnesses' instruction files or skills directories; each harness should handle syncing with `~/.agents/` on its own as much as possible.

## Identify Your Harness Paths

Before applying changes to your environment or `~/.agents/`, determine which harness you are currently running in and use its corresponding paths and specialization values, for example:

| Harness | Instruction File | Skills Directory | Agent Self-Reference | Harness Name | Dedicated Directory |
| --- | --- | --- | --- | --- | --- |
| Claude Code | `~/.claude/CLAUDE.md` | `~/.claude/skills` | `Claude` | `Claude Code` | `~/Documents/Agents` (shared) |
| Codex | `~/.codex/AGENTS.md` | `~/.codex/skills` | `ChatGPT` | `Codex` | `~/Documents/Agents` (shared) |
| Antigravity (agy) | `~/.gemini/config/GEMINI.md` | `~/.gemini/config/skills` | `Gemini` | `Antigravity` | `~/Documents/Agents` (shared) |
| Pi | `~/.pi/agent/AGENTS.md` | `~/.agents/skills` (discovered natively; no symlinks needed) | Your model's name | `Pi` | `~/Documents/Agents` (shared) |
| Other | Current harness's global user instruction file | Current harness's global skills directory | Your name | Your harness | `~/Documents/Agents` (shared) |

The table above is illustrative—if your own context or knowledge indicates otherwise, your context is more likely to be correct.
If you are unsure about any of these settings, ask the user.

## Specializing and De-specializing AGENTS.md

When translating between `~/.agents/AGENTS.md` (generic) and your current harness's instruction file (specialized), adapt the contents to fit the target context. Below are some common points to handle:

| Dimension | Generic (`~/.agents/AGENTS.md`) | Specialized (Current Harness) |
| --- | --- | --- |
| Agent identity | `the agent` / `The agent` | Your self-reference (e.g., `Claude`, `ChatGPT`, `Gemini`) |
| Internal policy wording | Generic phrasing (e.g., `"internal policy guidelines"`) | The policy applicable to you (e.g., `Claude's Constitution` for Claude) |
| High-tier models | Generic phrasing (`"a high-tier/flagship model in the current harness"`) | Equivalent models provided by your current harness (e.g., `opus` or `fable` for Claude; `Pro`, `Neon`, or `Carbon` for Antigravity; `sol` or `astra` for Codex; comparable tier models for other harnesses) |
| Persistent storage path | `~/Documents/Agents` (shared by all agents) | Same path; no specialization needed. Shared memory lives in `~/Documents/Agents/memory` |
| Harness-specific quirks | Explicitly note the applicable harness and scope | Applicable: explain that it targets the current harness; not applicable: remove it directly |

These are only examples—use your own judgment for what else needs adapting. In general, for the shared generic file, use environment-neutral phrasing without losing information useful to other harnesses; for your current harness's file, optimize for readability for yourself.

## Syncing Workflow

Check file modification timestamps and git commit history (if applicable), combined with the user's input and file contents, to decide how to perform the bidirectional sync.
For example, if files under `~/.agents/` are newer than those in your current harness, prioritize respecting their contents and syncing them into your local files.
Back up files before modifying them when necessary. When unsure, ask the user.

After each sync, it is recommended to save the diff between your harness's instruction file and `~/.agents/AGENTS.md` next to your instruction file (for example, `~/.claude/CLAUDE.md.agents.diff`).
This records the intended specialization differences at sync time, so a future sync can compare the current diff against it to tell deliberate specializations apart from new, unsynced edits on either side.

As a reminder: files under `~/.agents/` should retain all information needed to reconstruct every harness's configuration. Do not delete content meant for other harnesses simply because it does not apply to your current harness.

## Helper Script

`scripts/add-skills.sh` contains a helper script that you can run from the current harness's skills directory. It automatically creates symlinks for all skills in `~/.agents/skills/`, without deleting any existing or legacy symlinks.
