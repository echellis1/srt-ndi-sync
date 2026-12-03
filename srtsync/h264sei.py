"""Minimal H.264 Annex-B parser for the bits we need: SPS VUI/HRD fields and the
picture-timing / user-data SEI messages that carry per-frame timecode.

Pure Python, no GStreamer dependency, so it can be unit tested and reused by
the probe tool.
"""
from __future__ import annotations

from dataclasses import dataclass, field

NAL_SEI = 6
NAL_SPS = 7

SEI_PIC_TIMING = 1
SEI_USER_DATA_UNREGISTERED = 5

# Table D-1: NumClockTS by pic_struct
_NUM_CLOCK_TS = [1, 1, 1, 2, 2, 3, 3, 2, 3]

_HIGH_PROFILES = {100, 110, 122, 244, 44, 83, 86, 118, 128, 138, 139, 134, 135}


class BitReader:
    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0  # in bits

    def bits_left(self) -> int:
        return len(self.data) * 8 - self.pos

    def u(self, n: int) -> int:
        if n == 0:
            return 0
        if n > self.bits_left():
            raise EOFError("read past end of RBSP")
        val = 0
        for _ in range(n):
            byte = self.data[self.pos >> 3]
            val = (val << 1) | ((byte >> (7 - (self.pos & 7))) & 1)
            self.pos += 1
        return val

    def ue(self) -> int:
        zeros = 0
        while self.u(1) == 0:
            zeros += 1
            if zeros > 31:
                raise ValueError("bad exp-golomb code")
        return (1 << zeros) - 1 + self.u(zeros)

    def se(self) -> int:
        k = self.ue()
        return (k + 1) // 2 if k & 1 else -(k // 2)

    def i(self, n: int) -> int:
        v = self.u(n)
        return v - (1 << n) if n and v >> (n - 1) else v


def split_nals(data: bytes) -> list[bytes]:
    """Split an Annex-B byte stream into NAL units (start codes removed)."""
    nals = []
    n = len(data)
    i = data.find(b"\x00\x00\x01")
    while i != -1:
        start = i + 3
        nxt = data.find(b"\x00\x00\x01", start)
        end = n if nxt == -1 else nxt
        # strip trailing zero bytes (part of a 4-byte start code / trailing_zero_8bits)
        while end > start and data[end - 1] == 0:
            end -= 1
        if end > start:
            nals.append(data[start:end])
        i = nxt
    return nals


def unescape(nal_payload: bytes) -> bytes:
    """Remove emulation prevention bytes (00 00 03 -> 00 00)."""
    if b"\x00\x00\x03" not in nal_payload:
        return nal_payload
    out = bytearray()
    zeros = 0
    for b in nal_payload:
        if zeros >= 2 and b == 3:
            zeros = 0
            continue
        out.append(b)
        zeros = zeros + 1 if b == 0 else 0
    return bytes(out)


@dataclass
class SpsInfo:
    profile_idc: int = 0
    timing_info_present: bool = False
    num_units_in_tick: int = 0
    time_scale: int = 0
    cpb_dpb_delays_present: bool = False
    cpb_removal_delay_length: int = 24
    dpb_output_delay_length: int = 24
    time_offset_length: int = 24
    pic_struct_present: bool = False

    @property
    def frame_rate(self) -> float | None:
        if self.timing_info_present and self.num_units_in_tick:
            return self.time_scale / (2.0 * self.num_units_in_tick)
        return None


def _skip_scaling_list(r: BitReader, size: int) -> None:
    last, nxt = 8, 8
    for _ in range(size):
        if nxt != 0:
            nxt = (last + r.se() + 256) % 256
        last = nxt if nxt != 0 else last


def _parse_hrd(r: BitReader, sps: SpsInfo) -> None:
    cpb_cnt = r.ue() + 1
    r.u(4)
    r.u(4)
    for _ in range(cpb_cnt):
        r.ue()
        r.ue()
        r.u(1)
    r.u(5)  # initial_cpb_removal_delay_length_minus1
    sps.cpb_removal_delay_length = r.u(5) + 1
    sps.dpb_output_delay_length = r.u(5) + 1
    sps.time_offset_length = r.u(5)


def parse_sps(rbsp: bytes) -> SpsInfo:
    """rbsp: unescaped SPS NAL payload *without* the 1-byte NAL header."""
    r = BitReader(rbsp)
    sps = SpsInfo()
    sps.profile_idc = r.u(8)
    r.u(8)
    r.u(8)
    r.ue()
    if sps.profile_idc in _HIGH_PROFILES:
        chroma = r.ue()
        if chroma == 3:
            r.u(1)
        r.ue()
        r.ue()
        r.u(1)
        if r.u(1):
            for idx in range(8 if chroma != 3 else 12):
                if r.u(1):
                    _skip_scaling_list(r, 16 if idx < 6 else 64)
    r.ue()  # log2_max_frame_num_minus4
    poc_type = r.ue()
    if poc_type == 0:
        r.ue()
    elif poc_type == 1:
        r.u(1)
        r.se()
        r.se()
        for _ in range(r.ue()):
            r.se()
    r.ue()
    r.u(1)
    r.ue()
    r.ue()
    if not r.u(1):  # frame_mbs_only_flag
        r.u(1)
    r.u(1)
    if r.u(1):  # frame_cropping
        r.ue(), r.ue(), r.ue(), r.ue()
    if not r.u(1):  # vui_parameters_present_flag
        return sps
    if r.u(1):  # aspect_ratio_info_present
        if r.u(8) == 255:
            r.u(16)
            r.u(16)
    if r.u(1):
        r.u(1)
    if r.u(1):  # video_signal_type_present
        r.u(3)
        r.u(1)
        if r.u(1):
            r.u(24)
    if r.u(1):
        r.ue()
        r.ue()
    if r.u(1):  # timing_info_present
        sps.timing_info_present = True
        sps.num_units_in_tick = r.u(32)
        sps.time_scale = r.u(32)
        r.u(1)
    nal_hrd = r.u(1)
    if nal_hrd:
        _parse_hrd(r, sps)
    vcl_hrd = r.u(1)
    if vcl_hrd:
        _parse_hrd(r, sps)
    if nal_hrd or vcl_hrd:
        sps.cpb_dpb_delays_present = True
        r.u(1)
    sps.pic_struct_present = bool(r.u(1))
    return sps


