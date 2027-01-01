#!/usr/bin/env bash
# Makes a TPCloud release in one command, from any machine with git and gh (Mac or Linux).
#
#   cli/release.sh            the next patch version (0.5.9 → 0.5.10)
#   cli/release.sh minor      the next minor version (0.5.9 → 0.6.0)
#   cli/release.sh 0.6.0      that version
#   cli/release.sh --retry    reruns only the jobs that failed in the last release run
#   cli/release.sh --watch    follows the last release run
#   cli/release.sh --check    only the checks below, nothing changed or published
#
# It checks what used to break releases before anything is published (uncommitted or untracked
# files the build would leave out, npm lockfiles missing the Linux packages the build needs,
# external modules that no longer build with web/ui), bumps cli/Cargo.toml and cli/Cargo.lock together, commits «chore: release tpcloud X.Y.Z»,
# pushes, and runs .github/workflows/release.yml with that version. The workflow creates the tag
# only when the release is published: a failed build leaves no tag, so after a fix you run the
# same command with the same version again (no new patch number per failure).
set -euo pipefail

repo="$(cd "$(dirname "$0")/.." && pwd)"
cd "$repo"
say() { printf '  %s\n' "$*"; }
die() { printf '  ✗ %s\n' "$*" >&2; exit 1; }
command -v gh >/dev/null || die "gh (GitHub's command) isn't installed"

last_run() { gh run list --workflow release.yml --limit 1 --json databaseId --jq '.[0].databaseId'; }

watch() {
  local id="$1" version="${2:-}"
  say "Following the build: $(gh run view "$id" --json url --jq .url)"
  if gh run watch "$id" --exit-status --interval 20 >/dev/null; then
    [[ -n "$version" ]] && say "✓ TPCloud $version is out: $(gh release view "v$version" --json url --jq .url)"
    [[ -z "$version" ]] && say "✓ The run finished"
    say "Machines pick it up with \`tpcloud update\` (a host also from its Server screen)."
  else
    printf '\n'
    gh run view "$id" --log-failed 2>/dev/null | tail -30 || true
    printf '\n'
    say "✗ The build failed, and no tag or release was made."
    say "  A busy download or a missing macOS runner: cli/release.sh --retry"
    say "  A real error: fix it, commit, and run cli/release.sh ${version:-<version>} again."
    exit 1
  fi
}

check_only=false
[[ "${1:-}" == --check ]] && { check_only=true; shift; }

case "${1:-}" in
  --retry)
    id="$(last_run)"
    gh run rerun "$id" --failed
    sleep 5
    watch "$id"
    exit 0 ;;
  --watch)
    watch "$(last_run)"
    exit 0 ;;
  -h|--help)
    sed -n '2,17p' "$0" | sed 's/^# \{0,1\}//'
    exit 0 ;;
esac

# ── Where we are ──
[[ "$(git rev-parse --abbrev-ref HEAD)" == main ]] || die "releases are made from main"
git fetch -q origin main --tags
[[ -z "$(git status --porcelain --untracked-files=no)" ]] || die "there are uncommitted changes: commit them (or stash) first"
behind="$(git rev-list --count HEAD..origin/main)"
[[ "$behind" == 0 ]] || die "main is $behind commit(s) behind origin: git pull --rebase origin main"

current="$(sed -n 's/^version = "\(.*\)"/\1/p' cli/Cargo.toml | head -1)"
IFS=. read -r major minor patch <<<"$current"
case "${1:-patch}" in
  patch) next="$major.$minor.$((patch + 1))" ;;
  minor) next="$major.$((minor + 1)).0" ;;
  major) next="$((major + 1)).0.0" ;;
  [0-9]*.[0-9]*.[0-9]*) next="${1#v}" ;;
  *) die "${1}? a version (0.6.0), patch, minor, --retry or --watch" ;;
esac
released() { gh release view "v$1" >/dev/null 2>&1; }
# The version already in Cargo.toml was never released (its build failed): a retry after a fix,
# asked for by its number or with no argument.
if [[ -z "${1:-}" || "${1:-}" == "$current" ]] && ! released "$current" && ! git rev-parse -q --verify "refs/tags/v$current" >/dev/null; then
  next="$current"
