#!/usr/bin/env python3
"""Locate and inspect agent session transcripts across harnesses.

Supported harnesses:
  claude  Claude Code   ~/.claude/projects/<slug>/<session>.jsonl (+ <session>/subagents/*.jsonl)
  codex   Codex CLI     ~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl (+ ~/.codex/archived_sessions)
  agy     Antigravity   ~/.gemini/antigravity*/brain/<id>/.system_generated/logs/transcript_full.jsonl,
                        falling back to conversations/<id>.db (SQLite, protobuf step blobs)

Every subcommand prints bounded output so it is safe to run in the main
agent's context.  `dump` writes a rendered plain-text transcript to a file
meant to be read by a cheap summarizer subagent, never by the main agent.

Transcripts are opened read-only; SQLite databases are copied to a temporary
directory first so no -wal/-shm sidecars appear next to the originals.

Stdlib only.  Usage: python3 transcript.py <command> -h
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import unquote

HOME = os.path.expanduser("~")
CLAUDE_ROOT = os.environ.get("CLAUDE_CONFIG_DIR", os.path.join(HOME, ".claude"))
CODEX_ROOT = os.environ.get("CODEX_HOME", os.path.join(HOME, ".codex"))
GEMINI_ROOT = os.path.join(HOME, ".gemini")

# File-mutating tools per harness (tool name -> argument key that holds the path).
CLAUDE_EDIT_TOOLS = {"Edit": "file_path", "Write": "file_path", "MultiEdit": "file_path",
                     "NotebookEdit": "notebook_path"}
AGY_EDIT_TOOLS = {"edit_file", "write_file", "multi_edit_file", "replace_file_content",
                  "write_to_file", "multi_replace_file_content", "create_file", "delete_file"}
AGY_PATH_KEYS = ("Path", "TargetFile", "AbsolutePath", "FilePath", "file_path", "path")
# Patch headers; not anchored to line starts because patches inside JS/JSON tool inputs
# arrive with escaped newlines ("\\n*** Update File: ...").
PATCH_FILE_RE = re.compile(r"\*\*\* (?:Add|Update|Delete) File: ([^\n\\\"'`]+)")
PATCH_MOVE_RE = re.compile(r"\*\*\* Move to: ([^\n\\\"'`]+)")
UUID_RE = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
ROLES = ("user", "assistant", "thinking", "tool", "result", "system")


# --------------------------------------------------------------------------- model

@dataclass
class Event:
    i: int                 # sequential index within the session (stable across commands)
    ts: str                # ISO timestamp or ""
    role: str              # one of ROLES
    text: str              # rendered text
    tool: str = ""         # tool name for role == tool
    files: list = field(default_factory=list)   # absolute paths this event (tried to) modify
    ok: bool | None = None  # tool outcome when known: True, False (failed), None (unknown)
    compaction: bool = False


@dataclass
class Session:
    harness: str
    id: str
    path: str
    mtime: float
    cwd: str = ""
    title: str = ""
    model: str = ""
    sub: bool = False      # subagent transcript
    parent: str = ""       # parent session id, when known
    extra: str = ""        # agy: structured transcript_full.jsonl, if present


# --------------------------------------------------------------------------- helpers

def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def ago(ts: float) -> str:
    d = max(time.time() - ts, 0)
    for unit, n in (("d", 86400), ("h", 3600), ("m", 60)):
        if d >= n:
            return f"{d / n:.1f}{unit} ago"
    return "just now"


def clip(s: str, n: int) -> str:
    s = s.replace("\r", "")
    return s if len(s) <= n else s[: max(n - 1, 0)] + "…"


def one_line(s: str, n: int) -> str:
    return clip(re.sub(r"\s+", " ", s).strip(), n)


def read_jsonl(path: str):
    """Yield JSON objects; skip blank, malformed and non-object lines."""
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                o = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(o, dict):
                yield o


def as_dict(x) -> dict:
    return x if isinstance(x, dict) else {}


def norm_path(p: str) -> str:
    """file:// URI or path -> plain path (percent-decoded)."""
    if not isinstance(p, str):
        return ""
    if p.startswith("file://"):
        p = unquote(p[7:])
    return p


def abs_path(p: str, cwd: str) -> str:
    p = norm_path(p).strip().strip('"')
    if not p:
        return ""
    if os.path.isabs(p):
        return os.path.normpath(p)
    cwd = norm_path(cwd)
    return os.path.normpath(os.path.join(cwd, p)) if cwd else p   # relative = unresolved


_REMINDER_RE = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
_NOISE_PREFIXES = ("<local-command", "<environment_context>", "<user_instructions>", "# AGENTS.md",
                   "<permissions instructions>", "<turn_aborted>")


def clean_user_text(t: str) -> str:
    """Strip harness-injected blocks; return "" if nothing the user typed remains."""
    t = _REMINDER_RE.sub("", t).strip()
    if not t or t.startswith(_NOISE_PREFIXES):
        return ""
    m = re.search(r"<command-name>(.*?)</command-name>", t, re.S)
    if m:  # slash command: keep a compact marker (e.g. "/model claude-haiku-5-5")
        args = re.search(r"<command-args>(.*?)</command-args>", t, re.S)
        return f"[slash command] {m.group(1).strip()} {args.group(1).strip() if args else ''}".rstrip()
    return t


def positive(v: str) -> int:
    n = int(v)
    if n < 1:
        raise argparse.ArgumentTypeError("must be >= 1")
    return n


def non_negative(v: str) -> int:
    n = int(v)
    if n < 0:
        raise argparse.ArgumentTypeError("must be >= 0")
    return n


def compile_rx(pattern: str, flags=0):
    try:
        return re.compile(pattern, flags)
    except re.error as e:
        sys.exit(f"invalid regex {pattern!r}: {e}")


# --------------------------------------------------------------------------- Claude Code

