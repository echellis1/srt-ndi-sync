import subprocess
from pathlib import Path

import srtsync.gstenv as env

LDCONFIG = """1234 libs found in cache `/etc/ld.so.cache'
	libsndio.so.7 (libc6,x86-64) => /usr/lib/x86_64-linux-gnu/libsndio.so.7
	libndi.so.6 (libc6,x86-64) => /usr/local/lib/libndi.so.6
	libndi.so (libc6,x86-64) => /usr/local/lib/libndi.so
"""


def test_ldconfig_finds_ndi(monkeypatch):
    monkeypatch.setattr(subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=LDCONFIG))
    assert env._ldconfig_dir("libndi.so.6") == Path("/usr/local/lib")
    assert env._ldconfig_dir("libndi.so.5") is None


def test_env_var_wins(monkeypatch, tmp_path):
    (tmp_path / env._NDI_LIB).touch()
    monkeypatch.setenv("NDI_RUNTIME_DIR_V6", str(tmp_path))
    assert env.find_ndi_runtime() == tmp_path
