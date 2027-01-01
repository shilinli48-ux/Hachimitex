#!/bin/bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
DESKTOP_DIR="$ROOT_DIR/desktop"
BIN_DIR="$DESKTOP_DIR/bin"
DIST_DIR="$ROOT_DIR/dist"
APP_BUNDLE="$DIST_DIR/Hachimitex.app"
OLD_BUNDLE="$DIST_DIR/LingoTeX Studio.app"

mkdir -p "$BIN_DIR" "$DIST_DIR"

echo "[1/4] Compiling native macOS PDFKit renderer (pdfrender)..."
swiftc -O "$DESKTOP_DIR/pdfrender.swift" \
  -o "$BIN_DIR/pdfrender" \
  -framework PDFKit \
  -framework CoreGraphics \
  -framework ImageIO

echo "[2/4] Compiling native macOS desktop shell (Hachimitex)..."
rm -rf "$APP_BUNDLE" "$OLD_BUNDLE"
mkdir -p "$APP_BUNDLE/Contents/MacOS"
mkdir -p "$APP_BUNDLE/Contents/Resources/bin"
mkdir -p "$APP_BUNDLE/Contents/Resources/app"

swiftc -O "$DESKTOP_DIR/main.swift" \
  -o "$APP_BUNDLE/Contents/MacOS/Hachimitex" \
  -framework Cocoa \
  -framework WebKit

echo "[3/4] Packaging engine, UI, icon, and PDFKit helper inside .app bundle..."
cp "$BIN_DIR/pdfrender" "$APP_BUNDLE/Contents/Resources/bin/pdfrender"
if [ -f "$DESKTOP_DIR/assets/AppIcon.icns" ]; then
  cp "$DESKTOP_DIR/assets/AppIcon.icns" "$APP_BUNDLE/Contents/Resources/AppIcon.icns"
fi
cp -R "$ROOT_DIR/engine" "$APP_BUNDLE/Contents/Resources/app/engine"
cp -R "$ROOT_DIR/ui" "$APP_BUNDLE/Contents/Resources/app/ui"
find "$APP_BUNDLE/Contents/Resources/app" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true

cat << 'EOF' > "$APP_BUNDLE/Contents/Info.plist"
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key>
  <string>Hachimitex</string>
  <key>CFBundleDisplayName</key>
  <string>Hachimitex</string>
  <key>CFBundleIdentifier</key>
  <string>ai.hachimitex.app</string>
  <key>CFBundleVersion</key>
  <string>0.3.0</string>
  <key>CFBundleShortVersionString</key>
  <string>0.3.0</string>
  <key>CFBundleExecutable</key>
  <string>Hachimitex</string>
  <key>CFBundleIconFile</key>
  <string>AppIcon</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>NSHighResolutionCapable</key>
  <true/>
  <key>LSMinimumSystemVersion</key>
  <string>13.0</string>
  <key>NSAppTransportSecurity</key>
  <dict>
    <key>NSAllowsLocalNetworking</key>
    <true/>
  </dict>
</dict>
</plist>
EOF

touch "$APP_BUNDLE"

echo "[4/4] Done! Built standalone macOS desktop app:"
echo "  $APP_BUNDLE"
