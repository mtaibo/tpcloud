#!/usr/bin/env bash
# Builds runtime.tar.zst, everything a server runs without Docker (see runtime/Dockerfile), for the
# architecture Docker runs on here. Docker is needed only on the machine that builds.
#
#   TPHOME_DIR=../tphome cli/build-runtime.sh      → cli/dist/runtime-<arch>.tar.zst
#   ARCH=amd64 cli/build-runtime.sh                 another architecture, emulated
set -euo pipefail

cli="$(cd "$(dirname "$0")" && pwd)"
cloud="$(dirname "$cli")"
home="${TPHOME_DIR:-$(dirname "$cloud")/tphome}"
[[ -f "$home/docker-compose.yml" ]] || { echo "No tphome checkout at $home (set TPHOME_DIR)" >&2; exit 1; }
arch="${ARCH:-$(docker version --format '{{.Server.Arch}}')}"

ctx="$(mktemp -d)"
trap 'rm -rf "$ctx"' EXIT
pack() { # pack <repo> <name> <paths...>: the tracked files under <paths>, as in the working tree
  local repo="$1" name="$2"; shift 2
  mkdir -p "$ctx/$name"
  (cd "$repo" && git ls-files -z -- "$@" | xargs -0 -I{} sh -c 'test -e "{}" && echo "{}"' | tar -cf - -T -) | tar -xf - -C "$ctx/$name"
}
pack "$cloud" tpcloud services web
pack "$home" tphome api
cp "$cli/runtime/Dockerfile" "$ctx/Dockerfile"

mkdir -p "$cli/dist"
if [[ "${TPCLOUD_BUILD_CACHE:-}" == gha ]]; then
  # On GitHub Actions: the stages that don't change from one release to the next (ffmpeg, mosquitto,
  # rsync, the disk tools, Python's packages) come from the Actions cache, so a release rebuilds only
  # the web apps and the code, and doesn't download from VideoLAN or samba.org again. A cache that
  # can't be read or written only makes the build slower, never fails it.
  docker buildx build --platform "linux/$arch" --output "type=local,dest=$ctx/out" \
    --cache-from "type=gha,scope=runtime-$arch" \
    --cache-to "type=gha,mode=max,scope=runtime-$arch,ignore-error=true" "$ctx"
else
  docker build --platform "linux/$arch" --output "type=local,dest=$ctx/out" "$ctx"
fi
mv "$ctx/out/runtime.tar.zst" "$cli/dist/runtime-$arch.tar.zst"
ls -la "$cli/dist/runtime-$arch.tar.zst"
