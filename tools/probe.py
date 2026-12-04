#!/usr/bin/env python3
"""Inspect what timing data a camera puts in its stream.

  python tools/probe.py sample.ts                       # a recording
  python tools/probe.py "srt://:9001?mode=listener"     # live, wait for the camera to call in
  python tools/probe.py "srt://:9001?mode=listener" --record sample.ts --seconds 30

Prints, per frame: PTS, SEI message types, picture-timing timecode, and any
user-data-unregistered UUIDs (where vendors put proprietary timestamps), then
a summary. Use this on a GY-HC500 stream to confirm where its NTP time lives.
"""
import argparse
import collections
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import srtsync.gstenv  # noqa: E402,F401  (sets up GStreamer paths before gi)
import gi  # noqa: E402

gi.require_version("Gst", "1.0")
from gi.repository import GLib, Gst  # noqa: E402

from srtsync.h264sei import H264SeiParser  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("source", help="file path (.ts / .h264) or srt:// URI")
    ap.add_argument("--record", help="also save the raw stream to this .ts file (SRT sources only)")
    ap.add_argument("--seconds", type=float, default=15)
    ap.add_argument("--show", type=int, default=20, help="frames to print in detail")
    args = ap.parse_args()

    Gst.init(None)
    if args.source.startswith("srt://"):
        src = f'srtsrc uri="{args.source}"'
        if args.record:
            src += f' ! tee name=t t. ! queue ! filesink location="{args.record}" t.'
    else:
        src = f'filesrc location="{args.source}"'
    is_es = args.source.endswith((".h264", ".264"))
    demux = "" if is_es else " ! tsdemux"
    desc = (f"{src} ! queue{demux} ! h264parse ! video/x-h264,stream-format=byte-stream,alignment=au "
            "! appsink name=s emit-signals=true sync=false")
    pipe = Gst.parse_launch(desc)
    parser = H264SeiParser()
    loop = GLib.MainLoop()
    stats = dict(frames=0, with_tc=0, first=None)
    sei_counts = collections.Counter()
    uuids = collections.Counter()
    uuid_example = {}

    def on_sample(sink):
        sample = sink.emit("pull-sample")
        buf = sample.get_buffer()
        ok, info = buf.map(Gst.MapFlags.READ)
        data = bytes(info.data)
        buf.unmap(info)
        res = parser.parse_access_unit(data)
        stats["frames"] += 1
        if stats["first"] is None:
            stats["first"] = time.time()
            if parser.sps:
                print(f"SPS: {parser.sps}")
        sei_counts.update(res.payload_types)
        if res.timestamps:
            stats["with_tc"] += 1
        for ud in res.user_data:
            u = ud.uuid.hex()
            uuids[u] += 1
            uuid_example.setdefault(u, ud.payload[:48])
        if stats["frames"] <= args.show:
            pts = buf.pts / 1e9 if buf.pts != Gst.CLOCK_TIME_NONE else float("nan")
            tcs = " ".join(str(t) for t in res.timestamps) or "-"
            ud = " ".join(u.uuid.hex()[:8] for u in res.user_data)
            print(f"frame {stats['frames']:4d} pts={pts:10.4f} sei={res.payload_types} tc={tcs} "
                  f"pic_struct={res.pic_struct} {('userdata=' + ud) if ud else ''}  "
                  f"wall={time.strftime('%H:%M:%S', time.gmtime())}")
        if stats["first"] and time.time() - stats["first"] > args.seconds:
            GLib.idle_add(loop.quit)
        return Gst.FlowReturn.OK

    pipe.get_by_name("s").connect("new-sample", on_sample)
    bus = pipe.get_bus()
    bus.add_signal_watch()

    def on_msg(bus, msg):
        if msg.type in (Gst.MessageType.EOS, Gst.MessageType.ERROR):
            if msg.type == Gst.MessageType.ERROR:
                print("error:", msg.parse_error()[0].message)
            loop.quit()
    bus.connect("message", on_msg)
    pipe.set_state(Gst.State.PLAYING)
    print("waiting for video…")
    try:
        loop.run()
    except KeyboardInterrupt:
        pass
    pipe.send_event(Gst.Event.new_eos())
    time.sleep(0.5)
    pipe.set_state(Gst.State.NULL)

    print("\n=== summary ===")
    print(f"frames: {stats['frames']}, frames with picture-timing timecode: {stats['with_tc']}")
    print(f"SEI payload types seen: {dict(sei_counts)}  (1 = picture timing, 5 = user data)")
    for u, n in uuids.items():
        print(f"user-data UUID {u}: {n} frames, first bytes: {uuid_example[u].hex()}")
    if stats["frames"] and stats["with_tc"] == 0:
        print("No picture-timing timecode found: check the camera's timecode/NTP settings, "
              "or send this output so the reader can be extended for the camera's format.")


if __name__ == "__main__":
    main()
