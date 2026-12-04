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

### macOS (no admin rights needed)

```sh
tools/install_mac.sh ~/Downloads/Install_NDI_SDK_v6_Apple.pkg
.venv/bin/python -m srtsync
```

The script puts everything in your home folder and this repo:

* [uv](https://docs.astral.sh/uv/) in `~/.local/bin`, which downloads its own Python 3.12.
* GStreamer from its official pip wheels (`gstreamer-bundle`) in `.venv`. The
  wheels include the SRT, MPEG-TS, VideoToolbox (hardware decode) and **NDI**
  plugins, so nothing has to be built.
* The NDI runtime (`libndi.dylib`), unpacked from the *NDI SDK for Apple*
  package into `~/Library/Application Support/srt-ndi-sync/ndi`. NDI requires a
  form to download it, so get the `.pkg` from
  <https://ndi.video/for-developers/ndi-sdk/> first. The script unpacks it
  instead of installing it, so no password is asked. You can also run the
  script without the `.pkg` and again later with it.

At the end it checks that every GStreamer element the app needs is present and
that the NDI runtime is found. If the Mac already has NDI Tools or the NDI SDK
installed, the app finds that copy on its own.

### Windows

**Portable app (easiest).** Download `SrtSync-windows-x64.zip` from the
repository's Releases page, or from the *Windows package* workflow run's
artifacts on GitHub Actions. Unzip it and double-click `SrtSync.exe`. It includes
Python and GStreamer (with the SRT and NDI plugins). You only need NDI Tools
installed for the NDI runtime. To build the zip yourself, run
`packaging\windows\build.ps1` with Python 3.12.

**From source.** The same pip wheels work on Windows:

```bat
py -3.12 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m srtsync
```

Install the NDI runtime with NDI Tools from <https://ndi.video/tools/>. The app
looks for it in `C:\Program Files\NDI\NDI 6 Runtime\v6`. Otherwise, set
`NDI_RUNTIME_DIR_V6` to the folder that contains `Processing.NDI.Lib.x64.dll`.

### Linux

GStreamer publishes no Linux wheels, so use the distro packages (Debian/Ubuntu shown):

```sh
sudo apt install python3-gst-1.0 gstreamer1.0-plugins-{good,bad,ugly} gstreamer1.0-libav
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -r requirements.txt
```

Then follow [NDI on Linux](#ndi-on-linux) below, because distros don't ship the NDI plugin.

(On a Mac with admin rights, `brew install gstreamer pygobject3` plus this same
venv recipe also works, but the macOS script above is simpler and includes NDI.)

### NDI on Linux

Linux needs two pieces: the GStreamer NDI plugin, which you build once, and
the NDI runtime library from the NDI SDK.

**1. Build the GStreamer plugin.** Ubuntu's own Rust is usually too old (the
plugin needs Rust 1.92+), so install Rust with [rustup](https://rustup.rs), then:

```sh
sudo apt install pkg-config curl libgstreamer1.0-dev libgstreamer-plugins-base1.0-dev
tools/install_ndi_plugin_linux.sh            # builds and installs for your user
# only if the app will run as a different user (e.g. a system service):
sudo install -m 0755 ~/.local/share/gstreamer-1.0/plugins/libgstndi.so \
  "$(pkg-config --variable=pluginsdir gstreamer-1.0)/"
```

The script builds `gst-plugin-ndi` from crates.io and copies `libgstndi.so`
into `~/.local/share/gstreamer-1.0/plugins`, which GStreamer searches
without extra setup.
`gst-inspect-1.0 ndisink` should then find the element.

**2. Install the NDI runtime (`libndi.so.6`).** Download the *NDI SDK for
Linux* from <https://ndi.video/for-developers/ndi-sdk/>, then:

```sh
tar xzf Install_NDI_SDK_v6_Linux.tar.gz
sh Install_NDI_SDK_v6_Linux.sh               # accept the license; creates "NDI SDK for Linux/"
sudo cp -P "NDI SDK for Linux/lib/x86_64-linux-gnu/"libndi.so* /usr/local/lib/
sudo ldconfig
```

As an alternative to copying, set `NDI_RUNTIME_DIR_V6` to that `lib/...` folder
before starting the app. On an ARM machine, use the matching `aarch64-...`
folder.

**3. Make sure vMix can discover it.** NDI on Linux announces sources over mDNS,
so the `avahi-daemon` service must be running (`sudo apt install avahi-daemon`).
Allow NDI through the firewall (TCP/UDP 5353 and 5959-5990 or so). If the vMix PC is on
another subnet, add this machine's IP in NDI Access Manager on the vMix PC.

Test it before starting the app. A "test" source should appear in vMix:

```sh
gst-launch-1.0 videotestsrc is-live=true ! ndisink ndi-name=test
```

### Check the install

```sh
gst-inspect-1.0 srtsrc          # with the pip wheels: .venv/bin/gst-inspect-1.0
gst-inspect-1.0 ndisink          # finds the plugin even before the NDI runtime is installed
.venv/bin/python -c "import srtsync.gstenv, gi; gi.require_version('Gst','1.0'); from gi.repository import Gst; Gst.init(None); print(Gst.version_string())"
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
| Late frames | Frames that arrived after their slot and were dropped. "+N at output" counts frames that reached the NDI sender after their slot; if that climbs, raise Output latency. |
| Capture → shown | When the frame went out (on NDI, when it was handed to the NDI sender). Should be identical on every feed: on-air delay + output latency. |
| Output chain needs N ms | Shown next to the NDI source name when a feed's decode + NDI chain needs more than the Output latency setting (the NDI combiner holds one or two frames). The app runs that feed's output with the extra latency and stamps its frames earlier, so sync and the total delay don't change. |
| Preview | A small picture of the synced output (320 px, 4 frames/s by default; set "Preview frames/s" to 0 to turn it off). |

## Status

* Verified in testing: timecode parsing, re-timing, alignment of two simulated
  cameras with different latencies (within 1 ms), and recovery when a camera
  reconnects.
* Not yet verified: a real GY-HC500 stream (run `tools/probe.py` on one), NDI
  output (needs the NDI runtime), and the Windows install.
* Planned: auto-align from audio for feeds without timecode, and HEVC streams.
