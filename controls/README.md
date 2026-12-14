# Ruby Controls (plugin 0.5.0, part of Ruby for Hermes v0.1.0-beta.2)

A Hermes unified plugin: a desktop control board for the **Ruby** profile (support intensity, temporary change,
quiet hours, busy-meeting hold, follow-through preferences, Pause / Stop for today / Resume, plus Goals, Ideas,
Steering and Activity) and an authenticated backend. Settings are validated, saved and enforced by Ruby's own runtime
(`ruby/controls.py`, `scripts/ruby_controls.py` and `scripts/ruby_controls_goals.py` in the Ruby profile). The wire
contracts are in `contract/`; each is a byte copy of Ruby's text and both sides pin its SHA-256.

* `plugin.yaml` / `__init__.py` — agent half; registers **no** tool, hook or command (no model mutation path).
* `dashboard/plugin_api.py` — routes under `/api/plugins/ruby-controls/`: `GET /state`, `POST /preview`,
  `POST /commit`, `POST /control/intent`, `POST /control`, and for v5 `GET /v5/state`, `POST /goals/show`,
  `POST /goals/preview|commit`, `POST /steering/preview|commit`, `POST /ideas/preview|commit`. Auth: the host's
  documented mandatory plugin-route gate (401 before the route runs); no private Hermes import. Scope: the host's
  per-request profile home must be `profiles/ruby`; writes go through Ruby's installed entry scripts.
  Single-use 120 s intents bind each write to profile home, target, base revision and digest (or action).
* `desktop/plugin.js` — disk ESM plugin (route `/ruby-controls`, sidebar row, command palette entry).

## Privacy

| Label | Ruby Controls |
|---|---|
| Data collected by the plugin authors | None |
| Tracking, analytics, telemetry | None |
| Network access | None. The page talks only to its own authenticated host routes; the backend opens no listener and makes no outbound request. |
| Data shown | Ruby's own local status: saved settings, levels, counts, fixed codes and times, goal titles and notes, the steering text, routine titles and latest routine results. Shown on this Mac only. |
| Data written | Nothing by the plugin itself. Only after a preview and an explicit Confirm does Ruby's own entry write `workspace/controls/settings.json`, goal records, `workspace/PROACTIVE_PREFERENCES.md` or its routine list. |
| Protected work | Text that repeats a protected work record is refused (`work_content`); work details are never echoed back. |
| Secrets | Steering or routine text that looks like a credential is refused (`steering_secret`, `ideas_secret`); a routine result that looks like one is withheld. |
| Model access | None. No model-facing tool, hook or command can read or change these settings. |

Errors are fixed codes only: no paths, stack traces or settings text.

## Semantics
Missing settings = Ruby's installed behaviour ("Current (installed)"); nothing is selected implicitly. Levels never
exceed 12 weekday / 6 weekend / 3 per hour counted texts (gap >= 30 min); reserved brief/plan/digest unchanged;
overnight silence, bands, grants, sources, action levels, never-list, HOLD ownership, STOP invalidation and privacy
are untouched. The page says **Loaded** only when Ruby's tick wrote `effective.json` with the saved revision+digest.

## Contracts
`/state` asks Ruby for `describe {"contract": "ruby-controls/v4"}`, then v3, then v2, then without a payload (v1),
and accepts only the pinned hashes; anything else is `contract_mismatch` and the page saves nothing. `/v5/state`
does the same for `ruby-controls/v5` and the Ideas addendum `ruby-controls/v5-ideas`; a Ruby without the v5 entry
answers `needs_v5` and the page shows only the settings board.

## Max support hours (contract v3)

* With a v3 Ruby the page shows **Max support hours**: on/off plus From / To (default 08:00–22:00, only inside
  08:00–22:00; quiet hours never change). It saves through the same preview -> Confirm save path as everything else,
  as a `ruby-controls/v3` document with `support_schedule`. The line at the top of the card comes from Ruby's status:
  "Max on now until 22:00." or "Max off now — next starts 08:00 [tomorrow]." Pause / Stop always win.
