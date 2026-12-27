#!/usr/bin/env bash
# Run before every push: the CI checks that need no Docker and no browser. When all pass, the checked files (the git tree
# of HEAD) are recorded, and .githooks/pre-push lets exactly those files through. CI stays the full check.
#   scripts/check-local.sh
set -u
if [ -z "${CHECK_LOCAL_CLEAN:-}" ]; then   # start again without the caller's variables, so no test can find a real key
  keep=(CHECK_LOCAL_CLEAN=1)
  for name in PATH HOME TMPDIR LANG USER HTTPS_PROXY HTTP_PROXY NO_PROXY https_proxy http_proxy no_proxy SSL_CERT_FILE \
    NODE_EXTRA_CA_CERTS REQUESTS_CA_BUNDLE PIP_CERT PLAYWRIGHT_BROWSERS_PATH; do
    [ -n "${!name:-}" ] && keep+=("$name=${!name}")
  done
  exec env -i "${keep[@]}" bash "$0" "$@"
fi
cd "$(dirname "$0")/.." || exit 1
record="$(cd "$(git rev-parse --git-common-dir)" && pwd)/checked-trees"
tree=$(git rev-parse 'HEAD^{tree}') || exit 1
tmp=$(mktemp -d) && trap 'rm -rf "$tmp"' EXIT
failed=0

if [ -n "$(git status --porcelain)" ]; then
  git status --short | head -20
  echo "FAILED: commit or remove these files first. Only committed files are pushed, so only they can be checked."; exit 1
fi
# Switch the guard on for this clone. It is copied, so that it also guards branches from before it existed.
hook="$(git rev-parse --git-common-dir)/hooks/pre-push"
if [ -n "$(git config core.hooksPath)" ]; then echo "NOTE: git's core.hooksPath is set, so the push guard is off in this clone. Not changed."
elif [ -e "$hook" ] && ! grep -q 'scripts/check-local.sh' "$hook"; then echo "NOTE: $hook is another hook, so the push guard is off in this clone. Not changed."
else mkdir -p "${hook%/*}" && cp .githooks/pre-push "$hook"; fi

run() {   # run NAME COMMAND...: the output is shown only when the command fails
  local name=$1; shift
  if "$@" > "$tmp/log" 2>&1; then echo "ok       $name"
  else tail -40 "$tmp/log"; echo "FAILED   $name"; failed=1; fi
}
not_run() { echo "NOT RUN  $1" >> "$tmp/not-run"; }
secrets() {
  if ! gitleaks git --help > /dev/null 2>&1; then not_run "gitleaks (not installed, or too old)"
  elif ! git rev-parse -q --verify origin/main > /dev/null; then not_run "gitleaks (no origin/main to compare with)"
  else run "no secrets in the new commits (gitleaks)" gitleaks git --no-banner --redact --log-opts=origin/main..HEAD .; fi
}

live_skipped() {   # importing them reads .env files and could then call paid APIs, so: no home, an empty folder and switched off
  local root=$PWD; mkdir "$tmp/empty"
  (cd "$tmp/empty" && HOME="$tmp/empty" CROSSVET_LIVE=0 "$root/.venv/bin/python" -m pytest -q -rs -p no:cacheprovider --rootdir "$root" "$root/tests/live")
}
light_commands() {   # without keys, home or settings, as in CI
  mkdir "$tmp/new-user"; cd "$tmp/new-user" || return 1
  export HOME=$PWD; "$tmp/light/bin/crossvet" --version && "$tmp/light/bin/crossvet" chat --version || return 1
  "$tmp/light/bin/crossvet" chat route "Fix the race condition in this Go worker pool" || [ $? -eq 1 ]
}
light() {   # the base install, as a new user gets it
  uv build -q --wheel --out-dir "$tmp/dist" && uv venv -q "$tmp/light" &&
    uv pip install -q --python "$tmp/light/bin/python" "$tmp"/dist/*.whl pytest &&
    (light_commands) && "$tmp/light/bin/python" -m pytest -q -p no:cacheprovider tests/unit
}

not_run "the push guard's own test (it pushes between throwaway folders, and this script pushes nothing)"
run "install" uv sync --locked --all-extras
run "lint" uvx ruff@0.17.4 check src tests
run "unit tests" uv run pytest tests/unit -q
run "live tests are skipped" live_skipped
run "unit tests on the light install" light
secrets
not_run "the other Python versions"
not_run "container test (needs Docker), SBOM"

cat "$tmp/not-run"
if [ "$(git rev-parse 'HEAD^{tree}')" != "$tree" ] || [ -n "$(git status --porcelain)" ]; then
  git status --short | head -20; echo "FAILED   files changed while the checks ran"; failed=1
fi
[ "$failed" = 0 ] || { echo "Not ready to push."; exit 1; }
echo "$tree" >> "$record"
echo "Passed. These files can be pushed; what was not run is left to CI."
