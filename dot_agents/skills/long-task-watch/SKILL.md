---
name: long-task-watch
description: Use when starting or babysitting a long-running task (builds, test suites, training, large downloads, flashing, migrations, CI runs) that will take minutes to hours. Covers announcing the task and ETA up front, not trusting the task's own timeout, and choosing a self-wakeup interval that keeps the prompt cache warm for the current harness (Claude Code, Codex, Antigravity/agy, or unknown).
---

# Long Task Watch

## 1. Report before starting

Tell the user in one or two sentences:

- what will run and why it takes long;
- expected duration, based on evidence (past logs, size / bandwidth, previous runs). **No good estimate → omit it**; don't invent one;
- how often you will check in.

## 2. Don't fully trust the task's own timeout

Task timeouts, background-completion notifications and CI timeouts can all fail: the process hangs without exiting, the notification is lost, the timeout is too long, the container is reclaimed. So:

- Run the task in the background (or on CI / a remote host), logging to a file you can inspect.
- **Set a separate timer** to wake yourself periodically, even if you expect a completion notification.
- On each wakeup check: process alive? log still advancing (line count / size / mtime vs. last time)? errors?
  No progress on two consecutive wakeups → treat as stuck and report to the user.
- When the task ends, cancel the timer, then report.

## 3. Wakeup interval: stay under the cache TTL

Waking after the prompt cache expires re-bills the full context. First check that **harness and model match**:

| Harness + model | Cache TTL | Longest wakeup interval |
|---|---|---|
| Claude Code + Claude | 1 h | ≤ 59 min (20–30 min with no specific signal) |
| Codex + GPT | ~30 min | ≤ 25 min |
| agy + Gemini | poor; degrades sharply past 1 min | ≤ 120s |
| Anything else (incl. Claude / GPT on agy, a separate pipeline) | assume 5 min | ≤ 4 min |

- Match the interval to how fast the task actually changes; but no longer than your longest wareup interval.
- Can't tell the harness or model → use the fallback row.
