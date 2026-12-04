"""Owns the shared wall clock, the GLib main loop, the feeds and the config file."""
from __future__ import annotations

import json
import logging
import os
import threading
import uuid
from dataclasses import asdict, dataclass, fields

from . import gstenv  # noqa: F401  (must run before gi)
import gi  # noqa: E402

gi.require_version("Gst", "1.0")
from gi.repository import GLib, Gst  # noqa: E402

from . import srt  # noqa: E402
from .feed import Feed, FeedConfig  # noqa: E402

log = logging.getLogger(__name__)


@dataclass
class Settings:
    delay_ms: float = 1500.0  # capture -> on-air delay, same for every feed
    output_latency_ms: float = 100.0  # fixed pipeline latency, same for every feed
    ndi_prefix: str = "SYNC"
    sink: str = "ndi"  # "ndi" | "test"
    preview_fps: float = 4.0  # admin-page thumbnails per second per feed; 0 = off
    decoder: str = ""  # "" = decodebin (picks VideoToolbox on macOS); or e.g. "vtdec_hw"


DEFAULT_FEEDS = [
    FeedConfig(id=f"cam{i}", name=f"Cam {i}", srt_mode="listener", port=9000 + i)
    for i in range(1, 5)
]


def _pick(cls, data: dict) -> dict:
    names = {f.name for f in fields(cls)}
    return {k: v for k, v in data.items() if k in names}


def _feed_fields(data: dict) -> dict:
    """Accept configs saved before SRT settings were split out of `uri`."""
    data = dict(data)
    if "uri" in data and "srt_mode" not in data:
        data.update(srt.parse_uri(data["uri"]))
    if isinstance(data.get("host"), str):
        # a pasted URL or host:port fills in the other fields it contains,
        # without overriding values typed into those fields
        parsed = srt.split_address(data["host"])
        data["host"] = parsed.pop("host")
        for k, v in parsed.items():
            if k in ("port", "srt_mode") or not data.get(k):
                data[k] = v
    data = _pick(FeedConfig, data)
    for k in ("port", "latency_ms"):
        if k in data:
            data[k] = int(data[k])
    if data.get("local_port") in ("", None):
        data["local_port"] = None
    elif "local_port" in data:
        data["local_port"] = int(data["local_port"])
    return data


class Engine:
    def __init__(self, config_path: str):
        Gst.init(None)
        self.config_path = config_path
        self.clock = Gst.SystemClock.obtain()
        self.clock.set_property("clock-type", Gst.ClockType.REALTIME)
        self.settings = Settings()
        self.feeds: dict[str, Feed] = {}
        self._lock = threading.RLock()
        self._loop = GLib.MainLoop()
        self._thread = threading.Thread(target=self._loop.run, name="glib", daemon=True)
        self._load()

    # ------------------------------------------------------------ lifecycle
    def start(self):
        self._thread.start()
        for f in self.feeds.values():
            f.start()

    def shutdown(self):
        for f in self.feeds.values():
            f.stop()
        self._loop.quit()

    # --------------------------------------------------------------- config
    def _load(self):
        cfgs = DEFAULT_FEEDS
        if os.path.exists(self.config_path):
            with open(self.config_path) as fh:
                data = json.load(fh)
            self.settings = Settings(**_pick(Settings, data.get("settings", {})))
            cfgs = [FeedConfig(**_feed_fields(f)) for f in data.get("feeds", [])]
        for c in cfgs:
            self.feeds[c.id] = Feed(c, self)

    def save(self):
        data = {
            "settings": asdict(self.settings),
            "feeds": [asdict(f.cfg) for f in self.feeds.values()],
        }
        tmp = self.config_path + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(data, fh, indent=2)
        os.replace(tmp, self.config_path)

    # ------------------------------------------------------------------ api
    def state(self) -> dict:
        with self._lock:
            feeds = [f.snapshot() for f in self.feeds.values()]
        lat = [f["status"]["arrival_latency_ms"] for f in feeds
               if f["enabled"] and f["status"]["arrival_latency_ms"] is not None]
        suggested = round(max(lat) + 250, -1) if lat else None
        return {
            "settings": asdict(self.settings),
            "feeds": feeds,
            "clock_ns": self.clock.get_time(),
            "suggested_delay_ms": suggested,
        }

    def update_settings(self, changes: dict):
        with self._lock:
            old = asdict(self.settings)
            self.settings = Settings(**{**old, **_pick(Settings, changes)})
            needs_restart = any(
                old[k] != getattr(self.settings, k)
                for k in ("sink", "decoder", "ndi_prefix", "output_latency_ms", "preview_fps")
            )
            self.save()
        if needs_restart:
            for f in list(self.feeds.values()):
                f.restart()

    def add_feed(self, data: dict) -> dict:
        with self._lock:
            data = _feed_fields(data)
            data.setdefault("id", uuid.uuid4().hex[:8])
            if data["id"] in self.feeds:
                raise ValueError("feed id already exists")
            feed = Feed(FeedConfig(**data), self)
            self.feeds[feed.cfg.id] = feed
            self.save()
        feed.start()
        return feed.snapshot()

    def update_feed(self, feed_id: str, changes: dict) -> dict:
        with self._lock:
            feed = self.feeds[feed_id]
            clear_pass = bool(changes.get("clear_passphrase"))
            changes = _feed_fields(changes)
            changes.pop("id", None)
            # blank passphrase field on the admin page means "keep the current one"
            if changes.get("passphrase") == "" and not clear_pass:
                changes.pop("passphrase")
            new_cfg = FeedConfig(**{**asdict(feed.cfg), **changes})  # validates
            restart = any(getattr(new_cfg, k) != getattr(feed.cfg, k)
                          for k in ("srt_mode", "host", "port", "local_port", "latency_ms",
                                    "passphrase", "stream_id", "name", "enabled"))
            mode_changed = (new_cfg.mode != feed.cfg.mode or new_cfg.tc_zone != feed.cfg.tc_zone)
            feed.cfg = new_cfg
            self.save()
        if restart:
            feed.restart()
        elif mode_changed:
            feed.resync()
        return feed.snapshot()

    def remove_feed(self, feed_id: str):
        with self._lock:
            feed = self.feeds.pop(feed_id)
            self.save()
        feed.stop()

    def resync(self, feed_id: str | None = None):
        targets = [self.feeds[feed_id]] if feed_id else list(self.feeds.values())
        for f in targets:
            f.resync()
