"""Everything the web pages can do besides status and the engine's own actions (see api.py).

The web tools are split by area into webtools_*.py; this module holds the routing and the Tools class.

GET  /api/<name>?...       -> Tools.get_<name>(query)
POST /api/do/<name>  JSON  -> Tools.do_<name>(args)
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path

from .configedit import ConfigEditor
from .utils import safe_filename
from .webtools_common import Problem  # noqa: F401 - api.py and the tests use webtools.Problem
from .webtools_podcasts import PodcastMixin
from .webtools_ai import AIMixin
from .webtools_ads import AdsMixin
from .webtools_sharing import SharingMixin
from .webtools_system import SystemMixin

log = logging.getLogger(__name__)


class Tools(PodcastMixin, AIMixin, AdsMixin, SharingMixin, SystemMixin):
    def __init__(self, engine):
        self.engine = engine
        self._browse_cache: dict[str, tuple[float, object]] = {}
        self._machine_status: dict[str, str] = {}
        self._bench: dict = {"running": False}
        self._bench_stop = False
        self._lock = threading.Lock()

    # ---------- helpers ----------
    @property
    def worker(self):
        return self.engine.worker

    @property
    def cfg(self) -> dict:
        cfg = self.worker.cfg
        if not cfg:
            raise Problem("config.yaml has a problem - see the Log")
        return cfg

    def _folder(self, name: str) -> Path:
        return Path(self.cfg["output_dir"]) / safe_filename(name, 80)

    def _edit(self, fn) -> None:
        """Change config.yaml (checked before it's replaced), then the engine re-reads it."""
        from .config import ConfigError
        ed = ConfigEditor(self.worker.cfg_path)
        fn(ed)
        try:
            ed.save()
        except ConfigError as e:
            raise Problem(str(e).replace("config.check.yaml", "config.yaml")) from None
        err = self.worker.reload_config()
        if err:
            raise Problem(err)

    def _podcast(self, name: str) -> dict:
        p = next((x for x in self.cfg["podcasts"] if x["name"] == name), None)
        if not p:
            raise Problem(f"No podcast named {name}")
        return p


LOCAL_ONLY = {"open", "startup", "clean_files"}


def handle(tools: Tools, handler, method: str, parts: list[str], query: dict, args: dict, local: bool, reply):
    """Returns True when it answered."""
    try:
        if method == "GET":
            what = parts[1] if len(parts) > 1 else ""
            if what == "clip":
                handler._send(200, tools.clip(query), "audio/mpeg", False)
                return True
            if what == "learned-export":
                return _download(handler, tools.learned_export(), "learned-ads.json", "application/json")
            if what == "opml":
                fs = tools.engine.feed_server
                base = fs.base_url() if fs else ""
                return _download(handler, tools.opml_export(query, base), "podcasts.opml", "text/x-opml")
            if what == "ads-csv":
                from .adlog import AdLog
                return _download(handler, AdLog(tools.cfg["output_dir"]).export_csv(), "ads.csv", "text/csv")
            if what == "system":
                return reply(tools.get_system(query, local))
            fn = getattr(tools, f"get_{what.replace('-', '_')}", None)
            if fn is None:
                return False
            return reply(fn(query))
        if method == "POST" and len(parts) == 3 and parts[1] == "do":
            name = parts[2]
            fn = getattr(tools, f"do_{name}", None)
            if fn is None:
                return reply({"error": f"unknown {name}"}, 404)
            return reply(fn(args, local) if name in LOCAL_ONLY else fn(args))
    except Problem as e:
        return reply({"ok": False, "error": str(e)}, 400)
    return False


def _download(handler, data: bytes, name: str, ctype: str) -> bool:
    handler.send_response(200)
    handler.send_header("Content-Type", ctype)
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Content-Disposition", f'attachment; filename="{name}"')
    handler.end_headers()
    handler.wfile.write(data)
    return True
