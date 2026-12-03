from srtsync.h264sei import BitReader, ClockTimestamp, H264SeiParser, unescape
from srtsync.timecode import NS, TimecodeClock


def test_exp_golomb():
    # bits: 1 | 010 | 011 | 00100  -> ue: 0, 1, 2, 3
    r = BitReader(bytes([0b10100110, 0b01000000]))
    assert [r.ue(), r.ue(), r.ue(), r.ue()] == [0, 1, 2, 3]


def test_unescape():
    assert unescape(b"\x00\x00\x03\x01\x05") == b"\x00\x00\x01\x05"


def _epoch(h, m, s, ms=0, day=20_000):
    return day * 86_400 * NS + ((h * 3600 + m * 60 + s) * 1000 + ms) * 1_000_000


def test_tc_maps_to_today_utc():
    c = TimecodeClock(60)
    now = _epoch(21, 0, 1)
    got = c.to_epoch_ns(ClockTimestamp(21, 0, 0, 30), now)
    assert got == _epoch(21, 0, 0, 500)


def test_tc_across_midnight():
    c = TimecodeClock(60)
    now = _epoch(0, 0, 1, day=20_001)
    got = c.to_epoch_ns(ClockTimestamp(23, 59, 59, 0), now)
    assert got == _epoch(23, 59, 59, day=20_000)


def test_local_time_zone_is_removed():
    c = TimecodeClock(60)
    now = _epoch(21, 0, 1)  # UTC
    got = c.to_epoch_ns(ClockTimestamp(16, 0, 0, 0), now)  # camera on EST
    assert got == _epoch(21, 0, 0)


def test_half_rate_timecode_at_60p():
    c = TimecodeClock(60)
    now = _epoch(12, 0, 5)
    out = []
    for sec in range(3):
        for f in range(30):
            for _ in range(2):
                out.append(c.to_epoch_ns(ClockTimestamp(12, 0, sec, f), now))
    # after detection, consecutive frames are 1/60 s apart
    tail = out[-10:]
    diffs = {b - a for a, b in zip(tail, tail[1:])}
    assert all(abs(d - NS // 60) <= 2 for d in diffs)


def test_parses_generated_stream():
    # SPS + SEI from x264 with pic-struct and GStreamer-written timecode 21:47:00:55
    sps = bytes.fromhex("0000000167f4001f90d9640280bfe27016a0c0c0c8000003000800000303c4f8c19240")
    sei = bytes.fromhex("0000000106010909043702fa80000040800480")
    p = H264SeiParser()
    p.parse_access_unit(sps)
    res = p.parse_access_unit(sei)
    assert p.sps.pic_struct_present
    assert [str(t) for t in res.timestamps] == ["21:47:00:55"]
