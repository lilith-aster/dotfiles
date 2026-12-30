#!/usr/bin/env bash
set -euo pipefail

REPO_URL="https://github.com/lilith-aster/harness-interactivity.git"
INSTALL_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/harness-interactivity"

for cmd in git node npm python3; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    echo "harness-interactivity: missing $cmd, skipping install" >&2
    exit 0
  fi
done

mkdir -p "$(dirname "$INSTALL_DIR")"
if [ ! -d "$INSTALL_DIR/.git" ]; then
  git clone --depth 1 "$REPO_URL" "$INSTALL_DIR"
else
  # 仅在工作区干净时快进更新，避免覆盖本地调试改动
  if [ -z "$(git -C "$INSTALL_DIR" status --porcelain)" ]; then
    git -C "$INSTALL_DIR" pull --ff-only || true
  fi
fi

LOCK_STAMP="$INSTALL_DIR/node_modules/.package-lock.sha256"
CUR_LOCK="$(sha256sum "$INSTALL_DIR/package-lock.json" | awk '{print $1}')"
if [ ! -d "$INSTALL_DIR/node_modules" ] || [ ! -f "$LOCK_STAMP" ] || [ "$(cat "$LOCK_STAMP")" != "$CUR_LOCK" ]; then
  (cd "$INSTALL_DIR" && npm ci --omit=dev)
  printf '%s\n' "$CUR_LOCK" > "$LOCK_STAMP"
fi

AGY_JSON="$(node "$INSTALL_DIR/manifest.js" agy)"
CODEX_JSON="$(node "$INSTALL_DIR/manifest.js" codex)"

python3 - "$HOME" "$AGY_JSON" "$CODEX_JSON" <<'PY'
import glob
import json
import os
import sys

home, agy_raw, codex_raw = sys.argv[1], sys.argv[2], sys.argv[3]
agy_fragment = json.loads(agy_raw)
codex_fragment = json.loads(codex_raw)

def load_json(path):
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        return {}
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)

def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)

def is_interactivity_entry(entry):
    if not isinstance(entry, dict):
        return False
    for h in entry.get("hooks", []):
        if isinstance(h, dict) and "harness-interactivity" in str(h.get("command", "")) and "hook.js" in str(h.get("command", "")):
            return True
    return False

# 1. Antigravity CLI (~/.gemini/config/hooks.json) and any T3 provider dirs
agy_targets = [os.path.join(home, ".gemini", "config", "hooks.json")]
for cfg_dir in sorted(glob.glob(os.path.join(home, ".t3", "userdata", "providers", "antigravity", "*", "config"))):
    if os.path.isdir(cfg_dir):
        agy_targets.append(os.path.join(cfg_dir, "hooks.json"))

for path in agy_targets:
    data = load_json(path)
    if data.get("interactivity") != agy_fragment["interactivity"]:
        data["interactivity"] = agy_fragment["interactivity"]
        write_json(path, data)
        os.chmod(path, 0o600)
        print(f"updated {path}")

# 2. Codex (~/.codex/hooks.json) — preserve all non-harness-interactivity hooks
codex_path = os.path.join(home, ".codex", "hooks.json")
data = load_json(codex_path)
hooks = data.setdefault("hooks", {})
changed = False
for event, new_entries in codex_fragment["hooks"].items():
    existing = hooks.get(event, [])
    kept = [e for e in existing if not is_interactivity_entry(e)]
    merged = kept + new_entries
    if merged != existing:
        hooks[event] = merged
        changed = True
if changed or not os.path.exists(codex_path):
    write_json(codex_path, data)
    print(f"updated {codex_path}")
PY
