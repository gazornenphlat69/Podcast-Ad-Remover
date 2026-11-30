"""Ground-truth checks for ad detection: labelled episodes, a score, and a regression gate.

A case is a JSON file (tests/truth_cases/*.json, or any folder you give):
  {"name": "Show - ep 12", "duration": 1800,
   "ads": [{"start": 310, "end": 395, "kind": "host-read"}, ...],   # the real ad spans, in seconds
   "note": "a host-read ad with no code, and a company mentioned as content at 900 s"}
"kind" and "note" are for you; they are not scored.

score() compares the spans the app found with the real ones, in seconds: how much of the real ad time was found
(recall), how much of what was cut was really ad (precision), and how many seconds were cut wrongly.
"""
from __future__ import annotations

import json
from pathlib import Path


def _overlap(a: tuple[float, float], b: tuple[float, float]) -> float:
    return max(0.0, min(a[1], b[1]) - max(a[0], b[0]))


def _merge(spans: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out: list[list[float]] = []
    for s, e in sorted((float(s), float(e)) for s, e in spans if float(e) > float(s)):
        if out and s <= out[-1][1]:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [(s, e) for s, e in out]


def score(found: list[tuple[float, float]], truth: list[tuple[float, float]]) -> dict:
    """Seconds-based scores. found = what the app cut; truth = the real ad spans."""
    found, truth = _merge(found), _merge(truth)
    real = sum(e - s for s, e in truth)
    cut = sum(e - s for s, e in found)
    hit = sum(_overlap(f, t) for f in found for t in truth)
    return {
        "real_seconds": round(real, 1),
        "cut_seconds": round(cut, 1),
        "found_seconds": round(hit, 1),
        "missed_seconds": round(max(0.0, real - hit), 1),
        "wrong_seconds": round(max(0.0, cut - hit), 1),
        "recall": round(hit / real, 3) if real else 1.0,
        "precision": round(hit / cut, 3) if cut else 1.0,
    }


def load_cases(folder: Path) -> list[dict]:
    cases = []
    for p in sorted(Path(folder).glob("*.json")):
        data = json.loads(p.read_text(encoding="utf-8"))
        cases.append({"name": data.get("name") or p.stem, "duration": float(data["duration"]),
                      "ads": [(float(a["start"]), float(a["end"])) for a in data.get("ads", [])],
                      "file": p.name})
    return cases


def summarize(results: dict[str, dict]) -> dict:
    """Totals across all cases: the numbers the regression gate compares."""
    keys = ("real_seconds", "cut_seconds", "found_seconds", "missed_seconds", "wrong_seconds")
    tot = {k: round(sum(r[k] for r in results.values()), 1) for k in keys}
    tot["recall"] = round(tot["found_seconds"] / tot["real_seconds"], 3) if tot["real_seconds"] else 1.0
    tot["precision"] = round(tot["found_seconds"] / tot["cut_seconds"], 3) if tot["cut_seconds"] else 1.0
    return tot


def regressed(new: dict, baseline: dict, tolerance: float = 0.02) -> list[str]:
    """Names of the scores that got worse than the baseline by more than tolerance (2 points by default)."""
    return [k for k in ("recall", "precision") if new.get(k, 0) < baseline.get(k, 0) - tolerance]
