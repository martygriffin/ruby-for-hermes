# Ruby

A local-first, generic proactive assistant for Hermes (macOS beta and Windows practice preview `v0.1.0-beta.2`). On a schedule, deterministic
code builds a situation snapshot (calendar, tasks, reminders, weather, travel time, bills, recent conversations with
the user's other, optional assistants); a local model decides whether one short offer is worth sending now; Ruby
sends it on its own Telegram bot (or iMessage, when bound) and learns from the user's emoji reactions.

Profile id: `ruby`. Python stdlib only (`requires-python >= 3.11`).

## Safe by default: fresh install is practice mode

A fresh `rubyctl.py install` changes nothing that runs on its own:

- `config.json` is written with mode **`shadow`** (practice): offers are prepared and stored, **never sent**.
- Every Ruby job is created **paused** in the `ruby` profile's cron store. Nothing is scheduled, so no tick, scan,
  model call, collector request or message happens until you opt in.
- No model endpoint, chat, calendar or other source is configured by the installer; each needs its own config file
  in the data dir (`config/*.example.json` lists every key).

Opt in explicitly, when ready:

```
python rubyctl.py install                 # practice mode, jobs paused (default)
python rubyctl.py install --activate      # practice mode, jobs active (still sends nothing)
python rubyctl.py install --live          # live: pilot at the week-1 ramp, jobs active
```

On an existing install: `hermes cron resume <job id>` (job ids are printed by `rubyctl.py status`) and
`rubyctl.py mode pilot|shadow`. A pre-seeded `config.json` is kept as-is, and **upgrade never changes an existing
install's mode**; with no `config.json` at all Ruby runs in shadow.

The optional executor `handsctl.py install` (profile `ruby-hands`) follows the same rule: its poll job is created
paused unless `--activate` is given, and Ruby's actions stay at level `practice` until `rubyctl.py level set`.

## Live mode safety

- **Stricter at the start:** at most **2 live texts on install day** (all bands together), then the week-1 caps
  (weekday 4 / evening 1 / weekend 2, 30 min spacing, 0 overnight). The very first live text also carries a one-time
  line explaining how to react (👍 / 👎 / reply "too much"); it is part of that text, never an extra message.
- **Automatic safety:** a lane/privacy violation at the send gate, a send into the wrong chat, a duplicate send, or
  a HOLD violation puts Ruby on **HOLD and back to shadow**. Rolling precision below 50 % over at least 15 labelled
  live texts steps Ruby **down to shadow** (no HOLD). Both show in `rubyctl.py status` / `mode` and under `safety` in
  `metrics/daily.json`. Resume with `rubyctl.py unhold` and `rubyctl.py mode pilot`. With iMessage bound, an
  SMS/RCS/downgraded row also writes `workspace/imsg/SERVICE_STOP`; **`unhold` does not clear it**, and while it
  exists every send is refused unsent on every channel; what it held back is listed in
  `workspace/imsg/SERVICE_STOP.refused.jsonl`.
- **Outbound secret gate:** `ruby/secrets.py` (API keys, tokens, JWTs, auth headers, `password=`-style values, PEM
  keys, long high-entropy tokens) blocks any offer, question or digest line carrying one; learned facts never store
  one. Counts only (`findings.secrets_blocked`).
- **Shadow calibration:** in shadow mode the evening digest (and `rubyctl.py digest` on demand) shows what Ruby would
  have sent.

## Lanes

Every snapshot item carries a lane: `personal`, `business`, `work` or `ruby`. `work` is the **protected work lane**
(WORK in labels): the strictest lane, isolated from the others. Work-lane text is never written to another lane's
stores, `extra_stores` may only add `personal`/`business` sources (never `work`/`ruby`/a built-in), unmapped notes
fall to `work`, and an optional organisation-specific display label for the lane (`lane_labels.work`) is itself
treated as a deny term so it never appears in a learned pattern.

## Components

- `ruby/` (package), `ruby_tick.py`, `ruby_digest.py`, `ruby_dream.py` (cron entries), `rubyctl.py`
  (install/upgrade/reschedule/status/verify/hold/unhold/mode/uninstall into profile `ruby`), `jobs/jobs.json`.
- `ruby/router.py`: loopback/private-network-only llama.cpp router client (JSON-schema output, pinned sampler,
  wait-for-busy, optional local fallback chain). No cloud fallback exists. `router.json` `readiness` says how the
  endpoint announces readiness: `router` (default, llama.cpp router mode), `models` (an OpenAI-compatible server with
  a model list but no per-model status and no `/slots`) or `none` (no probe at all — the endpoint is assumed ready and
  only a transport error is offline). In this release the endpoint is still loopback or an allow-listed private
  address; `"allow_public_hosts": true` is a documented opt-in (https, `api_key_env`, non-router readiness) that
  changes the "no cloud model" promise in SECURITY.md and marks every result `endpoint_policy: "public"`.
- `ruby/scanner.py` + `ruby/extract.py`: read-only session scan of the configured profiles (refs + extracted text
  only); `ruby/learned.py`: memory ingestion (`rubyctl.py facts list|show|forget`). Enabled by `scan.json` +
  `router.json` in the data dir.
- Judgment: `ruby/wake.py`, `ruby/prompt.py`, `ruby/judge.py`; lane output policy enforced in code by
  `ruby/validate.py` before any cap or send. Judgment bench: `rubyctl.py bench` on your own labelled JSONL set.
- External sidecar intake is opt-in (`intake.json` in the data dir; absent = off). Read-only integration uses the
  versioned `export_v1_*` SQLite views; see `SQLITE-OBSERVER.md`.
- Dream cycle (`ruby_dream.py`): once per night inside 23:30–07:00 when the local router is idle; replays the day,
  consolidates learned facts and ranks tomorrow's queue. **It sends nothing.** Options: `config/dream.example.json`.
- Controls contract: `docs/design/controls-contract-v*.md` (mirrored by the Ruby Controls plugin).

Cron grid (created paused): `[ruby] Tick` `*/30 * * * *`, `[ruby] Digest`, `[ruby] Dream`, all no-agent, local
delivery, `catch_up=false`; `ruby/schedule.py` decides the band, so missed fires are never replayed.

## Time zone (fixed in this beta)

Ruby's clock is fixed to **`America/New_York`** (US Eastern, DST-aware) in this release, whatever the Mac's own time
zone is. Bands, quiet hours, Max support hours, the Day Driver windows, the hands executor's daily grants and every
job's schedule (`jobs/jobs.json` passes `timezone` to each job) are evaluated in that zone, and Controls v4 refuses an
`hours.timezone` other than it (`invalid:hours_timezone`). Outside US Eastern, enter times as Eastern times or keep
Ruby in practice mode. Other zones are not supported yet.

## Setup: Notes (optional)

Add a `notes` section to `collectors.json` (see `config/collectors.example.json`):

- **Obsidian:** `notes.obsidian.vault` = the vault root; `folders` maps vault-relative folders to lanes
  (`personal` | `business` | `work` | `ignore`; longest prefix wins). Anything unmapped falls to `unmapped_lane`
  (default `work`, the strictest output policy). Read-only; symlinks out of the vault are never followed.
- **Apple Notes:** `notes.apple.folders` maps a folder name (or `Account/Folder`) to a lane, read through the Notes
  scripting interface (JXA), never the database file. macOS Automation permission is required; until allowed,
  coverage shows `notes_apple` with error `automation_denied`. Locked notes are skipped.
- Bodies are capped, marked untrusted, used for one tick in memory and never stored.

## Setup: Telegram (only for live mode)

1. Ruby's profile `.env` holds `TELEGRAM_BOT_TOKEN`, `TELEGRAM_HOME_CHANNEL` and `TELEGRAM_ALLOWED_USERS`. The token
   is never printed or logged; rubyctl never copies credentials.
2. If the home chat is a group, make Ruby's bot a group administrator (Telegram only delivers `message_reaction`
   updates to admin bots). `rubyctl.py status` / `verify` check this read-only and print a WARNING, never a failure.
3. In a group home chat only a reply from an allowed user to the exact message that carried Ruby's question counts.

## Tests

Offline, synthetic fixtures only:

```
RUBY_NO_NETWORK=1 python -m pytest -q
```

Use a disposable `HOME`, `TMPDIR` and `HERMES_HOME`; the tests never contact a model, chat or network service.

## License

Ruby's first-party code and documentation in this directory are released under the MIT License. See
[LICENSE](LICENSE), a byte copy of the repository's root `LICENSE`.

Two paths were copied from separate projects. They keep their upstream licensing, and the MIT statement above does
not relicense them. Their upstream rights holder and licence are not yet confirmed (see
[../DEPENDENCIES.md](../DEPENDENCIES.md)):

- `ruby/imsgcore/`: shared byte-identically with a separate `ruby_imsg` iMessage platform plugin (pinned by
  `ruby/imsgcore/SHA256SUMS`).
- `tests/fixtures/calendar_executor/protocol.py`: a test-only copy of a separate calendar executor's request
  validator. It is not shipped or imported at runtime.

Hermes Agent and the packages Ruby uses from the host environment (PyYAML, psutil, pytest for the tests) are separate
works under their own licences. They are not distributed with Ruby.
