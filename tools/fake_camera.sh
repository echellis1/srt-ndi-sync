#!/usr/bin/env bash
# Simulate a JVC Connected Cam: 1080p60 H.264 + AAC over SRT, with real-time-clock
# timecode in the picture-timing SEI (like a camera locked to NTP).
#
#   tools/fake_camera.sh <host:port> [extra_delay_ms] [label]
#
# SRT mode is set with MODE=caller (default: calls the app's listener),
# MODE=listener (waits on <port> for the app to call), or
# MODE=rendezvous (both sides connect; LOCALPORT defaults to the port).
# PASSPHRASE=... encrypts the stream.
#
# extra_delay_ms holds the stream back before sending, to imitate a camera with a
# slower encoder / longer network path. Two fake cameras with different delays
# should still come out of the app perfectly aligned.
set -euo pipefail
DEST=${1:-127.0.0.1:9001}
DELAY_MS=${2:-0}
LABEL=${3:-CAM}
W=${W:-1920}; H=${H:-1080}
DELAY_NS=$((DELAY_MS * 1000000))
MODE=${MODE:-caller}
PORT=${DEST##*:}
case "$MODE" in
  listener)   URI="srt://:$PORT?mode=listener" ;;
  rendezvous) URI="srt://$DEST?mode=rendezvous&localport=${LOCALPORT:-$PORT}" ;;
  *)          URI="srt://$DEST?mode=caller" ;;
esac
URI="$URI&latency=200"
[ -n "${PASSPHRASE:-}" ] && URI="$URI&passphrase=$PASSPHRASE"

exec gst-launch-1.0 -q \
  videotestsrc is-live=true pattern=ball ! video/x-raw,width=$W,height=$H,framerate=60/1 \
  ! timecodestamper source=rtc ! timeoverlay time-mode=time-code font-desc="Sans 48" halignment=center valignment=center \
  ! textoverlay text="$LABEL" valignment=top font-desc="Sans 36" \
  ! x264enc tune=zerolatency speed-preset=ultrafast bitrate=8000 key-int-max=60 option-string="pic-struct=1" \
  ! h264parse update-timecode=true \
  ! queue max-size-time=0 max-size-bytes=0 max-size-buffers=0 min-threshold-time=$DELAY_NS \
  ! mux. \
  audiotestsrc is-live=true wave=ticks ! audioconvert ! avenc_aac ! aacparse \
  ! queue max-size-time=0 max-size-bytes=0 max-size-buffers=0 min-threshold-time=$DELAY_NS \
  ! mux. \
  mpegtsmux name=mux alignment=7 ! srtsink uri="$URI" wait-for-connection=true