def claude_sessions():
    root = os.path.join(CLAUDE_ROOT, "projects")
    for path in glob.glob(os.path.join(root, "*", "*.jsonl")):
        if os.path.getsize(path) == 0:
            continue
        yield Session("claude", os.path.basename(path)[:-6], path, os.path.getmtime(path))
    for path in glob.glob(os.path.join(root, "*", "*", "subagents", "*.jsonl")):
        parent = path.split(os.sep)[-3]
        s = Session("claude", f"{parent}/{os.path.basename(path)[:-6]}", path,
                    os.path.getmtime(path), sub=True, parent=parent)
        try:
            meta = json.load(open(path[:-6] + ".meta.json"))
            s.title = f"[{meta.get('agentType', 'subagent')}] {meta.get('description', '')}".strip()
        except (OSError, ValueError, AttributeError):
            pass
        yield s


def claude_meta(s: Session):
    for o in read_jsonl(s.path):
        t = o.get("type")
        if t == "custom-title":
            s.title = o.get("customTitle") or s.title
        elif t == "ai-title" and not s.title:
            s.title = o.get("aiTitle", "")
        elif t == "summary" and not s.title:
            s.title = o.get("summary", "")
        if isinstance(o.get("cwd"), str):
            s.cwd = o["cwd"]
        if t == "assistant":
            m = as_dict(o.get("message")).get("model")
            if m and m != "<synthetic>":
                s.model = m


def claude_events(s: Session):
    out: list[Event] = []
    pending: dict[str, Event] = {}      # tool_use id -> event, to attach is_error from results
    for o in read_jsonl(s.path):
        t = o.get("type")
        if t not in ("user", "assistant"):
            continue
        ts = o.get("timestamp", "")
        content = as_dict(o.get("message")).get("content")
        if isinstance(content, str):
            content = [{"type": "text", "text": content}]
        if not isinstance(content, list):
            continue
        if o.get("isCompactSummary"):
            txt = "\n".join(b.get("text", "") for b in content if isinstance(b, dict))
            out.append(Event(0, ts, "system", "[compaction summary]\n" + txt, compaction=True))
            continue
        for b in content:
            if not isinstance(b, dict):
                continue
            bt = b.get("type")
            if bt == "text":
                txt = b.get("text", "")
                if t == "user":
                    if o.get("isMeta"):
                        continue
                    txt = clean_user_text(txt)
                if txt:
                    out.append(Event(0, ts, t, txt))
            elif bt == "image":
                out.append(Event(0, ts, t, "[image]"))
            elif bt == "thinking" and b.get("thinking"):
                out.append(Event(0, ts, "thinking", b["thinking"]))
            elif bt == "tool_use":
                name, inp = b.get("name", ""), as_dict(b.get("input"))
                files = []
                key = CLAUDE_EDIT_TOOLS.get(name)
                if key and isinstance(inp.get(key), str):
                    files.append(abs_path(inp[key], o.get("cwd", "")))
                ev = Event(0, ts, "tool", json.dumps(inp, ensure_ascii=False), name, files)
                out.append(ev)
                if b.get("id"):
                    pending[b["id"]] = ev
            elif bt == "tool_result":
                c = b.get("content")
                if isinstance(c, list):
                    c = "\n".join(x.get("text", "") for x in c if isinstance(x, dict))
                err = bool(b.get("is_error"))
                call = pending.pop(b.get("tool_use_id", ""), None)
                if call is not None:
                    call.ok = not err
                out.append(Event(0, ts, "result", ("[error] " if err else "") + str(c or ""), ok=not err))
    return out


# --------------------------------------------------------------------------- Codex

