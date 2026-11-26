#!/usr/bin/env python3
"""Sketch of a visibility observer. Adapt it to your site; reply-guard deliberately ships no scraper.

The one rule: never check from the account that posted. Your own signed-in view always shows your reply, so it
proves nothing. Load the PARENT thread the way a stranger would (no cookies, fresh session, ideally a different
network) and look for your reply.

    observer_sketch.py <reply_id> <parent_url>

Verdicts it feeds to `python3 -m reply_guard observe`:
    visible  your reply id appears on the signed-out page
    hidden   it does not, and the thread is small enough that every normally ranked reply is shown,
             or the page carries a "hidden / low quality / probable spam" fold
    gone     the reply itself no longer resolves (deleted, removed, account limited)
    unknown  big thread, page did not render, rate-limited: anything you cannot judge. Never counted.

Many sites only render replies with JavaScript; then swap fetch() for a headless browser in a fresh context.
"""
import subprocess
import sys
import urllib.request

FOLD_WORDS = ("probable spam", "hidden replies", "low quality", "show more replies")   # tune per site
SMALL_THREAD = 5      # below this many replies shown, a missing reply is a hidden one, not a ranked-out one


def fetch(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})     # no cookies: signed out
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read().decode("utf-8", "replace")


def judge(page: str, reply_id: str, replies_shown: int) -> str:
    if reply_id in page:
        return "visible"
    if any(w in page.lower() for w in FOLD_WORDS) or replies_shown < SMALL_THREAD:
        return "hidden"
    return "unknown"


def main() -> int:
    reply_id, parent_url = sys.argv[1], sys.argv[2]
    try:
        page = fetch(parent_url)
    except Exception:
        verdict = "unknown"
    else:
        replies_shown = page.count('class="reply"')   # site-specific: count the reply containers you can see
        verdict = judge(page, reply_id, replies_shown)
    return subprocess.call([sys.executable, "-m", "reply_guard", "observe", reply_id, verdict])


if __name__ == "__main__":
    sys.exit(main())
