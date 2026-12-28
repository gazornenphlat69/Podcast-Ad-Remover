"""The desktop window (pywebview) - with a stand-in for the webview library, since it needs a real screen."""
from __future__ import annotations

import os
import socket
import sys
import time
import types

import pytest

from podcast_cleaner import api


class FakeWindow:
    def __init__(self, **kw):
        self.kw = kw
        self.hidden = kw.get("hidden", False)
        self.destroyed = False
        handlers = []
        self.events = types.SimpleNamespace(closing=types.SimpleNamespace(handlers=handlers))

        class Ev:
            def __iadd__(s, fn):
                handlers.append(fn)
                return s
        self.events.closing = Ev()
        self._closing = handlers

    def hide(self):
        self.hidden = True

    def show(self):
        self.hidden = False

    def restore(self):
        pass

    def destroy(self):
        self.destroyed = True

    def try_close(self):
        return all(h() is not False for h in self._closing)


@pytest.fixture
def fake_webview(monkeypatch):
    seen = {}

    def create_window(title, url=None, js_api=None, **kw):
        w = FakeWindow(url=url, js_api=js_api, **kw)
        seen["window"] = w
        return w

    def start(**kw):
        w = seen["window"]
        seen["status"] = api.call(w.kw["url"].replace("/app/", ""), "/api/status")
        seen["closed_by_x"] = w.try_close()           # the X button only hides it
        seen["hidden_after_x"] = w.hidden
        seen["page"] = __import__("urllib.request").request.urlopen(w.kw["url"], timeout=5).read()
    mod = types.SimpleNamespace(create_window=create_window, start=start, settings={},
                                FileDialog=types.SimpleNamespace(OPEN=10, FOLDER=20))
    monkeypatch.setitem(sys.modules, "webview", mod)
    os.environ["PYSTRAY_BACKEND"] = "dummy"
    import pystray
    for m in ("_update_menu", "_update_icon", "_update_title", "_show", "_hide"):
        monkeypatch.setattr(pystray.Icon, m, lambda self: None, raising=False)
    monkeypatch.setattr(pystray.Icon, "_run_detached", lambda self: self._mark_ready(), raising=False)
    monkeypatch.setattr(os, "_exit", lambda c: None)
    return seen


@pytest.mark.skipif(os.environ.get("PYSTRAY_BACKEND") == "dummy",
                    reason="needs a real tray icon; the headless (dummy) tray backend can't run it")
def test_web_window_with_separate_engine(fake_webview, make_cfg, monkeypatch):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    monkeypatch.setenv("PODCAST_CLEANER_ENGINE", "process")
    cfg = make_cfg(f"server: {{port: {port}, host: 127.0.0.1}}\ncheck_on_startup: false")
    from podcast_cleaner import app
    app.run_tray(cfg["_path"])
    seen = fake_webview
    assert seen["window"].kw["url"] == f"http://127.0.0.1:{port}/app/"
    assert seen["status"]["engine"]["pid"] != os.getpid()             # the engine is its own process
    assert seen["closed_by_x"] is False and seen["hidden_after_x"]      # X hides to the tray
    assert b"Podcast Cleaner" in seen["page"]
    assert seen["window"].destroyed                                     # quit at the end...
    for _ in range(50):                                                 # ...and the engine went with it
        if not api.ping(f"http://127.0.0.1:{port}", 0.5):
            break
        time.sleep(0.2)
    assert not api.ping(f"http://127.0.0.1:{port}", 0.5)


def test_available_needs_webview(monkeypatch):
    """available() is True only when pywebview can be imported."""
    from podcast_cleaner import desktop
    monkeypatch.setitem(sys.modules, "webview", None)
    assert desktop.available() is False
    monkeypatch.setitem(sys.modules, "webview", types.SimpleNamespace())
    assert desktop.available() is True


def test_run_raises_without_webview(monkeypatch, tmp_path):
    """No pywebview: run() fails with a plain-words error instead of opening another window."""
    from podcast_cleaner import desktop
    monkeypatch.setitem(sys.modules, "webview", None)
    with pytest.raises(RuntimeError, match="pywebview is not installed"):
        desktop.run(tmp_path / "config.yaml", None, "http://127.0.0.1:8585", False, False, False, False)


def test_no_webview_means_tray_only(make_cfg, monkeypatch):
    """pywebview missing: no window, no crash - the app runs in the tray only, the log says why,
    and the tray menu still offers the pages in a browser."""
    monkeypatch.setitem(sys.modules, "webview", None)     # `import webview` fails
    monkeypatch.setenv("PODCAST_CLEANER_ENGINE", "process")
    monkeypatch.setenv("PYSTRAY_BACKEND", "dummy")
    import pystray
    for m in ("_update_menu", "_update_icon", "_update_title", "_show", "_hide"):
        monkeypatch.setattr(pystray.Icon, m, lambda self: None, raising=False)
    menu_labels = []

    def fake_run(self, setup=None):
        menu_labels.extend(str(item) for item in self.menu)
        return setup(self) if setup else None
    monkeypatch.setattr(pystray.Icon, "run", fake_run, raising=False)
    monkeypatch.setattr(os, "_exit", lambda c: None)
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    cfg = make_cfg(f"server: {{port: {port}, host: 127.0.0.1}}\ncheck_on_startup: false")
    from podcast_cleaner import app
    app.run_tray(cfg["_path"])
    # run_tray replaces the root log handlers (setup_logging), which strips pytest's log capture,
    # so read the log files it wrote instead
    from pathlib import Path
    logged = ""
    for name in ("podcast-cleaner-window.log", Path(cfg["log_file"]).name):
        p = Path(cfg["log_file"]).with_name(name)
        if p.exists():
            logged += p.read_text(encoding="utf-8", errors="replace")
    assert "pywebview is not installed" in logged
    assert "tray icon only" in logged
    assert "Open in browser" in menu_labels
    for _ in range(50):                                   # the engine went away with the tray app
        if not api.ping(f"http://127.0.0.1:{port}", 0.5):
            break
        time.sleep(0.2)
    assert not api.ping(f"http://127.0.0.1:{port}", 0.5)


def test_hang_reporter_writes_where_the_window_is_stuck(tmp_path):
    """If the window stops answering, where every thread is waiting is written - by faulthandler, whose timer
    runs outside Python, so it works even if the whole program is frozen."""
    import threading
    from podcast_cleaner import desktop
    stuck = threading.Event()

    class Win:
        def evaluate_js(self, code):
            if stuck.is_set():
                stuck.clear()
                time.sleep(1.5)            # the window's thread is blocked for a while
            return 1
    report = tmp_path / "window-hang-report.txt"
    stop = threading.Event()
    t = threading.Thread(target=desktop.watch_window, args=(Win(), report),
                         kwargs={"every": 0.1, "limit": 0.5, "stop": stop}, daemon=True)
    t.start()
    time.sleep(0.6)
    assert report.read_text() == ""                      # answering: nothing written
    stuck.set()
    time.sleep(2.5)
    stop.set()
    t.join(3)
    text = report.read_text()
    assert "Timeout" in text and "Thread" in text and text.count("answered again") == 1


def test_browser_data_kept_on_this_pc(monkeypatch, tmp_path):
    from podcast_cleaner import desktop
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    assert desktop.webview_data_dir() == tmp_path / "Local" / "PodcastAdCleaner" / "webview"
