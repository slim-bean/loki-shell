#!/usr/bin/env bash
# Sourced by install; no installation or network activity on source.
# SHA256 values: jqlang/jq jq-1.8.2 release sha256sum.txt (2026-06-20).
# https://github.com/jqlang/jq/releases/tag/jq-1.8.2
jq_version=1.8.2

jq_asset() {
  case "$1" in
    'Darwin x86_64') echo jq-macos-amd64 ;;
    'Darwin arm64') echo jq-macos-arm64 ;;
    'Linux x86_64') echo jq-linux-amd64 ;;
    'Linux aarch64') echo jq-linux-arm64 ;;
    Linux\ armv7*) echo jq-linux-armhf ;;
    *) echo "No pre-built jq binary available for $1. Please install jq manually." >&2; return 1 ;;
  esac
}

jq_checksum() {
  case "$1" in
    jq-macos-amd64) echo e94b266e3c26690550006abe63152b782280f4e14374accdf04cbde844f00bc0 ;;
    jq-macos-arm64) echo 2d75340ba57a4b4b4c8708a21c2dc8e958a48aaa8bba13b27f77f6e4c0eca07e ;;
    jq-linux-amd64) echo b1c22172dd303f3be49e935aa56aa48a8b7a46e0bc838b4997d3bb451495870f ;;
    jq-linux-arm64) echo 8b85c817833814ddca00a144c33705546355afccf0cf39b188f3cdb48b852309 ;;
    jq-linux-armhf) echo 78458244fb546469b4042e9e07cf78714ef6848895eb9515df76b4eb0b1dc992 ;;
    *) return 1 ;;
  esac
}

jq_verify() {
  local expected actual
  expected=$(jq_checksum "$2") || return 1
  [ -f "$1" ] && [ ! -L "$1" ] || return 1
  if command -v sha256sum >/dev/null; then
    actual=$(sha256sum < "$1") || return 1
  elif command -v shasum >/dev/null; then
    actual=$(shasum -a 256 < "$1") || return 1
  else
    echo 'jq verification requires sha256sum or shasum.' >&2
    return 1
  fi
  [ "${actual%% *}" = "$expected" ]
}

# Private sibling temporary directory; final rename preserves existing binary on
# download/checksum/version failures, without accepting or executing cached bytes.
jq_download() (
  local asset temporary output
  asset=$(jq_asset "$2") || exit 1
  # Do not follow destination symlinks or install into a directory named jq.
  if [ -L "$1/bin/jq" ] || [ -d "$1/bin/jq" ]; then
    echo 'Refusing a symlink or directory at the jq fallback destination.' >&2
    exit 1
  fi
  mkdir -p "$1/bin" || exit 1
  temporary=$(mktemp -d "$1/bin/.jq-download.XXXXXXXX") || exit 1
  trap 'rm -rf -- "$temporary"' EXIT
  trap 'exit 1' HUP INT TERM
  curl -fL -o "$temporary/jq" "https://github.com/jqlang/jq/releases/download/jq-${jq_version}/${asset}" || {
    echo 'Failed to download jq.' >&2; exit 1;
  }
  jq_verify "$temporary/jq" "$asset" || {
    echo 'jq checksum verification failed; binary was not executed or installed.' >&2; exit 1;
  }
  chmod +x "$temporary/jq" || exit 1
  output=$("$temporary/jq" --version) && [ "$output" = "jq-${jq_version}" ] || {
    echo 'jq version check failed; binary was not installed.' >&2; exit 1;
  }
  [ ! -L "$1/bin/jq" ] && [ ! -d "$1/bin/jq" ] || exit 1
  mv -f -- "$temporary/jq" "$1/bin/jq" || exit 1
)

# Keep system jq under the user's package manager. If bin/jq is on PATH, treat it
# as the fallback and verify it before accepting it (never run it first).
jq_ensure() {
  local found asset
  found=$(command -v jq || true)
  if [ -n "$found" ] && [ "$found" != "$1/bin/jq" ]; then
    echo "jq found at $found (managed externally)"
    return 0
  fi
  asset=$(jq_asset "$2") || return 1
  if [ -x "$1/bin/jq" ] && jq_verify "$1/bin/jq" "$asset"; then
    echo "Verified jq ${jq_version} found at $1/bin/jq"
    return 0
  fi
  echo 'jq fallback missing or unverified. Install jq with your package manager,'
  echo 'or let this script download the pinned, checksum-verified fallback.'
  # install's ask returns 1 for yes and 0 for no.
  ask 'Download jq?'
  if [ "$?" -ne 1 ]; then
    echo 'jq is required. Please install it and re-run this script.' >&2
    return 1
  fi
  jq_download "$1" "$2"
}
