"""The guard: pre-post check, sent log, visibility observations, hidden rate and automatic back-off.

State (all append-only JSONL plus one small JSON, in the state dir):
    sent.jsonl          one row per reply actually sent (record)
    observations.jsonl  one row per third-party visibility check (observe); the newest per reply wins
    refusals.jsonl      every check that did not PASS, with its reasons
    pace.json           next_ok_at: the earliest moment the next reply may go out (gap + jitter, drawn at record)
"""
from __future__ import annotations

import json
import random
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from . import config as cfgmod
from . import rules

VERDICTS = ("visible", "hidden", "gone", "unknown")
PASS, REFUSE, WAIT = 0, 2, 3      # exit codes: content refusal is permanent, pace means retry after `wait` seconds


@dataclass
class Decision:
    lane: str
    refuse: list[str] = field(default_factory=list)
    wait: float = 0.0
    wait_why: str = ""

    @property
    def code(self) -> int:
        return REFUSE if self.refuse else WAIT if self.wait > 0 else PASS

    @property
    def ok(self) -> bool:
        return self.code == PASS

    def as_dict(self) -> dict:
        return {"lane": self.lane, "refuse": self.refuse, "wait": round(self.wait, 1), "wait_why": self.wait_why}


class Guard:
    def __init__(self, cfg: dict | None = None, state: str | Path | None = None,
                 clock=time.time, rng: random.Random | None = None):
        self.cfg = cfg if cfg is not None else cfgmod.load()
        self.dir = Path(state) if state else cfgmod.state_dir()
        self.clock = clock
        self.rng = rng or random.Random()

    # ---------- storage ----------
    def _path(self, name: str) -> Path:
        return self.dir / name

    def _read(self, name: str) -> list[dict]:
        p = self._path(name)
        if not p.exists():
            return []
        out = []
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue            # a torn last line from a crash must not brick the guard
        return out

    def _append(self, name: str, row: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        with self._path(name).open("a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")

    def _pace_state(self) -> dict:
        try:
            return json.loads(self._path("pace.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"next_ok_at": 0}

    def sent(self) -> list[dict]:
        return self._read("sent.jsonl")

    def recent_texts(self, n: int | None = None) -> list[str]:
        texts = [r.get("text", "") for r in self.sent()]
        return texts[-n:] if n else texts

    # ---------- hidden rate ----------
    def hidden_rate(self, now: float | None = None) -> dict:
        """Newest observation per reply sent inside the window, tallied overall and per lane."""
        now = self.clock() if now is None else now
        cut = now - self.cfg["backoff"]["window_h"] * 3600
        sent = {r["id"]: r for r in self.sent() if r.get("ts", 0) >= cut}
        latest: dict[str, dict] = {}
        for o in self._read("observations.jsonl"):
            if o.get("reply_id") in sent:
                latest[o["reply_id"]] = o
        rows = [(sent[rid].get("lane", "default"), o["verdict"]) for rid, o in latest.items()]

        def tally(vs: list[str]) -> dict:
            t = {v: vs.count(v) for v in VERDICTS}
            t["decisive"] = t["visible"] + t["hidden"]
            t["hidden_pct"] = round(100 * t["hidden"] / t["decisive"], 1) if t["decisive"] else None
            return t

        lanes = sorted({ln for ln, _ in rows})
        return {"window_h": self.cfg["backoff"]["window_h"], "sent": len(sent), "all": tally([v for _, v in rows]),
                "lanes": {ln: tally([v for l2, v in rows if l2 == ln]) for ln in lanes}}

    def _tier(self, t: dict, min_n: int) -> float:
        if (t.get("decisive") or 0) < min_n or t.get("hidden_pct") is None:
            return 1.0
        f = 1.0
        for pct, mult in sorted(self.cfg["backoff"]["tiers"]):
            if t["hidden_pct"] >= pct:
                f = float(mult)
        return f

    def factor(self, lane: str = "", now: float | None = None) -> tuple[float, str]:
        """(multiplier, why). Overall rate and the lane's own rate each pick a tier; the stricter one wins."""
        b = self.cfg["backoff"]
        r = self.hidden_rate(now)
        f, why = self._tier(r["all"], b["min_decisive"]), ""
        if f > 1:
            why = f"hidden {r['all']['hidden_pct']}% overall on {r['all']['decisive']} checks"
        lt = r["lanes"].get(lane)
        if lane and lt:
            lf = self._tier(lt, b["lane_min_decisive"])
            if lf > f:
                f, why = lf, f"lane {lane} hidden {lt['hidden_pct']}% on {lt['decisive']} checks"
        return f, why

    # ---------- gate ----------
    def pace(self, lane: str = "default", target: str = "", now: float | None = None) -> tuple[float, str]:
        """(seconds to wait, why). 0 = clear to send."""
        now = self.clock() if now is None else now
        _, p = cfgmod.for_lane(self.cfg, lane)
        f, fwhy = self.factor(lane, now)
        tag = f" x{f:g} ({fwhy})" if f > 1 else ""
        sent = self.sent()
        wait, why = 0.0, ""

        nxt = self._pace_state().get("next_ok_at", 0)
        if sent:                                  # a tightened factor stretches the gap since the last send too
            nxt = max(nxt, sent[-1]["ts"] + p["min_gap_s"] * f)
        if nxt - now > wait:
            wait, why = nxt - now, "min gap" + tag

        hour = [r["ts"] for r in sent if now - r["ts"] < 3600]
        cap = max(p["min_hourly_cap"], int(p["hourly_cap"] / f))
        if len(hour) >= cap:
            w = sorted(hour)[-cap] + 3600 - now
            if w > wait:
                wait, why = w, f"hourly cap {cap} reached" + tag

        if target:
            day = sorted(r["ts"] for r in sent if r.get("target") == target and now - r["ts"] < 86400)
            tcap = p["per_target_daily_cap"]
            if tcap and len(day) >= tcap:
                w = day[-tcap] + 86400 - now
                if w > wait:
                    wait, why = w, f"target {target!r} already got {len(day)} replies in 24 h (cap {tcap})"
        return max(0.0, wait), why

    def check(self, text: str, lane: str = "default", target: str = "", log: bool = True) -> Decision:
        c, _ = cfgmod.for_lane(self.cfg, lane)
        refuse = rules.content(text, self.recent_texts(), c)
        wait, why = self.pace(lane, target)
        d = Decision(lane, refuse, wait, why)
        if log and not d.ok:
            self._append("refusals.jsonl", {"ts": self.clock(), "lane": lane, "target": target,
                                            "text": text[:200], **d.as_dict()})
        return d

    def record(self, text: str, lane: str = "default", target: str = "", reply_id: str = "") -> dict:
        """Log a reply that was actually sent and draw the next gap (min gap + jitter, times the back-off)."""
        now = self.clock()
        _, p = cfgmod.for_lane(self.cfg, lane)
        f, _ = self.factor(lane, now)
        gap = (p["min_gap_s"] + self.rng.uniform(0, p["jitter_s"])) * f
        row = {"id": reply_id or uuid.uuid4().hex[:12], "ts": now, "lane": lane, "target": target, "text": text}
        self._append("sent.jsonl", row)
        self.dir.mkdir(parents=True, exist_ok=True)
        self._path("pace.json").write_text(json.dumps({"next_ok_at": now + gap, "gap_s": round(gap, 1)}),
                                           encoding="utf-8")
        return {**row, "next_gap_s": round(gap, 1)}

    def observe(self, reply_id: str, verdict: str, note: str = "") -> dict:
        if verdict not in VERDICTS:
            raise ValueError(f"verdict must be one of {', '.join(VERDICTS)}")
        if not any(r["id"] == reply_id for r in self.sent()):
            raise KeyError(f"no recorded reply with id {reply_id!r}")
        row = {"ts": self.clock(), "reply_id": reply_id, "verdict": verdict, "note": note}
        self._append("observations.jsonl", row)
        return row

    # ---------- reports ----------
    def sim(self, n: int = 50) -> list[tuple[dict, list[str]]]:
        """Replay the last n sent replies through the content rules, each against the replies before it."""
        sent = self.sent()
        out = []
        for i in range(max(0, len(sent) - n), len(sent)):
            row = sent[i]
            c, _ = cfgmod.for_lane(self.cfg, row.get("lane", "default"))
            out.append((row, rules.content(row["text"], [r["text"] for r in sent[:i]], c)))
        return out

    def status(self) -> dict:
        now = self.clock()
        lanes = sorted(set(self.cfg.get("lanes", {})) | {r.get("lane", "default") for r in self.sent()})
        per_lane = {}
        for ln in lanes:
            f, why = self.factor(ln, now)
            w, wwhy = self.pace(ln, "", now)
            per_lane[ln] = {"factor": f, "factor_why": why, "wait": round(w, 1), "wait_why": wwhy}
        f, why = self.factor("", now)
        return {"sent_last_hour": sum(1 for r in self.sent() if now - r["ts"] < 3600),
                "factor": f, "factor_why": why, "lanes": per_lane, "rate": self.hidden_rate(now),
                "min_decisive": self.cfg["backoff"]["min_decisive"],
                "refusals": self._read("refusals.jsonl")[-8:]}
