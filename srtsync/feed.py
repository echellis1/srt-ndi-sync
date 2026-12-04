"""One camera: SRT in -> read timecode -> re-time to wall clock -> NDI out.

Two GStreamer pipelines per feed:

  ingest:  srtsrc ! tsdemux ! h264parse ! appsink        (+ AAC audio branch)
  output:  appsrc ! h264parse ! queue ! decode ! convert ! ndisinkcombiner ! ndisink

Python sits between them. For every access unit it reads the picture-timing
SEI timecode, works out the frame's capture time in UTC, and stamps the buffer
with   capture_time + global_delay + trim.  The output pipeline runs on the
system realtime clock with base_time = 0, so a buffer's PTS *is* the wall-clock
instant it is shown. Every feed therefore shows the frame captured at time T at
exactly T + delay, which is what lines the cameras up.

Frames are held while still H.264-encoded (in the queue before the decoder), so
a 1.5 s delay at 1080p60 costs a few MB per feed instead of hundreds.
"""
from __future__ import annotations

import collections
import logging
import threading
import time
from dataclasses import asdict, dataclass, field

from . import gstenv  # noqa: F401  (must run before gi)
import gi  # noqa: E402

gi.require_version("Gst", "1.0")
gi.require_version("GstApp", "1.0")
from gi.repository import GLib, Gst, GstApp  # noqa: E402

from . import srt  # noqa: E402
from .h264sei import H264SeiParser  # noqa: E402
from .timecode import TimecodeClock  # noqa: E402

log = logging.getLogger(__name__)

MS = 1_000_000
SEC = 1_000_000_000
NONE = Gst.CLOCK_TIME_NONE


@dataclass
class FeedConfig:
    id: str
    name: str
    srt_mode: str = "listener"  # "listener" | "caller" | "rendezvous"
    host: str = ""  # caller/rendezvous: camera address; listener: optional bind address
    port: int = 9001  # listener: port to listen on; caller/rendezvous: camera's port
    local_port: int | None = None  # rendezvous only; defaults to port
    latency_ms: int = 500
    passphrase: str = ""
    stream_id: str = ""  # optional SRT stream ID, e.g. for restreamers like Castr
    mode: str = "timecode"  # sync mode: "timecode" | "manual"
    tc_zone: str = "auto"  # camera timecode time zone: "auto" | "utc" | "local"
    trim_ms: float = 0.0
    enabled: bool = True

    def __post_init__(self):
        srt.validate(self.srt_mode, self.host, self.port, self.local_port,
                     self.latency_ms, self.passphrase, self.stream_id)
        if self.mode not in ("timecode", "manual"):
            raise ValueError("sync mode must be timecode or manual")
        if self.tc_zone not in TimecodeClock.ZONES:
            raise ValueError("timecode time zone must be auto, utc or local")

    @property
    def uri(self) -> str:
        return srt.build_uri(self.srt_mode, self.host, self.port, self.local_port,
                             self.latency_ms, self.passphrase)

    def public(self) -> dict:
        """Config as shown to the admin page: passphrase is never sent back."""
        d = asdict(self)
        d["passphrase_set"] = bool(d.pop("passphrase"))
        d["uri"] = srt.build_uri(self.srt_mode, self.host, self.port, self.local_port,
                                 self.latency_ms, "")
        return d


