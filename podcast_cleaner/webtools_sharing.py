"""Web tools: sharing learned ads and OPML, phone test, model test (see webtools.py)."""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from pathlib import Path

from .state import peek_state

log = logging.getLogger(__name__)
from .webtools_common import Problem, _q


class SharingMixin:
    # ====================================================================== sharing
    def learned_export(self) -> bytes:
        import tempfile
        from .learned import export_file
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "learned-ads.json"
            export_file(self.cfg["output_dir"], path)
            return path.read_bytes()

    def do_learned_import(self, a) -> dict:
        import tempfile
        from .learned import import_file
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "in.json"
            path.write_text(str(a.get("content") or ""), encoding="utf-8")
            try:
                new, known = import_file(self.cfg["output_dir"], path)
            except Exception as e:  # noqa: BLE001
                raise Problem(f"Couldn't read that file: {e}") from None
        return {"ok": True, "new": new, "known": known}

    def get_learned(self, query) -> dict:
        from .learned import Learned
        ads, nots = Learned(self.cfg["output_dir"]).counts()
        return {"ads": ads, "not_ads": nots}

    def opml_export(self, query, base: str) -> bytes:
        from . import opml
        from .server import slugify
        pods = sorted(self.cfg["podcasts"], key=lambda p: p["name"].lower())
        if _q(query, "which") == "adfree":
            entries = [{"name": f"{p['name']} (Ad-Free)",
                        "rss": f"{base}feed/{slugify(self._folder(p['name']).name)}.xml"} for p in pods]
            title = "Podcasts (Ad-Free)"
        else:
            entries = [{"name": p["name"], "rss": p.get("rss") or peek_state(self._folder(p["name"])).feed_url or ""}
                       for p in pods]
            entries = [e for e in entries if e["rss"]]
            title = "Podcasts"
        return opml.build(entries, title).encode("utf-8")

    def do_opml_import(self, a) -> dict:
        from . import opml
        try:
            found = opml.parse(str(a.get("content") or ""))
        except Exception as e:  # noqa: BLE001
            raise Problem(f"That isn't an OPML file: {e}") from None
        have_names = {p["name"].lower() for p in self.cfg["podcasts"]}
        have_urls = {(p.get("rss") or "").lower() for p in self.cfg["podcasts"]}
        new = [f for f in found if f["name"].lower() not in have_names and f["rss"].lower() not in have_urls]
        if new:
            def fn(ed):
                for f in new:
                    ed.add_podcast({"name": f["name"], "rss": f["rss"],
                                    **({"auto_download": False} if a.get("choose") else {})})
            self._edit(fn)
        return {"ok": True, "added": len(new), "skipped": len(found) - len(new)}

    # ====================================================================== phone notifications
    def do_phone_test(self, a) -> dict:
        from . import phone
        n = {**(self.cfg.get("phone_notifications") or {}), "ntfy_topic": str(a.get("topic") or "").strip(),
             "ntfy_server": str(a.get("server") or "").strip() or "https://ntfy.sh"}
        if not n["ntfy_topic"]:
            raise Problem("Enter a topic first")
        ok, msg = phone.send(n, "Podcast Ad Cleaner", "Test: phone notifications work.", "white_check_mark", wait=True)
        return {"ok": ok, "message": "Sent - check your phone." if ok else f"Didn't work: {msg}"}

    # ====================================================================== model test
    def get_bench(self, query) -> dict:
        from . import bench
        cfg = self.cfg
        b = dict(self._bench)
        tracker = b.pop("tracker", None)
        if tracker is not None:
            done, total, eta, status = tracker.snapshot()
            b.update(done=done, total=total, eta=eta, status=status, elapsed=time.monotonic() - tracker.started)
        if _q(query, "lists") == "1":
            eps = bench.episodes(cfg)
            cur = {"ollama": "ollama:", "lmstudio": "lmstudio:"}.get(cfg["ai"]["service"], f"cloud:{cfg['ai']['service']}")
            b["episodes"] = [{"podcast": e["podcast"], "episode": e["episode"], "duration": e["duration"],
                              "ads": e["ads"], "corrected": e["corrected"]} for e in eps]
            b["setups"] = [{"key": s.key, "name": s.name, "current": s.key.startswith(cur)} for s in bench.setups(cfg)]
        return b

    def do_bench_start(self, a) -> dict:
        from . import bench
        with self._lock:
            if self._bench.get("running"):
                raise Problem("A test is already running")
            cfg = self.cfg
            eps = bench.episodes(cfg)
            chosen_e = [eps[i] for i in a.get("episodes") or [] if 0 <= int(i) < len(eps)]
            keys = set(a.get("setups") or [])
            chosen_s = [s for s in bench.setups(cfg) if s.key in keys]
            if not chosen_e or not chosen_s:
                raise Problem("Pick at least one episode and one AI")
            tracker = bench.Progress(cfg, chosen_s, chosen_e)
            self._bench_stop = False
            self._bench = {"running": True, "tracker": tracker, "report": "", "stopped": False}

        def work():
            try:
                results = bench.run(cfg, chosen_s, chosen_e, lambda m: None, lambda: not self._bench_stop,
                                    tracker=tracker)
                text = bench.report(results, chosen_e)
                folder = Path(cfg["output_dir"]) / "Model tests"
                folder.mkdir(parents=True, exist_ok=True)
                path = folder / f"{datetime.now():%Y-%m-%d %H%M} model test.txt"
                path.write_text(text, encoding="utf-8")
                text += f"\nSaved to {path}"
            except Exception as e:  # noqa: BLE001
                log.exception("Model test failed")
                text = f"The test failed: {e}"
            self._bench.update(running=False, report=text, stopped=self._bench_stop)
        threading.Thread(target=work, daemon=True, name="model-test").start()
        return {"ok": True}

    def do_bench_stop(self, a) -> dict:
        self._bench_stop = True
        return {"ok": True}
