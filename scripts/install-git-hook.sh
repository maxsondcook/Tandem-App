#!/usr/bin/env bash
# Optional: run the fast check (pytest, ~10 s) before every `git push` from this laptop.
# Skip it once with: git push --no-verify
set -euo pipefail
cd "$(dirname "$0")/.."
hook=.git/hooks/pre-push
cat > "$hook" <<'HOOK'
#!/usr/bin/env bash
exec "$(git rev-parse --show-toplevel)/scripts/check.sh" --fast
HOOK
chmod +x "$hook"
echo "Installed $hook"
