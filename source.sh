#!/usr/bin/env bash
# Checkout for a protected signing runner. Keep all app code except the six
# reviewed publisher modules off Python's import path.
set -euo pipefail
test "$(git rev-parse HEAD)" = "$GITHUB_SHA"
git clone --quiet --depth 1 --branch ultra --single-branch --no-checkout \
  https://github.com/mipmap-ai/t3code.git source
test "$(git -C source rev-parse HEAD)" = "$REVISION"
awk '{print "/" $2}' publisher.sha256 | git -C source sparse-checkout set --no-cone --stdin
git -C source checkout -q ultra
(
  cd source
  sha256sum --check --strict ../publisher.sha256
  diff -u <(awk '{print $2}' ../publisher.sha256 | sort) \
    <(find . -path ./.git -prune -o ! -type d -print | sed 's|^[.]/||' | sort)
  test -z "$(find mipmap -type l -print -quit)"
  test -z "$(git status --porcelain)"
)