@dataclass
class FeedStatus:
    state: str = "stopped"  # stopped | waiting | live | error
    error: str = ""
    has_audio: bool = False
    fps: float = 0.0
    bitrate_kbps: float = 0.0
    last_timecode: str = ""
    timecode_seen: bool = False
    sei_types: list = field(default_factory=list)
    arrival_latency_ms: float | None = None  # wall clock now - frame capture time
    headroom_ms: float | None = None  # time a frame waits before it is shown
    render_error_ms: float | None = None  # output: reached the sink vs. scheduled (negative = early)
    capture_to_render_ms: float | None = None  # capture -> shown (NDI: when ndisink sends it)
    output_latency_ms: float | None = None  # in use on this feed's output (>= the setting)
    output_late_frames: int = 0  # frames that reached the output sink after their slot
    problem: str = ""  # last connection problem, in plain words (kept until live)
    problem_detail: str = ""  # the raw GStreamer/SRT message
    problem_at: float | None = None  # unix time
    tc_zone_utc_offset_min: int | None = None  # camera timecode zone, e.g. -300 for EST
    clock_warning: str = ""
    late_frames: int = 0
    resyncs: int = 0
    width: int = 0  # incoming video, from the stream's caps
    height: int = 0
    interlaced: bool = False
    nominal_fps: float | None = None  # what the stream declares, e.g. 29.97
    video_codec: str = ""  # "H264", "HEVC"
    audio_codec: str = ""  # "AAC"
    audio_rate: int = 0
    audio_channels: int = 0
    audio_kbps: float = 0.0
    frames: int = 0


def explain_srt_problem(message: str, cfg: "FeedConfig") -> str:
    """Turn libsrt / srtsrc messages into something actionable."""
    m = message.lower()
    where = f"{cfg.host or 'this computer'}:{cfg.port}"
    if "rejection" in m or "rejected" in m:
        if "passphrase" in m or "bad secret" in m or "badsecret" in m:
            return "Rejected: the passphrase doesn't match the other end."
        return ("Rejected by the other end. Check the stream ID (pull links usually end in "
                "m=request), the passphrase, and that the stream is live.")
    if "timeout" in m or "timed out" in m:
        if cfg.srt_mode == "listener":
            return f"Nothing connected to port {cfg.port}. Check the camera's SRT target and firewalls."
        return (f"No answer from {where}. Check the address and port, that the source is "
                "online, and firewalls.")
    if "resolve" in m or "getaddrinfo" in m or "name or service" in m:
        return f"Can't find '{cfg.host}'. Check the spelling of the address."
    if "address already in use" in m or "bind" in m:
        return f"Port {cfg.port} is already in use by another feed or program."
    if "refused" in m:
        return f"{where} refused the connection. Check the port and the other end's SRT mode."
    return message


_COPY_FLAGS = (Gst.BufferCopyFlags.FLAGS | Gst.BufferCopyFlags.TIMESTAMPS
               | Gst.BufferCopyFlags.META | Gst.BufferCopyFlags.MEMORY)


_VIDEO_CODECS = {"video/x-h264": "H264", "video/x-h265": "HEVC"}


def _read_video_caps(st: "FeedStatus", caps) -> None:
    """Fill the incoming format readings from the parsed video caps."""
    if caps is None or caps.get_size() == 0:
        return
    s = caps.get_structure(0)
    st.video_codec = _VIDEO_CODECS.get(s.get_name(), s.get_name().split("/")[-1].upper())
    ok, w = s.get_int("width")
    ok2, h = s.get_int("height")
    if ok and ok2:
        st.width, st.height = w, h
    ok, num, den = s.get_fraction("framerate")
    st.nominal_fps = round(num / den, 3) if ok and num and den else None
    st.interlaced = s.get_string("interlace-mode") not in (None, "progressive")


def _read_audio_caps(st: "FeedStatus", caps) -> None:
    if caps is None or caps.get_size() == 0:
        return
    s = caps.get_structure(0)
    name = s.get_name()
    ok, ver = s.get_int("mpegversion")
    st.audio_codec = ("AAC" if name == "audio/mpeg" and ok and ver in (2, 4)
                      else "MP3" if name == "audio/mpeg" else name.split("/")[-1].upper())
    ok, rate = s.get_int("rate")
    st.audio_rate = rate if ok else 0
    ok, ch = s.get_int("channels")
    st.audio_channels = ch if ok else 0


