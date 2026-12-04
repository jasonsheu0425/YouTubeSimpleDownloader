from __future__ import annotations

from dataclasses import dataclass, replace
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import shutil
import stat
import tempfile
from threading import Event
from typing import Callable, Literal
from urllib.parse import parse_qs, urlparse

from yt_dlp import YoutubeDL
from yt_dlp.utils import download_range_func

from .ffmpeg_resolver import ensure_ffmpeg_exe
from .file_lock import exclusive_file_lock
from .media_probe import probe_media
from .network_security import YOUTUBE_HOSTS, YOUTUBE_SHORT_HOSTS, validate_youtube_url
from .time_range import TimeRange
from .transcoder import TranscodeCancelled, VideoTranscodeOptions, VideoTranscoder
from .yt_dlp_runtime import collect_runtime_diagnostics, javascript_runtime_options


DownloadMode = Literal["mp3", "mp4", "both"]
FileExistsAction = Literal["overwrite", "skip", "number"]
Mp3Quality = Literal["128", "192", "256", "320"]
Mp4Quality = Literal["best", "1080", "720", "480"]
AudioFormat = Literal["mp3", "m4a", "opus", "wav", "flac"]
VideoFormat = Literal["mp4", "mkv", "webm"]
ProgressCallback = Callable[[str], None]

AUDIO_FORMATS: tuple[str, ...] = ("mp3", "m4a", "opus", "wav", "flac")
VIDEO_FORMATS: tuple[str, ...] = ("mp4", "mkv", "webm")


@dataclass(frozen=True)
class OutputOptions:
    folder_rule: str = "none"
    filename_rule: str = "title"
    custom_template: str = ""


DEFAULT_OUTPUT_OPTIONS = OutputOptions()


class YtDlpLogger:
    def __init__(self, emit: ProgressCallback) -> None:
        self.emit = emit

    def debug(self, message: str) -> None:
        return

    def warning(self, message: str) -> None:
        self.emit(f"Warning: {message}")

    def error(self, message: str) -> None:
        self.emit(f"Error: {message}")


class DownloadCancelled(Exception):
    """Raised when the user cancels an active download."""


class DownloadCommitIncomplete(OSError):
    """One output was committed; do not automatically retry the download."""


@dataclass(frozen=True)
class DownloadResult:
    mode: Literal["mp3", "mp4"]
    path: Path
    skipped: bool = False


@dataclass(frozen=True)
class VideoInfo:
    title: str
    uploader: str
    duration: int | None
    thumbnail_url: str
    webpage_url: str
    mp3_path: Path
    mp4_path: Path
    audio_format: str = "mp3"
    video_format: str = "mp4"


@dataclass(frozen=True)
class PlaylistInfo:
    title: str
    urls: list[str]


PLAYLIST_ID_PREFIXES = ("PL", "UU", "OL", "FL")


def extract_video_id(url: str) -> str:
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme.lower() != "https" or host not in YOUTUBE_HOSTS | YOUTUBE_SHORT_HOSTS:
        return ""
    path_parts = [part for part in parsed.path.split("/") if part]

    if host in YOUTUBE_SHORT_HOSTS and path_parts:
        return path_parts[0]

    query = parse_qs(parsed.query)
    video_ids = query.get("v") or []
    if video_ids:
        return video_ids[0]

    if path_parts and path_parts[0] in {"embed", "shorts", "live"} and len(path_parts) > 1:
        return path_parts[1]

    return ""


def is_playlist_url(url: str) -> bool:
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme.lower() != "https" or host not in YOUTUBE_HOSTS:
        return False

    query = parse_qs(parsed.query)
    playlist_ids = query.get("list") or []
    if not playlist_ids:
        return False

    if parsed.path.rstrip("/") == "/playlist":
        return True

    playlist_id = playlist_ids[0]
    return parsed.path.rstrip("/") == "/watch" and playlist_id.startswith(PLAYLIST_ID_PREFIXES)