@dataclass
class ClockTimestamp:
    hours: int
    minutes: int
    seconds: int
    frames: int
    field_based: bool = False
    counting_type: int = 0
    drop_frame: bool = False
    discontinuity: bool = False
    time_offset: int = 0

    def __str__(self) -> str:
        sep = ";" if self.drop_frame else ":"
        return f"{self.hours:02d}:{self.minutes:02d}:{self.seconds:02d}{sep}{self.frames:02d}"


@dataclass
class UserData:
    uuid: bytes
    payload: bytes


@dataclass
class SeiResult:
    timestamps: list[ClockTimestamp] = field(default_factory=list)
    pic_struct: int | None = None
    user_data: list[UserData] = field(default_factory=list)
    payload_types: list[int] = field(default_factory=list)


class _TcState:
    """Holds last full h/m/s for SEIs that only send partial timestamps."""

    def __init__(self):
        self.h = self.m = self.s = 0


def _parse_pic_timing(payload: bytes, sps: SpsInfo, state: _TcState, out: SeiResult) -> None:
    r = BitReader(payload)
    if sps.cpb_dpb_delays_present:
        r.u(sps.cpb_removal_delay_length)
        r.u(sps.dpb_output_delay_length)
    if not sps.pic_struct_present:
        return
    pic_struct = r.u(4)
    out.pic_struct = pic_struct
    if pic_struct >= len(_NUM_CLOCK_TS):
        return
    for _ in range(_NUM_CLOCK_TS[pic_struct]):
        if not r.u(1):  # clock_timestamp_flag
            continue
        r.u(2)  # ct_type
        field_based = bool(r.u(1))
        counting_type = r.u(5)
        full = r.u(1)
        discontinuity = bool(r.u(1))
        dropped = bool(r.u(1))
        n_frames = r.u(8)
        if full:
            state.s = r.u(6)
            state.m = r.u(6)
            state.h = r.u(5)
        else:
            if r.u(1):
                state.s = r.u(6)
                if r.u(1):
                    state.m = r.u(6)
                    if r.u(1):
                        state.h = r.u(5)
        offset = r.i(sps.time_offset_length) if sps.time_offset_length else 0
        out.timestamps.append(
            ClockTimestamp(
                state.h, state.m, state.s, n_frames,
                field_based=field_based,
                counting_type=counting_type,
                drop_frame=dropped or counting_type == 4,
                discontinuity=discontinuity,
                time_offset=offset,
            )
        )


def parse_sei(rbsp: bytes, sps: SpsInfo | None, state: _TcState, out: SeiResult) -> None:
    """rbsp: unescaped SEI NAL payload without NAL header."""
    i = 0
    n = len(rbsp)
    while i < n and not (i == n - 1 and rbsp[i] == 0x80):
        ptype = 0
        while i < n and rbsp[i] == 0xFF:
            ptype += 255
            i += 1
        if i >= n:
            return
        ptype += rbsp[i]
        i += 1
        psize = 0
        while i < n and rbsp[i] == 0xFF:
            psize += 255
            i += 1
        if i >= n:
            return
        psize += rbsp[i]
        i += 1
        if i + psize > n:  # truncated / trailing garbage
            return
        payload = rbsp[i:i + psize]
        i += psize
        out.payload_types.append(ptype)
        try:
            if ptype == SEI_PIC_TIMING and sps is not None:
                _parse_pic_timing(payload, sps, state, out)
            elif ptype == SEI_USER_DATA_UNREGISTERED and len(payload) >= 16:
                out.user_data.append(UserData(payload[:16], payload[16:]))
        except (EOFError, ValueError):
            pass


class H264SeiParser:
    """Stateful parser: feed it one access unit at a time."""

    def __init__(self):
        self.sps: SpsInfo | None = None
        self._tc = _TcState()

    def parse_access_unit(self, data: bytes) -> SeiResult:
        res = SeiResult()
        for nal in split_nals(data):
            ntype = nal[0] & 0x1F
            if ntype == NAL_SPS:
                try:
                    self.sps = parse_sps(unescape(nal[1:]))
                except (EOFError, ValueError):
                    pass
            elif ntype == NAL_SEI:
                parse_sei(unescape(nal[1:]), self.sps, self._tc, res)
        return res