def _codex_session_meta(path: str) -> dict:
    """session_meta payload; normally line 1, but scan a few lines in case it is not."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for _ in range(20):
                line = fh.readline()
                if not line:
                    break
                try:
                    o = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(o, dict) and o.get("type") == "session_meta":
                    return as_dict(o.get("payload"))
    except OSError:
        pass
    return {}


def _codex_spawn(meta: dict) -> dict:
    src = meta.get("source")
    sub = as_dict(src).get("subagent") if isinstance(src, dict) else None
    return as_dict(as_dict(sub).get("thread_spawn"))


def codex_sessions():
    paths = glob.glob(os.path.join(CODEX_ROOT, "sessions", "*", "*", "*", "*.jsonl"))
    paths += glob.glob(os.path.join(CODEX_ROOT, "archived_sessions", "*.jsonl"))
    for path in paths:
        m = re.search(rf"({UUID_RE})\.jsonl$", path)
        meta = _codex_session_meta(path)
        sid = meta.get("id") or (m.group(1) if m else os.path.basename(path)[:-6])
        s = Session("codex", sid, path, os.path.getmtime(path))
        spawn = _codex_spawn(meta)
        if spawn or (isinstance(meta.get("source"), dict) and "subagent" in meta["source"]):
            s.sub = True
            s.parent = spawn.get("parent_thread_id", "")
            s.title = f"[subagent {spawn.get('agent_path') or ''}]".replace(" ]", "]")
        yield s


_codex_titles: dict | None = None


def codex_title(sid: str) -> str:
    global _codex_titles
    if _codex_titles is None:
        _codex_titles = {}
        idx = os.path.join(CODEX_ROOT, "session_index.jsonl")
        if os.path.exists(idx):
            for o in read_jsonl(idx):
                if o.get("id") and o.get("thread_name"):
                    _codex_titles[o["id"]] = o["thread_name"]
    return _codex_titles.get(sid, "")


def codex_meta(s: Session):
    t = codex_title(s.id)
    if t:
        s.title = f"{s.title} {t}".strip()
    for o in read_jsonl(s.path):
        p = as_dict(o.get("payload"))
        if o.get("type") in ("session_meta", "turn_context"):
            s.cwd = norm_path(p.get("cwd", s.cwd))
            s.model = p.get("model") or s.model
        elif p.get("type") == "thread_settings_applied":
            s.model = as_dict(p.get("thread_settings")).get("model") or s.model


def _codex_parts(content, user=False) -> str:
    parts = []
    for c in content or []:
        if isinstance(c, dict) and c.get("type") in ("text", "Text", "input_text", "output_text"):
            txt = c.get("text", "")
            if user:
                txt = clean_user_text(txt)
            if txt:
                parts.append(txt)
        elif isinstance(c, dict) and c.get("type") == "encrypted_content":
            parts.append("[encrypted payload omitted]")
        elif isinstance(c, dict) and c.get("type") in ("input_image", "image"):
            parts.append("[image]")
    return "\n".join(parts)


def _out_text(out) -> str:
    if isinstance(out, list):
        return _codex_parts(out)
    if isinstance(out, dict):
        return str(out.get("content") or json.dumps(out, ensure_ascii=False))
    return str(out or "")


def codex_events(s: Session):
    """Merge the two streams Codex writes: `response_item` (what the model saw) and
    `event_msg/item_completed` (what the UI saw: exit codes, file changes, MCP results,
    subagent activity).  Messages present in both are paired by occurrence and kept once."""
    out: list[Event] = []
    count = {"r": {}, "i": {}}      # stream -> dedupe key -> occurrences emitted
    cwd = s.cwd
    change_files: set[str] = set()  # paths seen in FileChange items (authoritative)
    header_events: list[Event] = []  # tool calls whose files came from patch headers only

    def emit(stream: str, ev: Event, dedupe: bool):
        if dedupe:
            k = (ev.role, re.sub(r"\s+", " ", ev.text).strip()[:4000])
            other = "i" if stream == "r" else "r"
            mine = count[stream].get(k, 0)
            count[stream][k] = mine + 1
            if count[other].get(k, 0) > mine:
                return                  # already emitted from the other stream
        out.append(ev)

    for o in read_jsonl(s.path):
        p = as_dict(o.get("payload"))
        ts = o.get("timestamp", "")
        typ = o.get("type")
        if typ in ("session_meta", "turn_context") and p.get("cwd"):
            cwd = norm_path(p["cwd"])
        elif typ == "compacted":
            msg = p.get("message") or ""
            emit("r", Event(0, ts, "system", "[context compacted]" + (f"\n{msg}" if msg else ""),
                            compaction=True), True)
        elif typ == "event_msg" and p.get("type") == "item_completed":
            it = as_dict(p.get("item"))
            t = it.get("type")
            if t == "UserMessage":
                txt = _codex_parts(it.get("content"), user=True)
                if txt:
                    emit("i", Event(0, ts, "user", txt), True)
            elif t == "AgentMessage":
                txt = _codex_parts(it.get("content"))
                if txt:
                    emit("i", Event(0, ts, "assistant", txt), True)
            elif t == "Reasoning":
                txt = "\n".join(x for x in it.get("summary_text") or [] if isinstance(x, str))
                if txt:
                    emit("i", Event(0, ts, "thinking", txt), True)
            elif t == "CommandExecution":
                cmd = it.get("command")
                cmd = cmd[-1] if isinstance(cmd, list) and cmd else str(cmd)
                ec = it.get("exit_code")
                where = norm_path(it.get("cwd") or "")
                head = f"$ {cmd}" + (f"   [cwd {where}]" if where and where != cwd else "")
                ok = None if ec is None else ec == 0
                out.append(Event(0, ts, "tool", head + f"\n[exit {ec}, {it.get('status')}]", "exec", ok=ok))
                if it.get("aggregated_output"):
                    out.append(Event(0, ts, "result", it["aggregated_output"], ok=ok))
            elif t == "FileChange":
                ch = as_dict(it.get("changes"))
                ok = it.get("status") == "completed" if it.get("status") else None
                files, body = [], []
                for f, d in ch.items():
                    d = as_dict(d)
                    fa = abs_path(f, cwd)
                    files.append(fa)
                    if d.get("move_path"):
                        files.append(abs_path(d["move_path"], cwd))
                    text = d.get("unified_diff") or d.get("content") or ""
                    body.append(f"--- {f} ({d.get('type')}"
                                + (f" -> {d['move_path']}" if d.get("move_path") else "") + f")\n{text}")
                change_files.update(files)
                out.append(Event(0, ts, "tool", "\n".join(body), "apply_patch", files, ok))
                if it.get("stderr"):
                    out.append(Event(0, ts, "result", it["stderr"], ok=ok))
            elif t == "McpToolCall":
                ok = {"completed": True, "failed": False}.get(it.get("status"))
                out.append(Event(0, ts, "tool", json.dumps(it.get("arguments"), ensure_ascii=False),
                                 f"mcp:{it.get('server')}/{it.get('tool')}", ok=ok))
                res = as_dict(it.get("result"))
                if res:
                    txt = _codex_parts(res.get("content")) or json.dumps(res, ensure_ascii=False)
                    out.append(Event(0, ts, "result", ("[error] " if res.get("isError") else "") + txt, ok=ok))
            elif t == "SubAgentActivity":
                out.append(Event(0, ts, "system",
                                 f"[subagent {it.get('kind')}] path={it.get('agent_path')} "
                                 f"thread={it.get('agent_thread_id')} model={it.get('model')} "
                                 f"effort={it.get('reasoning_effort')}"))
            elif t == "CollabAgentToolCall":
                out.append(Event(0, ts, "system",
                                 f"[collab {it.get('tool')} {it.get('status')}] "
                                 f"receivers={it.get('receiver_thread_ids') or []}"))
            elif t == "Extension":
                act = as_dict(it.get("action"))
                q = act.get("queries") or it.get("query") or ""
                out.append(Event(0, ts, "tool", json.dumps(q, ensure_ascii=False), it.get("kind") or "extension"))
            elif t == "Plan":
                emit("i", Event(0, ts, "assistant", "[plan]\n" + str(it.get("text", ""))), True)
            elif t == "ContextCompaction":
                emit("i", Event(0, ts, "system", "[context compacted]", compaction=True), True)
        elif typ == "response_item":
            t = p.get("type")
            if t == "message":
                role = p.get("role")
                if role == "user":
                    txt = _codex_parts(p.get("content"), user=True)
                    if txt:
                        emit("r", Event(0, ts, "user", txt), True)
                elif role == "assistant":
                    txt = _codex_parts(p.get("content"))
                    if txt:
                        emit("r", Event(0, ts, "assistant", txt), True)
            elif t == "agent_message":    # inter-agent message (a subagent's task arrives this way)
                txt = _codex_parts(p.get("content"))
                role = "user" if s.sub else "system"
                out.append(Event(0, ts, role, f"[from {p.get('author')} to {p.get('recipient')}]\n{txt}"))
            elif t in ("function_call", "custom_tool_call", "local_shell_call"):
                arg = p.get("arguments") or p.get("input") or json.dumps(p.get("action"), ensure_ascii=False)
                arg = arg if isinstance(arg, str) else json.dumps(arg, ensure_ascii=False)
                files = [abs_path(m.group(1), cwd) for m in PATCH_FILE_RE.finditer(arg)]
                files += [abs_path(m.group(1), cwd) for m in PATCH_MOVE_RE.finditer(arg)]
                ev = Event(0, ts, "tool", arg, p.get("name") or t, files)
                out.append(ev)
                if files:
                    header_events.append(ev)
            elif t in ("function_call_output", "custom_tool_call_output"):
                out.append(Event(0, ts, "result", _out_text(p.get("output"))))
            elif t == "reasoning":
                txt = "\n".join(x.get("text", "") for x in p.get("summary") or [] if isinstance(x, dict))
                if txt:
                    emit("r", Event(0, ts, "thinking", txt), True)
    # Patch headers in tool inputs duplicate FileChange items when both exist; keep a header
    # path only if no FileChange ever reported it (older versions / patches run inside JS).
    for ev in header_events:
        ev.files = [f for f in dict.fromkeys(ev.files) if f not in change_files]
    return out


# --------------------------------------------------------------------------- Antigravity

def _varint(b: bytes, i: int):
    r = sh = 0
    while True:
        if i >= len(b):
            raise ValueError("truncated varint")
        c = b[i]
        i += 1
        r |= (c & 0x7F) << sh
        sh += 7
        if c < 0x80:
            return r, i


def _pb_fields(b: bytes):
    i, out = 0, []
    while i < len(b):
        k, i = _varint(b, i)
        f, w = k >> 3, k & 7
        if f == 0:
            raise ValueError("field 0")
        if w == 0:
            v, i = _varint(b, i)
        elif w == 1:
            v, i = b[i:i + 8], i + 8
        elif w == 5:
            v, i = b[i:i + 4], i + 4
        elif w == 2:
            n, i = _varint(b, i)
            v = b[i:i + n]
            if len(v) < n:
                raise ValueError("truncated bytes")
            i += n
        else:
            raise ValueError("wire type")
        out.append((f, v))
    return out


def pb_path(b: bytes, path: tuple):
    """All values at an exact field path (no heuristics; repeated fields kept)."""
    vals = [b]
    for f in path:
        nxt = []
        for v in vals:
            if not isinstance(v, bytes):
                continue
            try:
                nxt += [x for ff, x in _pb_fields(v) if ff == f]
            except (ValueError, IndexError):
                pass
        vals = nxt
    return vals


def pb_text(b: bytes, path: tuple) -> list[str]:
    return [v.decode("utf-8", "replace") for v in pb_path(b, path) if isinstance(v, bytes) and v]


def pb_strings(b: bytes, depth=0):
    """Heuristic walk used only to find file:// URIs in metadata blobs."""
    if depth > 14:
        return
    try:
        fields = _pb_fields(b)
    except (ValueError, IndexError):
        return
    for _, v in fields:
        if isinstance(v, bytes) and v:
            try:
                yield v.decode("utf-8")
            except UnicodeDecodeError:
                pass
            yield from pb_strings(v, depth + 1)


