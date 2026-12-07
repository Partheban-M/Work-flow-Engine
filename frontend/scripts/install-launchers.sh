#!/usr/bin/env bash
# Adds "INIHOME Customer" to your application menu, so you can start the
# packaged app without a terminal.
# Run after `npm run package`. To remove: delete the .desktop file it names.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$APPS"
image="$ROOT/dist/INIHOME-Customer.AppImage"
if [[ ! -f "$image" ]]; then
  echo "Missing $image. Run: npm run package" >&2
  exit 1
fi
chmod +x "$image"
cat > "$APPS/inihome-customer.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=INIHOME Customer
Comment=INIHOME Customer app
Exec="$image"
Icon=$ROOT/build/icon-customer.png
Terminal=false
Categories=Office;
StartupWMClass=inihome-customer
DESKTOP
echo "Added $APPS/inihome-customer.desktop"
