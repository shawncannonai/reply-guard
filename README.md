# reply-guard

**Are your automated replies being hidden as spam? Measure it, and stop it before it happens.**

A small, stdlib-only gate that sits in front of any reply automation (social networks, forums, community sites,
support desks) and refuses or delays a reply that looks machine-made, then watches how many of your sent replies a
stranger can actually see and tightens the pace by itself when that number goes bad.

## Why it exists

Reply bots rarely get banned outright. They get *folded*: the site keeps your reply, shows it to you, and hides it from
everyone else behind "show more replies" or a probable-spam fold. From the signed-in account everything looks fine,
so the agent keeps posting into a void, and every templated reply digs the hole deeper.

This was learned the hard way. The triggers are boring and consistent:

- links and hashtags in replies
- several @-mentions in one reply
- near-identical text, or the same opening words, across replies
- replies that all come out the same length
- metronome timing, bursts, and hammering the same person

None of that needs machine learning to catch. It needs a check before every send, and an honest number afterwards.

## Install

```sh
pip install .          # or just copy the reply_guard/ folder; no dependencies
python3 -m reply_guard --help
```

Python 3.10+. TOML config needs 3.11+ (JSON works everywhere).

## Quick example

```text
$ python3 -m reply_guard check --lane mentions --target author-42 \
    --text "Fair point, though the retention data cuts the other way."
PASS                                                            # exit 0

$ python3 -m reply_guard record --lane mentions --target author-42 --id 1001 \
    --text "Fair point, though the retention data cuts the other way."
recorded 1001 (mentions); next reply no sooner than 267s

$ python3 -m reply_guard check \
    --text "Fair point, though the retention data cuts the other way! See https://example.com #growth"
REFUSE                                                          # exit 2: never send this text
  - link in a reply (https://example.com)
  - hashtag in a reply (#growth)
  - repeats an earlier reply (0.79 similar to 'Fair point, though the retention data cuts the oth')
  - same opening as a recent reply ('fair point though')

$ python3 -m reply_guard check --text "Counterpoint: annual plans hide churn for a year."
WAIT 267                                                        # exit 3: fine text, retry in 267 s
  - min gap
```

After your observer has checked a batch of replies and 4 of 10 came back hidden:

```text
$ python3 -m reply_guard status
sent last hour: 10 | back-off x3 hidden 40.0% overall on 10 checks
hidden 40.0% over 24 h (4/10 decisive, 0 gone, 0 unknown, 10 sent)
  default    x3  no checks              wait 60.0 min (hourly cap 4 reached x3 (hidden 40.0% overall on 10 checks))
  mentions   x3  no checks              wait 60.0 min (hourly cap 4 reached x3 (hidden 40.0% overall on 10 checks))
  outreach   x3  hidden 40.0% (4/10)    wait 60.0 min (hourly cap 4 reached x3 (hidden 40.0% overall on 10 checks))

$ python3 -m reply_guard sim -n 10
WOULD REFUSE [outreach] 'Interesting, did the trial length change the result at all?'
    7 replies in a row inside one length band (54-72 chars): vary it
...
4 of 10 recent replies would have been refused
```

`sim` is the fastest way to find out why you are being folded: it replays what you already sent through today's rules.

## The loop

```
draft -> check --> 0 PASS   -> send -> record --id <platform id>
               \-> 2 REFUSE -> rewrite (the reasons say what to change)
               \-> 3 WAIT   -> requeue for N seconds
later:  observer looks at the thread signed out -> observe <id> visible|hidden|gone|unknown
        hidden rate over 24 h -> back-off factor -> longer gaps, smaller hourly cap
```

See `examples/post_with_guard.sh` for a wrapper around any sender.

## Commands

| command | does |
|---|---|
| `check --text T [--lane L] [--target ID] [--json]` | content + pace gate. Exit 0 PASS, 2 content refusal, 3 wait |
| `record --text T [--lane L] [--target ID] [--id RID]` | log a sent reply, draw the next gap (min gap + random jitter, times back-off) |
| `observe RID visible\|hidden\|gone\|unknown [--note N]` | log what a third-party check saw; newest observation per reply wins |
| `status [--json]` | pace per lane, back-off level, hidden rate overall and per lane, last refusals |
| `sim [-n 50]` | replay the last N sent replies through the content rules |
| `config` | print the effective config |

Global flags: `--config FILE`, `--state-dir DIR`.

Python API:

