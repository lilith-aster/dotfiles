---
name: sanitize-git-history
description: Use when rewriting git history — purging files or secrets from past commits, normalizing author/committer identities, stripping commit-message trailers, or preparing a private repository for public release. Covers a full-repository audit, confirming scope with the user, a filter-branch helper script, and post-rewrite verification.
---

# Sanitize Git History

## Mental model

A history rewrite does not edit commits; it creates new ones and moves refs to them. The old commits keep existing for as long as **anything** can still reach them: another branch, a tag, a hidden ref under `refs/`, a linked worktree's `HEAD`, the reflog, or `refs/original/` left behind by `filter-branch`. A sanitization is therefore only complete when two things are true:

1. every ref that will survive has been rewritten, and
2. nothing else still points at the old graph, so `gc` can actually drop it.

Once the result is pushed or the old objects are pruned, the change is effectively irreversible. That is why the work is shaped as **audit → agree on scope → back up → rewrite → verify**, with the user deciding scope.

## 1. Audit the whole repository

Look across all refs, worktrees, and history — the current branch's `HEAD` shows only a slice.

- **Refs**: `git show-ref` and `git branch -a` reveal feature branches, tags, and tool-created hidden refs (for example a namespace such as `refs/<tool>/...`).
- **Worktrees**: `git worktree list`. A linked worktree, especially a detached one outside the main directory, keeps its commits reachable and survives the rewrite untouched.
- **Every file ever committed**: `git log --all --pretty=format: --name-only | sort -u`. Look for internal notes, plans, scratch files, credentials, `.env`-style files.
- **Commit metadata**: `git log --all --format="%H %an <%ae> | %cn <%ce> | %s%n%b"`. Look for agent or machine-local identities (e.g. `<agent>@localhost`), session-link trailers, and private URLs in message bodies.
- **Content of tracked files**: search history for home-directory paths, private IPs, tokens, personal email addresses.
- **Current files that are fine historically but wrong for the new audience**: agent instruction files describing internal workflows or stale state, a README in a language that doesn't suit the intended readers, placeholder license or packaging metadata.

## 2. Agree on scope with the user

Present the findings and let the user decide each of these explicitly; when an item is ambiguous, ask.

1. **Paths to purge** from all commits, and whether to save copies outside the repo first (the agent's own storage directory or a location the user names).
2. **Commit-message lines to strip** (as regexes).
3. **Identity normalization**: which author/committer names or emails map to which public `Name <email>`.
4. **Refs and worktrees**: which branches and tags survive the rewrite, and which branches, hidden refs, and worktrees are deleted.
5. **Follow-up edits** to current files (instruction files, README split or translation, license/packaging metadata), and whether a release tag should move to include them.

## 3. Rewrite

The order matters because of the mental model above: anything still pointing at old commits when you `gc` keeps them alive.

1. **Back up** the files the user wants to keep.
2. **Remove** the agreed-upon branches, hidden refs, and linked worktrees.
3. **Rewrite** with `scripts/rewrite_history.py`, a wrapper around `git filter-branch` that in one pass removes paths from every tree and prunes commits left empty, maps identities, strips message lines, and rewrites tags. Run it with `--dry-run` first and show the plan to the user. Usage and config format: [references/rewrite-script.md](references/rewrite-script.md).
4. **Purge leftovers**: delete `refs/original/*` and `.git/ORIG_HEAD`, then `git reflog expire --expire=now --all` and `git gc --prune=now --aggressive` (the script's `--gc` does this).
5. **Commit the follow-up edits** on the target branch; if a release tag should include them, move it with `git tag -f <tag>`.

## 4. Verify before pushing

The rewrite is done when each check below shows only what the user agreed to:

- `git show-ref` — only the intended branches and tags.
- `git worktree list` — no stale worktrees.
- `git log --all --format="%h %an <%ae> | %cn <%ce> | %s"` — only expected identities, and a plausible commit count.
- `git log --all --pretty=format: --name-only | sort -u` — none of the purged paths.
- A repeat of the content searches from the audit — no remaining private strings.
- `git status -s` — clean.

Then report the results to the user. Pushing (usually a force-push) is a separate step that needs the user's go-ahead.
