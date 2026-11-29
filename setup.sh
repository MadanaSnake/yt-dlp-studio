#!/usr/bin/env bash
# Download the official yt-dlp standalone Linux binary and verify its checksum.
set -euo pipefail
cd -- "$(dirname -- "$0")"

VERSION="2026.11.23"
URL="https://github.com/yt-dlp/yt-dlp/releases/download/${VERSION}/yt-dlp_linux"
SHA256="249ddb058234276bc449b9cd9492aad9f133bda5923c61a9e39983ae114ef17d"
DEST="yt-dlp_linux"

if [[ -x "$DEST" && "${1:-}" != "--force" ]]; then
  echo "$DEST is already present and executable."
  echo "Use ./setup.sh --force to download it again."
  exit 0
fi

for tool in curl sha256sum; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "error: $tool is required." >&2
    exit 1
  fi
done

tmp="$(mktemp ".${DEST}.download.XXXXXX")"
trap 'rm -f "$tmp"' EXIT

echo "Downloading yt-dlp ${VERSION} for Linux x86_64..."
curl -fL --retry 3 --connect-timeout 20 --progress-bar -o "$tmp" "$URL"

actual="$(sha256sum "$tmp" | awk '{print $1}')"
if [[ "$actual" != "$SHA256" ]]; then
  echo "error: checksum mismatch" >&2
  echo "  expected: $SHA256" >&2
  echo "  actual:   $actual" >&2
  exit 1
fi

chmod 755 "$tmp"
mv -f "$tmp" "$DEST"
trap - EXIT

echo "Verified SHA-256 and installed ./${DEST}."
