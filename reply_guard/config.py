"""Thresholds. Every number the guard uses lives here and can be overridden by a JSON or TOML file."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

DEFAULTS: dict = {
    "content": {
        "allow_links": False,          # true = any link is fine on this lane
        "link_allowlist": [],          # URL prefixes allowed even when allow_links is false
        "ban_hashtags": True,
        "max_mentions": 1,             # @-mentions in the body, beyond whatever the platform adds for the parent
        "similarity_max": 0.6,         # difflib ratio vs any of the last similarity_window replies
        "similarity_window": 50,
        "opening_words": 3,            # first N words may not repeat ...
        "opening_window": 20,          # ... any of the last M replies
        "length_band": 25,             # chars: a run of replies whose lengths all sit inside one band ...
        "length_run": 6,               # ... this many prior + the new one = refused
    },
    "pace": {
        "min_gap_s": 240,              # between ANY two replies, all lanes
        "jitter_s": 120,               # 0..jitter added to each gap, drawn when a reply is recorded
        "hourly_cap": 12,              # replies in any rolling 60 minutes
        "min_hourly_cap": 2,           # back-off never cuts the cap below this
        "per_target_daily_cap": 2,     # replies to one target (author/thread owner) in any rolling 24 h
    },
    "backoff": {
        "window_h": 24,                # hidden rate is measured over replies SENT in this window
        "min_decisive": 6,             # visible+hidden observations needed before the overall rate counts
        "lane_min_decisive": 4,        # same, per lane
        "tiers": [[20, 2.0], [35, 3.0]],   # hidden% >= first -> gaps x second, hourly cap / second
    },
    "lanes": {
        "default": {},
        "mentions": {"per_target_daily_cap": 4},
        "outreach": {"per_target_daily_cap": 1, "similarity_max": 0.5},
    },
}

CONTENT_KEYS = set(DEFAULTS["content"])
PACE_KEYS = set(DEFAULTS["pace"])


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load(path: str | os.PathLike | None = None) -> dict:
    """Defaults merged with a config file. Lookup: explicit path, $REPLY_GUARD_CONFIG, ./reply_guard.json|toml."""
    candidates = [path] if path else [os.environ.get("REPLY_GUARD_CONFIG"), "reply_guard.json", "reply_guard.toml"]
    for c in candidates:
        if not c:
            continue
        p = Path(c)
        if not p.exists():
            if path:
                raise FileNotFoundError(f"config not found: {p}")
            continue
        if p.suffix == ".toml":
            try:
                import tomllib
            except ImportError as exc:  # Python 3.10
                raise SystemExit("TOML config needs Python 3.11+; use JSON on 3.10") from exc
            data = tomllib.loads(p.read_text(encoding="utf-8"))
        else:
            data = json.loads(p.read_text(encoding="utf-8"))
        return _merge(DEFAULTS, data)
    return copy.deepcopy(DEFAULTS)


def for_lane(cfg: dict, lane: str) -> tuple[dict, dict]:
    """(content rules, pace rules) for one lane: globals with the lane's overrides on top."""
    over = cfg.get("lanes", {}).get(lane, {}) or {}
    content = {**cfg["content"], **{k: v for k, v in over.items() if k in CONTENT_KEYS}}
    pace = {**cfg["pace"], **{k: v for k, v in over.items() if k in PACE_KEYS}}
    return content, pace


def state_dir(explicit: str | None = None) -> Path:
    if explicit:
        return Path(explicit)
    if os.environ.get("REPLY_GUARD_STATE"):
        return Path(os.environ["REPLY_GUARD_STATE"])
    if os.environ.get("XDG_STATE_HOME"):
        return Path(os.environ["XDG_STATE_HOME"]) / "reply-guard"
    return Path("state")
