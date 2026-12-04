"""Make GStreamer and the NDI runtime findable before `import gi`.

Two ways GStreamer can be installed:

* System packages (Linux apt, Homebrew, the official installers): nothing to do.
* GStreamer's pip wheels (`pip install gstreamer-bundle`, macOS and Windows,
  no admin rights needed): the Python bindings and plugins live inside the
  venv, and the bundle's own helper puts them on the search paths.

The NDI plugin loads the NDI runtime (libndi.dylib / libndi.so.6 /
Processing.NDI.Lib.x64.dll) at run time. If NDI_RUNTIME_DIR_V6 isn't set, we
point it at the first known folder that contains the library, including the
per-user folder that tools/install_mac.sh fills without admin rights.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

_done = False
INFO = {"gstreamer": "system", "ndi_runtime": None}

APP_DATA = (
    Path.home() / "Library" / "Application Support" / "srt-ndi-sync"
    if sys.platform == "darwin"
    else Path(os.environ.get("LOCALAPPDATA", Path.home() / ".local" / "share")) / "srt-ndi-sync"
)

if sys.platform == "darwin":
    _NDI_LIB = "libndi.dylib"
    _NDI_DIRS = [
        APP_DATA / "ndi",
        Path("/Library/NDI SDK for Apple/lib/macOS"),
        Path("/Library/NDI SDK for Apple/lib/macos"),
        Path("/usr/local/lib"),
        Path("/opt/homebrew/lib"),
        Path("/Applications/NDI Video Monitor.app/Contents/Frameworks"),
    ]
elif sys.platform == "win32":
    _NDI_LIB = "Processing.NDI.Lib.x64.dll"
    _pf = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    _NDI_DIRS = [APP_DATA / "ndi", _pf / "NDI" / "NDI 6 Runtime" / "v6",
                 _pf / "NDI" / "NDI 6 SDK" / "Bin" / "x64"]
else:
    _NDI_LIB = "libndi.so.6"
    _NDI_DIRS = [APP_DATA / "ndi", Path("/usr/local/lib"), Path("/usr/lib"),
                 Path("/usr/local/lib64"), Path("/usr/lib64"),
                 Path("/usr/lib/x86_64-linux-gnu"), Path("/usr/lib/aarch64-linux-gnu"),
                 Path("/opt/ndi/lib")]


def _ldconfig_dir(name: str) -> Path | None:
    """Folder the dynamic loader would load `name` from, per `ldconfig -p`."""
    import subprocess
    for exe in ("ldconfig", "/sbin/ldconfig", "/usr/sbin/ldconfig"):
        try:
            out = subprocess.run([exe, "-p"], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        for line in out.splitlines():
            line = line.strip()
            if line.startswith(name + " ") and "=>" in line:
                return Path(line.split("=>", 1)[1].strip()).parent
        return None
    return None


def find_ndi_runtime() -> Path | None:
    for var in ("NDI_RUNTIME_DIR_V6", "NDI_RUNTIME_DIR_V5"):
        if os.environ.get(var) and (Path(os.environ[var]) / _NDI_LIB).exists():
            return Path(os.environ[var])
    for d in _NDI_DIRS:
        if (d / _NDI_LIB).exists():
            return d
    if sys.platform.startswith("linux"):
        return _ldconfig_dir(_NDI_LIB)
    return None


def setup() -> dict:
    """Idempotent. Returns what was found, for logging."""
    global _done
    info = INFO
    if _done:
        return info
    _done = True
    try:
        import gstreamer_libs  # from `pip install gstreamer-bundle`
    except ImportError:
        pass
    else:
        gstreamer_libs.setup_python_environment()
        info["gstreamer"] = "pip bundle"
    ndi = find_ndi_runtime()
    if ndi is not None:
        os.environ.setdefault("NDI_RUNTIME_DIR_V6", str(ndi))
        info["ndi_runtime"] = str(ndi)
    return info


setup()
