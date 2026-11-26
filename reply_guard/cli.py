"""Command line: python3 -m reply_guard <command> ...

Exit codes for `check`: 0 PASS, 2 content refusal (never send this text), 3 pace (retry after the printed seconds),
1 usage or input error.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime

from . import __version__
from . import config as cfgmod
from .guard import VERDICTS, Guard


def _fmt_ts(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%m-%d %H:%M")


def _pct(t: dict) -> str:
    return "n/a" if t["hidden_pct"] is None else f"{t['hidden_pct']}%"


def _print_status(s: dict) -> None:
    print(f"sent last hour: {s['sent_last_hour']} | back-off x{s['factor']:g} {s['factor_why']}".rstrip())
    a = s["rate"]["all"]
    print(f"hidden {_pct(a)} over {s['rate']['window_h']} h ({a['hidden']}/{a['decisive']} decisive, "
          f"{a['gone']} gone, {a['unknown']} unknown, {s['rate']['sent']} sent)"
          + (f" | back-off needs {s['min_decisive']} decisive" if a["decisive"] < s["min_decisive"] else ""))
    for ln, v in s["lanes"].items():
        t = s["rate"]["lanes"].get(ln)
        rate = f"hidden {_pct(t)} ({t['hidden']}/{t['decisive']})" if t else "no checks"
        nxt = "ready" if not v["wait"] else f"wait {v['wait'] / 60:.1f} min ({v['wait_why']})"
        print(f"  {ln:<10} x{v['factor']:g}  {rate:<22} {nxt}")
    if s["refusals"]:
        print("last refusals:")
        for r in s["refusals"]:
            why = "; ".join(r["refuse"]) or f"wait {r['wait']:.0f}s: {r['wait_why']}"
            print(f"  {_fmt_ts(r['ts'])} {r['lane']:<10} {why}")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="reply_guard", description="Keep automated replies out of the spam filter.")
    ap.add_argument("--config", help="JSON or TOML config (default: $REPLY_GUARD_CONFIG or ./reply_guard.json)")
    ap.add_argument("--state-dir", help="state directory (default: $REPLY_GUARD_STATE, $XDG_STATE_HOME, ./state)")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("check", help="pre-post gate: PASS, or the reasons not to send")
    c.add_argument("--text", required=True)
    c.add_argument("--lane", default="default")
    c.add_argument("--target", default="", help="who is being replied to (author id, thread owner)")
    c.add_argument("--json", action="store_true")

    r = sub.add_parser("record", help="log a reply that was actually sent")
    r.add_argument("--text", required=True)
    r.add_argument("--lane", default="default")
    r.add_argument("--target", default="")
    r.add_argument("--id", default="", help="the platform's id for the reply (default: generated)")

    o = sub.add_parser("observe", help="log what a signed-out / third-party check saw")
    o.add_argument("reply_id")
    o.add_argument("verdict", choices=VERDICTS)
    o.add_argument("--note", default="")

    s = sub.add_parser("status", help="pace, back-off, hidden rate, last refusals")
    s.add_argument("--json", action="store_true")

    m = sub.add_parser("sim", help="replay the last N sent replies through the content rules")
    m.add_argument("-n", type=int, default=50)

    sub.add_parser("config", help="print the effective config")
    return ap


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    try:
        cfg = cfgmod.load(a.config)
    except (FileNotFoundError, ValueError) as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 1
    g = Guard(cfg, cfgmod.state_dir(a.state_dir))

    if a.cmd == "check":
        d = g.check(a.text, a.lane, a.target)
        if a.json:
            print(json.dumps({**d.as_dict(), "code": d.code}))
        elif d.ok:
            print("PASS")
        elif d.refuse:
            print("REFUSE\n" + "\n".join(f"  - {w}" for w in d.refuse))
        else:
            print(f"WAIT {d.wait:.0f}\n  - {d.wait_why}")
        return d.code
    if a.cmd == "record":
        row = g.record(a.text, a.lane, a.target, a.id)
        print(f"recorded {row['id']} ({row['lane']}); next reply no sooner than {row['next_gap_s']:.0f}s")
        return 0
    if a.cmd == "observe":
        try:
            g.observe(a.reply_id, a.verdict, a.note)
        except (KeyError, ValueError) as exc:
            print(f"error: {exc.args[0]}", file=sys.stderr)
            return 1
        a_ = g.hidden_rate()["all"]
        print(f"observed {a.reply_id} {a.verdict}; hidden {_pct(a_)} ({a_['hidden']}/{a_['decisive']} decisive)")
        return 0
    if a.cmd == "status":
        s = g.status()
        print(json.dumps(s, indent=1)) if a.json else _print_status(s)
        return 0
    if a.cmd == "sim":
        res = g.sim(a.n)
        bad = [(row, why) for row, why in res if why]
        for row, why in bad:
            print(f"WOULD REFUSE [{row.get('lane')}] {row['text'][:60]!r}\n    " + "\n    ".join(why))
        print(f"{len(bad)} of {len(res)} recent replies would have been refused")
        return 0
    print(json.dumps(cfg, indent=1))
    return 0
