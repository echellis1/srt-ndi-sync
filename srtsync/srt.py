"""SRT connection settings for one feed, and the srtsrc URI built from them."""
from __future__ import annotations

import ipaddress
import re
from urllib.parse import parse_qs, quote, urlsplit

MODES = ("listener", "caller", "rendezvous")
_HOSTNAME = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9_]([A-Za-z0-9_-]*[A-Za-z0-9_])?"
                       r"(\.[A-Za-z0-9_]([A-Za-z0-9_-]*[A-Za-z0-9_])?)*\.?$")


def _is_ipv6(host: str) -> bool:
    try:
        return isinstance(ipaddress.ip_address(host.split("%")[0]), ipaddress.IPv6Address)
    except ValueError:
        return False


def split_address(text: str) -> dict:
    """Clean up what people paste into the address box.

    Accepts a bare host ("192.168.1.50", "live.castr.io"), host:port, [ipv6]:port,
    or a whole SRT URL ("srt://live.castr.io:9998?streamid=..."). Returns
    {"host": ..., and "port" / "stream_id" / "passphrase" / "latency_ms" / "srt_mode"
    when the text contained them}.
    """
    text = (text or "").strip()
    out: dict = {}
    if not text:
        return {"host": ""}
    if "://" not in text and not _is_ipv6(text):
        text = "srt://" + text
    if "://" in text:
        parts = urlsplit(text)
        try:
            port = parts.port
        except ValueError:
            raise ValueError(f"'{text}' has an invalid port")
        out["host"] = parts.hostname or ""
        if port:
            out["port"] = port
        q = {k: v[-1] for k, v in parse_qs(parts.query).items()}
        if "streamid" in q:
            out["stream_id"] = q["streamid"]
        if "passphrase" in q:
            out["passphrase"] = q["passphrase"]
        if "latency" in q and q["latency"].isdigit():
            out["latency_ms"] = int(q["latency"])
        mode = {"client": "caller", "server": "listener"}.get(q.get("mode", ""), q.get("mode", ""))
        if mode in MODES:
            out["srt_mode"] = mode
    else:
        out["host"] = text
    return out


def check_host(host: str) -> None:
    if host and not (_HOSTNAME.match(host) or _is_ipv6(host)):
        raise ValueError(f"'{host}' isn't a valid address (use an IP like 192.168.1.50 or a hostname)")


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
    check_host(host.strip())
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
    if _is_ipv6(host):
        host = f"[{host}]"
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
