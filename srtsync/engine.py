"""Owns the shared wall clock, the GLib main loop, the feeds and the config file."""
from __future__ import annotations

import json
import logging
import os
import threading
import uuid
from dataclasses import asdict, dataclass, fields

import gi

gi.require_version("Gst", "1.0")
from gi.repository import GLib, Gst  # noqa: E402

from .feed import Feed, FeedConfig  # noqa: E402

log = logging.getLogger(__name__)


@dataclass
class Settings:
    delay_ms: float = 1500.0  # capture -> on-air delay, same for every feed
    output_latency_ms: float = 100.0  # fixed pipeline latency, same for every feed
    ndi_prefix: str = "SYNC"
    sink: str = "ndi"  # "ndi" | "test"
    decoder: str = ""  # "" = decodebin (picks VideoToolbox on macOS); or e.g. "vtdec_hw"


DEFAULT_FEEDS = [
    FeedConfig(id=f"cam{i}", name=f"Cam {i}", uri=f"srt://:{9000 + i}?mode=listener&latency=500")
    for i in range(1, 5)
]


def _pick(cls, data: dict) -> dict:
    names = {f.name for f in fields(cls)}
    return {k: v for k, v in data.items() if k in names}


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
            cfgs = [FeedConfig(**_pick(FeedConfig, f)) for f in data.get("feeds", [])]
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
                for k in ("sink", "decoder", "ndi_prefix", "output_latency_ms")
            )
            self.save()
        if needs_restart:
            for f in list(self.feeds.values()):
                f.restart()

    def add_feed(self, data: dict) -> dict:
        with self._lock:
            data = _pick(FeedConfig, data)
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
            changes = _pick(FeedConfig, changes)
            changes.pop("id", None)
            restart = any(k in changes and changes[k] != getattr(feed.cfg, k)
                          for k in ("uri", "name", "enabled"))
            mode_changed = "mode" in changes and changes["mode"] != feed.cfg.mode
            for k, v in changes.items():
                setattr(feed.cfg, k, v)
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