class SingleVideoDownloader:
    def __init__(
        self,
        output_dir: Path,
        progress_callback: ProgressCallback | None = None,
        cancel_event: Event | None = None,
        test_seconds: int | None = None,
        file_exists_action: FileExistsAction = "number",
        mp3_quality: Mp3Quality = "192",
        mp4_quality: Mp4Quality = "best",
        audio_format: AudioFormat = "mp3",
        embed_audio_thumbnail: bool = False,
        video_format: VideoFormat = "mp4",
        video_processing_options: VideoTranscodeOptions | None = None,
        output_options: OutputOptions | None = None,
        resume_downloads: bool = True,
        time_range: TimeRange | None = None,
    ) -> None:
        self.output_dir = Path(output_dir)
        self.progress_callback = progress_callback or (lambda _message: None)
        self.cancel_event = cancel_event
        if test_seconds is not None and time_range is not None:
            raise ValueError("test_seconds and time_range cannot be used together.")
        self.test_seconds = test_seconds
        self.time_range = TimeRange(0, test_seconds) if test_seconds is not None else time_range
        self.file_exists_action = file_exists_action
        self.mp3_quality = mp3_quality
        self.mp4_quality = mp4_quality
        self.audio_format = self._validate_audio_format(audio_format)
        self.embed_audio_thumbnail = bool(embed_audio_thumbnail)
        self.video_format = self._validate_video_format(video_format)
        self.video_processing_options = video_processing_options or VideoTranscodeOptions()
        self.output_options = output_options or DEFAULT_OUTPUT_OPTIONS
        self.resume_downloads = resume_downloads
        self.ffmpeg_path = self._ensure_ffmpeg_exe()
        self.runtime_diagnostics = collect_runtime_diagnostics()

    def fetch_video_info(
        self,
        url: str,
        playlist_title: str = "",
        playlist_index: int | None = None,
    ) -> VideoInfo:
        clean_url = validate_youtube_url(url)

        self.output_dir.mkdir(parents=True, exist_ok=True)
        with YoutubeDL(self._base_opts()) as ydl:
            info = ydl.extract_info(clean_url, download=False)

        return VideoInfo(
            title=info.get("title") or "(unknown title)",
            uploader=info.get("uploader") or info.get("channel") or "(unknown channel)",
            duration=info.get("duration"),
            thumbnail_url=info.get("thumbnail") or "",
            webpage_url=info.get("webpage_url") or clean_url,
            mp3_path=self.expected_output_path(info, self._audio_suffix(), playlist_title, playlist_index),
            mp4_path=self.expected_video_output_path(info, playlist_title, playlist_index),
            audio_format=self.audio_format,
            video_format=self.video_format,
        )

    def fetch_playlist_info(self, url: str) -> PlaylistInfo:
        clean_url = validate_youtube_url(url)

        opts = self._base_opts()
        opts["noplaylist"] = False
        opts["extract_flat"] = "in_playlist"
        opts["ignoreerrors"] = True

        with YoutubeDL(opts) as ydl:
            info = ydl.extract_info(clean_url, download=False)

        entries = info.get("entries") or []
        urls = []
        for entry in entries:
            if not entry:
                continue
            webpage_url = entry.get("webpage_url")
            if webpage_url:
                urls.append(webpage_url)
                continue
            video_id = entry.get("id") or entry.get("url")
            if video_id:
                urls.append(f"https://www.youtube.com/watch?v={video_id}")

        if not urls:
            raise ValueError("Playlist does not contain downloadable public videos.")

        return PlaylistInfo(
            title=info.get("title") or "YouTube playlist",
            urls=urls,
        )

    def download(
        self,
        url: str,
        mode: DownloadMode,
        playlist_title: str = "",
        playlist_index: int | None = None,
    ) -> list[DownloadResult]:
        clean_url = validate_youtube_url(url)

        self.output_dir.mkdir(parents=True, exist_ok=True)

        if mode == "mp3":
            return [self.download_mp3(clean_url, playlist_title, playlist_index)]
        if mode == "mp4":
            return [self.download_mp4(clean_url, playlist_title, playlist_index)]
        if mode == "both":
            return [
                self.download_mp3(clean_url, playlist_title, playlist_index),
                self.download_mp4(clean_url, playlist_title, playlist_index),
            ]

        raise ValueError(f"Unsupported download mode: {mode}")

    def download_mp3(
        self,
        url: str,
        playlist_title: str = "",
        playlist_index: int | None = None,
    ) -> DownloadResult:
        label = self.audio_format.upper()
        self._emit(f"Starting {label} audio download...")
        info = self._extract_metadata(url)
        suffix = self._audio_suffix()
        target_path, skipped = self._prepare_target(info, suffix, playlist_title, playlist_index)
        if skipped:
            self._emit(f"{label} skipped, file already exists: {target_path}")
            return DownloadResult("mp3", target_path, skipped=True)
        if self.file_exists_action == "overwrite":
            return self._download_overwrite(url, "mp3", target_path, self._audio_options())

        info = self._run_yt_dlp(
            url,
            self._audio_options(),
            target_path,
        )
        path = self._expected_path(info, suffix, target_path)
        self._emit(f"{label} saved: {path}")
        return DownloadResult("mp3", path)

    def download_mp4(
        self,
        url: str,
        playlist_title: str = "",
        playlist_index: int | None = None,
    ) -> DownloadResult:
        label = self.video_format.upper()
        self._emit(f"Starting {label} video download...")
        info = self._extract_metadata(url)
        suffix = self._video_suffix()
        target_path, skipped = self._prepare_target(info, suffix, playlist_title, playlist_index)
        if skipped:
            self._emit(f"{label} skipped, file already exists: {target_path}")
            return DownloadResult("mp4", target_path, skipped=True)

        mode_options = {
            "format": self._video_format_selector(),
            "merge_output_format": self.video_format,
        }
        if self.file_exists_action == "overwrite":
            return self._download_overwrite(url, "mp4", target_path, mode_options)
        info = self._run_yt_dlp(url, mode_options, target_path)
        path = self._expected_path(info, suffix, target_path)
        self._emit(f"{label} saved: {path}")

        transcode_options = self.video_processing_options.normalized()
        if transcode_options.needs_transcode() or (
            transcode_options.prefer_compatible() and not self._is_video_compatible(path, transcode_options)
        ):
            if transcode_options.prefer_compatible():
                self._emit("Downloaded video is not fully compatible; starting FFmpeg conversion...")
            transcoder = VideoTranscoder(
                self.ffmpeg_path,
                progress_callback=self._emit,
                cancel_event=self.cancel_event,
            )
            result = transcoder.transcode(
                path,
                transcode_options,
                output_dir=path.parent,
                file_exists_action=self.file_exists_action,
            )
            path = result.path
        return DownloadResult("mp4", path)

    def _download_overwrite(
        self, url: str, mode: Literal["mp3", "mp4"], target: Path, mode_options: dict,
    ) -> DownloadResult:
        self._check_download_cancelled()
        options = self.video_processing_options.normalized()
        converted = None
        if mode == "mp4" and (options.needs_transcode() or options.prefer_compatible()):
            converted = self._converted_path(target, options)
        expected = {path: self._output_identity(path) for path in (target, converted) if path is not None}
        parent = target.parent.resolve()
        stage = Path(tempfile.mkdtemp(prefix=".ytsd-overwrite-", dir=parent))
        keep_stage = False
        try:
            staged = stage / ("media" + target.suffix)
            info = self._run_yt_dlp(url, mode_options, staged)
            media = self._expected_path(info, target.suffix, staged)
            if media.is_symlink() or media.resolve().parent != stage:
                raise ValueError("Download output escaped its staging directory.")
            self._check_download_cancelled()
            transcoder = VideoTranscoder(
                self.ffmpeg_path, progress_callback=self._emit, cancel_event=self.cancel_event,
            )
            outputs = [(media, target)]
            if converted is not None and (
                options.needs_transcode() or not self._is_video_compatible(media, options)
            ):
                result = transcoder.transcode(
                    media, replace(options, keep_original=True), output_dir=stage, file_exists_action="number",
                )
                outputs = outputs if options.keep_original else []
                outputs.append((result.path, converted))
            for candidate, _destination in outputs:
                if candidate.is_symlink() or candidate.resolve().parent != stage or not candidate.is_file():
                    raise ValueError("Invalid staged download output.")
                if candidate.stat().st_size == 0:
                    raise RuntimeError("Download produced an empty output file.")
                transcoder.verify_output_decode(candidate, video=mode == "mp4")
            self._check_download_cancelled()

            with exclusive_file_lock(parent / ".ytsd-download.lock"):
                for _candidate, destination in outputs:
                    if self._output_identity(destination) != expected[destination]:
                        raise FileExistsError(f"Download target changed before overwrite: {destination}")
                if len(outputs) > 1:
                    backup = None
                    if expected[target] is not None:
                        backup = stage / ("previous-original" + target.suffix)
                        shutil.copy2(target, backup)
                        if self._output_identity(target) != expected[target]:
                            raise FileExistsError(f"Download target changed during backup: {target}")
                    (stage / "recovery.json").write_text(json.dumps({
                        "original_target": target.name,
                        "converted_target": outputs[-1][1].name,
                        "original_backup": backup.name if backup is not None else None,
                    }), encoding="utf-8")
                self._check_download_cancelled()
                for candidate, destination in outputs:
                    self._check_download_cancelled()
                    if self._output_identity(destination) != expected[destination]:
                        raise FileExistsError(f"Download target changed before overwrite: {destination}")
                    if expected[destination] is None:
                        self._publish_new_output(candidate, destination)
                    else:
                        os.replace(candidate, destination)
                    keep_stage = len(outputs) > 1
                keep_stage = False
            path = outputs[-1][1]
            self._emit(f"{path.suffix[1:].upper()} saved: {path}")
            return DownloadResult(mode, path)
        except (OSError, DownloadCancelled) as exc:
            if keep_stage:
                raise DownloadCommitIncomplete(
                    f"Overwrite only partially committed. Recovery files retained at: {stage}"
                ) from exc
            raise
        except TranscodeCancelled as exc:
            raise DownloadCancelled(str(exc)) from exc
        finally:
            if keep_stage:
                self._emit(f"Overwrite only partially committed. Recovery files retained at: {stage}")
            elif stage.resolve() == stage and stage.parent == parent:
                try:
                    shutil.rmtree(stage)
                except OSError as exc:
                    self._emit(f"Could not clean download staging directory {stage}: {exc}")

    @staticmethod
    def _publish_new_output(candidate: Path, destination: Path) -> None:
        if os.name == "nt":
            os.rename(candidate, destination)
        else:
            # Link is no-clobber; the staging directory owns the extra name.
            os.link(candidate, destination)

    def _output_identity(self, path: Path) -> tuple[int, int, int, int, int] | None:
        self._require_contained_output_path(path)
        try:
            info = path.lstat()
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(info.st_mode) or (
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError(f"Download target is not a regular file: {path}")
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns

    def _check_download_cancelled(self) -> None:
        if self.cancel_event is not None and self.cancel_event.is_set():
            raise DownloadCancelled("Download cancelled by user.")

    def expected_output_path(
        self,
        info: dict,
        suffix: str,
        playlist_title: str = "",
        playlist_index: int | None = None,
    ) -> Path:
        prepared_info = self._info_with_context(info, playlist_title, playlist_index)
        outtmpl = self._output_template(suffix, playlist_title, playlist_index)
        with YoutubeDL({"outtmpl": outtmpl, "windowsfilenames": True, "restrictfilenames": False}) as ydl:
            path = Path(ydl.prepare_filename(prepared_info)).with_suffix(suffix)
        if self.time_range is not None:
            path = path.with_name(f"{path.stem}{self.time_range.filename_suffix()}{path.suffix}")
        self._require_contained_output_path(path)
        return path

    def expected_video_output_path(
        self,
        info: dict,
        playlist_title: str = "",
        playlist_index: int | None = None,
    ) -> Path:
        source_path = self.expected_output_path(info, self._video_suffix(), playlist_title, playlist_index)
        options = self.video_processing_options.normalized()
        if not (options.needs_transcode() or options.prefer_compatible()):
            return source_path
        return self._converted_path(source_path, options)

    def _converted_path(self, source_path: Path, options: VideoTranscodeOptions) -> Path:
        target = source_path.with_name(f"{source_path.stem}{options.suffix}{options.output_suffix()}")
        if target.resolve() == source_path.resolve():
            target = source_path.with_name(f"{source_path.stem}_converted{options.output_suffix()}")
        self._require_contained_output_path(target)
        return target

    def _extract_metadata(self, url: str) -> dict:
        url = validate_youtube_url(url)
        with YoutubeDL(self._base_opts()) as ydl:
            return ydl.extract_info(url, download=False)

    def _prepare_target(
        self,
        info: dict,
        suffix: str,
        playlist_title: str = "",
        playlist_index: int | None = None,
    ) -> tuple[Path, bool]:
        target_path = self.expected_output_path(info, suffix, playlist_title, playlist_index)
        self._require_contained_output_path(target_path)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        if not target_path.exists():
            return target_path, False

        if self.file_exists_action == "skip":
            return target_path, True
        if self.file_exists_action == "overwrite":
            return target_path, False

        return self._numbered_path(target_path), False

    def _numbered_path(self, path: Path) -> Path:
        counter = 2
        while True:
            candidate = path.with_name(f"{path.stem} ({counter}){path.suffix}")
            if not candidate.exists():
                return candidate
            counter += 1

    def _run_yt_dlp(self, url: str, mode_options: dict, target_path: Path) -> dict:
        url = validate_youtube_url(url)
        self._require_contained_output_path(target_path)
        opts = self._base_opts()
        opts["outtmpl"] = str(target_path.with_suffix("")).replace("%", "%%") + ".%(ext)s"
        opts["progress_hooks"] = [self._progress_hook]
        opts.update(self._download_range_options())
        opts.update(mode_options)

        with YoutubeDL(opts) as ydl:
            return ydl.extract_info(url, download=True)

    def _base_opts(self) -> dict:
        opts = {
            "outtmpl": str(self.output_dir / "%(title).200B [%(id)s].%(ext)s"),
            "ffmpeg_location": self.ffmpeg_path,
            "noplaylist": True,
            "windowsfilenames": True,
            "restrictfilenames": False,
            "quiet": True,
            "noprogress": True,
            "no_warnings": False,
            "continuedl": self.resume_downloads,
            "nopart": False,
            "logger": YtDlpLogger(self._emit),
        }
        opts.update(javascript_runtime_options(self.runtime_diagnostics))
        return opts

    def _download_range_options(self) -> dict:
        if self.time_range is None:
            return {}
        return {
            "download_ranges": download_range_func(
                None,
                [(self.time_range.start_seconds, self.time_range.end_seconds)],
            ),
            "force_keyframes_at_cuts": True,
        }

    def _audio_options(self) -> dict:
        postprocessor = {
            "key": "FFmpegExtractAudio",
            "preferredcodec": self.audio_format,
        }
        if self.audio_format == "mp3":
            postprocessor["preferredquality"] = self.mp3_quality

        if self.audio_format == "m4a":
            audio_selector = "bestaudio[ext=m4a]/bestaudio/best"
        elif self.audio_format == "opus":
            audio_selector = "bestaudio[acodec=opus]/bestaudio[ext=webm]/bestaudio/best"
        else:
            audio_selector = "bestaudio/best"

        postprocessors = [postprocessor]
        options = {
            "format": audio_selector,
            "postprocessors": postprocessors,
        }
        if self.embed_audio_thumbnail and self.audio_format == "mp3":
            options["writethumbnail"] = True
            postprocessors.append({
                "key": "EmbedThumbnail",
                "already_have_thumbnail": False,
            })
        return options

    def _video_format_selector(self) -> str:
        options = self.video_processing_options.normalized()
        if options.prefer_compatible() and options.container == "mp4" and options.video_codec == "h264":
            return self._h264_mp4_format_selector()
        if self.video_format == "mp4":
            return self._mp4_format_selector()
        if self.video_format == "webm":
            return self._webm_format_selector()
        return self._generic_video_format_selector()

    def _mp4_format_selector(self) -> str:
        if self.mp4_quality == "best":
            return "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/bv*+ba/best"

        height = int(self.mp4_quality)
        return (
            f"bv*[ext=mp4][height<={height}]+ba[ext=m4a]/"
            f"b[ext=mp4][height<={height}]/"
            f"bv*[height<={height}]+ba/"
            "best"
        )

    def _generic_video_format_selector(self) -> str:
        if self.mp4_quality == "best":
            return "bv*+ba/best"

        height = int(self.mp4_quality)
        return f"bv*[height<={height}]+ba/b[height<={height}]/best[height<={height}]/best"

    def _webm_format_selector(self) -> str:
        if self.mp4_quality == "best":
            return "bv*[ext=webm]+ba[ext=webm]/b[ext=webm]"

        height = int(self.mp4_quality)
        return f"bv*[ext=webm][height<={height}]+ba[ext=webm]/b[ext=webm][height<={height}]"

    def _h264_mp4_format_selector(self) -> str:
        if self.mp4_quality == "best":
            height_filter = ""
        else:
            height_filter = f"[height<={int(self.mp4_quality)}]"
        return (
            f"bv*[ext=mp4][vcodec^=avc1]{height_filter}+ba[ext=m4a]/"
            f"b[ext=mp4][vcodec^=avc1]{height_filter}/"
            f"bv*[ext=mp4]{height_filter}+ba[ext=m4a]/"
            f"b[ext=mp4]{height_filter}/"
            f"bv*{height_filter}+ba/best"
        )

    def _is_video_compatible(self, path: Path, options: VideoTranscodeOptions) -> bool:
        media = probe_media(path, self.ffmpeg_path)
        if media.error:
            self._emit(f"Media probe note: {media.error}")
        if options.container == "mp4" and path.suffix.lower() != ".mp4":
            return False
        if options.video_codec == "h264" and media.video_codec.lower() not in {"h264", "avc1"}:
            return False
        if options.pixel_format and media.pixel_format and options.pixel_format != media.pixel_format:
            return False
        return True

    def _progress_hook(self, data: dict) -> None:
        if self.cancel_event and self.cancel_event.is_set():
            raise DownloadCancelled("Download cancelled by user.")

        status = data.get("status")
        filename = data.get("filename")

        if status == "downloading":
            percent = data.get("_percent_str", "").strip()
            speed = data.get("_speed_str", "").strip()
            eta = data.get("_eta_str", "").strip()
            downloaded = data.get("_downloaded_bytes_str", "").strip()
            total = data.get("_total_bytes_str") or data.get("_total_bytes_estimate_str") or ""
            total = str(total).strip()
            bits = [part for part in (percent, speed, f"ETA {eta}" if eta else "") if part]
            if bits:
                size_part = f" | {downloaded}/{total}" if downloaded and total else ""
                self._emit("Downloading: " + " | ".join(bits) + size_part)
        elif status == "finished" and filename:
            self._emit(f"Downloaded: {filename}")

    def _expected_path(self, info: dict, suffix: str, target_path: Path) -> Path:
        requested_downloads = info.get("requested_downloads") or []
        for item in requested_downloads:
            filepath = item.get("filepath") or item.get("_filename")
            if filepath and Path(filepath).suffix.lower() == suffix:
                path = Path(filepath)
                self._require_contained_output_path(path)
                if path.resolve() == target_path.resolve() and path.is_file():
                    return path

        self._require_contained_output_path(target_path)
        if target_path.is_file():
            return target_path

        raise FileNotFoundError(f"Download completed without an identifiable output file: {target_path}")

    def _info_with_context(self, info: dict, playlist_title: str, playlist_index: int | None) -> dict:
        prepared = dict(info)
        if playlist_title:
            prepared["playlist_title"] = playlist_title
        if playlist_index is not None:
            prepared["playlist_index"] = playlist_index
        return prepared

    def _output_template(
        self,
        suffix: str,
        playlist_title: str = "",
        playlist_index: int | None = None,
    ) -> str:
        filename = self._filename_template(playlist_index)
        folder = self._folder_template(suffix, playlist_title)
        if folder:
            return str(self.output_dir / folder / filename)
        return str(self.output_dir / filename)

    def _folder_template(self, suffix: str, playlist_title: str = "") -> str:
        rule = self.output_options.folder_rule
        if rule == "mode":
            return self.audio_format.upper() if suffix.lstrip(".") in AUDIO_FORMATS else self.video_format.upper()
        if rule == "channel":
            return "%(uploader).100B"
        if rule == "date":
            return "%(upload_date)s"
        if rule == "playlist" and playlist_title:
            return "%(playlist_title).120B"
        return ""

    def _filename_template(self, playlist_index: int | None = None) -> str:
        rule = self.output_options.filename_rule
        if rule == "channel_title":
            return "%(uploader).80B - %(title).160B [%(id)s].%(ext)s"
        if rule == "playlist_index_title" and playlist_index is not None:
            return "%(playlist_index)03d - %(title).180B [%(id)s].%(ext)s"
        if rule == "upload_date_title":
            return "%(upload_date)s - %(title).180B [%(id)s].%(ext)s"
        if rule == "custom":
            template = self.output_options.custom_template.strip()
            if template:
                self._validate_custom_filename_template(template)
                if "%(ext)" not in template:
                    template += ".%(ext)s"
                return template
        return "%(title).200B [%(id)s].%(ext)s"

    @staticmethod
    def _validate_custom_filename_template(template: str) -> None:
        windows_path = PureWindowsPath(template)
        posix_path = PurePosixPath(template)
        parts = [part for part in template.replace("\\", "/").split("/") if part]
        if (
            windows_path.is_absolute()
            or bool(windows_path.drive)
            or posix_path.is_absolute()
            or ".." in parts
        ):
            raise ValueError("Custom filename template must stay inside the output folder.")

    def _require_contained_output_path(self, path: Path) -> None:
        output_root = self.output_dir.resolve()
        candidate = Path(path).resolve()
        try:
            candidate.relative_to(output_root)
        except ValueError as exc:
            raise ValueError("Output path must stay inside the selected output folder.") from exc

    def _audio_suffix(self) -> str:
        return f".{self.audio_format}"

    def _video_suffix(self) -> str:
        return f".{self.video_format}"

    def _validate_audio_format(self, value: str) -> AudioFormat:
        normalized = str(value).lower()
        if normalized not in AUDIO_FORMATS:
            raise ValueError(f"Unsupported audio format: {value}")
        return normalized  # type: ignore[return-value]

    def _validate_video_format(self, value: str) -> VideoFormat:
        normalized = str(value).lower()
        if normalized not in VIDEO_FORMATS:
            raise ValueError(f"Unsupported video format: {value}")
        return normalized  # type: ignore[return-value]

    def _emit(self, message: str) -> None:
        self.progress_callback(message)

    def _ensure_ffmpeg_exe(self) -> str:
        return ensure_ffmpeg_exe(self.progress_callback)
