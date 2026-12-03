"""SRT connection settings for one feed, and the srtsrc URI built from them."""
from __future__ import annotations

from urllib.parse import parse_qs, quote, urlsplit

MODES = ("listener", "caller", "rendezvous")


MAX_STREAM_ID = 512  # bytes, SRT protocol limit


def validate(mode: str, host: str, port: int, local_port: int | None, latency_ms: int,
             passphrase: str, stream_id: str = "") -> None:
    if mode not in MODES:
        raise ValueError(f"SRT mode must be one of {', '.join(MODES)}")
    if not 1 <= int(port) <= 65535:
        raise ValueError("port must be 1-65535")
    if local_port is not None and not 1 <= int(local_port) <= 65535:
        raise ValueError("local port must be 1-65535")
    if mode in ("caller", "rendezvous") and not host.strip():
        raise ValueError(f"{mode} mode needs the camera's address")
    if not 20 <= int(latency_ms) <= 8000:
        raise ValueError("SRT latency must be 20-8000 ms")
    if passphrase and not 10 <= len(passphrase) <= 79:
        raise ValueError("SRT passphrase must be 10-79 characters")
    if len(stream_id.encode()) > MAX_STREAM_ID:
        raise ValueError(f"SRT stream ID must be at most {MAX_STREAM_ID} bytes")


def build_uri(mode: str, host: str, port: int, local_port: int | None, latency_ms: int,
              passphrase: str) -> str:
    """
    listener:   srt://[bind-address]:port?mode=listener      (camera calls us)
    caller:     srt://camera:port?mode=caller                (we call the camera)
    rendezvous: srt://camera:port?mode=rendezvous&localport= (both call each other)
    """
    host = host.strip()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"  # IPv6
    params = [f"mode={mode}", f"latency={int(latency_ms)}"]
    if mode == "rendezvous":
        params.append(f"localport={int(local_port or port)}")
    if passphrase:
        params.append(f"passphrase={quote(passphrase, safe='')}")
    return f"srt://{host}:{int(port)}?{'&'.join(params)}"


def parse_uri(uri: str) -> dict:
    """Best-effort conversion of an old free-form URI into structured fields."""
    parts = urlsplit(uri)
    q = {k: v[-1] for k, v in parse_qs(parts.query).items()}
    mode = q.get("mode", "caller" if parts.hostname else "listener")
    if mode == "client":
        mode = "caller"
    if mode == "server":
        mode = "listener"
    out = {
        "srt_mode": mode if mode in MODES else "listener",
        "host": parts.hostname or "",
        "port": parts.port or 9001,
        "latency_ms": int(q.get("latency", 500)),
        "passphrase": q.get("passphrase", ""),
    }
    if "streamid" in q:
        out["stream_id"] = q["streamid"]
    if "localport" in q:
        out["local_port"] = int(q["localport"])
    return out
