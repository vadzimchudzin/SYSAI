#!/usr/bin/env bash
# Applies .patches/*.patch of this branch in order, one commit each (message from the matching .msg), then removes them.
# Run from the repository root on branch feat/siyai-employee-a2a-tenders:  bash scripts/apply_patches.sh && git push
set -euo pipefail
shopt -s nullglob
for p in .patches/*.patch; do
  m="${p%.patch}.msg"
  git apply --whitespace=nowarn "$p"
  git rm -q "$p"; [ -f "$m" ] && cp "$m" /tmp/sysai_msg && git rm -q "$m" || echo "chore: apply $(basename "$p")" > /tmp/sysai_msg
  git add -A
  git commit -q -F /tmp/sysai_msg
  echo "applied $p"
done
