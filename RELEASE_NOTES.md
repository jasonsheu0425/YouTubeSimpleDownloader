# YouTube Simple Downloader v0.12.1

## v0.12.1 - Reliability Maintenance

- Download overwrites keep the existing file until the staged download and
  post-processing output pass verification. If publication of a two-file
  result is interrupted, the app reports separately retained recovery files.
- Local transcodes stage incomplete output away from the final name and use
  the source folder by default. Closing the window waits for background work
  without blocking the event loop.
- History updates and corruption recovery coordinate across current app
  instances. The history format and settings storage are unchanged.
- The packaged app checks the pinned FFmpeg 8.1.2 executable before running it.
  The Actions pin checker rejects unsupported YAML structures instead of
  silently skipping them.
- Updated yt-dlp to the official 2026.11.23 stable release. The release
  continues to use the existing dependency locks, SBOM, provenance, and signing
  policy.

Dedicated-user Windows install, interactive GUI, and uninstall QA is pending.

## v0.12.0 - Maintenance & Build Integrity

### Build and release maintenance

- Python test and release-build environments use committed, resolved Windows
  CPython 3.12 dependency locks with SHA-256 verification.
- GitHub Actions use reviewed full commit SHA pins, checked by a repository
  policy test. The hosted YouTube metadata canary remains manual-only.
- Releases include a CycloneDX 1.6 SBOM describing the bundled Python runtime,
  Python packages, Qt, FFmpeg, native files, and relevant build tools, with
  component identities, declared license evidence, and payload file hashes.
- An unsigned local provenance JSON records the exact clean source commit,
  dependency locks, toolchain, signed-bundle receipt, installer and SBOM hashes,
  FFmpeg policy, and Authenticode signer. It is a local build record, not a
  cryptographic build attestation or a claim of a hermetic build.
- Packaging rejects stale source/bundle receipts, unexpected native DLL
  origins, changed payloads, inconsistent sidecars, and invalid signatures.
  Artifact verification rechecks actual Windows signatures and exact paths.

### Compatibility

- No new media features or intentional changes to downloads, playlists, Trim
  Download, Local Clip, history, QSettings, or update-reminder behavior.
- yt-dlp remains pinned to 2026.08.19. Bundled FFmpeg remains
  8.1.2-essentials_build-www.gyan.dev with the existing hash policy.
- Installation remains per-user, non-admin, with the optional current-user
  Desktop shortcut. The installer uses the existing self-signed test
  certificate; Windows trust/SmartScreen warnings may still appear.

### Validation disclosure

**MANUAL QA DEFERRED - Authorized by maintainer**

Dedicated-user Windows installation, interactive GUI, and uninstallation
validation was not completed before publication. Automated regression,
build-integrity, signature, and artifact checks do not replace that manual QA.
The remaining obligation is to install the exact published installer under a
disposable non-admin account; verify launch/version, Chinese and English UI,
Local Clip probe/ranges/success/cancel/results/history, controlled public MP3
and MP4 downloads, shortcuts, and uninstall/cleanup. The production user's
installation, history, Downloads, and HKCU settings must remain untouched.
No manual installation or GUI result is claimed as PASS for this release.

# YouTube Simple Downloader v0.11.0

## v0.11.0 - Local Clip

### Added

- Added a separate Local Clip workflow for one local video at a time.
- Select a start and end time using seconds, `MM:SS`, or `HH:MM:SS`, then create
  a deterministic H.264/yuv420p MP4 clip with AAC when the source has audio.
- Local Clip preserves the source resolution and frame rate, uses CRF 20, the
  medium preset, and faststart output.
- Clip results and history show the clip range and retain the final output path
  for open, copy, and show-folder actions.

### Safety and compatibility

- Local Clip writes an owned `.partial-<unique>.mp4` sibling before verifying
  and safely finalizing a new output; it never overwrites or skips an existing
  file.
- Output defaults to the source folder and can be selected independently of
  YouTube download settings. Local Clip source and output paths are not saved
  in QSettings.
- YouTube downloads, playlists, download queues, Trim Download, global download
  settings, history identity, and yt-dlp behavior are unchanged.

