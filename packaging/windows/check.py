"""Run with the bundled Python to check the package: python\python.exe check.py"""
import srtsync.gstenv as env
import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gst  # noqa: E402

Gst.init(None)
print(Gst.version_string(), "from", env.INFO["gstreamer"])
need = {"srtsrc": "SRT input", "tsdemux": "MPEG-TS", "h264parse": "H.264 parser", "aacparse": "AAC parser",
        "avdec_aac": "AAC decoder", "avdec_h264": "software H.264 decoder", "decodebin": "decodebin",
        "jpegenc": "preview", "videoconvert": "videoconvert",
        "ndisinkcombiner": "NDI output", "ndisink": "NDI output"}
missing = [f"{e} ({why})" for e, why in need.items() if Gst.ElementFactory.find(e) is None]
hw = [e for e in ("d3d11h264dec", "d3d12h264dec", "nvh264dec", "qsvh264dec") if Gst.ElementFactory.find(e)]
print("Hardware H.264 decoders:", ", ".join(hw) or "none found")
print("NDI runtime:", env.find_ndi_runtime() or "not found (install NDI Tools)")
if missing:
    raise SystemExit("Missing elements: " + ", ".join(missing))
print("All GStreamer elements found.")
