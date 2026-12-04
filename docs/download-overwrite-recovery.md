# Download overwrite recovery

Overwrite downloads use a private staging directory in the destination folder.
Network, trimming, post-processing and decode failures before publication do
not replace an existing file. When keeping both the downloaded video and its
conversion, the app verifies both before publishing either.

Publication is per file, not an atomic transaction. If publication of the
second file fails, the first file may already have changed. The app stops
automatic retry for that item and reports the retained `.ytsd-overwrite-*`
directory. Its `recovery.json` lists the destinations and the previous original
backup, when applicable. Close other app instances, inspect the outputs, and
copy the backup to a new name before deciding whether to restore it. The app
does not automatically roll back or remove incident recovery directories.
A forced termination can leave staging behind; this is not a power-loss
durability guarantee.

The destination lock coordinates this overwrite path across app instances.
The app also rechecks destination identity before publishing. Other processes
that do not use the lock may still race an existing-file replacement. A locked
destination fails rather than deleting the old file first. Leave the small
lock file in place while any instance might be running.

yt-dlp can resume within its own retries. A new application-level overwrite
attempt starts in a fresh directory and does not adopt legacy or failed
overwrite partial files. Number and skip downloads retain their existing
partial-file behavior.
