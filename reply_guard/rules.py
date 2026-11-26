"""Content rules: what makes a reply look like it came off a template. Pure functions, no state."""
from __future__ import annotations

import difflib
import re

LINK = re.compile(
    r"https?://\S+|www\.\S+|\b[a-z0-9-]+\.(?:com|io|co|net|org|xyz|ai|gg|ly|me|app|dev|link|info|biz)\b(?:/\S*)?",
    re.I,
)
HASHTAG = re.compile(r"(?<![\w&#])#[A-Za-z_]\w*")
MENTION = re.compile(r"(?<![\w.@])@[A-Za-z0-9_]{1,30}")


def norm(text: str) -> str:
    """Lowercase, punctuation to spaces, collapse whitespace. Apostrophes kept so "it's" stays one word."""
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s']", " ", text.lower())).strip()


def links(text: str) -> list[str]:
    return [m.rstrip(".,);:!?") for m in LINK.findall(text)]


def check_links(text: str, rules: dict) -> list[str]:
    found = links(text)
    if not found or rules.get("allow_links"):
        return []
    allow = rules.get("link_allowlist") or []
    bad = [u for u in found if not any(u.startswith(p) for p in allow)]
    return [f"link in a reply ({bad[0]})"] if bad else []


def check_hashtags(text: str, rules: dict) -> list[str]:
    if rules.get("ban_hashtags", True) and HASHTAG.search(text):
        return [f"hashtag in a reply ({HASHTAG.search(text).group(0)})"]
    return []


def check_mentions(text: str, rules: dict) -> list[str]:
    n = len(MENTION.findall(text))
    cap = rules.get("max_mentions", 1)
    return [f"{n} @-mentions (max {cap})"] if n > cap else []


def check_similarity(text: str, prior: list[str], rules: dict) -> list[str]:
    window = prior[-rules.get("similarity_window", 50):]
    me = norm(text)
    best, which = 0.0, ""
    for p in window:
        if not p:
            continue
        r = difflib.SequenceMatcher(None, me, norm(p)).ratio()
        if r > best:
            best, which = r, p
    if best > rules.get("similarity_max", 0.6):
        return [f"repeats an earlier reply ({best:.2f} similar to {which[:50]!r})"]
    return []


def check_opening(text: str, prior: list[str], rules: dict) -> list[str]:
    k = rules.get("opening_words", 3)
    words = norm(text).split()
    if k <= 0 or len(words) <= k:
        return []
    head = " ".join(words[:k])
    for p in prior[-rules.get("opening_window", 20):]:
        if " ".join(norm(p).split()[:k]) == head:
            return [f"same opening as a recent reply ({head!r})"]
    return []


def check_length_band(text: str, prior: list[str], rules: dict) -> list[str]:
    run, band = rules.get("length_run", 6), rules.get("length_band", 25)
    last = prior[-run:] if run > 0 else []
    if run <= 0 or len(last) < run:
        return []
    lens = [len(p) for p in last] + [len(text)]
    if max(lens) - min(lens) <= band:
        return [f"{run + 1} replies in a row inside one length band ({min(lens)}-{max(lens)} chars): vary it"]
    return []


def content(text: str, prior: list[str], rules: dict) -> list[str]:
    """Every reason the text should never be sent. Empty list = clean."""
    return (
        check_links(text, rules)
        + check_hashtags(text, rules)
        + check_mentions(text, rules)
        + check_similarity(text, prior, rules)
        + check_opening(text, prior, rules)
        + check_length_band(text, prior, rules)
    )