fi
released "$next" && die "v$next is released already"
git rev-parse -q --verify "refs/tags/v$next" >/dev/null && die "a tag v$next exists without a release (from the old flow): pick the next version"

# ── What used to break a release, found here in seconds ──
# The runtime is built from the files git tracks: a new file never `git add`ed is left out.
untracked="$(git ls-files --others --exclude-standard -- services web cli desktop)"
[[ -z "$untracked" ]] || die "these files aren't in git and the build would leave them out (git add them, or ignore them):
$untracked"
# npm ci in node:20-alpine needs each native package's musl builds for both architectures.
for lock in web/*/package-lock.json; do
  families="$(grep -o '"node_modules/[^"]*-linux-[^"]*-musl"' "$lock" | sed 's/-linux-.*//; s/"node_modules\///' | sort -u)"
  for f in $families; do
    for arch in x64 arm64; do
      grep -q "\"node_modules/$f-linux-$arch-musl\"" "$lock" \
        || die "$lock lacks $f-linux-$arch-musl (regenerate it with a full npm install in node:20-alpine)"
    done
  done
done
# External modules are built from web/ui too: a component taken out or renamed there breaks their next
# build. Each one checked out beside this repo is built, somewhere else, with what's about to go out.
for module in ../*/tpcloud-module.json; do
  page="$(dirname "$module")/web-src"
  [[ -f "$page/vite.config.js" ]] || continue
  name="$(basename "$(dirname "$module")")"
  [[ -d "$page/node_modules" ]] || { say "· $name isn't checked: run npm ci in its web-src"; continue; }
  out="$(mktemp -d)"
  log="$(cd "$page" && TPCLOUD_UI="$repo/web/ui" npx vite build --outDir "$out" --emptyOutDir --logLevel error 2>&1)" \
    || { rm -rf "$out"; die "$name doesn't build with this web/ui:
$log"; }
  rm -rf "$out"
  say "✓ $name builds"
done
# There's no tphome checkout to check here: the build takes tphome's main as it is.

if $check_only; then
  say "✓ Ready to release TPCloud $next (now $current)"
  exit 0
fi

# ── Bump, push, build ──
unpushed="$(git rev-list --count origin/main..HEAD)"
printf '\n'
say "TPCloud $current → $next"
[[ "$unpushed" == 0 ]] || { say "These commits go up with it:"; git log --oneline origin/main..HEAD | sed 's/^/    /'; }
if [[ -t 0 ]]; then
  read -r -p "  Release it? [Y/n] " answer
  [[ -z "$answer" || "$answer" == [yYsS]* ]] || die "nothing was changed"
fi

if [[ "$next" != "$current" ]]; then
  perl -0pi -e 's/^version = "[^"]*"/version = "'"$next"'"/m' cli/Cargo.toml
  perl -0pi -e 's/(name = "tpcloud"\nversion = ")[^"]*/${1}'"$next"'/' cli/Cargo.lock
  toml="$(sed -n 's/^version = "\(.*\)"/\1/p' cli/Cargo.toml | head -1)"
  lock="$(awk '/^name = "tpcloud"$/ { getline; gsub(/version = |"/, ""); print; exit }' cli/Cargo.lock)"
  [[ "$toml" == "$next" && "$lock" == "$next" ]] || { git checkout -- cli/Cargo.toml cli/Cargo.lock; die "the bump didn't take (Cargo.toml $toml, Cargo.lock $lock)"; }
  git commit -qm "chore: release tpcloud $next" cli/Cargo.toml cli/Cargo.lock
fi
git push -q origin main
sha="$(git rev-parse HEAD)"

gh workflow run release.yml --ref main -f version="$next"
# The run appears a moment later: the one for this commit. (Filtered here, not with `--event`:
# GitHub's event filter leaves out the newest runs.)
id=""
for _ in $(seq 1 20); do
  id="$(gh run list --workflow release.yml --limit 10 --json databaseId,headSha,event --jq ".[] | select(.headSha == \"$sha\" and .event == \"workflow_dispatch\") | .databaseId" | head -1)"
  [[ -n "$id" ]] && break
  sleep 3
done
[[ -n "$id" ]] || die "the workflow didn't start: gh run list --workflow release.yml"
watch "$id" "$next"
