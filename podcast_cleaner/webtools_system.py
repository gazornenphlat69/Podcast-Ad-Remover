"""Web tools that only work from this PC: open folders, Windows startup, clean files (see webtools.py)."""
from __future__ import annotations

import logging
import os
import subprocess
import sys
from pathlib import Path


log = logging.getLogger(__name__)
from .webtools_common import Problem


class SystemMixin:
    # ====================================================================== only from this PC
    def get_system(self, query, local: bool) -> dict:
        from .autostart import startup_enabled
        return {"local": local, "windows": sys.platform == "win32", "startup": startup_enabled() if local else None,
                "config_path": str(self.worker.cfg_path) if local else "",
                "output_dir": str(self.cfg["output_dir"]) if local else ""}

    def do_open(self, a, local: bool) -> dict:
        """Open a folder or file on this PC (Explorer / the default app)."""
        if not local:
            raise Problem("Only from this PC")
        what = a.get("what")
        cfg = self.cfg
        if what == "output":
            path = Path(cfg["output_dir"])
            path.mkdir(parents=True, exist_ok=True)
        elif what == "log":
            path = Path(cfg["log_file"])
        elif what == "config":
            path = Path(self.worker.cfg_path)
        elif what == "ads_csv":                       # a fresh copy of the ad history, opened in Excel
            from .adlog import AdLog
            path = AdLog(cfg["output_dir"]).write_export()
            if path is None:
                raise Problem("Couldn't write ads-export.csv - is it open in Excel?")
        elif what == "show":
            path = self._folder(a.get("name") or "")
        elif what == "episode":
            path = Path(cfg["output_dir"]) / str(a.get("folder") or "")
            if path.parent != Path(cfg["output_dir"]):
                raise Problem("bad folder")
        else:
            raise Problem("unknown")
        if not path.exists():
            raise Problem(f"{path.name} isn't there yet")
        if sys.platform == "win32":
            os.startfile(str(path))  # noqa: S606
        else:
            subprocess.Popen(["xdg-open", str(path)])
        return {"ok": True}

    def do_startup(self, a, local: bool) -> dict:
        if not local:
            raise Problem("Only from this PC")
        from .autostart import set_startup
        set_startup(bool(a.get("on")))
        return {"ok": True}

    def do_clean_files(self, a, local: bool) -> dict:
        if not local:
            raise Problem("Only from this PC")
        paths = [p for p in (str(x).strip().strip('"') for x in a.get("paths") or []) if p]
        missing = [p for p in paths if not Path(p).is_file()]
        if missing:
            raise Problem(f"Not found: {missing[0]}")
        if not paths:
            raise Problem("Pick some audio files")
        n = self.worker.clean_files(paths)
        return {"ok": True, "added": n, "where": str(Path(paths[0]).parent / "Ad-free")}