### Current limitations

- Local Clip supports exactly one local video and one contiguous clip range per
  operation. It does not add local batch clipping, multi-range clipping, or a
  draggable timeline.

# YouTube Simple Downloader v0.10.2

## v0.10.2 - Reliability Maintenance

### Reliability

- Added bounded yt-dlp and Node.js runtime diagnostics so supported, missing,
  outdated, and unavailable runtime states are easier to distinguish.
- Preserved yt-dlp's fallback behavior when a supported optional JavaScript
  runtime is not available.

### Download errors

- Improved download error classification for network failures, unavailable
  videos, access requirements, extractor failures, post-processing errors,
  and filesystem failures.
- Uncertain failures continue to use a conservative generic fallback instead
  of guessing at a specific cause.

### History safety

- History writes are now safer against interruption and partial files.
- Corrupted history files can be detected, backed up, and recovered without
  silently overwriting unreadable data.
- History writes remain blocked after read or recovery failures that cannot be
  handled safely.

### Upstream health

- Added a manual, metadata-only YouTube compatibility canary for controlled
  maintenance checks without downloading media.
- Canary configuration and diagnostics avoid exposing the configured target or
  raw upstream error details.

### Installer and update compatibility

- Retains the v0.10.1.1 fix that creates optional desktop shortcuts on the
  current user's Desktop while keeping the installer per-user and non-admin.
- Retains update comparison support for four-segment hotfix versions such as
  `0.10.1.1`.

### Internal reliability

- CI now acquires the bundled FFmpeg 8.1.2 archive from a version-pinned source
  and continues to verify both the archive and executable hashes.
- Python validation and FFmpeg artifact verification run independently so
  infrastructure failures have clearer results.

# YouTube Simple Downloader v0.10.1

## v0.10.1 - App Slimming Maintenance

### Maintenance

- Reduced responsibilities in `app.py` by extracting focused modules:
  `ui_text.py`, `result_display.py`, `history_store.py`,
  `queue_models.py`, and `error_messages.py`.
- Added focused regression tests for extracted helpers,
  history persistence, queue models, display formatting, and error messages.

### Compatibility

- No new user-facing features.
- No history schema or QSettings changes.
- No downloader, transcoder, Trim Download, or update-check behavior changes.
- No installer behavior changes beyond the normal version bump.

### Validation baseline

- Main passed 267 tests before release-candidate preparation.
- Compile validation and the bundled FFmpeg SHA-256 verifier passed.

# YouTube Simple Downloader v0.10.0

## v0.10.0 - Trim Download

### Added

- Added optional time-range downloads for a single public YouTube video.
- Start and end values accept integer seconds, `MM:SS`, or `HH:MM:SS`.
- Preview now shows the trim range, clip duration, and expected output path.
- Download results and history entries show the applied trim range and duration.
- History schema v3 records whether an item was trimmed and stores its start, end, and clip duration in seconds.
- Full downloads and different trim ranges use separate history and skip identities.
- Trimmed output filenames include a stable range suffix such as `_trim_30s-90s`.
- Fixed preview layout overflow caused by long expected output paths while preserving the full path in a tooltip.

### Current limitations

- Trim Download supports one video at a time.
- Playlist and multi-URL trimming are not supported.
- Multiple trim segments, a draggable timeline, local-video trimming, and SponsorBlock are not supported.
- Login, cookies, private, paid, members-only, age-restricted, and DRM-protected content are not supported.

### Build and security boundaries

- Bundled FFmpeg remains `8.1.2-essentials_build-www.gyan.dev` and is verified against the project artifact hash policy before packaging.
- Bundled yt-dlp is `2026.6.9`, matching the pinned runtime dependency.
- Release builds continue to verify the bundled FFmpeg artifact before PyInstaller and again before Inno Setup packaging.

# YouTube Simple Downloader v0.9.8

## v0.9.8 - Security Hardening

