#!/usr/bin/env bash
# Install a desktop entry and native launcher for yt-dlp Studio.
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "$0")" && pwd)"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
BIN_HOME="$HOME/.local/bin"
APPS="$DATA_HOME/applications"
ICONS="$DATA_HOME/icons/hicolor/scalable/apps"
LAUNCHER="$BIN_HOME/yt-dlp-studio"
DESKTOP="$APPS/yt-dlp-studio.desktop"
ICON="$ICONS/yt-dlp-studio.svg"

refresh_caches() {
  if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APPS" >/dev/null 2>&1 || true
  fi
  if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t "$DATA_HOME/icons/hicolor" >/dev/null 2>&1 || true
  fi
}

if [[ "${1:-}" == "--uninstall" ]]; then
  rm -f "$DESKTOP" "$ICON" "$LAUNCHER"
  refresh_caches
  echo "Removed the yt-dlp Studio desktop entry. The project files were left untouched."
  exit 0
fi

if [[ "${1:-}" == "--help" || "${1:-}" == "-h" ]]; then
  echo "usage: ./install-desktop.sh [--uninstall]"
  exit 0
fi

if ! command -v python3 >/dev/null 2>&1; then
  echo "error: python3 is required." >&2
  exit 1
fi

if ! python3 "$ROOT/app.py" --check; then
  cat >&2 <<'EOF'

error: the GTK/WebKit runtime needed for the app window is missing.
On Ubuntu, install it with:
  sudo apt install python3-gi gir1.2-webkit2-4.1
On Ubuntu 22.04, use gir1.2-webkit2-4.0 instead.
EOF
  exit 1
fi

if [[ ! -x "$ROOT/yt-dlp_linux" ]]; then
  echo "yt-dlp_linux is missing; downloading the official binary..."
  "$ROOT/setup.sh"
fi

mkdir -p "$BIN_HOME" "$APPS" "$ICONS"
install -m 644 "$ROOT/assets/yt-dlp-studio.svg" "$ICON"

cat > "$LAUNCHER" <<EOF
#!/usr/bin/env bash
exec "$ROOT/app.py" "\$@"
EOF
chmod 755 "$LAUNCHER"

cat > "$DESKTOP" <<EOF
[Desktop Entry]
Version=1.0
Type=Application
Name=yt-dlp Studio
GenericName=Video Downloader
Comment=Analyze links and download video or audio with yt-dlp
Exec=$LAUNCHER
TryExec=$LAUNCHER
Icon=yt-dlp-studio
Terminal=false
Categories=AudioVideo;
Keywords=yt-dlp;video;audio;download;youtube;
StartupNotify=true
StartupWMClass=yt-dlp-studio
EOF
chmod 644 "$DESKTOP"

if command -v desktop-file-validate >/dev/null 2>&1; then
  desktop-file-validate "$DESKTOP"
fi
refresh_caches

echo "Installed yt-dlp Studio. Open it from the Ubuntu app grid."
echo "Launcher: $LAUNCHER"
