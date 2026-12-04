from dataclasses import replace
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest

import ytsimpledownloader.downloader as module
from ytsimpledownloader.downloader import DownloadCancelled, DownloadCommitIncomplete, SingleVideoDownloader
from ytsimpledownloader.time_range import TimeRange
from ytsimpledownloader.transcoder import TranscodeCancelled, VideoTranscodeOptions, VideoTranscoder


URL = "https://www.youtube.com/watch?v=offline-test"


@pytest.fixture
def downloader(monkeypatch, tmp_path):
    monkeypatch.setattr(SingleVideoDownloader, "_ensure_ffmpeg_exe", lambda self: "test-ffmpeg")
    monkeypatch.setattr(module, "collect_runtime_diagnostics", lambda: None)
    downloader = SingleVideoDownloader(tmp_path, file_exists_action="overwrite", cancel_event=Event())
    monkeypatch.setattr(downloader, "_extract_metadata", lambda url: {"title": "old", "id": "test"})
    monkeypatch.setattr(downloader, "expected_output_path", lambda info, suffix, *args: tmp_path / ("old" + suffix))
    monkeypatch.setattr(VideoTranscoder, "verify_output_decode", lambda *args, **kwargs: None)

    def write_download(_url, _options, path):
        path.write_bytes(b"new download")
        return {"requested_downloads": [{"filepath": str(path)}]}

    monkeypatch.setattr(downloader, "_run_yt_dlp", write_download)
    return downloader


@pytest.mark.parametrize(("kind", "extension"), [
    ("mp3", "mp3"), ("mp3", "m4a"), ("mp3", "opus"), ("mp3", "wav"),
    ("mp3", "flac"), ("mp4", "mp4"), ("mp4", "mkv"), ("mp4", "webm"),
])
def test_overwrite_download_failure_preserves_original(downloader, tmp_path, monkeypatch, kind, extension):
    attr = "audio_format" if kind == "mp3" else "video_format"
    setattr(downloader, attr, extension)
    downloader.time_range = TimeRange(1, 4)
    target = tmp_path / f"old.{extension}"
    target.write_bytes(b"old user media")

    def fail(_url, _opts, path):
        assert path.parent != tmp_path
        path.with_suffix(".part").write_bytes(b"unfinished")
        raise RuntimeError("download failed")

    monkeypatch.setattr(downloader, "_run_yt_dlp", fail)
    with pytest.raises(RuntimeError, match="download failed"):
        downloader.download(URL, kind)
    assert target.read_bytes() == b"old user media"
    assert list(tmp_path.iterdir()).count(target) == 1
    assert not list(tmp_path.glob(".ytsd-overwrite-*"))


@pytest.mark.parametrize("changed", [False, True])
def test_overwrite_commits_only_if_destination_unchanged(downloader, tmp_path, monkeypatch, changed):
    target = tmp_path / "old.mp3"
    target.write_bytes(b"old data")

    def decode(*args, **kwargs):
        if changed:
            target.write_bytes(b"concurrent new data")

    monkeypatch.setattr(VideoTranscoder, "verify_output_decode", decode)
    if changed:
        with pytest.raises(FileExistsError, match="target changed"):
            downloader.download_mp3(URL)
        assert target.read_bytes() == b"concurrent new data"
    else:
        assert downloader.download_mp3(URL).path == target
        assert target.read_bytes() == b"new download"


@pytest.mark.parametrize("failure", [RuntimeError("decode failed"), TranscodeCancelled("cancelled")])
def test_overwrite_decode_failure_preserves_old_output(downloader, tmp_path, monkeypatch, failure):
    target = tmp_path / "old.mp3"
    target.write_bytes(b"old data")

    def fail(*args, **kwargs):
        raise failure

    monkeypatch.setattr(VideoTranscoder, "verify_output_decode", fail)
    with pytest.raises(DownloadCancelled if isinstance(failure, TranscodeCancelled) else RuntimeError):
        downloader.download_mp3(URL)
    assert target.read_bytes() == b"old data"


def test_overwrite_second_destination_failure_retains_recovery(downloader, tmp_path, monkeypatch):
    downloader.video_processing_options = VideoTranscodeOptions(mode="transcode", keep_original=True)
    original = tmp_path / "old.mp4"
    converted = tmp_path / "old_h264.mp4"
    original.write_bytes(b"previous original")
    converted.write_bytes(b"previous conversion")
    messages = []
    downloader.progress_callback = messages.append
    original_replace = module.os.replace

    def transcode(self, source, options, output_dir, **kwargs):
        assert options.keep_original
        path = output_dir / "converted.mp4"
        path.write_bytes(b"new conversion")
        return SimpleNamespace(path=path)

    def replace_file(source, destination):
        if destination == converted:
            raise PermissionError("second output locked")
        original_replace(source, destination)

    monkeypatch.setattr(VideoTranscoder, "transcode", transcode)
    monkeypatch.setattr(module.os, "replace", replace_file)
    with pytest.raises(DownloadCommitIncomplete) as exc:
        downloader.download_mp4(URL)
    assert isinstance(exc.value.__cause__, PermissionError)
    stage, = tmp_path.glob(".ytsd-overwrite-*")
    assert (stage / "previous-original.mp4").read_bytes() == b"previous original"
    assert (stage / "converted.mp4").read_bytes() == b"new conversion"
    assert (stage / "recovery.json").is_file()
    assert original.read_bytes() == b"new download"
    assert converted.read_bytes() == b"previous conversion"
    assert any(str(stage) in message for message in messages)


def test_overwrite_without_retaining_download_does_not_touch_older_original(downloader, tmp_path, monkeypatch):
    downloader.video_processing_options = replace(VideoTranscodeOptions(mode="transcode"), keep_original=False)
    original = tmp_path / "old.mp4"
    original.write_bytes(b"previous original")

    def transcode(self, source, options, output_dir, **kwargs):
        path = output_dir / "converted.mp4"
        path.write_bytes(b"new conversion")
        return SimpleNamespace(path=path)

    monkeypatch.setattr(VideoTranscoder, "transcode", transcode)
    assert downloader.download_mp4(URL).path == tmp_path / "old_h264.mp4"
    assert original.read_bytes() == b"previous original"
