"""cloudbase-gift-quota-claim — verify CloudBase gift quota, don't guess it.

A CloudBase growth-plan gift pack (free tokens / free image
generations) is only consumed when the call travels through the
right channel: the miniprogram frontend SDK, or a CloudBase timer
queue. A plain server-side proxy call does NOT consume gift quota
— it consumes resource points instead. Calling the wrong way
silently burns the wrong balance, and the console shows no
per-call breakdown, so the mistake is invisible until the pack
is gone.

This module is pure functions only: it classifies a call channel,
works out a pack's expiry level and burn order, reconciles an
expected gift consumption against an observed balance, and
validates a balance snapshot. No network, no credentials, no
account access — the caller supplies the snapshot, the functions
do the math. Every number in the examples is an EXAMPLE.

Channel rules (distilled from real reconciliation):
- "miniprogram-frontend-sdk": the miniprogram frontend calls the
  AI model through the SDK — consumes gift quota.
- "cloud-function-timer": a CloudBase timer triggers the call —
  consumes gift quota (verified for both text and image calls).
- "server-proxy-direct": a server calls the model directly as a
  proxy — consumes resource points, NOT gift quota.
- "cloud-function-http": a cloud function called over plain HTTP
  from outside — consumes resource points, NOT gift quota.
Anything else is "unknown": do not assume, verify first.
"""

from __future__ import annotations

import calendar
from datetime import date

# Channel -> which balance the call consumes.
GIFT_CHANNELS = ("miniprogram-frontend-sdk", "cloud-function-timer")
RESOURCE_POINT_CHANNELS = ("server-proxy-direct", "cloud-function-http")

# Days left at or below which a pack counts as expiring soon
# (example: 7).
EXPIRING_SOON_DAYS = 7


def classify_channel(channel):
    """Return "gift", "resource-points" or "unknown" for a channel."""
    if channel in GIFT_CHANNELS:
        return "gift"
    if channel in RESOURCE_POINT_CHANNELS:
        return "resource-points"
    return "unknown"