def retimed(buf: Gst.Buffer, shift: int) -> Gst.Buffer:
    """A copy of `buf` (sharing its data) with PTS/DTS moved by `shift` ns.

    GStreamer 1.26+ Python bindings refuse to change timestamps on a buffer that
    isn't writable, so make the copy writable first (a no-op if it already is).
    Older bindings have no make_writable and don't check.
    """
    # copy_region with MEMORY (not DEEP) shares the data, like gst_buffer_copy();
    # Python's buf.copy() can hand back the same buffer instead of a new one.
    out = buf.copy_region(_COPY_FLAGS, 0, buf.get_size())
    make_writable = getattr(out, "make_writable", None)
    if make_writable is not None:
        make_writable()
    if buf.pts != NONE:
        out.pts = buf.pts + shift
    if buf.dts != NONE:
        out.dts = buf.dts + shift
    return out


def _dur(ms: float) -> str:
    s = abs(ms) / 1000
    if s < 1:
        return f"{abs(ms):.0f} ms"
    if s < 90:
        return f"{s:.1f} s"
    return f"{int(s // 60)} min {int(s % 60)} s"


def _ema(old, new, a=0.1):
    return new if old is None else old + a * (new - old)


class Feed:
    def __init__(self, cfg: FeedConfig, engine):
        self.cfg = cfg
        self.engine = engine
        self.status = FeedStatus()
        self._lock = threading.RLock()
        self._ingest: Gst.Pipeline | None = None
        self._output: Gst.Pipeline | None = None
        self._vsrc = None
        self._asrc = None
        self._audio_caps = None
        self._audio_pad_seen = False
        self._parser = H264SeiParser()
        self._tcclock = TimecodeClock(zone=self.cfg.tc_zone)
        self._base: int | None = None  # capture_time_ns - stream_pts
        self._last_pts: int | None = None
        self._restart_id = 0
        self._bytes_window = collections.deque()
        self._extra_lat = 0  # ns the output pipeline needs beyond the Output latency setting
        self._audio_bytes = collections.deque()
        self._vcaps_str = ""
        self._frame_times = collections.deque(maxlen=120)
        self._capture_by_pts: dict[int, int] = {}
        self._running = False
        self._preview: tuple[bytes, float] | None = None
        self._logged: dict[str, float] = {}

    # ---------------------------------------------------------------- control
    def start(self):
        with self._lock:
            if self._running or not self.cfg.enabled:
                return
            self._running = True
            self._build_ingest()

    def stop(self):
        with self._lock:
            self._running = False
            self._teardown()
            self.status.state = "stopped"

    def restart(self):
        self.stop()
        self.start()

    def resync(self):
        """Forget the current timing and lock again on the next frame."""
        with self._lock:
            self._base = None
            self._tcclock = TimecodeClock(zone=self.cfg.tc_zone)
            self.status.arrival_latency_ms = self.status.headroom_ms = None
            self.status.render_error_ms = self.status.capture_to_render_ms = None
            self._capture_by_pts.clear()
            self.status.clock_warning = ""
            self.status.resyncs += 1
            self.status.late_frames = 0
            self.status.output_late_frames = 0

    def ndi_name(self) -> str:
        prefix = self.engine.settings.ndi_prefix
        return f"{prefix} {self.cfg.name}".strip()

    # --------------------------------------------------------------- pipelines
    def _teardown(self):
        for p in (self._ingest, self._output):
            if p is not None:
                p.get_bus().remove_signal_watch()
                p.set_state(Gst.State.NULL)
        self._ingest = self._output = None
        self._preview = None
        self._vsrc = self._asrc = None
        self._audio_caps = None
        self._audio_pad_seen = False
        self._base = None
        self._last_pts = None
        self._parser = H264SeiParser()
        self._tcclock = TimecodeClock(zone=self.cfg.tc_zone)
        self._capture_by_pts.clear()

    def _build_ingest(self):
        pipe = Gst.parse_launch("srtsrc name=src ! tsdemux name=demux")
        # set the URI as a property, not in the launch string, so passphrases
        # with quotes or spaces can't break parsing
        src = pipe.get_by_name("src")
        if Gst.Uri.from_string(self.cfg.uri) is None:
            self._ingest = pipe
            self._fail(f"invalid SRT address: {self.cfg.uri}")
            return
        src.set_property("uri", self.cfg.uri)
        if self.cfg.stream_id:
            # set directly: stream IDs often contain #!:: , = which a URI would mangle
            src.set_property("streamid", self.cfg.stream_id)
        pipe.get_by_name("demux").connect("pad-added", self._on_demux_pad)
        bus = pipe.get_bus()
        bus.add_signal_watch()
        bus.connect("message", self._on_bus, "ingest")
        self._ingest = pipe
        # fresh readings for the new connection; keep counters and the last problem
        old = self.status
        self.status = FeedStatus(state="waiting", problem=old.problem,
                                 problem_detail=old.problem_detail, problem_at=old.problem_at,
                                 late_frames=old.late_frames,
                                 output_late_frames=old.output_late_frames, resyncs=old.resyncs)
        if pipe.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
            self._fail("could not start SRT input (check the URI / port)")

    def _on_demux_pad(self, demux, pad):
        caps = pad.get_current_caps() or pad.query_caps(None)
        name = caps.get_structure(0).get_name()
        if name == "video/x-h264":
            desc = (
                "queue max-size-time=0 max-size-bytes=0 max-size-buffers=200 ! "
                "h264parse ! video/x-h264,stream-format=byte-stream,alignment=au ! "
                "appsink name=vsink emit-signals=true sync=false"
            )
            handler = self._on_video_sample
        elif name == "audio/mpeg":
            desc = (
                "queue max-size-time=0 max-size-bytes=0 max-size-buffers=200 ! "
                "aacparse ! appsink name=asink emit-signals=true sync=false"
            )
            handler = self._on_audio_sample
            self._audio_pad_seen = True
            self.status.has_audio = True
        else:
            log.info("%s: ignoring stream %s", self.cfg.name, name)
            return
        bin_ = Gst.parse_bin_from_description(desc, True)
        sink = bin_.get_by_name("vsink") or bin_.get_by_name("asink")
        sink.connect("new-sample", handler)
        self._ingest.add(bin_)
        bin_.sync_state_with_parent()
        pad.link(bin_.get_static_pad("sink"))

    def _build_output(self, video_caps: Gst.Caps):
        s = self.engine.settings
        q_hold = "queue max-size-buffers=0 max-size-bytes=0 max-size-time=20000000000"
        decode = s.decoder or "decodebin"
        appsrc = "appsrc is-live=true format=time do-timestamp=false block=false max-bytes=0"
        video = f"{appsrc} name=vsrc ! h264parse ! {q_hold} ! {decode} ! "
        if s.preview_fps > 0:
            # Small JPEG thumbnails of the synced output for the admin page. The
            # leaky queue + videorate drop frames before any scaling work, so the
            # preview costs a few frames per second of 320 px JPEG encoding.
            video += (
                "tee name=vt "
                "vt. ! queue leaky=downstream max-size-buffers=1 max-size-bytes=0 max-size-time=0 "
                f"! videorate drop-only=true max-rate={int(s.preview_fps)} "
                "! videoscale ! videoconvert ! video/x-raw,width=320,pixel-aspect-ratio=1/1 "
                "! jpegenc quality=70 "
                "! appsink name=preview sync=true max-buffers=1 drop=true emit-signals=true "
                "vt. ! queue max-size-buffers=2 max-size-bytes=0 max-size-time=0 ! "
            )
        video += "videoconvert ! "
        audio = (
            f"{appsrc} name=asrc ! aacparse ! {q_hold} ! avdec_aac ! audioconvert ! audioresample ! "
            if self._audio_pad_seen else None
        )
        if s.sink == "ndi":
            name = self.ndi_name().replace('"', "")
            desc = f'ndisinkcombiner name=comb ! ndisink name=nout ndi-name="{name}" ' + video + "comb.video "
            if audio:
                desc += audio + "comb.audio"
        else:  # "test": sinks that sync to the clock and report render timing
            desc = video + "fakesink name=vout sync=true signal-handoffs=true qos=true "
            if audio:
                desc += audio + "fakesink sync=true"
        log.info("%s output: %s", self.cfg.name, desc)
        pipe = Gst.parse_launch(desc)
        pipe.use_clock(self.engine.clock)
        pipe.set_start_time(NONE)
        pipe.set_base_time(0)  # running time == wall clock (ns since epoch)
        pipe.set_latency(int(s.output_latency_ms * MS))
        self._extra_lat = 0
        self.status.output_latency_ms = s.output_latency_ms
        self._vsrc = pipe.get_by_name("vsrc")
        self._vsrc.set_caps(video_caps)
        self._asrc = pipe.get_by_name("asrc")
        if self._asrc is not None and self._audio_caps is not None:
            self._asrc.set_caps(self._audio_caps)
        preview = pipe.get_by_name("preview")
        if preview is not None:
            preview.connect("new-sample", self._on_preview)
        vout = pipe.get_by_name("vout")
        if vout is not None:
            vout.connect("handoff", self._on_rendered)
        nout = pipe.get_by_name("nout")
        if nout is not None:
            # ndisink has no handoff signal. Watch buffers as they reach it: a
            # buffer that arrives early is held until its slot and sent then, so
            # "shown" is the later of arrival and the scheduled time.
            nout.get_static_pad("sink").add_probe(Gst.PadProbeType.BUFFER, self._on_ndi_buffer)
        bus = pipe.get_bus()
        bus.add_signal_watch()
        bus.connect("message", self._on_bus, "output")
        self._output = pipe
        pipe.set_state(Gst.State.PLAYING)

    # ---------------------------------------------------------------- samples
    def _offset(self) -> int:
        s = self.engine.settings
        # If the output chain needs more than the Output latency setting, its
        # pipeline runs with the higher latency and frames are stamped that much
        # earlier, so they still go out at capture + delay + Output latency and
        # stay in sync with the other feeds.
        return (self._base + int(s.delay_ms * MS) + int(self.cfg.trim_ms * MS)
                - self._extra_lat)

    def _on_video_sample(self, sink):
        sample = sink.emit("pull-sample")
        if sample is None:
            return Gst.FlowReturn.OK
        buf = sample.get_buffer()
        now = self.engine.clock.get_time()
        pts = buf.pts
        if pts == NONE:
            return Gst.FlowReturn.OK
        ok, info = buf.map(Gst.MapFlags.READ)
        if not ok:
            return Gst.FlowReturn.OK
        try:
            sei = self._parser.parse_access_unit(bytes(info.data))
        finally:
            buf.unmap(info)

        caps = sample.get_caps()
        caps_str = caps.to_string() if caps is not None else ""
        with self._lock:
            st = self.status
            if caps_str != self._vcaps_str or not st.video_codec:
                self._vcaps_str = caps_str
                _read_video_caps(st, caps)
            self._stats(now, buf.get_size())
            if self._parser.sps:
                self._tcclock.set_fps(self._parser.sps.frame_rate)
            for t in sei.payload_types:
                if t not in st.sei_types:
                    st.sei_types.append(t)

            capture = None
            if sei.timestamps:
                tc = sei.timestamps[0]
                capture = self._tcclock.to_epoch_ns(tc, now)
                st.timecode_seen = True
                st.last_timecode = str(tc)
                st.arrival_latency_ms = _ema(st.arrival_latency_ms, (now - capture) / MS)
                if self._tcclock.zone_offset_ns is not None:
                    st.tc_zone_utc_offset_min = -self._tcclock.zone_offset_ns // (60 * SEC)
                st.clock_warning = self._clock_warning(st.arrival_latency_ms)

            jumped = self._last_pts is not None and abs(pts - self._last_pts) > 2 * SEC
            self._last_pts = pts
            if self.cfg.mode == "timecode" and capture is not None:
                new_base = capture - pts
                if self._base is not None and abs(new_base - self._base) > 5 * MS:
                    st.resyncs += 1
                self._base = new_base
            elif self._base is None or (jumped and capture is None):
                # manual mode, or no timecode yet: anchor on arrival time
                self._base = now - pts

            target = pts + self._offset()
            headroom = target - now
            st.headroom_ms = _ema(st.headroom_ms, headroom / MS)
            if headroom < 0:
                st.late_frames += 1
            if capture is not None and len(self._capture_by_pts) < 1000:
                self._capture_by_pts[target] = capture

            if self._output is None:
                self._build_output(sample.get_caps())
            if st.state != "live":
                st.problem = st.problem_detail = ""
                st.problem_at = None
            st.state = "live"
            vsrc = self._vsrc
            shift = target - pts

        out = retimed(buf, shift)
        vsrc.emit("push-buffer", out)
        return Gst.FlowReturn.OK

    def _clock_warning(self, arrival_ms: float) -> str:
        """Arrival time outside what a network can do means the clocks disagree."""
        delay = self.engine.settings.delay_ms
        if abs(arrival_ms) > 30 * 60_000:
            return ("The timecode is hours away from this computer's clock. It's probably in "
                    "another time zone: set Timecode time zone to Auto-detect.")
        if arrival_ms < -40:
            return (f"This camera's clock is {_dur(-arrival_ms)} ahead of this computer. "
                    "Check NTP on both (frames are held until their time comes).")
        if arrival_ms > max(10_000, delay):
            return (f"Frames arrive {_dur(arrival_ms)} after capture, more than the delay. "
                    "Check NTP on the camera and this computer, or raise the delay.")
        return ""

    def _on_audio_sample(self, sink):
        sample = sink.emit("pull-sample")
        if sample is None:
            return Gst.FlowReturn.OK
        buf = sample.get_buffer()
        now = self.engine.clock.get_time()
        with self._lock:
            if self._audio_caps is None:
                self._audio_caps = sample.get_caps()
                if self._asrc is not None:
                    self._asrc.set_caps(self._audio_caps)
            st = self.status
            if not st.audio_codec:
                _read_audio_caps(st, self._audio_caps)
            win = self._audio_bytes
            win.append((now, buf.get_size()))
            while win and now - win[0][0] > SEC:
                win.popleft()
            st.audio_kbps = sum(b for _, b in win) * 8 / 1000
            if self._base is None or self._asrc is None:
                return Gst.FlowReturn.OK
            if buf.pts == NONE:
                return Gst.FlowReturn.OK
            shift = self._offset()
            asrc = self._asrc
        out = retimed(buf, shift)
        asrc.emit("push-buffer", out)
        return Gst.FlowReturn.OK

    def _on_preview(self, sink):
        sample = sink.emit("pull-sample")
        if sample is not None:
            buf = sample.get_buffer()
            ok, info = buf.map(Gst.MapFlags.READ)
            if ok:
                jpeg = bytes(info.data)
                buf.unmap(info)
                with self._lock:
                    self._preview = (jpeg, time.time())
        return Gst.FlowReturn.OK

    def preview(self) -> tuple[bytes, float] | None:
        with self._lock:
            return self._preview

    def _on_ndi_buffer(self, pad, info):
        buf = info.get_buffer()
        if buf is not None and buf.pts != NONE:
            self._record_shown(buf.pts, self.engine.clock.get_time(), held_by_sink=True)
        return Gst.PadProbeReturn.OK

    def _on_rendered(self, sink, buf, pad):
        self._record_shown(buf.pts, self.engine.clock.get_time())

    def _record_shown(self, pts: int, now: int, held_by_sink: bool = False):
        lat = int(self.engine.settings.output_latency_ms * MS) + self._extra_lat
        slot = pts + lat
        with self._lock:
            st = self.status
            st.render_error_ms = _ema(st.render_error_ms, (now - slot) / MS)
            if now > slot + 20 * MS:
                st.output_late_frames += 1
            shown = max(now, slot) if held_by_sink else now
            capture = self._capture_by_pts.pop(pts, None)
            if capture is not None:
                st.capture_to_render_ms = _ema(st.capture_to_render_ms, (shown - capture) / MS)
            if len(self._capture_by_pts) > 600:
                for k in sorted(self._capture_by_pts)[:300]:
                    del self._capture_by_pts[k]

    def _stats(self, now, size):
        st = self.status
        st.frames += 1
        self._frame_times.append(now)
        self._bytes_window.append((now, size))
        while self._bytes_window and now - self._bytes_window[0][0] > SEC:
            self._bytes_window.popleft()
        st.bitrate_kbps = sum(b for _, b in self._bytes_window) * 8 / 1000
        if len(self._frame_times) > 1:
            span = self._frame_times[-1] - self._frame_times[0]
            if span > 0:
                st.fps = (len(self._frame_times) - 1) * SEC / span

    # -------------------------------------------------------------------- bus
    def _on_bus(self, bus, msg, which):
        t = msg.type
        if t == Gst.MessageType.ERROR:
            err, dbg = msg.parse_error()
            log.warning("%s %s error: %s (%s)", self.cfg.name, which, err.message, dbg)
            self._fail(err.message)
        elif t == Gst.MessageType.EOS:
            log.info("%s %s: end of stream", self.cfg.name, which)
            self._fail("stream ended")
        elif t == Gst.MessageType.LATENCY and which == "output":
            self._fit_output_latency()
        elif t == Gst.MessageType.WARNING:
            w, dbg = msg.parse_warning()
            if which == "output" and dbg and "Configured latency is lower than detected" in dbg:
                self._fit_output_latency()  # handled: raise this feed's pipeline latency
                return
            text = w.message
            if which != "ingest" and dbg:
                # GStreamer's short text ("clock problem.") says little on its own;
                # the detail names the element and the actual issue.
                if "Impossible to configure latency" in dbg:
                    text += (" Startup latency check failed (harmless if video is flowing): "
                             + dbg.rsplit("):", 1)[-1].strip())
                else:
                    text += f" ({dbg})"
            self._note_problem(text, which)

    def _fit_output_latency(self):
        """Give the output pipeline at least the latency its elements report.

        The NDI combiner holds a frame or two and decoders add their own delay, so
        the chain can need more than the Output latency setting (e.g. 120 ms at
        29.97 fps). Run this pipeline with what it needs and stamp frames that much
        earlier (see _offset), which keeps every feed's output time the same.
        """
        pipe = self._output
        if pipe is None:
            return
        q = Gst.Query.new_latency()
        if not pipe.query(q):
            return
        _live, min_lat, _max = q.parse_latency()
        configured = int(self.engine.settings.output_latency_ms * MS)
        with self._lock:
            current = configured + self._extra_lat
            if min_lat <= current:
                pipe.recalculate_latency()
                return
            step = 10 * MS
            need = -(-(min_lat + step) // step) * step  # detected + margin, rounded up to 10 ms
            self._extra_lat = need - configured
            self.status.output_latency_ms = need / MS
        log.info("%s output: chain needs %.0f ms; running it at %.0f ms (Output latency "
                 "setting %.0f ms is kept by stamping frames earlier)",
                 self.cfg.name, min_lat / MS, need / MS, configured / MS)
        pipe.set_latency(need)

    def _note_problem(self, message: str, which: str = "ingest"):
        """Keep the latest connection problem for the admin page; log each kind once per 10 s."""
        now = time.time()
        with self._lock:
            st = self.status
            if which == "ingest" and st.state != "live":
                st.problem = explain_srt_problem(message, self.cfg)
                st.problem_detail = message
                st.problem_at = now
            last = self._logged.get(message, 0)
            if now - last < 10:
                return
            self._logged[message] = now
        log.info("%s %s: %s", self.cfg.name, which, message)

    def _fail(self, message: str):
        self._note_problem(message)
        with self._lock:
            self.status.state = "error"
            self.status.error = message
            if not self._running:
                return
            self._restart_id += 1
            rid = self._restart_id
        # tear down & retry from the main loop, not from a streaming thread
        GLib.idle_add(self._schedule_retry, rid)

    def _schedule_retry(self, rid):
        GLib.timeout_add(1500, self._retry, rid)
        return False

    def _retry(self, rid):
        with self._lock:
            if not self._running or rid != self._restart_id:
                return False
            self._teardown()
            self._build_ingest()
        return False

    def snapshot(self) -> dict:
        with self._lock:
            return {**self.cfg.public(), "ndi_name": self.ndi_name(), "status": asdict(self.status)}
