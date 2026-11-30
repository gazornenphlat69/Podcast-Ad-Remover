"""Shared pieces of the web tools (see webtools.py): the error type, query helper, constants and small helpers."""
from __future__ import annotations

import logging


log = logging.getLogger(__name__)


REMOVE_CHOICES = {"cross_promo": "promos for other shows", "self_promo": "the hosts' own promos",
                  "intro": "generic intros", "outro": "generic outros", "jingle": "ad jingles, dead air"}
SECRET = "********"


class Problem(Exception):
    """A plain message for the page (400)."""


def _q(query: dict, name: str, default: str = "") -> str:
    return (query.get(name) or [default])[0]



def _browse_status(folder: str, guid: str, info: dict, choice: dict) -> tuple[str, bool]:
    req = choice.get((folder, guid))
    st = info.get("status")
    if st == "done":
        return ("Downloaded" if not info.get("deleted") else "Downloaded (since deleted)"), False
    if req == "download" or st == "queued":
        return "Queued for download", False
    if st == "failed":
        return "Failed - tick to retry", True
    if st == "skipped":
        return ("Skipped by you" if info.get("skipped_by_user") else "Not downloaded"), True
    if st == "available":
        return "New - not downloaded", True
    return "Not downloaded", True


def _remap(t: float, cuts: list[tuple[float, float]]) -> float:
    return t - sum(max(0.0, min(e, t) - s) for s, e in cuts if s < t)


def _ollama_label(m: dict) -> str:
    size = m.get("size") or 0
    d = m.get("details") or {}
    bits = [x for x in (d.get("parameter_size"), f"{size / 1e9:.1f} GB" if size else "") if x]
    return f"{m['name']}  ({', '.join(bits)})" if bits else m["name"]
