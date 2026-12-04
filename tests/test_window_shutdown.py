from types import SimpleNamespace

import pytest
from PySide6.QtGui import QCloseEvent

from ytsimpledownloader.app import MainWindow


@pytest.mark.parametrize("kind", ["worker", "preview_worker", "queue_worker", "probe"])
def test_window_waits_for_workers_without_blocking_gui(qapp, monkeypatch, kind):
    window = MainWindow()
    running = True
    calls = []
    worker = SimpleNamespace(
        isRunning=lambda: running, cancel=lambda: calls.append("cancel"),
    )
    if kind == "probe":
        class Probe:
            isRunning = staticmethod(worker.isRunning)
            cancel = staticmethod(worker.cancel)

        window._local_clip_probe_workers.add(Probe())
    else:
        setattr(window, kind, worker)
    monkeypatch.setattr(window, "save_settings", lambda: calls.append("save"))
    try:
        request = QCloseEvent()
        window.closeEvent(request)
        assert not request.isAccepted()
        assert window._shutdown_timer.isActive()
        assert not window.isEnabled()
        assert calls == (["cancel"] if kind in {"worker", "probe"} else [])

        running = False
        window._finish_deferred_close()
        assert not window._shutdown_timer.isActive()
        assert calls[-1] == "save"
    finally:
        running = False
        window.close()
