from __future__ import annotations

from dataclasses import replace
import hashlib
import subprocess
import sys
from pathlib import Path
from threading import Event

import pytest
from yt_dlp import YoutubeDL

import ytsimpledownloader.downloader as downloader_module
import ytsimpledownloader.transcoder as transcoder_module
from ytsimpledownloader.downloader import SingleVideoDownloader
from ytsimpledownloader.media_probe import MediaInfo, probe_media
from ytsimpledownloader.transcoder import (
    TranscodeCancelled,
    VideoTranscodeOptions,
    VideoTranscoder,
    ensure_ffmpeg_exe,
    friendly_transcode_error,
)
from ytsimpledownloader.time_range import TimeRange


@pytest.fixture(scope="session")
def ffmpeg_path(isolated_user_environment) -> str:
    return ensure_ffmpeg_exe()


def test_ffmpeg_cache_is_inside_the_pytest_session(ffmpeg_path: str, isolated_user_environment) -> None:
    assert Path(ffmpeg_path).resolve().is_relative_to(isolated_user_environment.resolve())


@pytest.fixture()
def sample_video(tmp_path: Path, ffmpeg_path: str) -> Path:
    target = tmp_path / "sample.mp4"
    command = [
        ffmpeg_path,
        "-hide_banner",
        "-y",
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=320x180:rate=24",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=1000:sample_rate=44100",
        "-t",
        "2",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "64k",
        str(target),
    ]
    subprocess.run(command, check=True, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return target


@pytest.mark.parametrize("mode", ["mp3", "mp4"])
def test_local_yt_dlp_output_identity(
    sample_video: Path, ffmpeg_path: str, tmp_path: Path, mode: str,
) -> None:
    output_dir = tmp_path / "local-yt-dlp-output"
    output_dir.mkdir()
    downloader = object.__new__(SingleVideoDownloader)
    downloader.output_dir = output_dir
    downloader.audio_format = "mp3"
    downloader.mp3_quality = "192"
    downloader.embed_audio_thumbnail = False
    downloader.video_format = "mp4"
    downloader.mp4_quality = "best"
    downloader.video_processing_options = VideoTranscodeOptions()
    options = {
        "enable_file_urls": True,
        "outtmpl": str(output_dir / "output.%(ext)s"),
        "ffmpeg_location": ffmpeg_path,
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
    }
    if mode == "mp3":
        options.update(downloader._audio_options())
    else:
        options.update({"format": downloader._video_format_selector(), "merge_output_format": "mp4"})

    with YoutubeDL(options) as ydl:
        info = ydl.extract_info(sample_video.as_uri(), download=True)

    expected = output_dir / f"output.{mode}"
    output = downloader._expected_path(info, f".{mode}", expected)
    assert output == expected
    assert output.is_file() and output.stat().st_size > 0
    subprocess.run(
        [ffmpeg_path, "-v", "error", "-i", str(output), "-f", "null", "-"],
        check=True, capture_output=True, timeout=30,
    )


@pytest.mark.parametrize("failure", [RuntimeError("ffmpeg failed"), TranscodeCancelled("cancelled")])
def test_transcode_overwrite_failure_preserves_existing_files(
    sample_video: Path, ffmpeg_path: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: Exception,
) -> None:
    output_dir = tmp_path / "overwrite-output"
    output_dir.mkdir()
    target = output_dir / "sample_h264.mp4"
    target.write_bytes(b"existing valid output fixture")
    source_bytes = sample_video.read_bytes()
    transcoder = VideoTranscoder(ffmpeg_path)

    def fail_after_partial(command: list[str], _duration: float | None) -> str:
        partial = Path(command[-1])
        assert partial.suffix == ".mp4" and ".partial-" in partial.name
        partial.write_bytes(b"incomplete")
        raise failure

    monkeypatch.setattr(transcoder, "_run_ffmpeg", fail_after_partial)
    with pytest.raises(type(failure)):
        transcoder.transcode(
            sample_video, VideoTranscodeOptions(mode="transcode", keep_original=False),
            output_dir=output_dir, file_exists_action="overwrite",
        )
    assert target.read_bytes() == b"existing valid output fixture"
    assert sample_video.read_bytes() == source_bytes
    assert list(output_dir.iterdir()) == [target]


def test_transcode_overwrite_replace_failure_preserves_existing_files(
    sample_video: Path, ffmpeg_path: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    output_dir = tmp_path / "replace-failure"
    output_dir.mkdir()
    target = output_dir / "sample_h264.mp4"
    target.write_bytes(b"existing valid output fixture")
    source_bytes = sample_video.read_bytes()
    transcoder = VideoTranscoder(ffmpeg_path)

    def write_partial(command: list[str], _duration: float | None) -> str:
        if command[-1] != "-":
            Path(command[-1]).write_bytes(b"new output fixture")
        return ""

    def fail_replace(_src: Path, _dst: Path) -> None:
        raise PermissionError("simulated locked destination")

    monkeypatch.setattr(transcoder, "_run_ffmpeg", write_partial)
    original_probe = transcoder_module.probe_media
    monkeypatch.setattr(
        transcoder_module, "probe_media",
        lambda path, ffmpeg: (
            MediaInfo(path=Path(path), video_codec="h264")
            if ".partial-" in Path(path).name else original_probe(path, ffmpeg)
        ),
    )
    monkeypatch.setattr(transcoder_module.os, "replace", fail_replace)
    with pytest.raises(PermissionError, match="locked destination"):
        transcoder.transcode(
            sample_video, VideoTranscodeOptions(mode="transcode", keep_original=False),
            output_dir=output_dir, file_exists_action="overwrite",
        )
    assert target.read_bytes() == b"existing valid output fixture"
    assert sample_video.read_bytes() == source_bytes
    assert list(output_dir.iterdir()) == [target]


def test_transcode_overwrite_cancellation_during_probe_preserves_existing_files(
    sample_video: Path, ffmpeg_path: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    output_dir = tmp_path / "cancel-during-probe"
    output_dir.mkdir()
    target = output_dir / "sample_h264.mp4"
    target.write_bytes(b"existing output")
    source_bytes = sample_video.read_bytes()
    cancel_event = Event()
    transcoder = VideoTranscoder(ffmpeg_path, cancel_event=cancel_event)
    original_probe = transcoder_module.probe_media
    original_run = transcoder._run_ffmpeg
    calls = 0

    def count_runs(command: list[str], duration: float | None) -> str:
        nonlocal calls
        calls += 1
        return original_run(command, duration)

    def probe_and_cancel(path: Path, ffmpeg: str) -> MediaInfo:
        info = original_probe(path, ffmpeg)
        if ".partial-" in Path(path).name:
            cancel_event.set()
        return info

    monkeypatch.setattr(transcoder_module, "probe_media", probe_and_cancel)
    monkeypatch.setattr(transcoder, "_run_ffmpeg", count_runs)
    with pytest.raises(TranscodeCancelled):
        transcoder.transcode(
            sample_video, VideoTranscodeOptions(mode="transcode", keep_original=False),
            output_dir=output_dir, file_exists_action="overwrite",
        )
    assert target.read_bytes() == b"existing output"
    assert sample_video.read_bytes() == source_bytes
    assert list(output_dir.iterdir()) == [target]
    assert calls == 1


@pytest.mark.parametrize("payload", [b"", b"not video data"])
def test_transcode_overwrite_unrecognizable_output_preserves_existing_files(
    sample_video: Path, ffmpeg_path: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    payload: bytes,
) -> None:
    output_dir = tmp_path / "invalid-probe"
    output_dir.mkdir()
    target = output_dir / "sample_h264.mp4"
    target.write_bytes(b"existing output")
    source_bytes = sample_video.read_bytes()
    transcoder = VideoTranscoder(ffmpeg_path)

    def write_invalid(command: list[str], _duration: float | None) -> str:
        Path(command[-1]).write_bytes(payload)
        return ""

    monkeypatch.setattr(transcoder, "_run_ffmpeg", write_invalid)
    with pytest.raises(RuntimeError, match="video|output file"):
        transcoder.transcode(
            sample_video, VideoTranscodeOptions(mode="transcode", keep_original=False),
            output_dir=output_dir, file_exists_action="overwrite",
        )
    assert target.read_bytes() == b"existing output"
    assert sample_video.read_bytes() == source_bytes
    assert list(output_dir.iterdir()) == [target]


def test_transcode_overwrite_truncated_video_preserves_existing_files(
    sample_video: Path, ffmpeg_path: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    faststart = tmp_path / "faststart.mp4"
    subprocess.run(
        [ffmpeg_path, "-v", "error", "-y", "-i", str(sample_video), "-c", "copy",
         "-movflags", "+faststart", str(faststart)],
        check=True, capture_output=True,
    )
    truncated = faststart.read_bytes()[:faststart.stat().st_size // 2]
    output_dir = tmp_path / "truncated-output"
    output_dir.mkdir()
    target = output_dir / "sample_h264.mp4"
    target.write_bytes(b"existing output")
    source_bytes = sample_video.read_bytes()
    transcoder = VideoTranscoder(ffmpeg_path)
    original_run = transcoder._run_ffmpeg
    calls = 0

    def write_truncated(command: list[str], duration: float | None) -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            Path(command[-1]).write_bytes(truncated)
            assert probe_media(command[-1], ffmpeg_path).video_codec
            return ""
        return original_run(command, duration)

    monkeypatch.setattr(transcoder, "_run_ffmpeg", write_truncated)
    with pytest.raises(RuntimeError):
        transcoder.transcode(
            sample_video, VideoTranscodeOptions(mode="transcode", keep_original=False),
            output_dir=output_dir, file_exists_action="overwrite",
        )
    assert target.read_bytes() == b"existing output"
    assert sample_video.read_bytes() == source_bytes
    assert list(output_dir.iterdir()) == [target]


def test_transcode_overwrite_cancel_during_decode_preserves_existing_files(
    sample_video: Path, ffmpeg_path: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    output_dir = tmp_path / "cancel-during-decode"
    output_dir.mkdir()
    target = output_dir / "sample_h264.mp4"
    target.write_bytes(b"existing output")
    source_bytes = sample_video.read_bytes()
    cancel_event = Event()
    transcoder = VideoTranscoder(ffmpeg_path, cancel_event=cancel_event)
    original_run = transcoder._run_ffmpeg
    calls = 0

    def cancel_on_verification(command: list[str], duration: float | None) -> str:
        nonlocal calls
        calls += 1
        if calls == 2:
            cancel_event.set()
            raise TranscodeCancelled("cancelled during decode")
        return original_run(command, duration)

    monkeypatch.setattr(transcoder, "_run_ffmpeg", cancel_on_verification)
    with pytest.raises(TranscodeCancelled):
        transcoder.transcode(
            sample_video, VideoTranscodeOptions(mode="transcode", keep_original=False),
            output_dir=output_dir, file_exists_action="overwrite",
        )
    assert target.read_bytes() == b"existing output"
    assert sample_video.read_bytes() == source_bytes
    assert list(output_dir.iterdir()) == [target]


def test_transcode_overwrite_cancel_after_commit_keeps_source(
    sample_video: Path, ffmpeg_path: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    output_dir = tmp_path / "cancel-after-commit"
    output_dir.mkdir()
    target = output_dir / "sample_h264.mp4"
    target.write_bytes(b"existing output")
    source_bytes = sample_video.read_bytes()
    cancel_event = Event()
    messages: list[str] = []
    transcoder = VideoTranscoder(ffmpeg_path, cancel_event=cancel_event, progress_callback=messages.append)
    original_replace = transcoder_module.os.replace

    def replace_and_cancel(source: Path, destination: Path) -> None:
        original_replace(source, destination)
        cancel_event.set()

    monkeypatch.setattr(transcoder_module.os, "replace", replace_and_cancel)
    result = transcoder.transcode(
        sample_video, VideoTranscodeOptions(mode="transcode", keep_original=False),
        output_dir=output_dir, file_exists_action="overwrite",
    )
    assert result.path == target and target.read_bytes() != b"existing output"
    assert sample_video.read_bytes() == source_bytes
    assert any("original file was retained" in message for message in messages)


def test_transcode_overwrite_source_delete_failure_reports_retained_source(
    sample_video: Path, ffmpeg_path: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    output_dir = tmp_path / "source-delete-failure"
    output_dir.mkdir()
    target = output_dir / "sample_h264.mp4"
    target.write_bytes(b"existing output")
    source_bytes = sample_video.read_bytes()
    messages: list[str] = []
    original_unlink = Path.unlink

    def fail_source_unlink(path: Path, *args, **kwargs) -> None:
        if path == sample_video:
            raise PermissionError("simulated locked source")
        original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_source_unlink)
    result = VideoTranscoder(ffmpeg_path, progress_callback=messages.append).transcode(
        sample_video, VideoTranscodeOptions(mode="transcode", keep_original=False),
        output_dir=output_dir, file_exists_action="overwrite",
    )
    assert result.path == target and target.read_bytes() != b"existing output"
    assert sample_video.read_bytes() == source_bytes
    assert any("original file was retained" in message for message in messages)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows sharing semantics")
def test_transcode_overwrite_real_windows_lock_preserves_files(
    sample_video: Path, ffmpeg_path: str, tmp_path: Path,
) -> None:
    import ctypes
    from ctypes import wintypes

    output_dir = tmp_path / "locked-output"
    output_dir.mkdir()
    target = output_dir / "sample_h264.mp4"
    target.write_bytes(b"existing output")
    source_bytes = sample_video.read_bytes()
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    handle = kernel32.CreateFileW(str(target), 0x80000000, 0, None, 3, 0x80, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        with pytest.raises(PermissionError):
            VideoTranscoder(ffmpeg_path).transcode(
                sample_video, VideoTranscodeOptions(mode="transcode", keep_original=False),
                output_dir=output_dir, file_exists_action="overwrite",
            )
    finally:
        assert kernel32.CloseHandle(handle)
    assert target.read_bytes() == b"existing output"
    assert sample_video.read_bytes() == source_bytes
    assert list(output_dir.iterdir()) == [target]


def test_transcode_overwrite_real_ffmpeg_replaces_after_success(
    sample_video: Path, ffmpeg_path: str, tmp_path: Path,
) -> None:
    output_dir = tmp_path / "overwrite-success"
    output_dir.mkdir()
    target = output_dir / "sample_h264.mp4"
    target.write_bytes(b"previous output fixture")
    source_bytes = sample_video.read_bytes()
    result = VideoTranscoder(ffmpeg_path).transcode(
        sample_video, VideoTranscodeOptions(mode="transcode", keep_original=True),
        output_dir=output_dir, file_exists_action="overwrite",
    )
    assert result.path == target and target.read_bytes() != b"previous output fixture"
    assert sample_video.read_bytes() == source_bytes
    assert list(output_dir.iterdir()) == [target]
    subprocess.run([ffmpeg_path, "-v", "error", "-i", str(target), "-f", "null", "-"], check=True)


@pytest.mark.parametrize("mode", ["mp3", "mp4"])
def test_staged_download_overwrite_with_real_local_media(
    sample_video: Path, ffmpeg_path: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str,
) -> None:
    folder = tmp_path / "100% output"
    folder.mkdir()
    target = folder / f"existing.{mode}"
    target.write_bytes(b"old output")
    monkeypatch.setattr(SingleVideoDownloader, "_ensure_ffmpeg_exe", lambda self: ffmpeg_path)
    monkeypatch.setattr(downloader_module, "collect_runtime_diagnostics", lambda: None)
    monkeypatch.setattr(downloader_module, "validate_youtube_url", lambda url: url)
    downloader = SingleVideoDownloader(folder, file_exists_action="overwrite")
    monkeypatch.setattr(downloader_module, "javascript_runtime_options", lambda _diagnostics: {})
    original_opts = downloader._base_opts
    monkeypatch.setattr(downloader, "_base_opts", lambda: {**original_opts(), "enable_file_urls": True})
    monkeypatch.setattr(downloader, "expected_output_path", lambda *_args: target)

    result, = downloader.download(sample_video.as_uri(), mode)

    assert result.path == target
    assert target.read_bytes() != b"old output"
    assert not list(folder.glob(".ytsd-overwrite-*"))


@pytest.mark.parametrize("action", ["number", "skip"])
def test_transcode_failure_never_publishes_final_name(sample_video, ffmpeg_path, tmp_path, monkeypatch, action):
    folder = tmp_path / "output"
    transcoder = VideoTranscoder(ffmpeg_path)

    def fail(command, _duration):
        Path(command[-1]).write_bytes(b"unfinished media")
        raise TranscodeCancelled("cancelled")

    monkeypatch.setattr(transcoder, "_run_ffmpeg", fail)
    with pytest.raises(TranscodeCancelled):
        transcoder.transcode(
            sample_video, VideoTranscodeOptions(mode="transcode", keep_original=False),
            output_dir=folder, file_exists_action=action,
        )
    assert not list(folder.iterdir())
    assert sample_video.is_file()


def test_transcode_number_never_clobbers_racing_file(sample_video, ffmpeg_path, tmp_path, monkeypatch):
    folder = tmp_path / "output"
    final = folder / "sample_h264.mp4"
    publish = VideoTranscoder._publish_no_clobber

    def create_competing_output(partial, target):
        assert target == final
        final.write_bytes(b"competing output")
        publish(partial, target)

    monkeypatch.setattr(VideoTranscoder, "_publish_no_clobber", staticmethod(create_competing_output))
    with pytest.raises(FileExistsError):
        VideoTranscoder(ffmpeg_path).transcode(
            sample_video, VideoTranscodeOptions(mode="transcode", keep_original=False), output_dir=folder,
        )
    assert final.read_bytes() == b"competing output"
    assert list(folder.iterdir()) == [final]
    assert sample_video.is_file()


def test_transcode_partial_name_is_bounded_independently_of_final_name(tmp_path):
    final = tmp_path / ("a" * 240 + "_h264.mkv")
    partial = VideoTranscoder._create_local_clip_partial_path(final)
    assert partial.parent == tmp_path
    assert partial.suffix == ".mkv"
    assert ".partial-" in partial.name
    assert len(partial.name) < 64
    assert not final.exists()


def test_probe_reads_basic_media_info(sample_video: Path, ffmpeg_path: str) -> None:
    info = probe_media(sample_video, ffmpeg_path)

    assert info.video_codec
    assert info.width == 320
    assert info.height == 180
    assert info.has_audio
    assert info.duration and info.duration > 1


def test_h264_transcode_keeps_audio(sample_video: Path, ffmpeg_path: str, tmp_path: Path) -> None:
    transcoder = VideoTranscoder(ffmpeg_path)
    result = transcoder.transcode(
        sample_video,
        VideoTranscodeOptions(
            mode="transcode",
            container="mp4",
            video_codec="h264",
            resolution="720",
            fps="30",
            quality="custom",
            crf=20,
            speed="medium",
            audio="keep",
            suffix="_h264",
        ),
        output_dir=tmp_path / "out",
        file_exists_action="number",
    )

    assert result.path.exists()
    assert result.path.suffix == ".mp4"
    assert result.media_info.video_codec.lower() in {"h264", "avc1"}
    assert result.media_info.has_audio
    assert result.media_info.height and result.media_info.height <= 720


def test_local_clip_outputs_safe_h264_aac_mp4(
    sample_video: Path,
    ffmpeg_path: str,
    tmp_path: Path,
) -> None:
    source_hash = hashlib.sha256(sample_video.read_bytes()).hexdigest()
    time_range = TimeRange(0, 1)
    output_dir = tmp_path / "clips"
    output_dir.mkdir()
    existing = output_dir / "sample_clip_0s-1s.mp4"
    existing.write_bytes(b"existing user output")

    transcoder = VideoTranscoder(ffmpeg_path)
    result = transcoder.transcode(
        sample_video,
        VideoTranscodeOptions.local_clip(time_range),
        output_dir=output_dir,
        file_exists_action="number",
        time_range=time_range,
    )

    assert result.path.name == "sample_clip_0s-1s (2).mp4"
    assert existing.read_bytes() == b"existing user output"
    assert result.path.exists()
    assert result.media_info.video_codec.lower() in {"h264", "avc1"}
    assert result.media_info.has_audio
    assert result.media_info.duration is not None
    assert result.media_info.duration == pytest.approx(1.0, abs=0.25)
    assert hashlib.sha256(sample_video.read_bytes()).hexdigest() == source_hash
    assert not list(output_dir.glob("*.partial-*.mp4"))


def test_local_clip_command_uses_output_seek_and_mp4_muxer(sample_video: Path, ffmpeg_path: str) -> None:
    time_range = TimeRange(30, 90)
    options = VideoTranscodeOptions.local_clip(time_range)
    transcoder = VideoTranscoder(ffmpeg_path)
    command = transcoder.build_command(
        sample_video,
        sample_video.with_name("sample_clip_30s-90s.partial-test.mp4"),
        options,
        time_range=time_range,
    )

    input_index = command.index("-i")
    seek_index = command.index("-ss")
    duration_index = command.index("-t")
    muxer_index = command.index("-f")
    assert input_index < seek_index < duration_index
    assert command[seek_index + 1] == "30"
    assert command[duration_index + 1] == "60"
    assert command[muxer_index + 1] == "mp4"
    assert command[command.index("-c:v") + 1] == "libx264"
    assert command[command.index("-c:a") + 1] == "aac"
    assert command[-1].endswith(".partial-test.mp4")


def test_regular_transcode_command_does_not_add_local_clip_options(
    sample_video: Path,
    ffmpeg_path: str,
) -> None:
    transcoder = VideoTranscoder(ffmpeg_path)
    command = transcoder.build_command(
        sample_video,
        sample_video.with_name("sample_h264.mp4"),
        VideoTranscodeOptions(mode="transcode", container="mp4", suffix="_h264"),
    )

    assert "-ss" not in command
    assert "-t" not in command
    assert command.count("-f") == 0


@pytest.mark.parametrize(
    "options,file_exists_action,error",
    [
        (
            VideoTranscodeOptions(mode="transcode", container="mp4", video_codec="copy"),
            "number",
            "H.264 MP4",
        ),
        (
            replace(VideoTranscodeOptions.local_clip(TimeRange(0, 1)), keep_original=False),
            "number",
            "preserves the source",
        ),
        (VideoTranscodeOptions.local_clip(TimeRange(0, 1)), "overwrite", "numbered output"),
    ],
)
def test_local_clip_rejects_unsafe_contracts(
    sample_video: Path,
    ffmpeg_path: str,
    tmp_path: Path,
    options: VideoTranscodeOptions,
    file_exists_action: str,
    error: str,
) -> None:
    transcoder = VideoTranscoder(ffmpeg_path)

    with pytest.raises(ValueError, match=error):
        transcoder.transcode(
            sample_video,
            options,
            output_dir=tmp_path / "clips",
            file_exists_action=file_exists_action,  # type: ignore[arg-type]
            time_range=TimeRange(0, 1),
        )


def test_local_clip_rejects_range_past_known_source_duration(
    sample_video: Path,
    ffmpeg_path: str,
    tmp_path: Path,
) -> None:
    transcoder = VideoTranscoder(ffmpeg_path)
    time_range = TimeRange(0, 3)

    with pytest.raises(ValueError, match="greater than the video duration"):
        transcoder.transcode(
            sample_video,
            VideoTranscodeOptions.local_clip(time_range),
            output_dir=tmp_path / "clips",
            file_exists_action="number",
            time_range=time_range,
        )


def test_local_clip_requires_a_known_positive_duration(
    sample_video: Path,
    ffmpeg_path: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    time_range = TimeRange(0, 1)
    transcoder = VideoTranscoder(ffmpeg_path)
    monkeypatch.setattr(
        transcoder_module,
        "probe_media",
        lambda path, _ffmpeg: MediaInfo(path=Path(path), duration=None),
    )

    with pytest.raises(ValueError, match="known positive source duration"):
        transcoder.transcode(
            sample_video,
            VideoTranscodeOptions.local_clip(time_range),
            output_dir=tmp_path / "clips",
            file_exists_action="number",
            time_range=time_range,
        )

    assert not list((tmp_path / "clips").glob("*.partial-*.mp4"))


@pytest.mark.parametrize("failure", [RuntimeError("forced FFmpeg failure"), TranscodeCancelled("cancelled")])
def test_local_clip_failure_or_cancel_removes_only_owned_partial(
    sample_video: Path,
    ffmpeg_path: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: Exception,
) -> None:
    source_hash = hashlib.sha256(sample_video.read_bytes()).hexdigest()
    time_range = TimeRange(0, 1)
    output_dir = tmp_path / "clips"
    transcoder = VideoTranscoder(ffmpeg_path)

    def fail_after_writing_partial(command: list[str], _duration: float | None) -> str:
        partial_path = Path(command[-1])
        assert ".partial-" in partial_path.name
        assert partial_path.suffix == ".mp4"
        partial_path.write_bytes(b"partial output")
        raise failure

    monkeypatch.setattr(transcoder, "_run_ffmpeg", fail_after_writing_partial)

    with pytest.raises(type(failure)):
        transcoder.transcode(
            sample_video,
            VideoTranscodeOptions.local_clip(time_range),
            output_dir=output_dir,
            file_exists_action="number",
            time_range=time_range,
        )

    assert hashlib.sha256(sample_video.read_bytes()).hexdigest() == source_hash
    assert not (output_dir / "sample_clip_0s-1s.mp4").exists()
    assert not list(output_dir.glob("*.partial-*.mp4"))


def test_local_clip_finalization_failure_keeps_existing_output_and_cleans_partial(
    sample_video: Path,
    ffmpeg_path: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source_hash = hashlib.sha256(sample_video.read_bytes()).hexdigest()
    time_range = TimeRange(0, 1)
    output_dir = tmp_path / "clips"
    transcoder = VideoTranscoder(ffmpeg_path)

    monkeypatch.setattr(transcoder_module, "encoder_available", lambda *_args: True)
    monkeypatch.setattr(
        transcoder_module,
        "probe_media",
        lambda path, _ffmpeg: MediaInfo(
            path=Path(path),
            video_codec="h264",
            audio_codec="aac",
            duration=2.0,
            has_audio=True,
        ),
    )

    def write_partial(command: list[str], _duration: float | None) -> str:
        Path(command[-1]).write_bytes(b"complete temporary mp4")
        return ""

    def collide(partial_path: Path, output_path: Path) -> None:
        output_path.write_bytes(b"late user output")
        raise FileExistsError("Local Clip output already exists")

    monkeypatch.setattr(transcoder, "_run_ffmpeg", write_partial)
    monkeypatch.setattr(transcoder, "_finalize_local_clip_output", collide)

    with pytest.raises(FileExistsError, match="already exists"):
        transcoder.transcode(
            sample_video,
            VideoTranscodeOptions.local_clip(time_range),
            output_dir=output_dir,
            file_exists_action="number",
            time_range=time_range,
        )

    assert hashlib.sha256(sample_video.read_bytes()).hexdigest() == source_hash
    assert (output_dir / "sample_clip_0s-1s.mp4").read_bytes() == b"late user output"
    assert not list(output_dir.glob("*.partial-*.mp4"))


def test_osu_preset_outputs_h264_mp4_without_audio(sample_video: Path, ffmpeg_path: str, tmp_path: Path) -> None:
    transcoder = VideoTranscoder(ffmpeg_path)
    result = transcoder.transcode(
        sample_video,
        VideoTranscodeOptions.osu("60"),
        output_dir=tmp_path / "osu",
        file_exists_action="number",
    )

    assert result.path.exists()
    assert result.path.name.endswith("_osu_h264.mp4")
    assert result.media_info.video_codec.lower() in {"h264", "avc1"}
    assert not result.media_info.has_audio
    assert result.media_info.height and result.media_info.height <= 720


def test_auto_number_output_path(sample_video: Path, ffmpeg_path: str, tmp_path: Path) -> None:
    transcoder = VideoTranscoder(ffmpeg_path)
    output_dir = tmp_path / "numbered"
    output_dir.mkdir()
    existing = output_dir / "sample_h264.mp4"
    existing.write_bytes(b"already exists")

    path, skipped = transcoder.prepare_output_path(
        sample_video,
        VideoTranscodeOptions(mode="transcode", container="mp4", suffix="_h264"),
        output_dir=output_dir,
        file_exists_action="number",
    )

    assert not skipped
    assert path.name == "sample_h264 (2).mp4"


def test_friendly_transcode_error_messages() -> None:
    assert "不存在" in friendly_transcode_error("No such file or directory")
    assert "權限" in friendly_transcode_error("Permission denied")
    assert "編碼器" in friendly_transcode_error("Unknown encoder 'libx264'")
