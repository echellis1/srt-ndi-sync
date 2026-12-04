"""retimed() must work with both older GStreamer Python bindings and 1.26+,
which raise NotWritableMiniObject when setting pts on a shared buffer."""
import pytest

gi = pytest.importorskip("gi")
gi.require_version("Gst", "1.0")
from gi.repository import Gst  # noqa: E402

from srtsync.feed import NONE, retimed  # noqa: E402

Gst.init(None)


def test_retimed_real_buffer():
    buf = Gst.Buffer.new_wrapped(b"frame-data")
    buf.pts, buf.dts = 1_000, 900
    out = retimed(buf, 5_000)
    assert (out.pts, out.dts) == (6_000, 5_900)
    assert (buf.pts, buf.dts) == (1_000, 900)  # original untouched
    ok, info = out.map(Gst.MapFlags.READ)
    assert ok and bytes(info.data) == b"frame-data"
    out.unmap(info)


def test_retimed_keeps_missing_dts():
    buf = Gst.Buffer.new_wrapped(b"x")
    buf.pts = 10
    out = retimed(buf, 5)
    assert out.pts == 15 and out.dts == NONE


class StrictBuffer:
    """Behaves like a 1.26+ buffer: timestamps can only be set once writable."""

    def __init__(self, pts, dts):
        self._pts, self._dts, self.writable = pts, dts, True

    def get_size(self):
        return 0

    def copy_region(self, flags, offset, size):
        c = StrictBuffer(self._pts, self._dts)
        c.writable = False  # a fresh copy can still count as shared
        return c

    def make_writable(self):
        self.writable = True
        return True

    def _check(self):
        if not self.writable:
            raise RuntimeError("Trying to set pts on immutable GstBuffer")

    pts = property(lambda s: s._pts, lambda s, v: (s._check(), setattr(s, "_pts", v)))
    dts = property(lambda s: s._dts, lambda s, v: (s._check(), setattr(s, "_dts", v)))


def test_retimed_with_strict_bindings():
    out = retimed(StrictBuffer(100, 90), 1_000)
    assert (out.pts, out.dts) == (1_100, 1_090)