* UI fixtures: `scripts/make_ui_fixtures_v3.sh <v3-ruby> <new-root>`.

## Max support (contract v2)
* The boost is **off unless the user ticks "Turn on temporary Max support"** and confirms a save. Durations: 30 min,
  1/2/4/8 h or until 22:00, limited to describe's 15 min–8 h and to 22:00 in the bands timezone. A boost and a
  temporary change are mutually exclusive. The Confirm button appears only if Ruby's preview returned the support
  budget (numbers, expiry, restore target, `permissions_change`/`quiet_override` false); the commit carries the
  previewed digest (Ruby refuses `digest_required` otherwise).
* Without a boost the page still saves an exact `ruby-controls/v1` document, so v1 digests and rollback hold;
  "End Max support now" is a v1 save, which drops the boost.
* Saved vs effective: "Saved: …" is the settings file; the state line is Ruby's clock-evaluated
  `support_budget` (active / suspended by a hold / ended by Stop / ended at expiry / not in use / unknown), and only
  after Ruby's tick acknowledged the saved revision (before that: "not yet loaded by Ruby").
* Runtime: the next check **slot** (`next_check`) is labelled as not a promised text; the next **promised** check-in,
  open promises and recently held-back texts come from the frozen `behavior` view. Missing or invalid data is shown as
  `Unknown (<code>)`, never as "none".

## Safe onboarding: start in practice mode

Try Ruby and this page first with nothing sent on your behalf. These steps touch only the `ruby` profile.

