# Demo: a synthetic morning brief

`sample_briefing.py` shows what Ruby prepares at the weekday morning-brief slot, without any account, device, model
server or network connection. It sends nothing.

```
~/.hermes/hermes-agent/venv/bin/python demo/sample_briefing.py \
  --workdir "$(mktemp -d "${TMPDIR:-/tmp}/ruby-demo.XXXXXX")"
```

Ruby targets Python 3.11 or newer; the demo was checked with Hermes' own Python (3.11) and a separate Python 3.13, and
it needs no Hermes profile. `--workdir` must be a new or empty directory, and the demo
writes only inside it (a throwaway Ruby data directory with its SQLite store). Delete it afterwards. Run from the
repository root; `--core <dir>` points at a different `core/` checkout.

## What is real and what is scripted

Real Ruby code, unchanged:

- `paths.install_config`: the practice-mode `config.json` a fresh `rubyctl.py install` writes;
- `rhythm.set_mode`: the same switch as `rubyctl.py rhythm set-mode shadow`;
- `tick.run`: one full tick at Monday 08:00 on Ruby's runtime clock (`America/New_York` unless `RUBY_TZ` says
  otherwise), including the snapshot, the regular interrupt judgment, the Daily Rhythm brief, the lane validator
  and the SQLite store;
- `router.Router`: the local-model client, with its readiness polls and JSON-schema checks;
- `digest.compose`: the evening shadow digest that lists what Ruby would have sent.

Replaced in-process:

- the source collectors return three invented records: a task (renew a library card), a water bill and a dentist
  appointment, all due today;
- the local model is a scripted stand-in at the router client's transport seam. It reports one idle, loaded model and
  answers the brief with three lines. One of them claims an action ("I booked your dentist checkup ..."), which Ruby
  never takes on its own;
- the message transport raises if anything tries to send.

## Expected result

The output should match [expected-output.txt](expected-output.txt) exactly (the demo uses fixed dates, so the time
zone of the Mac does not matter):

```
~/.hermes/hermes-agent/venv/bin/python demo/sample_briefing.py \
  --workdir "$(mktemp -d "${TMPDIR:-/tmp}/ruby-demo.XXXXXX")" | diff demo/expected-output.txt - && echo same
```

What it shows:

- Ruby is in practice mode (`mode: shadow`) and the brief is stored with outcome `shadow`, not sent
  (`messages sent: 0`);
- the validator dropped the action-claim line (`dropped by validator: completed_action_claim=1`), so the stored brief
  has two lines;
- the evening shadow digest would list that brief plus one "silent sample" (a tick where the model chose to stay
  quiet).

The demo exits 0 and prints `DEMO OK` only when all of that holds; otherwise it prints `DEMO FAILED` and exits 1.

## Windows smoke test

`windows_smoke.py` runs this demo unchanged, compares its output with `expected-output.txt`, and adds offline
Telegram routing checks with invented data (a personal offer, a WORK-lane offer that must be refused, practice mode,
and inbound messages through the `ruby_feedback` hook). Nothing is sent and no connection is opened. Windows is a practice preview; see [../docs/WINDOWS.md](../docs/WINDOWS.md) for the exact commands, what is checked, and the
known Windows gaps. The same command also runs on macOS:

```
~/.hermes/hermes-agent/venv/bin/python demo/windows_smoke.py
```
