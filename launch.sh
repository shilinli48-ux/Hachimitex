#!/bin/bash
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
APP_BUNDLE="$ROOT_DIR/dist/Hachimitex.app"

if [ ! -d "$APP_BUNDLE" ]; then
  echo "Building Hachimitex.app..."
  "$ROOT_DIR/desktop/build_app.sh"
fi

echo "Launching Hachimitex..."
open "$APP_BUNDLE"