def agy_roots():
    return [d for d in glob.glob(os.path.join(GEMINI_ROOT, "antigravity*")) if os.path.isdir(d)]


def _agy_jsonl(root: str, cid: str) -> str:
    logs = os.path.join(root, "brain", cid, ".system_generated", "logs")
    for name in ("transcript_full.jsonl", "transcript.jsonl"):
        p = os.path.join(logs, name)
        if os.path.isfile(p):
            return p
    return ""


_agy_meta: dict | None = None
_agy_parents: dict | None = None


def agy_metadata() -> dict:
    """conversation id -> {title, cwd, updated} from the CLI's cache files."""
    global _agy_meta
    if _agy_meta is None:
        _agy_meta = {}
        for root in agy_roots():
            cm = os.path.join(root, "cache", "conversation_metadata.json")
            lc = os.path.join(root, "cache", "last_conversations.json")
            try:
                for cid, v in as_dict(json.load(open(cm)).get("conversations")).items():
                    sm = as_dict(as_dict(v).get("summary"))
                    m = _agy_meta.setdefault(cid, {})
                    if sm.get("Title"):
                        m["title"] = sm["Title"]
                    ws = sm.get("WorkspaceURIs") or []
                    if ws and isinstance(ws, list):
                        m["cwd"] = norm_path(ws[0])
                    if sm.get("UpdatedAt") and not str(sm["UpdatedAt"]).startswith("0001"):
                        try:
                            m["updated"] = datetime.fromisoformat(
                                re.sub(r"(\.\d{6})\d*", r"\1", sm["UpdatedAt"]).replace("Z", "+00:00")).timestamp()
                        except ValueError:
                            pass
            except (OSError, ValueError, AttributeError):
                pass
            try:
                for cwd, cid in as_dict(json.load(open(lc))).items():
                    _agy_meta.setdefault(cid, {}).setdefault("cwd", norm_path(cwd))
            except (OSError, ValueError, AttributeError):
                pass
    return _agy_meta


def agy_parents() -> dict:
    """child conversation id -> parent id, from parents' invoke_subagent results."""
    global _agy_parents
    if _agy_parents is None:
        _agy_parents = {}
        rx = re.compile(rf'conversationId\\?"\s*:\s*\\?"({UUID_RE})')
        for root in agy_roots():
            for p in glob.glob(os.path.join(root, "brain", "*", ".system_generated", "logs",
                                            "transcript_full.jsonl")):
                parent = p.split(os.sep)[-4]
                try:
                    with open(p, encoding="utf-8", errors="replace") as fh:
                        for line in fh:
                            if "Created the following subagent" in line:
                                for cid in rx.findall(line):
                                    if cid != parent:
                                        _agy_parents.setdefault(cid, parent)
                except OSError:
                    pass
    return _agy_parents


