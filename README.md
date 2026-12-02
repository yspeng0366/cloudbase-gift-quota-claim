# cloudbase-gift-quota-claim

A CloudBase growth-plan gift pack (free tokens, free image
generations) is only consumed when the call travels through the
right channel. Call it the wrong way and the gift pack sits
untouched while resource points quietly drain — and the console
shows no per-call breakdown, so the mistake is invisible until
the pack expires unused.

This repository is only the shell: channel classification, pack
expiry levels, the expiry-first burn order, balance
reconciliation, snapshot validation, and the claim checklist. It
makes no calls, sends nothing, reads no account, holds no keys.
The operator pastes in a balance snapshot copied from the
console by hand; the shell does the math and says which channel
a call will bill, and whether the last test call actually
consumed gift quota the way it should have. All numbers and
dates in the examples are EXAMPLES.

## Where the idea comes from

The sister projects in this series each solve one step of living
on free quota: `free-quota-expiry-reminder` watches the dates,
`quota-burn-scheduler` plans the burn, `miniprogram-fleet-dispatch`
fans work out across environments. All three assume the work
actually consumes the gift pack. That assumption is the trap:
gift quota only counts for calls that come through the
miniprogram frontend SDK or a CloudBase timer queue. A plain
server-side proxy call does not touch the gift pack at all — it
bills resource points. The claim step — proving, per
environment, that the gift pack exists, that a gift channel is
configured, and that one test call really moved the gift balance
— is what makes the rest of the chain real.

The shape that actually works, distilled from reconciling gift
balances for real:

- **The channel decides the balance, not the model.** The same
  model call bills gift quota from the frontend SDK and resource
  points from a server proxy. Check the channel before you check
  the model.
- **Timers count as gift.** A CloudBase timer triggering the
  call consumes gift quota, for text and for image calls alike.
  That is what makes unattended burning possible at all.
- **Reconcile one test call before you trust the channel.** Run
  one call, read the balance before and after, and compare the
  observed drop with the expected gift use. No movement means
  the call billed the other balance — stop and check the
  channel, do not scale up.
- **Expiry-first, like the scheduler.** The pack that dies
  soonest burns first; an expired pack never receives work.
- **A reset day clamps, never crashes.** A reset on the 31st in
  February means the last day of February; a reset day that
  already passed this month means next month.

## File layout

- `src/quota.py` — pure functions (`classify_channel`,
  `pack_level`, `burn_order`, `reconcile`, `validate_snapshot`,
  `claim_checklist`) plus a thin CLI.
- `test/test_quota.py` — tests for the pure functions and the CLI.
- `config.example.yaml` — example config (copy to `config.yaml`).
- `LICENSE`, `.gitignore`.

## Usage

```bash
# Which balance will this channel bill?
echo '{"channel": "cloud-function-timer"}' | python3 src/quota.py classify
# -> {"channel": "cloud-function-timer", "consumes": "gift"}

# What level is this pack at today?
echo '{"name": "example-pack", "pack_expiry": "2026-12-05"}' \
  | python3 src/quota.py level --today 2026-12-02
# -> {"name": "example-pack", "level": "expiring-soon", "days_left": 3}

# Did the test call really consume gift quota?
echo '{"expected": 1200, "before": 5000, "after": 3800}' \
  | python3 src/quota.py reconcile
# -> {"observed_used": 1200, "delta": 0, "match": true}

# Is this hand-copied console snapshot well-formed?
cat snapshot.json | python3 src/quota.py validate
# What is still missing for this environment to be claim-ready?
cat env.json | python3 src/quota.py checklist
```

Channels: `miniprogram-frontend-sdk` and `cloud-function-timer`
bill gift quota; `server-proxy-direct` and `cloud-function-http`
bill resource points; anything else is `unknown` — verify before
you trust it.

## Tests

```bash
python3 -m unittest discover -s test -v
```

## License

MIT. See `LICENSE`.