- Hardened URL validation for preview and batch input.
- Only supported HTTPS YouTube hosts and video, Shorts, and playlist URL forms are accepted.
- Rejected HTTP, non-YouTube domains, embedded credentials, localhost, private IPs, malformed URLs, and unsupported schemes.
- Hardened thumbnail loading with trusted hosts, redirect and final-URL validation, image content-type checks, a timeout, and a 5 MiB size limit.
- Thumbnail failures no longer break metadata preview.
- Stopped using arbitrary `ffprobe` executables discovered through `PATH`.
- Media probing now uses the verified FFmpeg fallback when no separately verified ffprobe artifact is available.
- Added a 15-second timeout to media probe subprocesses.
- Contained custom filename templates under the selected output folder.
- Rejected parent traversal, Windows absolute and drive-relative paths, UNC paths, and POSIX absolute paths.
- Updated the security backlog to mark YTSD-SEC-001, YTSD-SEC-002, and YTSD-SEC-004 as addressed in v0.9.8.
- The download core behavior and history schema are unchanged.
- Dependency locking, SBOM generation, immutable Actions, and the Node.js 20 warning remain maintenance backlog items.

# YouTube Simple Downloader v0.9.7

## v0.9.7 - Update Reminder

- Added an asynchronous update check after startup that does not block the GUI.
- Checks the latest stable GitHub Release while ignoring drafts and prereleases.
- Displays a non-blocking banner when a newer stable version is available.
- The banner shows the current and latest versions and provides a button to open the validated GitHub Release download page.
- Added a close action for dismissing the update banner.
- Added an automatic update-check checkbox to the footer.
- Automatic checks run at most once every 24 hours.
- Network errors, timeouts, HTTP failures, malformed JSON, invalid versions, and invalid release URLs fail silently without preventing application startup.
- The reminder never downloads or installs updates automatically.
- Tests use local data and do not contact GitHub.
- The download core, history schema, FFmpeg resolver, and installer flow are unchanged.

# YouTube Simple Downloader v0.9.6

## v0.9.6 - Workflow Settings Polish

- Renamed the visible download mode field to download type, with clearer audio-only, video-only, and audio-and-video choices.
- Preserved the internal `mp3`, `mp4`, and `both` values so existing behavior and saved settings remain compatible.
- Reorganized download settings into basic settings and an advanced section that is collapsed by default.
- Audio and video controls now appear only when they apply to the selected download type.
- Improved disabled control styling, tooltips, preview output paths, and setting locks while a job is running.
- Fixed a blocking layout and hitbox regression that compressed advanced file-organization and download-behavior sections after switching from video to audio while expanded.
- Preserved compatibility with saved MP3 / MP4 / MP3 + MP4 settings and older history display values.
- The download core, history schema, and existing QSettings keys are unchanged.

# YouTube Simple Downloader v0.9.5

## v0.9.5 - MP3 Cover Art Update

- Added an optional MP3 thumbnail embedding feature.
- Users can now embed the YouTube thumbnail into MP3 downloads as cover art.
- Added a new checkbox: "嵌入縮圖作為 MP3 封面".
- The option is disabled by default.
- The option is only available for MP3 audio output.
- M4A, OPUS, WAV, FLAC, MP4, preview, local transcode, and osu! preset flows are unchanged.
- Added QSettings key: `embed_audio_thumbnail`.
- No history schema changes.
- No existing QSettings key changes.
- No FFmpegMetadata behavior added.
- Added tests for audio options, unsupported formats, settings behavior, and UI checkbox enablement.

# YouTube Simple Downloader v0.9.4

## v0.9.4 - Stability and Build Integrity Update

- Added release build FFmpeg SHA-256 verification before PyInstaller packaging.
- Added dist FFmpeg SHA-256 verification before Inno installer packaging.
- Centralized FFmpeg artifact metadata in `security/artifact_hashes.json`.
- Reused the same FFmpeg verifier in CI and release build scripts.
- Improved FFmpeg subprocess handling to avoid stdout/stderr pipe deadlock.
- Improved cancellation behavior for FFmpeg transcodes.
- Added inactivity timeout for stalled FFmpeg subprocesses.
- Preserved progress parsing and stderr diagnostics.
- Added regression tests for pipe pressure, cancellation, timeout, non-zero exit, and kill escalation.
- No UI changes.
- No history schema changes.
- No QSettings key changes.

