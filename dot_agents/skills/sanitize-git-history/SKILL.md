---
name: sanitize-git-history
description: Use when rewriting git history — purging files or secrets from past commits, normalizing author/committer identities, stripping commit-message trailers, or preparing a private repository for public release. Covers a full-repository audit (including a local-model scan of all history for credentials, PII and account names), confirming scope with the user, a filter-branch helper script, and post-rewrite verification.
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
- **Content across history**: run the scanner described below for credentials, PII, hostnames and account names.
- **Current files that are fine historically but wrong for the new audience**: agent instruction files describing internal workflows or stale state, a README in a language that doesn't suit the intended readers, placeholder license or packaging metadata.

### Scanning history content

```sh
uv run <skill-dir>/scripts/scan_sensitive.py <repo> --out <dir-outside-repo>/findings.json
```

The script reads every blob, commit and tag reachable from any ref and combines two local models (`Tamarillo/pii-secrets-guard-base` for credentials and PII, `CobuildX-AI/cbx-secrets-detector-32M` as a second opinion on credentials) with regexes for private IPs, internal hostnames, home paths and emails. The repository stays on the machine. The first run downloads about 1.4 GB of model weights and dependencies; a repository of a few hundred objects takes under half a minute on a GPU and a few minutes on CPU.

Its output is a candidate list to triage, not a verdict:

- Work from stdout, where credentials are masked. The JSON report holds raw values with their object locations; consult single entries when needed and delete it when the task ends.
- Expect noise, especially fragments and hashes in asset manifests, documented example addresses, and public names such as `noreply@` addresses. Group by file and label before presenting findings.
- Recall is good for credentials and PII but weak for bare account names and public-looking hostnames. Once the audit reveals the user's own names, handles and domains, search history for those literally (`git log --all -S<string>`, `git log --all --grep=<string>`).
- Skipped objects (binaries, lockfiles, minified bundles, files over `--max-bytes`) are listed on stderr; glance through them for anything that deserves a manual look.
- If `gitleaks` is installed, `gitleaks git <repo> --log-opts=--all` is a cheap extra pass.

A live credential found in history needs rotation regardless of the rewrite. Report it to the user as such, especially if the repository has ever been pushed.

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
- A repeat of the history scan and literal searches from the audit — no remaining private strings.
- `git status -s` — clean.

Then report the results to the user. Pushing (usually a force-push) is a separate step that needs the user's go-ahead.
