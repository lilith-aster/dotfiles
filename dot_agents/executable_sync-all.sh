#!/usr/bin/env bash
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROMPT="/sync-agent-config do it"

cd "$SCRIPT_DIR"

failures=0

confirm() {
  local prompt="${1:-是否进行？}"
  local default="${2:-}"
  local hint="[y/n]"

  if [[ "$default" =~ ^[Yy]$ ]]; then
    hint="[Y/n]"
  elif [[ "$default" =~ ^[Nn]$ ]]; then
    hint="[y/N]"
  fi

  while true; do
    read -r -p "$prompt $hint " answer
    # 如果直接回车且设置了默认值，则采用默认值
    answer="${answer:-$default}"

    case "$answer" in
      [yY]|[yY][eE][sS]) return 0 ;;
      [nN]|[nN][oO])     return 1 ;;
      *) echo "输入无效，请输入 y 或 n。" ;;
    esac
  done
}

run_harness() {
    local name="$1"
    shift
    echo "========================================"
    echo "Syncing: $name"
    echo "========================================"
    confirm || return 0
    if "$@"; then
        echo "[OK] $name"
    else
        local rc=$?
        echo "[FAIL] $name (exit code: $rc)" >&2
        failures=$((failures + 1))
    fi
    echo
}

run_harness "Antigravity (agy)" \
    agy -p "$PROMPT" \
    --model gemini-4-hydrogen-medium \
    --effort medium \
    --dangerously-skip-permissions

run_harness "Claude Code (claude)" \
    claude -p "$PROMPT" \
    --model claude-sonnet-5-5 \
    --effort medium \
    --dangerously-skip-permissions

run_harness "Codex (codex)" \
    codex exec \
    -m gpt-6.2-sol \
    -c 'model_reasoning_effort="medium"' \
    --dangerously-bypass-approvals-and-sandbox \
    --skip-git-repo-check \
    "$PROMPT"

# pi invokes skills as /skill:<name> and discovers them from ~/.agents/skills
run_harness "Pi (pi)" \
    pi -p "/skill:sync-agent-config do it" \
    --model deepseek/deepseek-flash \
    --thinking medium

if [ "$failures" -ne 0 ]; then
    echo "$failures harness(es) failed to sync." >&2
    exit 1
fi

echo "All harnesses synced successfully."
