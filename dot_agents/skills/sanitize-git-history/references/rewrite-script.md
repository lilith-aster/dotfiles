# `scripts/rewrite_history.py`

A wrapper around `git filter-branch` that applies an agreed sanitization plan in one pass. Options can come from a JSON config file, repeatable CLI flags, or both.

| Config key | CLI flag (repeatable) | Effect |
|---|---|---|
| `remove_paths` | `--remove-path` | Remove the path from every commit's tree (`--index-filter`); commits left empty are pruned (`--prune-empty`) |
| `strip_msg_regexes` | `--strip-msg-regex` | Remove matching lines from commit messages, plus trailing blank lines (`--msg-filter`) |
| `rewrite_authors` | `--rewrite-author` | `OLD=Name <email>`; `OLD` matches a name or an email, applied to both author and committer (`--env-filter`) |
| `drop_branches` | `--drop-branch` | Delete these local branches before the rewrite |
| `drop_ref_prefixes` | `--drop-ref-prefix` | Delete every ref under this prefix before the rewrite |
| `prune_worktrees` | `--prune-worktrees` | Remove linked worktrees before the rewrite |
| `gc` | `--gc` | Afterwards, delete `refs/original/`, expire reflogs, and run `git gc --prune=now --aggressive` |

Other flags: `--repo PATH` (default `.`), `--config FILE`, `--dry-run` (print the plan, change nothing). Tags are rewritten with `--tag-name-filter cat`.

## Example config

```json
{
  "remove_paths": ["notes/internal-plan.md", "scratch/"],
  "strip_msg_regexes": ["^Agent-Session:\\s*https://\\S+$"],
  "rewrite_authors": [
    "agent@localhost=Public Name <public@example.com>",
    "old-local-username=Public Name <public@example.com>"
  ],
  "drop_branches": ["old-experiment"],
  "drop_ref_prefixes": ["refs/<tool>/"],
  "prune_worktrees": true,
  "gc": true
}
```

```sh
python3 <skill-dir>/scripts/rewrite_history.py --repo . --config sanitize.json --dry-run
python3 <skill-dir>/scripts/rewrite_history.py --repo . --config sanitize.json
```

Keep the config file outside the repository (or delete it afterwards) so it is not committed — it names exactly what was removed.