1. Install Ruby with its default (see Ruby's own README): `rubyctl.py install`. A fresh install is **practice
   mode** (`shadow`) with every Ruby job created **paused**: Ruby prepares offers but does not text them, and nothing
   runs on a schedule until you resume the jobs; `rubyctl.py mode` shows `shadow`. Its evening digest of what it
   would have sent can only reach a messaging channel you configured, so leave messaging unconfigured while you
   explore.
2. Install this package (below) and open **Ruby Controls**. With no saved settings the page shows
   "Current (installed)" and nothing is selected for you.
3. Try a made-up plan, for example *weekdays Max 09:00–17:00, Balanced 17:00–19:00, quiet from 21:30*. Every change
   is a preview first: the page lists the effects in plain words, and nothing is saved until you press **Confirm**.
   A preview that is left or expires (120 s) saves nothing.
4. **Pause** and **Resume** take effect at once, and Pause / Stop win over every level. **Stop for today** ends at
   the next day's start.
5. Goals, Steering and Ideas use the same preview → Confirm path. Goals stay read-only until Ruby's goals switch is
   on (Controls never turns it on). Ideas never installs, schedules or runs anything unless you approve the named
   schedule; a custom routine's words are stored and shown, never run.
6. When you are ready, leave practice mode only through Ruby's own named opt-ins: `rubyctl.py install --live` on a
   fresh install, or `rubyctl.py mode pilot` plus resuming Ruby's paused jobs on an existing one. This page never
   changes Ruby's mode, permissions, sources or grants.

## Time zone
Every time on this page (Max support hours, quiet hours, boosts "until 22:00", Stop for today) is a wall-clock time on
Ruby's runtime clock — `America/New_York` unless the operator set `RUBY_TZ` or wrote `clock.json` in Ruby's data dir
(`rubyctl.py status` prints it). Ruby refuses a settings document with any other `hours.timezone`
(`invalid:hours_timezone`), so re-save the page after changing the clock.

## Tests
All suites use synthetic data only and run offline (`RUBY_NO_NETWORK=1`).

* `scripts/run_backend_tests.sh <ruby-candidate> <new-synthetic-root>` — real host app, real route/guard/mount, Ruby
  entry + real tick, two launch profiles (`ruby` and a non-Ruby profile named `assistant`). HOME, TMPDIR,
  HERMES_HOME, the kanban home, the gateway lock dir and the runtime dir all live inside the synthetic root.
  `HERMES_CORE` = the Hermes checkout (default `~/.hermes/hermes-agent`), `HERMES_TEST_PY` = an interpreter with its
  test dependencies (default its venv). `RC_RUBY_WORKTREE=1` takes the Ruby entries from the candidate's working
  tree instead of its git `HEAD`.
* `scripts/run_ui_tests.sh` — node:test + jsdom + the host Desktop's React 19 (read only from `HERMES_CORE`);
  fixtures from the real Ruby entry (`scripts/make_ui_fixtures*.sh`).
* `scripts/harness/` and `tests/ui/render/` — disposable real-host smoke and render harnesses (not shipped),
  including `run_plugin_host_probe.sh <ruby-candidate> <install-package> <new-root>`: a non-Ruby launch profile
  serving `?profile=ruby` through the Ruby profile's real plugin host child process.

## Install package vs source
The install package is ONLY the files in `scripts/package_files.txt`, built from a clean git HEAD by
`scripts/make_package.sh <out.tar.gz>` (top-level `ruby-controls/`). Tests, harnesses and `scripts/` are
source-only. `RC_PACKAGE=<tar.gz> scripts/run_backend_tests.sh …` runs the backend suite against that exact package.

## Install / rollback
Install requires BOTH: (1) a Ruby release that ships `scripts/ruby_controls.py` + `ruby/controls.py` (and, for
Goals / Ideas / Steering / Activity, `scripts/ruby_controls_goals.py`), installed with Ruby's `rubyctl.py`, and
(2) copying this package to `<HERMES_HOME>/profiles/ruby/plugins/ruby-controls` and adding `ruby-controls` to that
profile's `plugins.enabled`, then Desktop Capabilities → Plugins → Rescan/enable, and a restart of the process
serving the Ruby profile's plugin routes. Without a saved settings file Ruby behaves exactly as before. Rollback:
remove `workspace/controls/settings.json` (Ruby returns to installed behaviour at its next tick), disable/remove the
plugin, and use Ruby's `rubyctl.py` to return to the previous release.

## Native Windows (backend port, preview)
The backend runs the same code on Windows with Windows rules where POSIX ones do not apply: a junction, mount point
or any other reparse point counts as a link everywhere a symlink is refused; Ruby's entries get a minimal Windows
environment (`SYSTEMROOT` / `WINDIR`, the system `PATH`, the host user's own `TEMP` / `TMP`, never a dir inside the
profile) and run as `python.exe -I -B -X utf8` without a console window; the v5 store snapshot is taken into the
user's temp dir and loaded into memory before that private copy is removed. Install and check without a shell:

* `python scripts\install_package.py --profile-home <HERMES_HOME>\profiles\ruby [--package <tar.gz>] [--dry-run]` —
  copies exactly `scripts/package_files.txt` byte for byte, refuses linked profile paths, an existing install and
  contract texts that differ from their pins (for example a CRLF checkout: check out with LF).
* `python scripts\offline_check.py --profile-home <same>` — read-only, offline: package files, pins, enablement,
  scope, the child interpreter (`zoneinfo` / `tzdata`, `sqlite3`), Ruby's `describe` / `status` and v5 status.
* `python scripts\run_windows_backend_tests.py <new-root>` — the isolated backend tests (`tests_windows/`, no host
  app or FastAPI needed; Ruby's real entries as child processes). They also run on POSIX.

Windows file locking is included. See the [Windows guide](../docs/WINDOWS.md) for what was tested.

## License
Ruby Controls is released under the MIT License. See [LICENSE](LICENSE), a byte copy of the repository's root
`LICENSE`; it is part of the install package (`scripts/package_files.txt`). Hermes Agent, the host Desktop's React and
the Python packages the backend uses from the host (FastAPI, Starlette; Uvicorn for the harness) are separate works
under their own licences and are not part of the package. See [../DEPENDENCIES.md](../DEPENDENCIES.md).
