#!/usr/bin/env bash
# Everything that must pass before a change reaches riders. Prints PASS, or the step that failed.
#
#   scripts/check.sh          backend tests, sample rides, random-trip rules, page build, screen tests
#   scripts/check.sh --fast   backend tests, sample rides and rules only (~10 s; no browser)
#
# GitHub runs this on every pull request (.github/workflows/check.yml).
set -uo pipefail
cd "$(dirname "$0")/.."

if [[ -z "${PYTHON:-}" ]]; then
  if [[ -x .venv/bin/python ]]; then PYTHON="$PWD/.venv/bin/python"; else PYTHON=python3; fi
fi
export PYTHON
FAST=0; [[ "${1:-}" == "--fast" ]] && FAST=1
failed=()

step() {
  local name=$1; shift
  printf '\n━━ %s\n' "$name"
  local start=$SECONDS
  if "$@"; then
    printf '   ok (%ss)\n' $((SECONDS - start))
  else
    printf '   FAILED: %s\n' "$name"
    failed+=("$name")
  fi
}

need() {   # a clear message instead of a stack trace when a tool is missing
  "$PYTHON" -c "import pytest, yaml, hypothesis" 2>/dev/null || {
    echo "Missing test packages. Run: $PYTHON -m pip install -r requirements.txt -r tests/requirements.txt"; exit 2; }
  if (( ! FAST )); then
    [[ -d frontend/node_modules ]] || { echo "Run: npm --prefix frontend ci"; exit 2; }
    [[ -d tests/e2e/node_modules ]] || { echo "Run: npm --prefix tests/e2e ci && npx --prefix tests/e2e playwright install chromium"; exit 2; }
  fi
}
need

step "Backend tests, sample rides and random-trip rules (pytest)" "$PYTHON" -m pytest -q -p no:cacheprovider
if (( ! FAST )); then
  step "The page builds (vite)" npm --prefix frontend run build --silent
  step "Screen tests (Playwright)" bash -c 'cd tests/e2e && npx playwright test'
fi

printf '\n'
if (( ${#failed[@]} )); then
  printf 'FAIL — %s\n' "${failed[@]}"
  exit 1
fi
printf 'PASS — safe to ship\n'
