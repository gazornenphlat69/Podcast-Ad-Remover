"""Web tools: sponsors, the watch list, and listening to cut ads (see webtools.py)."""
from __future__ import annotations

import logging
import subprocess
from pathlib import Path

from .state import peek_state
from .utils import safe_filename

log = logging.getLogger(__name__)
from .webtools_common import Problem, _q, _remap


class AdsMixin:
    # ====================================================================== sponsors
    def get_sponsors(self, query) -> dict:
        from .adlog import AdLog
        stats = AdLog(self.cfg["output_dir"]).sponsor_stats()
        rows = [{"name": v.get("name") or k, "ads": v["ads"], "not_ads": v["not_ads"], "shows": len(v["shows"]),
                 "seconds": round(v["seconds"]), "last": v["last"]} for k, v in stats.items()]
        rows.sort(key=lambda r: -(r.get("ads") or 0))
        watch, seen = [], set()
        for x in (self.cfg.get("ollama", {}).get("watch_sponsors") or []):
            n = " ".join(str(x).split())
            if n and n.lower() not in seen:
                seen.add(n.lower())
                watch.append(n)
        return {"sponsors": rows[:200], "watch": watch}

    def do_watch(self, a) -> dict:
        watch = self.get_sponsors({})["watch"]
        add = " ".join(str(a.get("add") or "").split())
        drop = {str(x).lower() for x in a.get("remove") or []}
        if add and add.lower() not in {w.lower() for w in watch}:
            watch.append(add)
        watch = [w for w in watch if w.lower() not in drop]
        self._edit(lambda ed: ed.set("ollama.watch_sponsors", watch))
        return {"ok": True, "watch": watch}

    # ====================================================================== listening
    def _episode_file(self, podcast: str, episode: str) -> Path | None:
        folder = self._folder(podcast)
        for info in peek_state(folder).episodes.values():
            if info.get("status") == "done" and info.get("file") and episode in (info.get("title"), info.get("display_title")):
                p = folder / info["file"]
                return p if p.exists() else None
        return None

    def _cuts_of(self, podcast: str, episode: str) -> list[tuple[float, float]]:
        from .adlog import AdLog
        return sorted((r["start"], r["end"]) for r in AdLog(self.cfg["output_dir"]).rows()
                      if r.get("podcast") == podcast and r.get("episode") == episode and r["status"] != "not_ad")

    def clip(self, query) -> bytes:
        """An MP3 clip: kind=ad&id= (the join where an ad was cut), or kind=held&folder&guid&start&end."""
        from . import media
        from .utils import NO_WINDOW
        kind = _q(query, "kind")
        if kind == "ad":
            from .adlog import AdLog
            r = next((x for x in AdLog(self.cfg["output_dir"]).rows() if str(x.get("id")) == _q(query, "id")), None)
            if not r:
                raise Problem("No such ad")
            src = self._episode_file(r.get("podcast", ""), r.get("episode", ""))
            if not src:
                raise Problem("That episode's file is no longer there")
            t = _remap(r["start"], self._cuts_of(r.get("podcast", ""), r.get("episode", "")))
            start, length = t - 8, 16.0
        elif kind == "held":
            from . import review
            folder, guid = _q(query, "folder"), _q(query, "guid")
            if not folder or safe_filename(folder, 80) != folder:    # only names the app itself makes
                raise Problem("No such podcast")
            s0, e0 = float(_q(query, "start", "0")), float(_q(query, "end", "0"))
            length = min(e0 - s0 + 6, 75)
            kept = review.load_bundle(self.cfg["output_dir"], folder, guid)
            info = peek_state(Path(self.cfg["output_dir"]) / folder).episodes.get(guid) or {}
            if kept:
                src, start = kept[0], s0 - 3
            else:
                name = next((p["name"] for p in self.cfg["podcasts"] if safe_filename(p["name"], 80) == folder), folder)
                src = self._episode_file(name, info.get("title", ""))
                if not src:
                    raise Problem("That episode's file is no longer there")
                start = _remap(s0, self._cuts_of(name, info.get("title", ""))) - 3
        else:
            raise Problem("kind must be ad or held")
        ffmpeg = media.resolve_tool(self.cfg["tools"]["ffmpeg"])
        p = subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-ss", f"{max(0.0, start):.2f}", "-t", f"{length:.2f}",
                            "-i", str(src), "-vn", "-c:a", "libmp3lame", "-b:a", "128k", "-f", "mp3", "-"],
                           capture_output=True, creationflags=NO_WINDOW, timeout=60)
        if p.returncode != 0 or not p.stdout:
            raise Problem("Couldn't make the clip: " + p.stderr.decode(errors="replace")[-200:])
        return p.stdout