# YouTube Simple Downloader v0.9.3

## v0.9.3 - FFmpeg Security Update

- Updated bundled FFmpeg from 7.1 to 8.1.2.
- Addresses CVE-2026-8461 exposure in the FFmpeg MagicYUV decoder by bundling a fixed FFmpeg version.
- Unified FFmpeg resolution so development, dist, installer, and the AppData runtime copy use the verified bundled binary.
- Removed the old imageio-ffmpeg bundled FFmpeg 7.1 binary from packaged output.
- Rebuilt the EXE and Inno Setup installer with the updated FFmpeg binary.

Known note: the `imageio-ffmpeg` dependency remains as a Python compatibility dependency, but its bundled old binary is no longer used or packaged.

# YouTube Simple Downloader v0.9.2

## v0.9.2 - Installer Hardening and Open Source Cleanup

- The Inno Setup installer now always shows the destination folder page and no longer reuses a prior installation directory automatically.
- The default per-user installation location remains `%LOCALAPPDATA%\Programs\YouTubeSimpleDownloader`.
- Refined settings spacing, column widths, and default window sizing so format and transcoding controls remain readable on normal desktop sizes.
- Added the MIT License, contribution guide, security policy, GitHub issue forms, and Windows CI for local tests.
- Split runtime, build, and development dependencies into `requirements.txt`, `requirements-build.txt`, and `requirements-dev.txt`.
- Updated installer notes with installation location, self-signed certificate, and responsible-use information.

Known limitation: the installer is still self-signed for testing. Windows may show a SmartScreen or trust warning because it is not signed with a paid trusted code-signing certificate.

# YouTube Simple Downloader v0.9.1

## v0.9.1 - Stabilization

- Fixed local media probe duration parsing so ffprobe/FFmpeg probe summaries report duration correctly.
- Added `schema_version` to new history entries while preserving older history records.
- Added local pytest coverage for generated short-video probing, H.264 MP4 conversion, osu! compatible output, auto-number naming, and friendly transcode errors.
- Added development test setup and clearer smoke-test documentation, including which checks require YouTube network access and which can run locally.
- Confirmed v0.9.0 video conversion architecture remains split across downloader, transcoder, and media probe modules.
- Documented SHA-256 installer verification for release downloads.

## v0.9.0 - Video Output Transcoding and osu! Compatibility

- Added video processing modes: keep downloaded format, prefer compatible format, transcode after download, and osu! compatible video.
- Added FFmpeg-based H.264 MP4 transcoding with yuv420p, CRF, preset, FPS, resolution, faststart, and audio removal options.
- Added osu! compatible preset: MP4 / H.264 / yuv420p / max 720p / selectable 30 or 60 FPS / CRF 20 / no audio / faststart / `_osu_h264` suffix.
- Added local video conversion for MP4, MKV, WEBM, MOV, and AVI files.
- Added media probing support to display real container, codec, resolution, FPS, pixel format, duration, file size, and audio information.
- Smoke test CLI now supports video processing, local video transcoding, and media probing options.

## v0.8.0 - Configurable Audio and Video Formats

- Added audio format selection: MP3, M4A, OPUS, WAV, and FLAC.
- Added video format selection: MP4, MKV, and WEBM.
- Preview output paths now follow the selected audio/video formats.
- Download history records selected audio/video formats and skip logic checks the exact requested format.
- Result rows display the real output format based on the generated file extension.
- Smoke test CLI now supports `--audio-format` and `--video-format`.

## v0.6.2 - UI and Queue Flow

Patch release improving the desktop interface and correcting direct-download and queue behavior.

## Changes

- Reorganized the interface into numbered sections for input, settings, preview, queue, progress, and results/history/errors.
- Added a dark desktop theme, clearer primary actions, result tabs, a URL paste button, and a version/status footer.
- A single video URL now downloads directly without being inserted into the queue.
- Multiple URLs still create a download queue automatically.
- Duplicate videos are no longer added to the queue more than once.
- Pressing Start again no longer resets completed queue items back to Waiting when the requested output already exists.
- Changing from MP3 to MP4, or requesting a missing format in MP3 + MP4 mode, queues only the missing output.
- Completed items are filtered before the worker starts, avoiding unnecessary repeated checks and numbered duplicate files.

