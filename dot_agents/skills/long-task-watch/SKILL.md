---
name: long-task-watch
description: Use when starting or supervising a task that runs for minutes to hours (builds, test suites, training, large downloads, flashing, migrations, CI runs). Covers setting expectations with the user up front, watching progress independently of the task's own timeout or completion signal, and choosing a self-wakeup interval that keeps the prompt cache warm in the current harness (Claude Code, Codex, Antigravity/agy, or unknown).
---

# Long Task Watch

A long task has two failure surfaces: the task itself, and your ability to notice what it is doing. This skill is about the second. The goal is that the user always knows what is running and roughly when to expect news, and that you notice a stall or failure within one wakeup interval, at a predictable cost.

## 1. Set expectations before starting

Open with one or two sentences covering:

- **what** will run and why it takes a while;
- **how long** you expect it to take, grounded in evidence such as earlier logs, data size over measured bandwidth, or a previous run. An estimate is only useful if it is earned, so when the evidence is thin, say the duration is unknown and describe how you will judge progress instead;
- **how often** you will check in.

## 2. Watch the task through an independent channel

Timeouts, background-completion notifications, and CI status are all signals produced by the same system that might be failing: a process can hang without exiting, a notification can be dropped, a timeout can be far longer than useful, a container can be reclaimed. Treat them as welcome shortcuts and keep your own observation channel alongside them.

- Run the task in the background (or on CI / a remote host) with output going to a log you can inspect.
- Schedule your own periodic wakeup, even when a completion notification is expected.
- On each wakeup, look at three things: is the process still alive, is the log advancing (line count, size, or mtime compared with last time), and do errors appear. Two consecutive wakeups without progress is a good working definition of "stuck" — report it to the user with what you observed.
- When the task finishes, cancel the timer first, then report the outcome.

## 3. Pick the wakeup interval from the cache TTL

Each wakeup re-sends the conversation. Inside the prompt-cache TTL that is cheap; after it expires the full context is billed again. So the interval has a hard ceiling set by the cache, and within that ceiling it should follow how fast the task actually changes (a CI run that takes 8 minutes deserves one check near the 8-minute mark, not eight 1-minute checks).

The TTL depends on the **pairing** of harness and model, so identify both:

| Harness + model | Cache TTL | Longest wakeup interval |
|---|---|---|
| Claude Code + Claude | 1 h | ≤ 59 min (20–30 min when there is no specific signal to watch for) |
| Codex + GPT | ~30 min | ≤ 25 min |
| Antigravity (agy) + Gemini | weak; degrades sharply after ~1 min | ≤ 120 s |
| Any other pairing (including Claude or GPT on agy, or a custom pipeline) | assume 5 min | ≤ 4 min |

When you cannot tell the harness or model, use the last row; it is the safe default.
