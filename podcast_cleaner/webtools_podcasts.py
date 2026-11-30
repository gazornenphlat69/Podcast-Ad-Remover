"""Web tools: podcasts, choosing and browsing episodes (see webtools.py)."""
from __future__ import annotations

import logging
import time
from pathlib import Path

from .configedit import ConfigEditor
from .state import DownloadRequests, peek_state

log = logging.getLogger(__name__)
from .webtools_common import Problem, REMOVE_CHOICES, _q, _browse_status


class PodcastMixin:
    # ====================================================================== podcasts
    def get_podcast(self, query) -> dict:
        """One show as written in config.yaml (blank = use the default), for the edit form."""
        name = _q(query, "name")
        raw = dict(ConfigEditor(self.worker.cfg_path).find(name) or {}) if name else {}
        d = self.cfg.get("podcast_defaults", {})
        own = dict(raw.get("remove") or {})
        glob = dict(self.cfg["ad_removal"].get("remove") or {})
        return {"name": raw.get("name", ""), "rss": raw.get("rss", "") or "",
                "auto_download": raw.get("auto_download", d.get("auto_download", True)),
                "enabled": raw.get("enabled", True), "smart_schedule": raw.get("smart_schedule", True),
                "priority": str(raw.get("priority", "medium")).lower(),
                "initial_episodes": raw.get("initial_episodes", ""), "keep_episodes": raw.get("keep_episodes", ""),
                "keep_days": raw.get("keep_days", ""), "sponsors": ", ".join(raw.get("sponsors") or []),
                "remove": {k: bool(own.get(k, glob.get(k, False))) for k in REMOVE_CHOICES},
                "remove_labels": REMOVE_CHOICES, "default_initial": d.get("initial_episodes", 1),
                "search": raw.get("search") or ""}

    def get_search(self, query) -> list[dict]:
        from .feeds import itunes_search, make_session
        term = _q(query, "term").strip()
        if not term:
            return []
        return [{"name": r["name"], "author": r.get("author", ""), "feed_url": r["feed_url"],
                 "image": r.get("artwork") or r.get("image") or ""} for r in itunes_search(term, make_session(), limit=15)]

    def do_podcast_save(self, a) -> dict:
        orig = a.get("orig_name") or None
        name = " ".join(str(a.get("name") or "").split())
        rss = str(a.get("rss") or "").strip()
        search = None if rss else (a.get("search") or None)
        if not name:
            raise Problem("Enter a name.")
        if not rss and not search:
            raise Problem("Enter the RSS feed address (or search and pick a show).")
        if rss and not rss.lower().startswith(("http://", "https://")):
            raise Problem("The RSS feed should start with http:// or https://")

        def num(key, label):
            v = str(a.get(key) if a.get(key) is not None else "").strip()
            if not v:
                return None
            try:
                return int(v)
            except ValueError:
                raise Problem(f"{label} must be a whole number") from None
        glob = dict(self.cfg["ad_removal"].get("remove") or {})
        remove = {k: bool(v) for k, v in (a.get("remove") or {}).items()
                  if k in REMOVE_CHOICES and bool(v) != bool(glob.get(k, False))}
        prio = str(a.get("priority") or "medium").lower()
        fields = {"name": name, "rss": rss or None,
                  "auto_download": None if a.get("auto_download", True) else False,
                  "enabled": None if a.get("enabled", True) else False,
                  "smart_schedule": None if a.get("smart_schedule", True) else False,
                  "priority": None if prio == "medium" else prio,
                  "initial_episodes": num("initial_episodes", "First check"),
                  "keep_episodes": num("keep_episodes", "Keep at most") or None,
                  "keep_days": num("keep_days", "Delete after") or None,
                  "sponsors": [s.strip() for s in str(a.get("sponsors") or "").split(",") if s.strip()] or None,
                  "remove": remove or None}
        if rss:
            fields["search"] = None
        old_folder = self._folder(orig) if orig else None

        def fn(ed):
            try:
                if orig:
                    ed.update_podcast(orig, fields)
                else:
                    ed.add_podcast({k: v for k, v in fields.items() if v is not None})
            except ValueError as e:
                raise Problem(str(e)) from None
        self._edit(fn)
        note = ""
        if old_folder is not None and old_folder.is_dir():       # renamed: its folder (and history) moves along
            new_folder = self._folder(name)
            if new_folder != old_folder and not new_folder.exists():
                try:
                    old_folder.rename(new_folder)
                except OSError as e:
                    note = f"Saved, but the folder couldn't be renamed: {e}"
        return {"ok": True, "note": note}

    def do_podcast_remove(self, a) -> dict:
        name = a.get("name") or ""
        self._edit(lambda ed: ed.remove_podcast(name))
        return {"ok": True}

    def do_podcast_toggle(self, a) -> dict:
        """field: enabled or auto_download - flips it."""
        name, field = a.get("name") or "", a.get("field")
        if field not in ("enabled", "auto_download"):
            raise Problem("unknown field")
        cur = self._podcast(name).get(field, True)
        self._edit(lambda ed: ed.update_podcast(name, {field: None if not cur else False}))
        return {"ok": True, "value": not cur}

    # ====================================================================== choose / browse
    def get_choose(self, query) -> list[dict]:
        cfg = self.cfg
        choice = {(r["folder"], r["guid"]): r.get("action", "download")
                  for r in DownloadRequests(cfg["output_dir"]).all()}
        out = []
        for p in cfg["podcasts"]:
            if not p.get("enabled", True) or p.get("auto_download", True):
                continue
            folder = self._folder(p["name"])
            eps = peek_state(folder).choosable(limit=50) if folder.is_dir() else []
            rows = []
            for g, e in eps:
                if choice.get((folder.name, g)) == "skip":
                    continue
                wanted = choice.get((folder.name, g)) == "download" or e.get("status") == "queued"
                rows.append({"guid": g, "title": e.get("title", ""), "published": (e.get("published") or "")[:10],
                             "status": "queued" if wanted else e.get("status"),
                             "error": (e.get("error") or "")[:100] if e.get("status") == "failed" else ""})
            if any(r["status"] != "queued" for r in rows):       # only shows with something left to pick
                out.append({"name": p["name"], "folder": folder.name, "episodes": rows})
        return out

    def get_browse(self, query) -> dict:
        from .feeds import fetch_feed, itunes_search, make_session
        name = _q(query, "show")
        p = self._podcast(name)
        hit = self._browse_cache.get(name)
        if not hit or _q(query, "refresh") == "1" or time.time() - hit[0] > 600:
            url = p.get("rss") or peek_state(self._folder(name)).feed_url
            sess = make_session()
            if not url and p.get("search"):
                res = itunes_search(p["search"], sess, limit=1)
                url = res[0]["feed_url"] if res else None
            if not url:
                raise Problem("No RSS feed address for this podcast")
            try:
                feed = fetch_feed(url, sess)
            except Exception as e:  # noqa: BLE001
                raise Problem(f"Couldn't load the feed: {str(e)[:200]}") from None
            hit = self._browse_cache[name] = (time.time(), feed)
        feed = hit[1]
        folder = self._folder(name)
        state = peek_state(folder)
        choice = {(r["folder"], r["guid"]): r.get("action", "download")
                  for r in DownloadRequests(self.cfg["output_dir"]).all()}
        rows = []
        for ep in feed.episodes:
            info = state.episodes.get(ep.guid) or {}
            status, can = _browse_status(folder.name, ep.guid, info, choice)
            rows.append({"guid": ep.guid, "title": ep.title, "can": can, "status": status,
                         "published": ep.published.astimezone().strftime("%Y-%m-%d") if ep.published else "",
                         "duration": ep.duration or 0})
        return {"name": name, "folder": folder.name, "episodes": rows, "loaded": hit[0]}

    def do_get_episodes(self, a) -> dict:
        """Download these episodes of a show (Browse Feeds / Choose Episodes)."""
        folder = self._folder(a.get("show") or "") if a.get("show") else Path(self.cfg["output_dir"]) / a["folder"]
        folder.mkdir(parents=True, exist_ok=True)
        action = "skip" if a.get("skip") else "download"
        for it in a.get("episodes") or []:
            (self.worker.skip_episode if action == "skip" else self.worker.request_episode)(
                folder.name, it["guid"], it.get("title", ""))
        return {"ok": True, "count": len(a.get("episodes") or [])}