```python
from reply_guard import Guard, load

g = Guard(load("reply_guard.json"), "state")
d = g.check(text, lane="outreach", target=author_id)
if d.ok:
    reply_id = post(text)                       # your sender
    g.record(text, "outreach", author_id, reply_id)
elif d.refuse:
    rewrite(d.refuse)
else:
    requeue(after=d.wait)
```

`Guard(clock=..., rng=...)` takes an injectable clock and `random.Random`, which is how the tests drive pace and
jitter without sleeping.

## Rules

**Content** (permanent refusal, exit 2). Checked against your own sent log:

- no links, unless the lane sets `allow_links` or the URL starts with a `link_allowlist` prefix
- no hashtags (`ban_hashtags`)
- at most `max_mentions` @-mentions in the body (emails are not counted)
- difflib similarity to each of the last `similarity_window` replies must stay at or below `similarity_max`
- the first `opening_words` words may not match any of the last `opening_window` replies
- not the next reply in a run of `length_run` replies whose lengths all fit in one `length_band`

**Pace** (retry later, exit 3, with the seconds to wait):

- global `min_gap_s` between any two replies on any lane, plus `0..jitter_s` drawn at random on each `record`
- `hourly_cap` replies in any rolling 60 minutes
- `per_target_daily_cap` replies to one target in any rolling 24 hours (`--target` is whatever identifies the person
  or thread owner on your site)

**Back-off** (automatic). Hidden rate = hidden / (visible + hidden) over replies *sent* in the last `window_h` hours,
using the newest observation per reply. `gone` and `unknown` are reported but never counted, so the denominator stays
honest.

| hidden rate | gaps | hourly cap |
|---|---|---|
| < 20% | x1 | as configured |
| >= 20% | x2 | halved |
| >= 35% | x3 | a third |

The overall rate only counts once there are `min_decisive` (6) decisive observations; a lane's own rate counts at
`lane_min_decisive` (4). Each picks a tier and the stricter one applies to that lane's sends. The cap never drops below
`min_hourly_cap`. Back-off releases on its own as bad replies age out of the window.

## Config

JSON or TOML, found at `--config`, `$REPLY_GUARD_CONFIG`, or `./reply_guard.json`. Anything omitted keeps its default
(`python3 -m reply_guard config` prints them). Lanes override any `content` or `pace` key:

```json
{
  "pace": {"min_gap_s": 240, "jitter_s": 120, "hourly_cap": 12, "per_target_daily_cap": 2},
  "backoff": {"window_h": 24, "min_decisive": 6, "lane_min_decisive": 4, "tiers": [[20, 2.0], [35, 3.0]]},
  "lanes": {
    "default": {},
    "mentions": {"per_target_daily_cap": 4, "link_allowlist": ["https://example.com/docs"]},
    "outreach": {"per_target_daily_cap": 1, "similarity_max": 0.5, "min_gap_s": 600}
  }
}
```

The hourly cap and min gap are shared across lanes on purpose: a site sees one account, not your lanes.

State lives in `--state-dir`, `$REPLY_GUARD_STATE`, `$XDG_STATE_HOME/reply-guard`, or `./state`: append-only
`sent.jsonl`, `observations.jsonl`, `refusals.jsonl`, plus `pace.json`. Plain files, easy to grep, safe to delete.

## Building an observer

reply-guard does not scrape anything; the observation method is yours, because every site differs. The rule that
matters: **never check from the account that posted.** Your own view always shows your reply.

1. Open the parent thread the way a stranger would: no cookies, a fresh browser context, ideally another network.
2. Wait for replies to render (many sites need a headless browser, not a plain HTTP fetch).
3. Your reply is on the page: `visible`.
4. It is missing and the thread is small enough that every normally ranked reply shows, or there is a
   hidden/low-quality fold: `hidden`.
5. The reply itself no longer resolves: `gone`.
6. Big thread where the site only shows its top few, page failed, rate-limited: `unknown`. Do not guess.
7. Give ranking 15-30 minutes after posting before judging, and re-check a few hours later.

`examples/observer_sketch.py` is a stdlib starting point. Run it on a timer over the last day of `sent.jsonl`.

## Limits

- Heuristics, not the site's model. Passing the gate lowers the odds; the hidden rate tells you whether it worked.
- On busy threads a signed-out reader only sees the top replies, so many checks come back `unknown`. That is correct,
  and it means the rate needs volume on small threads to mean anything.
- One process at a time per state dir; there is no file locking. Run checks from a single queue.
- Content rules compare against what *this* guard recorded. Replies sent around it are invisible to it.
- English-leaning normalisation (lowercase, punctuation stripped). Works on other scripts, less tuned.

## Tests

```sh
python3 -m unittest discover -s tests -v
```

## Licence

MIT
