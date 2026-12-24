---
name: delegated-ui-testing
description: >-
  Use when interactively testing or verifying a GUI — desktop apps via computer
  use, Android devices/emulators, or web pages in a browser — especially
  multi-step flows. Covers delegating the driving to a low-tier subagent with a
  written brief and receiving a compact text report, so the main agent avoids
  loading screenshots and large DOM/UI dumps into its own context. Also covers
  the consent rule for the user's own devices and bundled helpers that shrink
  screenshots and condense HTML / Android UI dumps.
---

# Delegated UI Testing

**Codex scope.** Run GUI checks in the main session unless the user explicitly requests delegation for this task. Skip the delegation and delegation consent prompts below when working directly. The screenshot and UI dump helpers remain available. For requested delegation, follow Codex model and device authorization rules.

## Why this exists

Everything the main agent observes stays in its context and is paid for again on every later turn. A full-screen screenshot costs roughly 1.5–2k tokens, a page's HTML or an Android `uiautomator` dump easily tens of thousands, and an interactive test produces many of both. The main agent's job in a test is judgment: what to test, whether the result is right, what to try next. Clicking, looking and reading dumps is operator work.

So the main agent acts as **test lead** and hands the operating to a **low-tier subagent** (the harness's smallest/fastest model; in Claude Code, `haiku`). The operator absorbs the screenshots and dumps in its own disposable context and returns a short text report. The lead reads the report, decides, and sends the next brief.

## Whose device is it?

Classify the target before delegating:

- **Agent-owned environments** are ones the agent created for this work: an emulator it booted, a headless or isolated browser it launched, a preview tab it opened, a test VM or nested session. Delegate these freely.
- **The user's own devices** are the user's real desktop session and its windows, physical phones or tablets attached over adb, and their everyday browser profile or logged-in sessions. Before handing one of these to a subagent, ask the user once, naming the device and what the operator will do there. The approval covers that device for the current task.
  - Approved: delegate as below.
  - Declined, or no answer (the question goes unanswered, the harness cannot ask, or the user replies about something else): the main agent operates the device personally in the main session, applying the same observation discipline (text first, cropped screenshots) to keep its own context lean.

## When delegation pays off

Delegate whenever the check involves screenshots, DOM/UI dumps, or more than a couple of actions. A single cheap textual probe (one `desktop_state`, one `adb shell dumpsys` line, one `curl`) is faster to run directly. If the harness has no subagent facility, run the test in the main session with the same observation discipline.

| Harness | Spawn | Continue the same operator | Notes |
| --- | --- | --- | --- |
| Claude Code | `Agent` with `model: "haiku"`, `subagent_type: "general-purpose"`; wait for its report before any step that depends on it | `SendMessage` to the agent's id/name | Subagents see MCP tools; deferred ones need `ToolSearch` first, so say which to load |
| Codex | Only on explicit request, use `spawn_agent` and `wait_agent` with the authorized model | `send_message` or `followup_task` within the requested scope |
| Others | The harness's subagent facility, smallest model | Its continue/message mechanism | No facility: do it in the main session |

## Writing the brief

The operator starts cold and is a small model: it follows explicit instructions well and improvises poorly. A good brief makes the operator's success observable and its boundaries unambiguous. Use [references/brief-template.md](references/brief-template.md); the essentials are:

- **Target and access**: which window, URL, or device serial, which skill to load first (e.g. `niri-computer-use` for the desktop), which deferred tools to load, and absolute paths to this skill's `scripts/`.
- **Starting state and steps**, at intent level ("open Settings → Network, toggle Wi-Fi off"), not pixel coordinates.
- **Acceptance criteria** that can be checked by reading something: a label's exact text, an element's state, a URL, a log line. "Looks right" is not a criterion; if visual quality is the point, ask for a cropped screenshot of the specific region as evidence.
- **Budget and stop rules**: a maximum number of actions; stop and report `BLOCKED` on anything unexpected (unknown dialog, login prompt, ambiguous choice) instead of improvising.
- **Boundaries**: what must not happen (purchases, sending messages, deleting data, closing windows it did not open). Secrets never go in a brief; if a login is needed, the lead arranges it with the user first.
- **Evidence directory**: where to save screenshots (the session scratchpad, or a fresh temporary directory).
- **Report format**: the fixed structure in the template, short, with verbatim quotes of observed text.

## Observation discipline (operator and lead alike)

Prefer the cheapest observation that answers the question, in this order:

1. **Structured text**: window lists and accessibility trees (`desktop_state`, `elements`), a scoped DOM query, `ui_outline.js` in the page, `uiautomator dump` through `ui_outline.py`, filtered logs (`logcat --pid`, browser console errors).
2. **Cropped or downscaled screenshots** through `shot.py`, or a native region capture.
3. **Full screenshots**, only for orientation when nothing else helps.

## Bundled helpers

All three live in `scripts/` and print one compact result; pass their absolute paths in briefs.

- **`shot.py`** (Python + Pillow) — crops, downscales (default longest side 1024 px), optionally grayscales or overlays a labelled coordinate grid, and writes a compressed copy without touching the original. Its output line reports the estimated Claude token cost and the formula mapping output coordinates back to source pixels, so a grid or crop can still drive `adb shell input tap`. Typical saving: a 2560×1440 capture drops from ~1.8k to ~0.8k tokens, and a quarter-screen crop to ~0.4k.
- **`ui_outline.js`** — evaluated in a live page (harness browser `evaluate` tools, Playwright `page.evaluate`, DevTools). Walks the rendered DOM, including shadow roots, honours real visibility, and returns headings, landmarks, controls with labels/state/centre coordinates, merged text runs, and summarised lists and tables. Options on its last line: `root` selector, `interactive`, `viewport`, `maxText`, `maxLines`.
- **`ui_outline.py`** (standard library) — the same outline for static input: saved HTML (cannot see CSS-hidden elements; use the JS version on live pages) or Android XML piped from `adb exec-out uiautomator dump /dev/tty`. For Android it folds text into the clickable row that contains it and prints tap centres. Narrow with `--root` and `--interactive-only`.

## Reading the report

The report is the lead's only view of the test, so read it critically rather than re-observing everything:

- Accept `PASS` lines that quote a concrete observation. Treat a `PASS` without one as unverified and ask the same operator for the observation.
- Spot-check only what is critical, surprising, or inherently visual. Open the operator's saved evidence through `shot.py --crop` around the relevant region instead of viewing the full image.
- On `BLOCKED`, decide yourself (or ask the user when the choice is theirs) and send the decision back to the same operator, which still knows the app's state.

## Continuity and parallelism

- Follow-ups within one flow go to the **same operator** via its continue mechanism; it already knows where the app is. Start a fresh operator for a new flow, or when the old one has accumulated many screenshots, and pass the previous report's end state as its starting state.
- Only one operator can drive the desktop at a time (the compositor lease is exclusive), and each Android device takes one operator. Independent browser contexts or emulators may run in parallel, within the user's general limit on concurrent subagents.