def _parse_day(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _next_reset(today, reset_day):
    """Next reset date on or after today for a monthly reset day.

    A reset day past the end of a short month clamps to that
    month's last day; December rolls to January. Never raises.
    """
    if not isinstance(reset_day, int) or reset_day < 1 or reset_day > 31:
        return None
    year, month = today.year, today.month
    for _ in range(2):
        last = calendar.monthrange(year, month)[1]
        day = min(reset_day, last)
        candidate = date(year, month, day)
        if candidate >= today:
            return candidate
        month += 1
        if month > 12:
            month, year = 1, year + 1
    return None


def days_until_expiry(pack, today):
    """Days until a pack's soonest event (expiry or reset).

    Returns None when the pack has neither an expiry date nor a
    reset day. Negative means already expired.
    """
    today_d = _parse_day(today)
    if today_d is None:
        return None
    soonest = None
    expiry = _parse_day(pack.get("pack_expiry"))
    if expiry is not None:
        soonest = (expiry - today_d).days
    reset = _next_reset(today_d, pack.get("reset_day"))
    if reset is not None:
        reset_days = (reset - today_d).days
        soonest = reset_days if soonest is None else min(soonest, reset_days)
    return soonest


def pack_level(pack, today):
    """Return "expired", "expiring-soon", "healthy" or "no-expiry"."""
    days = days_until_expiry(pack, today)
    if days is None:
        return "no-expiry"
    if days < 0:
        return "expired"
    if days <= EXPIRING_SOON_DAYS:
        return "expiring-soon"
    return "healthy"


def usable_remaining(pack, reserve=0):
    """Quota left after holding back a reserve. Never negative."""
    remaining = pack.get("remaining", 0)
    if not isinstance(remaining, (int, float)) or remaining < 0:
        return 0
    return max(0, remaining - reserve)


def burn_order(packs, today):
    """Order packs soonest-event-first; expired packs go last.

    A pack with no expiry date sorts after dated packs but before
    expired ones — it is not urgent, but it is still alive.
    Returns a list of pack names.
    """
    def key(pack):
        days = days_until_expiry(pack, today)
        if days is not None and days < 0:
            return (2, 0)
        if days is None:
            return (1, 0)
        return (0, days)
    return [p.get("name") for p in sorted(packs, key=key)]


def reconcile(expected_gift_used, observed_before, observed_after):
    """Check an observed balance move against the expected gift use.

    Returns {"observed_used": int, "delta": int, "match": bool}.
    delta is observed minus expected; match is True only when the
    observed drop equals the expected gift consumption exactly.
    A mismatch means the call did not consume gift quota the way
    the channel rules predicted — stop and check the channel.
    """
    observed_used = observed_before - observed_after
    return {
        "observed_used": observed_used,
        "delta": observed_used - expected_gift_used,
        "match": observed_used == expected_gift_used,
    }


def validate_snapshot(snapshot):
    """Validate a balance snapshot. Returns a list of errors."""
    errors = []
    if not isinstance(snapshot, dict):
        return ["snapshot is not an object"]
    envs = snapshot.get("environments")
    if not isinstance(envs, list) or not envs:
        return ["environments must be a non-empty list"]
    for env in envs:
        if not isinstance(env, dict):
            errors.append("environment is not an object")
            continue
        env_id = env.get("env_id", "?")
        packs = env.get("packs")
        if not isinstance(packs, list) or not packs:
            errors.append("%s: packs must be a non-empty list" % env_id)
            continue
        for pack in packs:
            if not isinstance(pack, dict):
                errors.append("%s: pack is not an object" % env_id)
                continue
            name = pack.get("name", "?")
            if not pack.get("name"):
                errors.append("%s: pack name is missing" % env_id)
            remaining = pack.get("remaining")
            if not isinstance(remaining, (int, float)) or remaining < 0:
                errors.append("%s/%s: remaining must be a non-negative number"
                              % (env_id, name))
            if pack.get("pack_expiry") is not None and _parse_day(
                    pack.get("pack_expiry")) is None:
                errors.append("%s/%s: pack_expiry is not a YYYY-MM-DD date"
                              % (env_id, name))
            reset_day = pack.get("reset_day")
            if reset_day is not None and (
                    not isinstance(reset_day, int)
                    or reset_day < 1 or reset_day > 31):
                errors.append("%s/%s: reset_day must be 1-31" % (env_id, name))
    return errors


def claim_checklist(env):
    """Build the claim checklist for one environment.

    Each step is {"step": str, "done": bool}. A step is done when
    the snapshot carries the fact that proves it; anything missing
    is a step the operator still has to do by hand in the console.
    """
    packs = env.get("packs") or []
    has_packs = bool(packs)
    has_expiry = any(p.get("pack_expiry") for p in packs if isinstance(p, dict))
    channels = env.get("channels") or []
    gift_channel = any(classify_channel(c) == "gift" for c in channels)
    return [
        {"step": "gift pack visible in console", "done": has_packs},
        {"step": "pack expiry date recorded", "done": has_expiry},
        {"step": "at least one gift-quota channel configured",
         "done": gift_channel},
        {"step": "one test call reconciled against the balance",
         "done": bool(env.get("reconciled"))},
    ]


def main(argv=None):
    """Thin CLI: classify | level | order | reconcile over JSON args.

    Only the interface placeholder — the caller supplies the data
    on stdin as JSON, the pure functions do the work, the result
    goes to stdout as JSON.
    """
    import argparse
    import json
    import sys

    parser = argparse.ArgumentParser(prog="quota")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("classify")
    p = sub.add_parser("level")
    p.add_argument("--today", required=True)
    sub.add_parser("order").add_argument("--today", required=True)
    sub.add_parser("reconcile")
    sub.add_parser("validate")
    sub.add_parser("checklist")
    args = parser.parse_args(argv)

    data = json.load(sys.stdin)
    if args.cmd == "classify":
        print(json.dumps({"channel": data.get("channel"),
                          "consumes": classify_channel(data.get("channel"))},
                         ensure_ascii=False))
    elif args.cmd == "level":
        print(json.dumps({"name": data.get("name"),
                          "level": pack_level(data, args.today),
                          "days_left": days_until_expiry(data, args.today)},
                         ensure_ascii=False))
    elif args.cmd == "order":
        print(json.dumps({"order": burn_order(data.get("packs", []),
                                              args.today)},
                         ensure_ascii=False))
    elif args.cmd == "reconcile":
        print(json.dumps(reconcile(data["expected"], data["before"],
                                   data["after"]), ensure_ascii=False))
    elif args.cmd == "validate":
        print(json.dumps({"errors": validate_snapshot(data)},
                         ensure_ascii=False))
    elif args.cmd == "checklist":
        print(json.dumps({"steps": claim_checklist(data)},
                         ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
