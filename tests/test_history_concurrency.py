from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
import sys
from threading import Event, Thread

import pytest

from ytsimpledownloader import history_store
from ytsimpledownloader.file_lock import exclusive_file_lock


def test_two_processes_do_not_lose_history_records(tmp_path):
    target = tmp_path / "history.json"
    script = """
from pathlib import Path
import sys
from ytsimpledownloader.history_store import update_history
for number in range(12):
    result = update_history(Path(sys.argv[1]), {"title": f"{sys.argv[2]}:{number}"})
    assert result.safe_to_write
"""
    env = os.environ.copy()
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    with subprocess.Popen([sys.executable, "-c", script, str(target), "a"], env=env) as first:
        with subprocess.Popen([sys.executable, "-c", script, str(target), "b"], env=env) as second:
            try:
                assert first.wait(timeout=15) == 0
                assert second.wait(timeout=15) == 0
            finally:
                for process in (first, second):
                    if process.poll() is None:
                        process.kill()
    assert {record["title"] for record in history_store.load_history(target)} == {
        f"{prefix}:{number}" for prefix in ("a", "b") for number in range(12)
    }


def test_recovery_rereads_after_lock_acquired(tmp_path, monkeypatch):
    target = tmp_path / "history.json"
    target.write_text("broken", encoding="utf-8")

    @contextmanager
    def replace_before_acquisition(_lock_path, **_kwargs):
        target.write_text('[{"title": "new record"}]', encoding="utf-8")
        yield

    monkeypatch.setattr(history_store, "exclusive_file_lock", replace_before_acquisition)
    result = history_store.load_history_result(target)
    assert result.items == [{"title": "new record"}]
    assert not list(tmp_path.glob("*.bak"))


def test_held_history_lock_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(history_store, "HISTORY_LOCK_TIMEOUT", 0.05)
    target = tmp_path / "history.json"
    target.write_bytes(b"broken")
    with exclusive_file_lock(tmp_path / ".history.json.lock"):
        result = history_store.load_history_result(target)
        assert not result.safe_to_write
        with pytest.raises(TimeoutError):
            history_store.update_history(target, {"title": "new"})
    assert target.read_bytes() == b"broken"
    assert not list(tmp_path.glob("*.bak"))


def test_history_write_can_wait_more_than_half_a_second(tmp_path):
    target = tmp_path / "history.json"
    acquired = Event()
    waiter_started = Event()

    def hold_lock():
        with exclusive_file_lock(tmp_path / ".history.json.lock"):
            acquired.set()
            assert waiter_started.wait(5)
            Event().wait(0.65)

    with pytest.MonkeyPatch.context() as patch:
        @contextmanager
        def signal_waiter(path, **kwargs):
            waiter_started.set()
            with exclusive_file_lock(path, **kwargs):
                yield

        patch.setattr(history_store, "exclusive_file_lock", signal_waiter)
        holder = Thread(target=hold_lock)
        holder.start()
        try:
            assert acquired.wait(5)
            assert history_store.update_history(target, {"title": "saved"}).safe_to_write
        finally:
            waiter_started.set()
            holder.join(5)
        assert not holder.is_alive()
    assert history_store.load_history(target) == [{"title": "saved"}]
