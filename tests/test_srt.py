import pytest

from srtsync import srt
from srtsync.engine import _feed_fields
from srtsync.feed import FeedConfig


def test_listener_uri():
    c = FeedConfig(id="a", name="A", srt_mode="listener", port=9001)
    assert c.uri == "srt://:9001?mode=listener&latency=500"


def test_caller_uri_with_passphrase():
    c = FeedConfig(id="a", name="A", srt_mode="caller", host="10.0.0.5", port=7001,
                   latency_ms=300, passphrase="secret pass&1")
    assert c.uri == "srt://10.0.0.5:7001?mode=caller&latency=300&passphrase=secret%20pass%261"
    assert "passphrase" not in c.public()["uri"]
    assert c.public()["passphrase_set"] is True
    assert "passphrase" not in c.public()


def test_rendezvous_uri_defaults_local_port():
    c = FeedConfig(id="a", name="A", srt_mode="rendezvous", host="cam.local", port=5000)
    assert c.uri == "srt://cam.local:5000?mode=rendezvous&latency=500&localport=5000"
    c = FeedConfig(id="a", name="A", srt_mode="rendezvous", host="cam.local", port=5000, local_port=6000)
    assert "localport=6000" in c.uri


@pytest.mark.parametrize("kw", [
    dict(srt_mode="caller", host=""),
    dict(srt_mode="rendezvous", host=" "),
    dict(srt_mode="bogus"),
    dict(port=0),
    dict(passphrase="short"),
    dict(latency_ms=5),
])
def test_invalid(kw):
    with pytest.raises(ValueError):
        FeedConfig(id="a", name="A", **kw)


def test_old_uri_config_is_migrated():
    d = _feed_fields({"id": "a", "name": "A",
                      "uri": "srt://192.168.1.9:9005?mode=caller&latency=250&passphrase=abcdefghijk"})
    c = FeedConfig(**d)
    assert (c.srt_mode, c.host, c.port, c.latency_ms, c.passphrase) == (
        "caller", "192.168.1.9", 9005, 250, "abcdefghijk")
    d = _feed_fields({"id": "b", "name": "B", "uri": "srt://:9002?mode=listener"})
    assert FeedConfig(**d).srt_mode == "listener"


def test_ipv6_host_is_bracketed():
    assert srt.build_uri("caller", "fe80::1", 9000, None, 500, "").startswith("srt://[fe80::1]:9000?")


def test_stream_id_is_kept_out_of_uri_and_migrated():
    sid = "#!::r=live/abc123,m=request"
    c = FeedConfig(id="a", name="A", srt_mode="caller", host="ingest.example", port=9998, stream_id=sid)
    assert "streamid" not in c.uri  # passed as the srtsrc property instead
    assert c.public()["stream_id"] == sid
    d = _feed_fields({"id": "b", "name": "B", "uri": "srt://h:1?mode=caller&streamid=cam1"})
    assert FeedConfig(**d).stream_id == "cam1"


def test_stream_id_too_long():
    with pytest.raises(ValueError):
        FeedConfig(id="a", name="A", stream_id="x" * 513)


@pytest.mark.parametrize("typed, host, extra", [
    ("192.168.1.50", "192.168.1.50", {}),
    (" 192.168.1.50 ", "192.168.1.50", {}),
    ("192.168.1.50:7001", "192.168.1.50", {"port": 7001}),
    ("srt://live.castr.io:9998", "live.castr.io", {"port": 9998}),
    ("srt://live.castr.io:9998?streamid=%23%21%3A%3Ar%3Dlive%2Fk&latency=800&mode=caller",
     "live.castr.io", {"port": 9998, "stream_id": "#!::r=live/k", "latency_ms": 800, "srt_mode": "caller"}),
    ("fe80::1", "fe80::1", {}),
    ("[fe80::1]:9000", "fe80::1", {"port": 9000}),
])
def test_split_address(typed, host, extra):
    assert srt.split_address(typed) == {"host": host, **extra}


def test_pasted_url_fills_feed_fields():
    d = _feed_fields({"id": "c", "name": "C", "srt_mode": "listener", "port": 9001,
                      "host": "srt://live.castr.io:9998?mode=caller&streamid=abc"})
    c = FeedConfig(**d)
    assert (c.srt_mode, c.host, c.port, c.stream_id) == ("caller", "live.castr.io", 9998, "abc")
    assert c.uri == "srt://live.castr.io:9998?mode=caller&latency=500"


@pytest.mark.parametrize("bad", ["cam 1", "bad/host", "a..b"])
def test_bad_host_rejected(bad):
    with pytest.raises(ValueError):
        FeedConfig(id="a", name="A", srt_mode="caller", host=bad)
