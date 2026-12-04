from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

from ytsimpledownloader import ffmpeg_resolver


def test_bundled_minimum_version_is_accepted(tmp_path: Path, monkeypatch) -> None:
    bundled = tmp_path / "bundled" / "ffmpeg.exe"
    bundled.parent.mkdir()
    bundled.write_bytes(b"fixed-ffmpeg-binary")

    monkeypatch.setattr(ffmpeg_resolver, "_bundled_ffmpeg_candidates", lambda: [bundled])
    monkeypatch.setattr(ffmpeg_resolver, "_read_ffmpeg_version", lambda _path: ((8, 1, 2), "8.1.2"))

    source, is_fallback = ffmpeg_resolver.resolve_ffmpeg_source()

    assert source == bundled
    assert is_fallback is False


def test_runtime_copy_is_synchronized_by_content(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "bundled" / "ffmpeg.exe"
    source.parent.mkdir()
    source.write_bytes(b"fixed-ffmpeg-binary")
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    target = runtime_dir / "ffmpeg.exe"
    target.write_bytes(b"old-ffmpeg-binary!!")

    monkeypatch.setattr(ffmpeg_resolver, "FFMPEG_DIR", runtime_dir)
    monkeypatch.setattr(ffmpeg_resolver, "_bundled_ffmpeg_candidates", lambda: [source])
    monkeypatch.setattr(ffmpeg_resolver, "_read_ffmpeg_version", lambda _path: ((8, 1, 2), "8.1.2"))

    resolved = Path(ffmpeg_resolver.ensure_ffmpeg_exe())

    assert resolved == target
    assert target.read_bytes() == source.read_bytes()


def test_imageio_fallback_below_minimum_is_rejected(tmp_path: Path, monkeypatch) -> None:
    fallback = tmp_path / "imageio-ffmpeg.exe"
    fallback.write_bytes(b"fallback")
    messages: list[str] = []

    monkeypatch.setattr(ffmpeg_resolver, "_bundled_ffmpeg_candidates", list)
    monkeypatch.setattr(ffmpeg_resolver.imageio_ffmpeg, "get_ffmpeg_exe", lambda: str(fallback))
    monkeypatch.setattr(ffmpeg_resolver, "_read_ffmpeg_version", lambda _path: ((7, 1, 0), "7.1.0"))

    with pytest.raises(RuntimeError, match=r"imageio-ffmpeg fallback.*7\.1\.0.*8\.1\.2"):
        ffmpeg_resolver.resolve_ffmpeg_source(messages.append)

    assert any("checking imageio-ffmpeg fallback" in message for message in messages)
    assert any("required minimum 8.1.2" in message for message in messages)


@pytest.mark.parametrize("case", ["valid", "missing", "tampered", "bad-policy"])
def test_frozen_runtime_authenticates_before_execution(tmp_path, monkeypatch, case):
    monkeypatch.setattr(ffmpeg_resolver.sys, "frozen", True, raising=False)
    monkeypatch.setattr(ffmpeg_resolver.sys, "_MEIPASS", str(tmp_path), raising=False)
    candidate = tmp_path / "ffmpeg" / "ffmpeg.exe"
    candidate.parent.mkdir()
    if case != "missing":
        candidate.write_bytes(b"expected" if case != "tampered" else b"tampered")
    policy = tmp_path / "security" / "artifact_hashes.json"
    policy.parent.mkdir()
    expected = hashlib.sha256(b"expected").hexdigest() if case != "bad-policy" else "invalid"
    policy.write_text(json.dumps({"artifacts": {"ffmpeg_windows_x64": {"sha256": expected}}}), encoding="utf-8")
    called = []

    def read_version(path):
        called.append(path)
        return (8, 1, 2), "8.1.2"

    monkeypatch.setattr(ffmpeg_resolver, "_read_ffmpeg_version", read_version)
    monkeypatch.setattr(ffmpeg_resolver.imageio_ffmpeg, "get_ffmpeg_exe", lambda: pytest.fail("unexpected fallback"))
    previous_path = os.environ.get("PATH")
    if case == "valid":
        assert Path(ffmpeg_resolver.ensure_ffmpeg_exe()) == candidate
        assert called == [candidate]
    else:
        with pytest.raises(RuntimeError, match="integrity verification failed"):
            ffmpeg_resolver.ensure_ffmpeg_exe()
        assert not called
    assert os.environ.get("PATH") == previous_path
