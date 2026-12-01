#!/usr/bin/env python3
"""Configurable git history sanitizer for preparing repositories for public release."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path


def run(cmd: list[str], cwd: Path, check: bool = True, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    return subprocess.run(cmd, cwd=cwd, text=True, capture_output=True, check=check, env=merged_env)


def parse_author_rule(rule: str) -> tuple[str, str, str]:
    if "=" not in rule:
        raise ValueError(f"invalid --rewrite-author rule (expected OLD=Name <email>): {rule}")
    old, new = rule.split("=", 1)
    m = re.match(r"^\s*(.+?)\s*<([^<>]+)>\s*$", new)
    if not m:
        raise ValueError(f"invalid target identity (expected 'Name <email>'): {new}")
    return old.strip(), m.group(1).strip(), m.group(2).strip()


def load_config(path: Path | None) -> dict:
    if not path:
        return {}
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError("config file must contain a JSON object")
    return data


def merge_options(args: argparse.Namespace, cfg: dict) -> dict:
    return {
        "repo": Path(args.repo).resolve(),
        "remove_paths": list(dict.fromkeys([*cfg.get("remove_paths", []), *args.remove_path])),
        "strip_msg_regexes": list(dict.fromkeys([*cfg.get("strip_msg_regexes", []), *args.strip_msg_regex])),
        "rewrite_authors": [parse_author_rule(r) for r in [*cfg.get("rewrite_authors", []), *args.rewrite_author]],
        "drop_branches": list(dict.fromkeys([*cfg.get("drop_branches", []), *args.drop_branch])),
        "drop_ref_prefixes": list(dict.fromkeys([*cfg.get("drop_ref_prefixes", []), *args.drop_ref_prefix])),
        "prune_worktrees": bool(args.prune_worktrees or cfg.get("prune_worktrees", False)),
        "gc": bool(args.gc or cfg.get("gc", False)),
        "dry_run": bool(args.dry_run),
    }


def list_refs(repo: Path) -> list[str]:
    res = run(["git", "for-each-ref", "--format=%(refname)"], repo)
    return [line.strip() for line in res.stdout.splitlines() if line.strip()]


def list_linked_worktrees(repo: Path) -> list[Path]:
    res = run(["git", "worktree", "list", "--porcelain"], repo)
    paths: list[Path] = []
    for line in res.stdout.splitlines():
        if line.startswith("worktree "):
            wt = Path(line[len("worktree "):].strip()).resolve()
            if wt != repo:
                paths.append(wt)
    return paths


def build_index_filter(remove_paths: list[str]) -> str | None:
    if not remove_paths:
        return None
    quoted = " ".join(shlex.quote(p) for p in remove_paths)
    return f"git rm -r -f --cached --ignore-unmatch -- {quoted}"


def build_env_filter(rules: list[tuple[str, str, str]]) -> str | None:
    if not rules:
        return None
    blocks: list[str] = []
    for old, name, email in rules:
        q_old = shlex.quote(old)
        q_name = shlex.quote(name)
        q_email = shlex.quote(email)
        blocks.append(
            f'if [ "$GIT_AUTHOR_NAME" = {q_old} ] || [ "$GIT_AUTHOR_EMAIL" = {q_old} ]; then\n'
            f"  export GIT_AUTHOR_NAME={q_name}\n"
            f"  export GIT_AUTHOR_EMAIL={q_email}\n"
            f"fi\n"
            f'if [ "$GIT_COMMITTER_NAME" = {q_old} ] || [ "$GIT_COMMITTER_EMAIL" = {q_old} ]; then\n'
            f"  export GIT_COMMITTER_NAME={q_name}\n"
            f"  export GIT_COMMITTER_EMAIL={q_email}\n"
            f"fi"
        )
    return "\n".join(blocks)


def write_msg_filter_script(tmpdir: Path, regexes: list[str]) -> Path | None:
    if not regexes:
        return None
    script = tmpdir / "msg_filter.py"
    script.write_text(
        "import json, re, sys\n"
        f"patterns = [re.compile(p) for p in {json.dumps(regexes)}]\n"
        "msg = sys.stdin.read()\n"
        "lines = [l for l in msg.splitlines() if not any(p.match(l) for p in patterns)]\n"
        "while lines and not lines[-1].strip():\n"
        "    lines.pop()\n"
        "sys.stdout.write(('\\n'.join(lines) + '\\n') if lines else '')\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def main() -> int:
    parser = argparse.ArgumentParser(description="Sanitize git history for public release.")
    parser.add_argument("--repo", default=".", help="Path to git repository (default: .)")
    parser.add_argument("--config", type=Path, help="Optional JSON configuration file")
    parser.add_argument("--remove-path", action="append", default=[], help="Path to purge from all commits")
    parser.add_argument("--strip-msg-regex", action="append", default=[], help="Regex of commit message lines to strip")
    parser.add_argument("--rewrite-author", action="append", default=[], help="Rule OLD=Name <email>")
    parser.add_argument("--drop-branch", action="append", default=[], help="Local branch to delete before rewrite")
    parser.add_argument("--drop-ref-prefix", action="append", default=[], help="Ref prefix to delete (e.g. refs/codex/)")
    parser.add_argument("--prune-worktrees", action="store_true", help="Remove linked worktrees before rewrite")
    parser.add_argument("--gc", action="store_true", help="Expire reflogs and run aggressive git gc after rewrite")
    parser.add_argument("--dry-run", action="store_true", help="Show planned actions without modifying the repo")
    args = parser.parse_args()

    cfg = load_config(args.config)
    opts = merge_options(args, cfg)
    repo: Path = opts["repo"]

    status = run(["git", "status", "--porcelain"], repo)
    if status.stdout.strip():
        print("Error: working tree is not clean. Commit or stash changes first.", file=sys.stderr)
        return 1

    all_refs = list_refs(repo)
    matching_prefix_refs = [r for r in all_refs if any(r.startswith(p) for p in opts["drop_ref_prefixes"])]
    linked_worktrees = list_linked_worktrees(repo) if opts["prune_worktrees"] else []

    if opts["dry_run"]:
        print(json.dumps({
            "repo": str(repo),
            "remove_paths": opts["remove_paths"],
            "strip_msg_regexes": opts["strip_msg_regexes"],
            "rewrite_authors": opts["rewrite_authors"],
            "drop_branches": opts["drop_branches"],
            "drop_refs": matching_prefix_refs,
            "prune_worktrees": [str(w) for w in linked_worktrees],
            "gc": opts["gc"],
        }, indent=2, ensure_ascii=False))
        return 0

    for wt in linked_worktrees:
        print(f"Removing linked worktree: {wt}")
        run(["git", "worktree", "remove", str(wt)], repo)

    for branch in opts["drop_branches"]:
        ref = f"refs/heads/{branch}"
        if ref in all_refs:
            print(f"Deleting branch: {branch}")
            run(["git", "branch", "-D", branch], repo)

    for ref in matching_prefix_refs:
        print(f"Deleting ref: {ref}")
        run(["git", "update-ref", "-d", ref], repo)

    with tempfile.TemporaryDirectory() as td:
        tmpdir = Path(td)
        cmd = ["git", "filter-branch", "-f"]
        idx_filter = build_index_filter(opts["remove_paths"])
        if idx_filter:
            cmd += ["--index-filter", idx_filter, "--prune-empty"]
        env_filter = build_env_filter(opts["rewrite_authors"])
        if env_filter:
            cmd += ["--env-filter", env_filter]
        msg_script = write_msg_filter_script(tmpdir, opts["strip_msg_regexes"])
        if msg_script:
            cmd += ["--msg-filter", f"{shlex.quote(sys.executable)} {shlex.quote(str(msg_script))}"]

        if len(cmd) > 3:
            cmd += ["--tag-name-filter", "cat", "--", "--all"]
            print("Running git filter-branch...")
            res = run(cmd, repo, env={"FILTER_BRANCH_SQUELCH_WARNING": "1"})
            if res.stdout:
                print(res.stdout.strip())
        else:
            print("No commit rewrite filters specified; skipping git filter-branch.")

    if opts["gc"]:
        for ref in list_refs(repo):
            if ref.startswith("refs/original/"):
                run(["git", "update-ref", "-d", ref], repo)
        orig_head = repo / ".git" / "ORIG_HEAD"
        if orig_head.exists():
            orig_head.unlink()
        print("Expiring reflogs and running git gc --prune=now --aggressive...")
        run(["git", "reflog", "expire", "--expire=now", "--all"], repo)
        run(["git", "gc", "--prune=now", "--aggressive"], repo)

    print("Done.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
