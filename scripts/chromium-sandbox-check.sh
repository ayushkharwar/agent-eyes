#!/usr/bin/env bash
# Read-only Chromium sandbox diagnostics for Ubuntu 23.10+ (AppArmor user namespaces).
# This script never uses root, never modifies AppArmor, and never launches a browser.
# It prints what blocks the sandbox and points at supported remediations:
#   1. Use a Chromium build packaged with an AppArmor profile that grants userns
#      (for example the distribution's google-chrome or chromium package).
#   2. Or use the isolated Blood Browser Docker image (see docs/SECURITY.md).
# Global AppArmor protections must stay enabled. Do not disable userns restrictions.
set -u

echo "== kernel settings"
for k in kernel.apparmor_restrict_unprivileged_userns kernel.unprivileged_userns_clone; do
  v=$(sysctl -n "$k" 2>/dev/null || echo "unknown")
  echo "$k = $v"
done

echo "== unprivileged user namespace probe (non-root)"
errf=$(mktemp -t ae-userns-probe.XXXXXX) || exit 1
trap 'rm -f "$errf"' EXIT
if unshare -U -r true 2>"$errf"; then
  echo "unshare -U -r: ok"
else
  echo "unshare -U -r: blocked ($(head -c 120 "$errf"))"
fi

echo "== candidate browser binaries and AppArmor coverage"
found=""
for b in "${CHROME_BIN:-}" "$HOME/tools/cft/chrome-linux64/chrome" \
         $HOME/.cache/ms-playwright/chromium-*/chrome-linux*/chrome \
         /opt/google/chrome/chrome /usr/lib/chromium/chromium /usr/lib/chromium-browser/chromium-browser; do
  [ -n "$b" ] && [ -x "$b" ] || continue
  found=1
  cov="no profile mentions this path"
  if grep -RqsF "$b" /etc/apparmor.d 2>/dev/null; then
    cov="an AppArmor profile references this path"
  fi
  echo "$b: $cov"
done
[ -n "$found" ] || echo "no browser binary found"

echo "== recommendation"
echo "If the probe is blocked and the binary has no profile, use a packaged browser with a"
echo "shipped AppArmor profile, or select --browser blood for the"
echo "isolated Blood container. Do not run browser binaries as root and do not disable"
echo "AppArmor userns restrictions. Policy changes are outside this project's scope."
