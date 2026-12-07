#!/usr/bin/env bash
# Adds "INIHOME Customer" to your application menu,
# so you can start the packaged app without a terminal.
# Run after `npm run package`. To remove: delete the .desktop file it names.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$APPS"
for app in customer; do
  Name="$(tr '[:lower:]' '[:upper:]' <<< "${app:0:1}")${app:1}"
  image="$ROOT/dist/INIHOME-$Name.AppImage"
  if [[ ! -f "$image" ]]; then
    echo "Missing $image. Run: npm run package" >&2
    exit 1
  fi
  chmod +x "$image"
  cat > "$APPS/inihome-$app.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=INIHOME $Name
Comment=INIHOME Workflow Engine demo
Exec="$image"
Icon=$ROOT/build/icon-$app.png
Terminal=false
Categories=Office;
StartupWMClass=inihome-$app
DESKTOP
  echo "Added $APPS/inihome-$app.desktop"
done