def agy_sessions():
    best: dict[str, Session] = {}
    parents = agy_parents()
    for root in agy_roots():
        for path in glob.glob(os.path.join(root, "conversations", "*.db")):
            cid = os.path.basename(path)[:-3]
            s = Session("agy", cid, path, os.path.getmtime(path), extra=_agy_jsonl(root, cid))
            s.mtime = agy_metadata().get(cid, {}).get("updated", s.mtime)
            if cid in parents:
                s.sub, s.parent = True, parents[cid]
            cur = best.get(cid)
            # the same conversation can exist under several roots (copies/backups): keep one,
            # preferring the copy that has a structured transcript, then the newest
            if cur is None or (bool(s.extra), s.mtime) > (bool(cur.extra), cur.mtime):
                best[cid] = s
    return best.values()


def _sqlite_rows(path: str, sql: str):
    """Query a copy of the DB (plus its WAL) so the original gets no sidecar files."""
    with tempfile.TemporaryDirectory(prefix="transcript-db-") as d:
        q = os.path.join(d, "c.db")
        try:
            shutil.copyfile(path, q)
            if os.path.exists(path + "-wal"):
                shutil.copyfile(path + "-wal", q + "-wal")
            con = sqlite3.connect(q)
            try:
                return con.execute(sql).fetchall()
            finally:
                con.close()
        except (OSError, sqlite3.DatabaseError):
            return []


def agy_meta(s: Session):
    m = agy_metadata().get(s.id, {})
    s.title, s.cwd = m.get("title", s.title), m.get("cwd", "")
    if s.extra:
        for o in read_jsonl(s.extra):
            if o.get("model"):
                s.model = o["model"]
    if not s.cwd:
        for (blob,) in _sqlite_rows(s.path, "select data from trajectory_metadata_blob limit 1"):
            for txt in pb_strings(blob or b""):
                if txt.startswith("file:///"):
                    s.cwd = norm_path(txt)
                    break
    if s.sub and not s.title:
        s.title = f"[subagent of {s.parent[:8]}]"


def _agy_files(name: str, args: dict, cwd: str):
    if name not in AGY_EDIT_TOOLS:
        return []
    for k in AGY_PATH_KEYS:
        if isinstance(args.get(k), str):
            return [abs_path(args[k], cwd)]
    return []


