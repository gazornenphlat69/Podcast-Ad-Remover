"""Web tools: the AI service, the computers that find ads, and the computers that transcribe (see webtools.py)."""
from __future__ import annotations

import logging
import os
import threading

from .configedit import ConfigEditor

log = logging.getLogger(__name__)
from .webtools_common import Problem, SECRET, _q, _ollama_label


class AIMixin:
    # ====================================================================== AI service and computers
    def get_ai(self, query) -> dict:
        from . import cloud
        cfg = self.cfg
        ai = cfg.get("ai") or {}
        svcs = {"ollama": "Ollama (free, private)", "lmstudio": "LM Studio (GPU, free, private)",
                **{k: v["label"] for k, v in cloud.SERVICES.items()}}
        clouds = {}
        for k, info in cloud.SERVICES.items():
            own = ai.get(k) or {}
            env = [e for e in info["env"] if os.environ.get(e)]
            clouds[k] = {"has_key": bool(own.get("api_key")), "env": env[0] if env else "",
                         "model": own.get("model") or info["model"], "base_url": own.get("base_url") or "",
                         "keys": info.get("keys") or ""}
        lc = cfg.get("lmstudio") or {}
        return {"service": ai.get("service", "ollama"), "services": svcs,
                "think": bool(cfg["ollama"].get("think", False) or lc.get("think", False)), "fallback": ai.get("fallback_to_ollama", True),
                "parallel": ai.get("parallel", 4), "cloud": clouds,
                "ollama": {"url": cfg["ollama"].get("url"), "model": cfg["ollama"].get("model"),
                           "this_pc": cfg["ollama"].get("this_pc", "when_idle")},
                "lmstudio": {"url": lc.get("url"), "model": lc.get("model"), "has_token": bool(lc.get("api_token")),
                             "this_pc": lc.get("this_pc", "always"), "load": lc.get("load") or {}}}

    def _ai_from(self, a) -> tuple[str, dict]:
        """The service settings from the form; a key left as ******** means the saved one."""
        from . import cloud
        svc = a.get("service") or "ollama"
        ai = dict(self.cfg.get("ai") or {})
        if svc in cloud.SERVICES:
            own = dict(ai.get(svc) or {})
            key = a.get("api_key")
            if key and key != SECRET:
                own["api_key"] = key.strip()
            for k in ("model", "base_url"):
                if a.get(k) is not None:
                    own[k] = str(a[k]).strip()
            ai[svc] = own
        return svc, cloud.settings({**ai, "service": svc}, svc) if svc in cloud.SERVICES else {}

    def _lms_from(self, a) -> dict:
        lc = dict(self.cfg.get("lmstudio") or {})
        if a.get("url"):
            lc["url"] = str(a["url"]).strip()
        if a.get("api_token") and a["api_token"] != SECRET:
            lc["api_token"] = str(a["api_token"]).strip()
        if a.get("model") is not None:
            lc["model"] = str(a["model"]).strip()
        lc["load"] = {**(lc.get("load") or {}), **(a.get("load") or {})}
        return lc

    def do_ai_models(self, a) -> dict:
        svc = a.get("service") or "ollama"
        if svc == "ollama":
            import requests
            url = (a.get("url") or self.cfg["ollama"].get("url") or "http://localhost:11434").rstrip("/")
            try:
                r = requests.get(f"{url}/api/tags", timeout=6)
                r.raise_for_status()
            except Exception as e:  # noqa: BLE001
                raise Problem(f"Couldn't reach Ollama at {url}: {e.__class__.__name__}") from None
            models = [m for m in r.json().get("models", []) if "embed" not in m.get("name", "")]
            return {"models": [{"id": m["name"], "label": _ollama_label(m)} for m in models]}
        if svc == "lmstudio":
            from . import lmstudio
            lc = self._lms_from(a)
            try:
                models = lmstudio.list_models(lmstudio.norm_url(lc.get("url") or lmstudio.DEFAULT_URL), lc)
            except Exception as e:  # noqa: BLE001
                raise Problem(str(e)[:200]) from None
            out = []
            for m in sorted(models, key=lambda m: (not m["loaded"], m["key"].lower())):
                extra = ", ".join(x for x in ("loaded" if m["loaded"] else "",
                                              f"{m['size_gb']} GB" if m.get("size_gb") else "", m.get("quant") or "") if x)
                out.append({"id": m["key"], "label": f"{m['key']}  ({extra})" if extra else m["key"]})
            return {"models": out}
        from . import cloud
        _, s = self._ai_from(a)
        try:
            return {"models": [{"id": m, "label": m} for m in cloud.list_models(s)]}
        except cloud.CloudError as e:
            raise Problem(f"Couldn't list models: {e}") from None

    def do_ai_test(self, a) -> dict:
        from . import cloud
        svc = a.get("service") or "ollama"
        if svc == "lmstudio":
            import requests
            from . import lmstudio
            lc = self._lms_from(a)
            url = lmstudio.norm_url(lc.get("url") or lmstudio.DEFAULT_URL)
            try:
                model, par, note, budget = lmstudio.prepare(url, lc)
                data, _, _ = lmstudio.ask(url, model, lc, "Answer with JSON only.",
                                          "Transcript:\n[0] Welcome back to the show.", 120)
                ok = isinstance(data, dict) and "ads" in data
                msg = (f"Works: {model}, {par} at once, {budget:,} tokens each" + (f" - {note}" if note else "")) \
                    if ok else "Answered, but not in the expected format - try another model"
            except (requests.RequestException, Exception) as e:  # noqa: BLE001
                ok, msg = False, str(e)[:300]
            return {"ok": ok, "message": msg}
        if svc not in cloud.SERVICES:
            self.do_machines_test({})
            return {"ok": True, "message": "Checking the computers below..."}
        _, s = self._ai_from(a)
        ok, msg = cloud.check(s)
        if ok:
            try:
                data, _, _ = cloud.ask(s, "Answer with JSON only.", 'Reply with exactly {"ads": [], "chapters": []}')
                ok = isinstance(data, dict)
                msg = "Works" if ok else "Answered, but not with JSON - try another model"
            except cloud.CloudError as e:
                ok, msg = False, str(e)
        return {"ok": ok, "message": msg}

    def do_ai_save(self, a) -> dict:
        from . import cloud
        svc = a.get("service") or "ollama"
        try:
            par = max(1, min(16, int(a.get("parallel") or 4)))
        except ValueError:
            raise Problem("Sections at once must be a number") from None

        def fn(ed):
            ed.set("ai.service", svc)
            if "think" in a:                       # one switch for both local services
                ed.set("ollama.think", bool(a["think"]))
                ed.set("lmstudio.think", bool(a["think"]))
            if (a.get("ollama") or {}).get("url"):
                ed.set("ollama.url", a["ollama"]["url"].strip())
            if (a.get("ollama") or {}).get("model"):
                ed.set("ollama.model", a["ollama"]["model"].strip())
            if svc == "lmstudio":
                lc = self._lms_from(a.get("lmstudio") or {})
                ed.set("lmstudio.url", lc.get("url") or "http://localhost:1234")
                ed.set("lmstudio.api_token", lc.get("api_token") or "")
                ed.set("lmstudio.model", lc.get("model") or "")
                for k, v in (lc.get("load") or {}).items():
                    ed.set(f"lmstudio.load.{k}", v)
                ed.set("lmstudio.load.parallel", par)
            if svc in cloud.SERVICES:
                key = a.get("api_key")
                if key is not None and key != SECRET:
                    ed.set(f"ai.{svc}.api_key", key.strip())
                ed.set(f"ai.{svc}.model", str(a.get("model") or "").strip())
                if svc == "compatible":
                    ed.set("ai.compatible.base_url", str(a.get("base_url") or "").strip())
                ed.set("ai.fallback_to_ollama", bool(a.get("fallback", True)))
                ed.set("ai.parallel", par)
        self._edit(fn)
        return {"ok": True}

    def _pc_kind(self) -> str:
        return "lmstudio" if (self.cfg.get("ai") or {}).get("service") == "lmstudio" else "ollama"

    def _servers(self, section: str) -> list:
        return list(ConfigEditor(self.worker.cfg_path).get(f"{section}.servers", []) or [])

    def get_machines(self, query) -> dict:
        from . import lmstudio
        from .pool import _host, _norm_url
        kind = _q(query, "kind") or self._pc_kind()
        norm = lmstudio.norm_url if kind == "lmstudio" else _norm_url
        sec = self.cfg.get(kind) or {}
        this_url = sec.get("url") or (lmstudio.DEFAULT_URL if kind == "lmstudio" else "http://localhost:11434")
        live = {m["url"]: m for m in self.worker.activity.snapshot().get("machines") or []
                if m.get("kind", "ollama") == kind}
        paused = self.worker.paused_computers()
        rows = [{"name": "This PC", "url": norm(this_url), "this": True}]
        for e in self._servers(kind):
            url = e if isinstance(e, str) else str((e or {}).get("url", ""))
            if url:
                name = _host(url) if isinstance(e, str) else str(e.get("name") or _host(url))
                rows.append({"name": name + (" (off)" if isinstance(e, dict) and e.get("enabled", True) is False else ""),
                             "url": norm(url), "this": False})
        for r in rows:
            m = live.get(r["url"])
            r["state"] = (m["state"] + (f" - {m['problem']}" if m.get("problem") and m["state"] != "busy" else "")) \
                if m else self._machine_status.get(r["url"], "")
            r["paused"] = r["url"] in paused
            r["done"] = m["done"] if m else None
            r["failed"] = m.get("failed") if m else None
            r["avg"] = m.get("avg") if m else None
        return {"kind": kind, "name": "LM Studio" if kind == "lmstudio" else "Ollama",
                "this_pc": sec.get("this_pc", "always" if kind == "lmstudio" else "when_idle"),
                "port": 1234 if kind == "lmstudio" else 11434, "machines": rows}

    def do_machine_add(self, a) -> dict:
        from . import lmstudio
        from .pool import _host, _norm_url
        kind = self._pc_kind()
        norm = lmstudio.norm_url if kind == "lmstudio" else _norm_url
        addr = str(a.get("address") or "").strip()
        if not addr:
            raise Problem("Enter the PC's address")
        url = norm(addr)
        have = [norm(e if isinstance(e, str) else e.get("url", "")) for e in self._servers(kind)]
        if url in have:
            raise Problem(f"{url} is already in the list")
        entry = {"url": url, "name": str(a.get("name") or "").strip() or _host(url)}
        servers = self._servers(kind) + [entry]
        self._edit(lambda ed: ed.set(f"{kind}.servers", servers))
        self.do_machines_test({})
        return {"ok": True}

    def do_machine_remove(self, a) -> dict:
        from . import lmstudio
        from .pool import _norm_url
        kind = self._pc_kind()
        norm = lmstudio.norm_url if kind == "lmstudio" else _norm_url
        keep = [e for e in self._servers(kind) if norm(e if isinstance(e, str) else e.get("url", "")) != a.get("url")]
        self._edit(lambda ed: ed.set(f"{kind}.servers", keep))
        return {"ok": True}

    def do_this_pc(self, a) -> dict:
        value = a.get("value")
        if value not in ("always", "when_idle", "never"):
            raise Problem("always, when_idle or never")
        kind = self._pc_kind()
        self._edit(lambda ed: ed.set(f"{kind}.this_pc", value))
        return {"ok": True}

    def do_machines_test(self, a) -> dict:
        kind = self._pc_kind()
        rows = self.get_machines({"kind": [kind]})["machines"]
        for r in rows:
            self._machine_status[r["url"]] = "checking..."
        cfg = self.cfg

        def work():
            if kind == "lmstudio":
                from . import lmstudio
                lc = dict(cfg.get("lmstudio") or {})
                want = str(lc.get("model") or "")

                def check(url):
                    try:
                        models = lmstudio.list_models(url, lc)
                    except Exception as e:  # noqa: BLE001
                        return str(e)[:160]
                    loaded = [m["key"] for m in models if m["loaded"]]
                    if want and want in loaded:
                        return f"ready - {want} loaded"
                    if want and any(m["key"] == want for m in models):
                        return f"ready - {want} will be loaded when needed"
                    if want:
                        return f"reachable, but {want} isn't downloaded there"
                    return f"ready - {loaded[0]} loaded" if loaded else "reachable, no model loaded"
                ts = [threading.Thread(target=lambda u=r["url"]: self._machine_status.__setitem__(u, check(u)),
                                       daemon=True) for r in rows]
                for t in ts:
                    t.start()
                for t in ts:
                    t.join(20)
                return
            from .pool import OllamaPool
            pool = OllamaPool({**cfg["ollama"], "servers": self._servers("ollama")})
            pool.check()
            for m in pool.machines:
                self._machine_status[m.url] = "ready" if m.online else (m.problem or "not reachable")
        threading.Thread(target=work, daemon=True, name="machines-test").start()
        return {"ok": True}

    # ====================================================================== computers that transcribe
    def _tservers(self) -> list:
        return list(ConfigEditor(self.worker.cfg_path).get("transcription.servers", []) or [])

    def get_transcribers(self, query) -> dict:
        from . import whisperpool as wp
        cfg = self.cfg
        live = {m["url"]: m for m in self.worker.activity.snapshot().get("transcribers") or []}
        paused = self.worker.paused_computers()
        rows = [{"name": "This PC", "url": wp.LOCAL, "kind": "local", "this": True, "model": ""}]
        for e in self._tservers():
            e = {"url": e} if isinstance(e, str) else dict(e or {})
            if not e.get("url"):
                continue
            kind = "whispercpp" if str(e.get("kind", "")).lower().replace(".", "").startswith("whisper") else "speaches"
            url = wp.norm_url(e["url"], kind)
            rows.append({"name": str(e.get("name") or wp.host(url)) + (" (off)" if e.get("enabled", True) is False else ""),
                         "url": url, "kind": kind, "this": False, "model": str(e.get("model") or "")})
        for r in rows:
            m = live.get(r["url"])
            r["paused"] = r["url"] in paused
            r["state"] = m["state"] if m else self._machine_status.get("w:" + r["url"], "")
            r["done"] = m["done"] if m else None
            r["failed"] = m["failed"] if m else None
            r["speed"] = m["speed"] if m else None
            if r["kind"] == "speaches":
                r["model_used"] = wp.speaches_model(wp.Transcriber(url=r["url"], name="", kind="speaches",
                                                                   model=r["model"]), cfg["whisper"])
        tc = cfg.get("transcription") or {}
        return {"this_pc": tc.get("this_pc", "always"), "machines": rows,
                "kinds": {k: v["label"] for k, v in wp.KINDS.items()}}

    def _token_for(self, url: str) -> str:
        """The access token saved for one transcription server (never sent to the web pages)."""
        from . import whisperpool as wp
        for e in self._tservers():
            if isinstance(e, dict) and wp.norm_url(e.get("url", ""), "whispercpp" if str(e.get("kind", "")).startswith("whisper") else "speaches") == url:
                return str(e.get("token") or "")
        return ""

    def do_transcriber_add(self, a) -> dict:
        from . import whisperpool as wp
        kind = "whispercpp" if a.get("kind") == "whispercpp" else "speaches"
        addr = str(a.get("address") or "").strip()
        if not addr:
            raise Problem("Enter the PC's address")
        url = wp.norm_url(addr, kind)
        have = [wp.norm_url(e if isinstance(e, str) else e.get("url", ""),
                            "whispercpp" if not isinstance(e, str) and str(e.get("kind", "")).startswith("whisper") else "speaches")
                for e in self._tservers()]
        if url in have:
            raise Problem(f"{url} is already in the list")
        entry = {"url": url, "name": str(a.get("name") or "").strip() or wp.host(url), "kind": kind}
        if kind == "speaches" and str(a.get("model") or "").strip():
            entry["model"] = str(a["model"]).strip()
        servers = self._tservers() + [entry]
        self._edit(lambda ed: ed.set("transcription.servers", servers))
        self.do_transcribers_test({})
        return {"ok": True}

    def do_transcriber_remove(self, a) -> dict:
        from . import whisperpool as wp

        def url_of(e):
            if isinstance(e, str):
                return wp.norm_url(e, "speaches")
            return wp.norm_url(e.get("url", ""), "whispercpp" if str(e.get("kind", "")).startswith("whisper") else "speaches")
        keep = [e for e in self._tservers() if url_of(e) != a.get("url")]
        self._edit(lambda ed: ed.set("transcription.servers", keep))
        return {"ok": True}

    def do_transcriber_this_pc(self, a) -> dict:
        if a.get("value") not in ("always", "when_others_busy", "never"):
            raise Problem("always, when_others_busy or never")
        self._edit(lambda ed: ed.set("transcription.this_pc", a["value"]))
        return {"ok": True}

    def do_transcribers_test(self, a) -> dict:
        from . import whisperpool as wp
        rows = [r for r in self.get_transcribers({})["machines"] if not r["this"]]
        wcfg = self.cfg["whisper"]
        for r in rows:
            self._machine_status["w:" + r["url"]] = "checking..."

        def one(r):
            self._machine_status["w:" + r["url"]] = wp.check(r["url"], r["kind"], wcfg, r["model"],
                                                             token=self._token_for(r["url"]))
        for r in rows:
            threading.Thread(target=one, args=(r,), daemon=True).start()
        return {"ok": True}
