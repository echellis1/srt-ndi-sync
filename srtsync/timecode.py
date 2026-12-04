"""Turn per-frame time-of-day timecode into absolute wall-clock nanoseconds."""
from __future__ import annotations

import time

from .h264sei import ClockTimestamp

NS = 1_000_000_000
DAY_NS = 86_400 * NS
ZONE_STEP_NS = 15 * 60 * NS  # time zones are multiples of 15 minutes


class TimecodeClock:
    """Maps HH:MM:SS:FF timecode to UTC epoch nanoseconds.

    * Timecode has no date, so we pick the day that puts it closest to "now".
    * The timecode's time zone is `zone`: "utc", "local" (this computer's zone),
      or "auto", which detects the whole-zone offset (multiple of 15 min) from
      the first frame. Auto needs the camera clock within 7.5 min of ours.
    * Drop-frame timecode (29.97/59.94) is labelled at the nominal integer rate,
      so frames are divided by round(rate), which tracks real time closely.
    * At 60p some cameras count frames 0-29 twice; we detect that and advance
      the second frame by one frame period.
    """

    ZONES = ("auto", "utc", "local")

    def __init__(self, nominal_fps: float = 60.0, zone: str = "auto"):
        self.nominal_fps = nominal_fps
        self.zone = zone if zone in self.ZONES else "auto"
        self.zone_offset_ns: int | None = None
        self._max_frames_seen = 0
        self._frames_observed = 0
        self._last_key: tuple | None = None
        self._repeat = 0

    def set_fps(self, fps: float | None) -> None:
        if fps and 1 <= fps <= 120:
            self.nominal_fps = fps

    def tc_rate(self) -> float:
        fps = self.nominal_fps
        # Frames counter never exceeds 29 at 50/60p -> timecode counts at half rate.
        if fps > 30.5 and self._frames_observed >= 2 * round(fps) and self._max_frames_seen < round(fps / 2):
            return fps / 2
        return fps

    def to_epoch_ns(self, tc: ClockTimestamp, now_ns: int) -> int:
        self._frames_observed += 1
        self._max_frames_seen = max(self._max_frames_seen, tc.frames)
        rate = self.tc_rate()
        key = (tc.hours, tc.minutes, tc.seconds, tc.frames)
        if key == self._last_key:
            self._repeat += 1
        else:
            self._repeat = 0
        self._last_key = key

        tod_ns = (tc.hours * 3600 + tc.minutes * 60 + tc.seconds) * NS
        tod_ns += int(tc.frames * NS / max(1, round(rate)))
        if rate < self.nominal_fps:
            tod_ns += int(self._repeat * NS / self.nominal_fps)

        if self.zone_offset_ns is None:
            if self.zone == "utc":
                self.zone_offset_ns = 0
            elif self.zone == "local":
                # local -> UTC: subtract this computer's UTC offset (DST-aware)
                self.zone_offset_ns = -time.localtime(now_ns // NS).tm_gmtoff * NS
            else:
                self.zone_offset_ns = self._estimate_zone(tod_ns, now_ns)
        tod_ns = (tod_ns + self.zone_offset_ns) % DAY_NS

        day0 = (now_ns // DAY_NS) * DAY_NS
        candidates = (day0 - DAY_NS + tod_ns, day0 + tod_ns, day0 + DAY_NS + tod_ns)
        return min(candidates, key=lambda c: abs(c - now_ns))

    @staticmethod
    def _estimate_zone(tod_ns: int, now_ns: int) -> int:
        now_tod = now_ns % DAY_NS
        diff = (now_tod - tod_ns + DAY_NS // 2) % DAY_NS - DAY_NS // 2
        return round(diff / ZONE_STEP_NS) * ZONE_STEP_NS

    def reset(self) -> None:
        self.zone_offset_ns = None
        self._last_key = None
        self._repeat = 0
