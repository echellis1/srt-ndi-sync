# SRT NDI Sync

Takes SRT feeds from cameras such as JVC's GY-HC500 Connected Cam series, lines
them up by the NTP-locked timecode each camera stamps on every frame, and
outputs each camera as its own NDI source for vMix. It's written in Python, has a
browser-based admin page, and runs on Windows, macOS and Linux.

## How it syncs

SRT itself carries no wall-clock time. Its packet timestamps count from the
start of the connection. The real time comes from the camera:

1. Each camera sets its clock from an NTP server and writes the time as timecode
   in every frame (the H.264 *picture timing* SEI).
2. This app reads that timecode, works out when the frame was captured (UTC),
   and schedules the frame to go out at **capture time + on-air delay**.
3. The output runs on this computer's system clock, so a frame captured at
   20:15:03.250 on any camera goes out at 20:15:04.750 (with a 1.5 s delay).
   Cameras with slower encoders or longer network paths simply wait less.

This is the same model JVC uses with its own decoders and switchers.

Requirements for frame-accurate sync:

* All cameras **and this computer** use the same NTP server.
  * macOS: System Settings → General → Date & Time → Source.
  * Windows: the built-in time service is loose. Use Meinberg NTP or
    `w32tm /config /manualpeerlist:<server> /syncfromflags:manual /update`.
  * Linux: chrony.
* The on-air delay must be longer than the slowest camera's capture-to-arrival
  time. The admin page shows each camera's arrival time and suggests a delay.

Feeds without timecode can use **Manual** mode. The feed is anchored on arrival
time, and you line it up with the per-feed trim (a clap or a flash on camera
works well).

## Install

You need GStreamer 1.24 or newer with its Python bindings, the GStreamer NDI
plugin (`ndisink` / `ndisinkcombiner` from gst-plugins-rs), and the NDI runtime
from <https://ndi.video>.

### Option A: pip (Windows, macOS, Linux)

GStreamer 1.28 and later publish wheels on PyPI:

```sh
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install gstreamer-bundle
pip install -r requirements.txt
```

### Option B: system packages

* **macOS:** `brew install gstreamer pygobject3`
* **Linux (Debian/Ubuntu):** `apt install python3-gst-1.0 gstreamer1.0-plugins-{good,bad,ugly} gstreamer1.0-libav`.
  Build the NDI plugin from gst-plugins-rs (`cargo cinstall -p gst-plugin-ndi`) if your distro doesn't ship it.
* **Windows:** the official MSVC installer (complete install), then use a Python
  version its bindings were built for, or use Option A.

Then create a virtual environment with `--system-site-packages` and run
`pip install -r requirements.txt`.

### Check the install

```sh
gst-inspect-1.0 srtsrc
gst-inspect-1.0 ndisink          # needs the NDI runtime installed
python -c "import gi; gi.require_version('Gst','1.0'); from gi.repository import Gst; Gst.init(None); print(Gst.version_string())"
```

## Run

```sh
python -m srtsync                # admin page at http://<this-computer>:8080
python -m srtsync --sink test    # no NDI output, for checking sync without vMix
```

The first run creates four feeds that listen on SRT ports 9001 to 9004. In vMix,
add each **SYNC Cam N** NDI source.

Each feed has its own SRT mode, set on the admin page:

| SRT mode | Use when | Camera side |
| --- | --- | --- |
| Listener | The camera can reach this computer (same network, or a forwarded port). | Caller, pointed at `<this-computer>:<port>` |
| Caller | This computer can reach the camera. | Listener on the port you enter |
| Rendezvous | Both sides are behind firewalls/NAT and each can reach the other's public address. | Rendezvous, with the ports swapped (its local port = your "camera's port") |

Each feed also has its own SRT latency (the retransmission buffer, typically 3
to 4 times the round trip) and an optional passphrase (10 to 79 characters, and
it must match the camera). Passphrases are saved in `config.json` on this
computer and never sent back to the browser.

A feed can also send an optional **stream ID**. This is not the passphrase: it's
a label the caller sends when it connects, so a server knows which stream you
want. Restreaming services such as Castr, and some decoders, need it in caller
mode, often in a form like `#!::r=live/stream-key,m=request`. Paste it exactly as
the service gives it.

Hardware decoding is automatic. GStreamer picks VideoToolbox on macOS, the GPU
decoder (NVIDIA, Intel or AMD) on Windows, and VA-API or NVIDIA on Linux. To
force one, set *Decoder* on the admin page, for example `vtdec_hw`,
`nvh264dec` or `d3d11h264dec`.

Bandwidth: full NDI at 1080p60 is about 125 to 150 Mb/s per camera. Put this
computer and the vMix PC on wired gigabit.

## Tools

* `tools/probe.py <file.ts | srt://...> [--record sample.ts]` prints the SEI
  data and timecode a camera sends. Use it to confirm a camera's format.
* `tools/fake_camera.sh <host:port> [extra_delay_ms] [label]` simulates an
  NTP-locked camera (test pattern + real-time timecode) so you can test without
  hardware. Two fake cameras with different delays should line up exactly.
* `pytest tests` runs the unit tests for the timecode parser.

## Admin page readings

| Field | Meaning |
| --- | --- |
| Capture → arrival | How long after capture the frame reached this computer (encoder + network + SRT latency). |
| Spare buffer | How long a frame waits before going out. If this nears 0, raise the on-air delay. |
| Late frames | Frames that arrived after their slot and were dropped. |
| Capture → shown | Measured in test mode only. Should be identical on every feed. |
| Preview | A small picture of the synced output (320 px, 4 frames/s by default; set "Preview frames/s" to 0 to turn it off). |

## Status

* Verified in testing: timecode parsing, re-timing, alignment of two simulated
  cameras with different latencies (within 1 ms), and recovery when a camera
  reconnects.
* Not yet verified: a real GY-HC500 stream (run `tools/probe.py` on one), NDI
  output (needs the NDI runtime), and the Windows install.
* Planned: auto-align from audio for feeds without timecode, and HEVC streams.