## v0.6.1 Features

Patch release adding an explicit resume setting.

## Features

- Added a setting to keep unfinished files and let yt-dlp resume downloads when possible.
- The downloader now explicitly enables yt-dlp continue mode and `.part` temporary files when resume is enabled.
- Cancelling a download leaves the queue item as Canceled, so the same task can be run again with the same output template.
- The status area explains the limitation: MP3 audio download can often resume, but FFmpeg post-processing may need to run again after interruption.
- CLI smoke test now supports `--no-resume`.

## v0.6.0 Features

- Added folder grouping options: no grouping, by download mode, by channel, by date, or by playlist.
- Playlist grouping creates a folder named after the playlist and stores that playlist's downloads inside it.
- Single video downloads stay in the selected output folder when playlist grouping is selected.
- Added filename format options: title, channel - title, playlist number - title, upload date - title, and custom.
- Previewed MP3/MP4 output paths now use the same output template as the actual download path.
- CLI smoke test now supports folder and filename rule options.

## v0.5.1 Features

- Added Retry Failed for queue items that end in the Failed state.
- Added an Auto Retry setting: do not retry, retry 1 time, retry 2 times, or retry 3 times.
- Queue tasks now track attempts, max retries, last error, and friendly error category.
- Failed downloads stay in the queue as Failed instead of only being listed in the result area.
- Expanded friendly error categories for unavailable/region-blocked videos, sign-in required, network errors, YouTube temporary limits, FFmpeg failures, file permission errors, and filename/path problems.

## v0.5.0 Features

- Added a visible download queue.
- Added Add to Queue, Move Up, Move Down, Remove, and Clear Queue actions.
- Playlist URLs can be expanded into queue items before downloading.
- Queue items update status while downloading: Waiting, Downloading, Completed, Failed, Skipped, or Canceled.

## v0.4.1 Features

- Added a custom application icon for the EXE, GUI window, installer, Start Menu shortcut, and optional desktop shortcut.

## v0.4.0 Features

- Added a "skip previously downloaded videos" option, enabled by default.
- Playlist repeat runs now compare video IDs against local download history and only download missing MP3/MP4 formats.
- If a video already has MP3 but not MP4, MP3 + MP4 mode only downloads the missing MP4.

## v0.3.0 Features

- Added playlist URL support for public or unlisted YouTube playlists that do not require login.
- Playlist URLs are expanded into individual video downloads and processed through the existing batch queue.
- Private playlists and login/cookie-only playlists remain unsupported.

## v0.2.1 Fixes

- Fixed startup failure on computers that do not have an `E:` drive.
- Moved app data, history, and FFmpeg cache to the user's local app data folder.
- Changed the default download folder to the user's Downloads folder.

## v0.2.0 Features

- Added multi-URL batch mode. Paste multiple YouTube video URLs, one per line, and download them sequentially.
- Batch mode continues after individual URL failures and records failed items in the result list.
- Batch mode auto-numbers existing output files to avoid overwriting earlier downloads.

## v0.1.1 Fixes

- Fixed a crash that could happen after pressing Cancel while a download worker was still shutting down.

## v0.1.0 Features

- Single public YouTube video URL download.
- MP3, MP4, or MP3 + MP4 modes.
- MP3 quality: 128K, 192K, 256K, 320K.
- MP4 quality: Best, 1080p, 720p, 480p.
- Video preview with title, channel, duration, thumbnail, and expected output paths.
- Traditional Chinese and English UI.
- Download progress, ETA, result actions, and history.
- Inno Setup installer with selectable install location, optional desktop shortcut, Start Menu shortcut, and uninstall entry.

## Notes

This release is self-signed for testing and friend-to-friend sharing. Windows may still show SmartScreen or trust warnings because this is not a paid trusted code-signing certificate.