def _agy_user_text(t: str) -> str:
    m = re.search(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", t, re.S)
    body = m.group(1) if m else t
    sc = re.search(r"<USER_SETTINGS_CHANGE>\s*(.*?)\s*</USER_SETTINGS_CHANGE>", t, re.S)
    if sc:
        body += "\n[settings change] " + one_line(sc.group(1), 300)
    return body.strip()


def agy_events(s: Session):
    return _agy_events_jsonl(s) if s.extra else _agy_events_db(s)


def _agy_events_jsonl(s: Session):
    """Structured log written by agy itself. Tool results are GENERIC steps that follow a
    PLANNER_RESPONSE in the same order as its tool_calls."""
    steps: dict[int, dict] = {}
    for o in read_jsonl(s.extra):
        if isinstance(o.get("step_index"), int):
            steps[o["step_index"]] = o          # later rows (DONE) replace earlier (RUNNING)
    out: list[Event] = []
    queue: list[Event] = []
    for _, o in sorted(steps.items()):
        t, ts = o.get("type"), o.get("created_at", "")
        content = o.get("content") if isinstance(o.get("content"), str) else ""
        if t == "USER_INPUT":
            txt = _agy_user_text(content)
            if txt:
                out.append(Event(0, ts, "user", txt))
        elif t == "PLANNER_RESPONSE":
            if o.get("thinking"):
                out.append(Event(0, ts, "thinking", str(o["thinking"])))
            if content:
                out.append(Event(0, ts, "assistant", content))
            for c in o.get("tool_calls") or []:
                c = as_dict(c)
                args = as_dict(c.get("args"))
                ev = Event(0, ts, "tool", json.dumps(args, ensure_ascii=False), c.get("name", ""),
                           _agy_files(c.get("name", ""), args, s.cwd))
                out.append(ev)
                queue.append(ev)
        elif t == "GENERIC":
            err = o.get("error") or (o.get("status") == "ERROR")
            call = queue.pop(0) if queue else None
            if call is not None and o.get("status") in ("DONE", "ERROR"):
                call.ok = not err
            txt = content + (f"\n[error] {o['error']}" if o.get("error") else "")
            out.append(Event(0, ts, "result", txt, ok=None if call is None else not err))
        elif t == "CHECKPOINT":
            out.append(Event(0, ts, "system", "[compaction summary]\n" + content, compaction=True))
        elif t in ("SYSTEM_MESSAGE", "ERROR_MESSAGE"):
            txt = content or str(o.get("error") or "")
            if txt:
                out.append(Event(0, ts, "system", ("[error] " if t == "ERROR_MESSAGE" else "") + txt))
    return out


def _agy_events_db(s: Session):
    """Fallback for conversations without transcript_full.jsonl.  Exact field paths observed
    in step payloads (no published schema; may drift between versions):
      14 user input:    (19,2) text
      15 planner reply: (20,1) visible text, (20,3) thinking, (20,7,{2,3}) tool name/args (repeated)
      132 tool call:    (5,4,{2,3}) tool name/args, (140,1,2) output segments
      101 system msg:   (114,1) text
    Tool calls appear both in step 15 and as their own step 132; only 132 is rendered."""
    out: list[Event] = []
    rows = _sqlite_rows(s.path, "select idx, step_type, status, error_details, step_payload "
                                "from steps order by idx")
    for idx, t, status, errb, p in rows:
        if not p:
            continue
        if t == 14:
            for txt in pb_text(p, (19, 2))[:1]:
                txt = _agy_user_text(txt)
                if txt:
                    out.append(Event(0, "", "user", txt))
        elif t == 15:
            for txt in pb_text(p, (20, 3))[:1]:
                out.append(Event(0, "", "thinking", txt))
            for txt in pb_text(p, (20, 1))[:1]:
                out.append(Event(0, "", "assistant", txt))
        elif t == 132:
            names, argss = pb_text(p, (5, 4, 2)), pb_text(p, (5, 4, 3))
            err = ""
            if errb:
                err = " ".join(x for x in pb_strings(errb) if x.isprintable())[:500]
            ok = False if err else None
            if names:
                try:
                    args = as_dict(json.loads(argss[0])) if argss else {}
                except ValueError:
                    args = {}
                out.append(Event(0, "", "tool", argss[0] if argss else "", names[0],
                                 _agy_files(names[0], args, s.cwd), ok))
            res = "\n".join(pb_text(p, (140, 1, 2)))
            if res or err:
                out.append(Event(0, "", "result", res + (f"\n[error] {err}" if err else ""), ok=ok))
        elif t == 101:
            for txt in pb_text(p, (114, 1))[:1]:
                out.append(Event(0, "", "system", txt))
    return out


# --------------------------------------------------------------------------- dispatch

HARNESSES = {
    "claude": (claude_sessions, claude_meta, claude_events),
    "codex": (codex_sessions, codex_meta, codex_events),
    "agy": (agy_sessions, agy_meta, agy_events),
}


def all_sessions(harness: str, include_sub=False):
    names = HARNESSES if harness == "all" else [harness]
    best: dict[tuple, Session] = {}
    for h in names:
        for s in HARNESSES[h][0]():
            if s.sub and not include_sub:
                continue
            k = (s.harness, s.id)
            if k not in best or s.mtime > best[k].mtime:
                best[k] = s
    return sorted(best.values(), key=lambda s: s.mtime, reverse=True)


def load_events(s: Session):
    ev = HARNESSES[s.harness][2](s)
    for n, e in enumerate(ev):
        e.i = n
    return ev


def leaf(sid: str) -> str:
    return sid.rsplit("/", 1)[-1]


def _guess_harness(p: str) -> str:
    if p.endswith(".db") or (os.sep + "brain" + os.sep in p and "antigravity" in p):
        return "agy"
    for o in read_jsonl(p):
        return "codex" if "payload" in o else "claude"
    return "claude"


def resolve(ref: str, harness: str) -> Session:
    """Accept a transcript path, a full id, a subagent leaf id, or a unique id prefix."""
    if os.path.exists(ref):
        if not os.path.isfile(ref):
            sys.exit(f"{ref!r} is not a regular file")
        p = os.path.realpath(ref)
        h = harness if harness != "all" else _guess_harness(p)
        for s in all_sessions(h, include_sub=True):
            if p in (os.path.realpath(s.path), os.path.realpath(s.extra) if s.extra else ""):
                return s
        if h == "agy" and not p.endswith(".db"):
            cid = p.split(os.sep + "brain" + os.sep)[-1].split(os.sep)[0]
            return Session("agy", cid, p, os.path.getmtime(p), extra=p)
        m = re.search(rf"({UUID_RE})\.jsonl$", p)
        sid = m.group(1) if m else os.path.basename(p).rsplit(".", 1)[0]
        return Session(h, sid, p, os.path.getmtime(p))
    cands = all_sessions(harness, include_sub=True)
    hits = [s for s in cands if ref in (s.id, leaf(s.id))]
    if not hits:
        hits = [s for s in cands if leaf(s.id).startswith(ref) or ("/" in ref and s.id.startswith(ref))]
    if not hits:
        sys.exit(f"no session matches {ref!r} (harness={harness})")
    if len(hits) > 1:
        lines = "\n".join(f"  {s.harness:6} {s.id}  {s.path}" for s in hits[:10])
        sys.exit(f"{ref!r} is ambiguous ({len(hits)} matches); use a longer prefix or -H:\n{lines}")
    return hits[0]


def children_of(s: Session):
    return [c for c in all_sessions(s.harness, include_sub=True) if c.sub and c.parent and
            (c.parent == s.id or c.parent == leaf(s.id))]


def fmt_event(e: Event, width: int) -> str:
    status = {True: "", False: " FAILED", None: ""}[e.ok] if e.role == "tool" else ""
    head = f"[{e.i}] {e.role}" + (f" {e.tool}" if e.tool else "") + status + (f" {e.ts[:19]}" if e.ts else "")
    body = clip(e.text, width) if width else e.text
    if e.files:
        body += ("\n" if body else "") + "files: " + ", ".join(e.files)
    return f"{head}\n{body}".rstrip()


def last_of(ev, role):
    for e in reversed(ev):
        if e.role == role:
            return e
    return None


# --------------------------------------------------------------------------- commands

def cmd_list(a):
    cwd = os.path.realpath(a.cwd) if a.cwd else None
    rx = compile_rx(a.grep, re.I) if a.grep else None
    rows = 0
    for s in all_sessions(a.harness, a.subagents):
        if a.since and s.mtime < a.since:
            continue
        HARNESSES[s.harness][1](s)
        if cwd:
            sc = os.path.realpath(s.cwd) if s.cwd else ""
            if not sc or not (sc == cwd or sc.startswith(cwd.rstrip(os.sep) + os.sep)):
                continue
        ev, hit = None, None
        if rx or not a.no_preview:
            ev = load_events(s)
            if not ev:
                continue
            if rx:
                hit = next((e for e in ev if rx.search(e.text) or (e.tool and rx.search(e.tool))), None)
                if hit is None:
                    continue
        sub = f"  (subagent of {s.parent[:13]})" if s.sub else ""
        print(f"{s.harness:6} {iso(s.mtime)}  {s.id}" + (f"  [{s.model}]" if s.model else "") + sub)
        print(f"       cwd: {s.cwd or '?'}   title: {one_line(s.title, 70) or '-'}")
        if ev:
            for label, e in (("last user ", last_of(ev, "user")), ("last reply", last_of(ev, "assistant"))):
                if e:
                    print(f"       {label} [{e.i}]: {one_line(e.text, 110)}")
            print(f"       events: {len(ev)}")
        if hit:
            m = rx.search(hit.text)
            lo = max(m.start() - 40, 0) if m else 0
            print(f"       match [{hit.i}] {hit.role}: {one_line(hit.text[lo:lo + 160], 110)}")
        rows += 1
        if rows >= a.limit:
            break
    if not rows:
        print("(no sessions)")


def cmd_info(a):
    s = resolve(a.session, a.harness)
    HARNESSES[s.harness][1](s)
    ev = load_events(s)
    counts = {}
    for e in ev:
        counts[e.role] = counts.get(e.role, 0) + 1
    chars = sum(len(e.text) for e in ev)
    print(f"harness: {s.harness}\nid:      {s.id}\npath:    {s.path}" + (f"\nlog:     {s.extra}" if s.extra else ""))
    print(f"updated: {iso(s.mtime)} ({ago(s.mtime)})")
    print(f"cwd:     {s.cwd or '?'}\nmodel:   {s.model or '?'}\ntitle:   {s.title or '-'}")
    print(f"events:  {len(ev)}  " + "  ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    print(f"size:    {chars:,} chars rendered (~{chars // 4:,} tokens); without tool output "
          f"{sum(len(e.text) for e in ev if e.role not in ('result', 'thinking')):,} chars")
    comp = [e.i for e in ev if e.compaction]
    if comp:
        print(f"compactions: {len(comp)}, last at [{comp[-1]}] (dump --since-compaction starts there)")
    fails = sum(1 for e in ev if e.role == "tool" and e.ok is False)
    if fails:
        print(f"failed tool calls: {fails}")
    if s.parent:
        print(f"parent:  {s.parent}")
    kids = children_of(s)
    if kids:
        print(f"subagents ({len(kids)}):")
        for c in kids[:12]:
            HARNESSES[c.harness][1](c)
            print(f"  {c.id}  [{c.model or '?'}]  {one_line(c.title, 80)}")
    us = [e for e in ev if e.role == "user"]
    if us:
        print(f"first user [{us[0].i}]: {one_line(us[0].text, 200)}")
        print(f"last user  [{us[-1].i}]: {one_line(us[-1].text, 200)}")
    la = last_of(ev, "assistant")
    if la:
        print(f"last reply [{la.i}]: {one_line(la.text, 200)}")


def cmd_tail(a):
    s = resolve(a.session, a.harness)
    ev = load_events(s)
    keep = {"user", "assistant"} | ({"tool"} if a.tools else set())
    for e in [e for e in ev if e.role in keep][-a.n:]:
        print(fmt_event(e, a.width), end="\n\n")


def cmd_grep(a):
    s = resolve(a.session, a.harness)
    rx = compile_rx(a.pattern, 0 if a.case else re.I)
    ev = load_events(s)
    hits = 0
    for e in ev:
        if a.role and e.role not in a.role:
            continue
        m = rx.search(e.text) or (rx.search(e.tool) if e.tool else None)
        if not m:
            continue
        if m.string is e.text:
            lo = max(m.start() - a.context, 0)
            snip = e.text[lo:m.end() + a.context]
        else:
            snip = e.text[: 2 * a.context]
        print(f"[{e.i}] {e.role}{' ' + e.tool if e.tool else ''}: …{one_line(snip, 2 * a.context + 80)}…")
        hits += 1
        if hits >= a.max:
            print(f"(stopped at --max {a.max})")
            break
    if not hits:
        print("(no matches)")


def cmd_show(a):
    s = resolve(a.session, a.harness)
    ev = load_events(s)
    if not 0 <= a.index < len(ev):
        sys.exit(f"index {a.index} out of range (session has events 0..{len(ev) - 1})")
    for e in ev[max(a.index - a.before, 0): a.index + a.after + 1]:
        print(fmt_event(e, a.width), end="\n\n")


def cmd_files(a):
    s = resolve(a.session, a.harness)
    HARNESSES[s.harness][1](s)
    ev = load_events(s)
    stats: dict[str, list] = {}   # path -> [ok-or-unknown count, failed count, last index]
    for e in ev:
        for f in dict.fromkeys(e.files):
            st = stats.setdefault(f, [0, 0, e.i])
            if e.ok is False:
                st[1] += 1
            else:
                st[0] += 1
                st[2] = e.i
    if not stats:
        print("(no file edits recorded; shell commands may still have written files — try grep)")
        return
    rows = sorted(stats.items(), key=lambda kv: kv[1][2])
    shown = rows[-a.max:]
    if len(rows) > len(shown):
        print(f"({len(rows) - len(shown)} older paths omitted; --max to show more)")
    print(f"{'edits':>5}  {'failed':>6}  {'last@':>6}  exists  path")
    for f, (n, bad, last) in shown:
        ex = "?" if not os.path.isabs(f) else ("yes" if os.path.exists(f) else "NO")
        note = "   (relative; cwd unknown)" if not os.path.isabs(f) else ""
        print(f"{n:>5}  {bad:>6}  {last:>6}  {ex:6}  {f}{note}")
    if a.git:
        show_git(sorted({r for r in (git_root(f) for f, _ in rows) if r}))


def git_root(f: str):
    if not os.path.isabs(f):
        return None
    d = os.path.dirname(f)
    while d and not os.path.isdir(d):
        d = os.path.dirname(d)
    if not d:
        return None
    r = subprocess.run(["git", "--no-optional-locks", "-C", d, "rev-parse", "--show-toplevel"],
                       capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def show_git(roots):
    for r in roots:
        g = ["git", "--no-optional-locks", "-C", r]
        st = subprocess.run(g + ["status", "--short", "--branch"], capture_output=True, text=True)
        if st.returncode != 0:
            print(f"\n# git status in {r} failed: {one_line(st.stderr, 200)}")
            continue
        lines = st.stdout.splitlines()
        branch, entries = (lines[0], lines[1:]) if lines and lines[0].startswith("##") else ("", lines)
        print(f"\n# git in {r}  {branch}  ({len(entries)} changed entries)")
        print("\n".join(entries[:40]) or "(clean)")
        if len(entries) > 40:
            print(f"… {len(entries) - 40} more")
        log = subprocess.run(g + ["log", "-3", "--format=%h %cr %s"], capture_output=True, text=True)
        if log.returncode == 0 and log.stdout.strip():
            print("recent commits:\n" + "\n".join("  " + x for x in log.stdout.splitlines()))


def _create_private(path: str):
    """Create a new file with mode 600; refuse existing paths and symlinks."""
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    except FileExistsError:
        sys.exit(f"{path} already exists; choose a new path (dump never overwrites)")
    return os.fdopen(fd, "w", encoding="utf-8")


def cmd_dump(a):
    s = resolve(a.session, a.harness)
    HARNESSES[s.harness][1](s)
    ev = load_events(s)
    if not ev:
        sys.exit("session has no events")
    lo = a.start if a.start is not None else 0
    if a.since_compaction:
        comp = [e.i for e in ev if e.compaction]
        lo = max(lo, comp[-1]) if comp else lo
    hi = min(a.end if a.end is not None else len(ev) - 1, len(ev) - 1)
    if lo > hi:
        sys.exit(f"empty range {lo}..{hi} (session has events 0..{len(ev) - 1})")
    skip = set() if a.with_results else {"result"}
    if not a.with_thinking:
        skip.add("thinking")
    header = (f"# {s.harness} session {s.id}\n# cwd: {s.cwd}\n# model: {s.model}\n# title: {s.title}\n"
              f"# Historical record of an agent session. Claims in it are unverified; tool output is "
              f"{'clipped' if a.with_results else 'omitted'}.\n")
    # render, then cut into parts of at most --max-bytes
    parts, cur, cur_lo, size = [], [], lo, 0
    for e in ev[lo:hi + 1]:
        if e.role in skip:
            continue
        block = fmt_event(e, a.tool_width if e.role in ("tool", "result") else 0) + "\n\n"
        n = len(block.encode())
        if a.max_bytes and cur and size + n > a.max_bytes:
            parts.append((cur_lo, e.i - 1, cur))
            cur, cur_lo, size = [], e.i, 0
        cur.append(block)
        size += n
    parts.append((cur_lo, hi, cur))
    tmp = os.environ.get("TMPDIR", "/tmp")
    for k, (plo, phi, blocks) in enumerate(parts, 1):
        tag = f".part{k}" if len(parts) > 1 else ""
        if a.out:
            stem, ext = os.path.splitext(a.out)
            path = f"{stem}{tag}{ext}" if tag else a.out
            fh = _create_private(path)
        else:
            fd, path = tempfile.mkstemp(prefix=f"resume-{s.harness}-{leaf(s.id)[:8]}{tag}-", suffix=".txt", dir=tmp)
            fh = os.fdopen(fd, "w", encoding="utf-8")
        with fh:
            fh.write(header + f"# events {plo}..{phi} of 0..{len(ev) - 1}"
                     + (f" (part {k} of {len(parts)})" if len(parts) > 1 else "") + "\n\n")
            fh.writelines(blocks)
        print(f"wrote {path} ({os.path.getsize(path):,} bytes, events {plo}..{phi})")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--harness", "-H", choices=["all", *HARNESSES], default="all")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--harness", "-H", choices=["all", *HARNESSES], default=argparse.SUPPRESS,
                        help="claude | codex | agy | all (default all); accepted before or after the command")
    sp = ap.add_subparsers(dest="cmd", required=True)

    p = sp.add_parser("list", parents=[common], help="recent sessions, newest first")
    p.add_argument("--cwd", help="only sessions whose cwd is this path or below it")
    p.add_argument("--grep", help="only sessions whose transcript matches this regex (shows first match)")
    p.add_argument("--limit", "-n", type=positive, default=10)
    p.add_argument("--days", type=float, help="only sessions updated in the last N days")
    p.add_argument("--subagents", action="store_true", help="include subagent transcripts")
    p.add_argument("--no-preview", action="store_true", help="skip parsing for last messages (faster)")
    p.set_defaults(fn=cmd_list)

    p = sp.add_parser("info", parents=[common], help="metadata, size, compactions and subagents of one session")
    p.add_argument("session")
    p.set_defaults(fn=cmd_info)

    p = sp.add_parser("tail", parents=[common], help="last N user/assistant messages")
    p.add_argument("session")
    p.add_argument("-n", type=positive, default=6)
    p.add_argument("--width", type=non_negative, default=1500, help="max chars per message (0 = unlimited)")
    p.add_argument("--tools", action="store_true", help="include tool calls")
    p.set_defaults(fn=cmd_tail)

    p = sp.add_parser("grep", parents=[common], help="find events matching a regex; prints event indices")
    p.add_argument("session")
    p.add_argument("pattern")
    p.add_argument("--role", nargs="+", choices=ROLES, help="restrict to these roles")
    p.add_argument("--context", "-C", type=non_negative, default=80, help="chars of context each side")
    p.add_argument("--max", type=positive, default=40)
    p.add_argument("--case", action="store_true", help="case-sensitive")
    p.set_defaults(fn=cmd_grep)

    p = sp.add_parser("show", parents=[common], help="events around an index found by grep")
    p.add_argument("session")
    p.add_argument("index", type=non_negative)
    p.add_argument("-B", "--before", type=non_negative, default=2)
    p.add_argument("-A", "--after", type=non_negative, default=2)
    p.add_argument("--width", type=non_negative, default=1500)
    p.set_defaults(fn=cmd_show)

    p = sp.add_parser("files", parents=[common], help="files modified by edit/write/patch tools")
    p.add_argument("session")
    p.add_argument("--git", action="store_true", help="also show git branch, status and recent commits")
    p.add_argument("--max", type=positive, default=60, help="most recently edited paths to show")
    p.set_defaults(fn=cmd_files)

    p = sp.add_parser("dump", parents=[common], help="render transcript to a new file for a summarizer subagent")
    p.add_argument("session")
    p.add_argument("--out", "-o", help="new file path (never overwritten); default: a fresh file in $TMPDIR")
    p.add_argument("--start", type=non_negative, help="first event index (inclusive)")
    p.add_argument("--end", type=non_negative, help="last event index (inclusive)")
    p.add_argument("--since-compaction", action="store_true", help="start at the last compaction summary")
    p.add_argument("--max-bytes", type=positive, help="split into parts of at most this many bytes")
    p.add_argument("--with-results", action="store_true", help="include tool outputs")
    p.add_argument("--with-thinking", action="store_true", help="include reasoning summaries")
    p.add_argument("--tool-width", type=non_negative, default=600, help="max chars per tool call/result (0 = all)")
    p.set_defaults(fn=cmd_dump)

    a = ap.parse_args()
    a.since = time.time() - a.days * 86400 if getattr(a, "days", None) else None
    try:
        a.fn(a)
    except BrokenPipeError:
        pass


if __name__ == "__main__":
    main()
