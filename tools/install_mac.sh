#!/usr/bin/env bash
# Set up SRT NDI Sync on a Mac without admin rights.
#
#   tools/install_mac.sh [path/to/NDI-installer.pkg]
#
# Everything goes into your home folder and this repo:
#   * uv (Python manager)        -> ~/.local/bin
#   * Python 3.12 + GStreamer    -> ./.venv   (GStreamer's official pip wheels, which
#                                   include SRT, MPEG-TS, VideoToolbox and NDI plugins)
#   * NDI runtime (libndi.dylib) -> ~/Library/Application Support/srt-ndi-sync/ndi
#
# The NDI runtime can't be downloaded automatically (NDI asks for a form). Download
# "NDI SDK for Apple" from https://ndi.video/for-developers/ndi-sdk/ and pass the
# .pkg to this script. It is unpacked, not installed, so no admin password is needed.
# Run the script again later with the .pkg to add NDI.
set -euo pipefail
cd "$(dirname "$0")/.."
PY_VERSION=3.12
NDI_HOME="$HOME/Library/Application Support/srt-ndi-sync/ndi"
NDI_PKG="${1:-}"

say() { printf '\n\033[1m%s\033[0m\n' "$*"; }

[ "$(uname)" = "Darwin" ] || { echo "This script is for macOS." >&2; exit 1; }

# 1. uv -------------------------------------------------------------------------
if ! command -v uv >/dev/null 2>&1 && [ ! -x "$HOME/.local/bin/uv" ]; then
  say "Installing uv into ~/.local/bin (no admin needed)…"
  curl -LsSf https://astral.sh/uv/install.sh | env UV_NO_MODIFY_PATH=1 sh
fi
UV=$(command -v uv 2>/dev/null || echo "$HOME/.local/bin/uv")

# 2. Python + GStreamer + app dependencies ----------------------------------------
say "Creating .venv with Python $PY_VERSION…"
"$UV" venv --python "$PY_VERSION" --allow-existing .venv
say "Installing GStreamer (about 250 MB) and the app's packages…"
"$UV" pip install --python .venv/bin/python -r requirements.txt

# 3. NDI runtime ----------------------------------------------------------------
if [ -n "$NDI_PKG" ]; then
  [ -f "$NDI_PKG" ] || { echo "No such file: $NDI_PKG" >&2; exit 1; }
  say "Unpacking the NDI runtime from $(basename "$NDI_PKG")…"
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT
  pkgutil --expand-full "$NDI_PKG" "$tmp/pkg"
  lib=$(find "$tmp/pkg" -name 'libndi.dylib' -not -path '*/iOS/*' -not -path '*/tvOS/*' \
        -not -path '*/visionOS/*' | head -1)
  if [ -z "$lib" ]; then
    lib=$(find "$tmp/pkg" -name 'libndi*.dylib' -not -path '*/iOS/*' | head -1)
  fi
  [ -n "$lib" ] || { echo "Couldn't find libndi.dylib inside that package." >&2; exit 1; }
  mkdir -p "$NDI_HOME"
  cp -fL "$lib" "$NDI_HOME/libndi.dylib"
  xattr -dr com.apple.quarantine "$NDI_HOME" 2>/dev/null || true
  echo "NDI runtime: $NDI_HOME/libndi.dylib"
fi

# 4. Check ----------------------------------------------------------------------
say "Checking the install…"
.venv/bin/python - <<'EOF'
import srtsync.gstenv as env
import gi
gi.require_version("Gst", "1.0")
from gi.repository import Gst
Gst.init(None)
print(Gst.version_string(), "from", env.INFO["gstreamer"])
need = {"srtsrc": "SRT input", "tsdemux": "MPEG-TS", "h264parse": "H.264 parser",
        "vtdec": "VideoToolbox decoder", "avdec_aac": "AAC decoder",
        "ndisinkcombiner": "NDI output", "ndisink": "NDI output"}
missing = [f"{e} ({why})" for e, why in need.items() if Gst.ElementFactory.find(e) is None]
print("Missing elements: " + ", ".join(missing) if missing else "All GStreamer elements found.")
ndi = env.find_ndi_runtime()
print(f"NDI runtime: {ndi}" if ndi else
      "NDI runtime NOT found: run this script again with the NDI SDK .pkg (see the top of this file).")
EOF

say "Done. Start the app with:"
echo "  .venv/bin/python -m srtsync"
echo "then open http://localhost:8080"
