#!/usr/bin/env bash
# Build and install GStreamer's NDI plugin (ndisink / ndisinkcombiner from
# gst-plugins-rs) on Linux, for the current user.
#
#   tools/install_ndi_plugin_linux.sh            # installs to ~/.local/share/gstreamer-1.0/plugins
#   tools/install_ndi_plugin_linux.sh --system   # installs to the system plugin dir (asks for sudo)
#
# Needs: Rust 1.92+ (rustup.rs), pkg-config, and the GStreamer dev packages:
#   sudo apt install pkg-config libgstreamer1.0-dev libgstreamer-plugins-base1.0-dev
# The NDI runtime itself (libndi.so.6) comes from the NDI SDK; see README.
set -euo pipefail
VERSION=${NDI_PLUGIN_VERSION:-0.15.4}
MIN_RUST=1.92

need() { command -v "$1" >/dev/null || { echo "Missing '$1'. $2" >&2; exit 1; }; }
need cargo "Install Rust from https://rustup.rs (distro Rust is usually too old)."
need pkg-config "sudo apt install pkg-config"
need curl "sudo apt install curl"
pkg-config --exists gstreamer-video-1.0 gstreamer-audio-1.0 || {
  echo "Missing GStreamer dev packages: sudo apt install libgstreamer1.0-dev libgstreamer-plugins-base1.0-dev" >&2; exit 1; }
have=$(rustc --version | awk '{print $2}')
if [ "$(printf '%s\n%s\n' "$MIN_RUST" "$have" | sort -V | head -1)" != "$MIN_RUST" ]; then
  echo "Rust $have is too old (need $MIN_RUST+). Run: rustup update" >&2; exit 1
fi

if [ "${1:-}" = "--system" ]; then
  DEST=$(pkg-config --variable=pluginsdir gstreamer-1.0)
else
  DEST="$HOME/.local/share/gstreamer-1.0/plugins"
fi

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
echo "Downloading gst-plugin-ndi $VERSION…"
curl -fsSL "https://crates.io/api/v1/crates/gst-plugin-ndi/$VERSION/download" | tar xz -C "$work"
echo "Building (takes a minute)…"
(cd "$work/gst-plugin-ndi-$VERSION" && cargo build --release --locked --quiet)
if [ "${1:-}" = "--system" ]; then
  sudo install -m 0755 "$work/gst-plugin-ndi-$VERSION/target/release/libgstndi.so" "$DEST/"
else
  mkdir -p "$DEST"
  install -m 0755 "$work/gst-plugin-ndi-$VERSION/target/release/libgstndi.so" "$DEST/"
fi
echo "Installed $DEST/libgstndi.so"

rm -f "$HOME/.cache/gstreamer-1.0/registry."*.bin 2>/dev/null || true
if gst-inspect-1.0 ndisink >/dev/null 2>&1; then
  echo "OK: GStreamer can see ndisink."
else
  echo "GStreamer still can't see ndisink. Check: gst-inspect-1.0 ndisink" >&2; exit 1
fi
if ! ldconfig -p | grep -q 'libndi.so.[56]' && [ -z "${NDI_RUNTIME_DIR_V6:-}" ]; then
  echo
  echo "NOTE: the NDI runtime (libndi.so.6) isn't installed yet, so NDI output will fail"
  echo "until it is. See 'NDI on Linux' in the README."
fi
