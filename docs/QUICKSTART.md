# Quickstart: practice mode

For Windows, use the [native practice preview](WINDOWS.md). The instructions below are for macOS.

This guide installs Ruby in practice mode, where Ruby prepares offers and briefs and stores them instead of sending
them. (The evening shadow digest, a review of what Ruby would have sent, is still posted in practice mode to a Telegram
chat you configured; leave Telegram unconfigured while you practise.) Start
with Part A, a throwaway Hermes home that you delete afterwards. Move on to Part B (your real `ruby` profile) only when
you are comfortable with the commands and with [RECOVERY.md](RECOVERY.md).

Run every command from the repository root (the directory that contains `core/` and `controls/`).

## Before you start

- macOS with Hermes installed.
- `rubyctl.py` must run under Hermes' own Python, because it uses Hermes' cron store API and PyYAML:

  ```
  HERMES_PY=~/.hermes/hermes-agent/venv/bin/python
  "$HERMES_PY" --version          # 3.11 or newer
  ```

  If Hermes lives somewhere else, point `HERMES_PY` at its venv and set `HERMES_AGENT_DIR` to the Hermes checkout.
- Install runs one Hermes CLI command for you: `hermes plugins enable ruby_feedback`, with `HERMES_HOME` set to the
  `ruby` profile only. `RUBY_HERMES_BIN` overrides which `hermes` binary is used.

## Part A: practice in a throwaway Hermes home

For a **no-install preview**, try the [sample briefing](../demo/README.md) instead. Steps 1–2 below only prepare a temporary profile and preview the install. **Stop before step 3** if you want to avoid dependency changes. The temporary profile is not a sandbox: enabling the plugin can update your installed Hermes dependency environment and download files. Use a separate test installation for a fully isolated rehearsal.

1. Create the throwaway home and an empty `ruby` profile directory in it:

   ```
   SANDBOX="$(cd "$(mktemp -d "${TMPDIR:-/tmp}/ruby-practice.XXXXXX")" && pwd -P)"
   mkdir -p "$SANDBOX/hermes/profiles/ruby"
   ```

   `pwd -P` matters: rubyctl refuses a Hermes home reached through a symbolic link (`REFUSED: redirected Hermes
   home`), and macOS temporary directories sit under `/var`, which is one. Without the profile directory, install
   refuses with `REFUSED: profile 'ruby' does not exist`.

2. See what install would do. Nothing is written:

   ```
   "$HERMES_PY" core/rubyctl.py install --dry-run --hermes-home "$SANDBOX/hermes"
   ```

   The plan ends with the config line `mode shadow (practice mode, install default; ...)` and three jobs
   (`[ruby] Tick`, `[ruby] Shadow digest`, `[ruby] Dream`), each `PAUSED until explicit opt-in`.

3. Install:

   ```
   "$HERMES_PY" core/rubyctl.py install --hermes-home "$SANDBOX/hermes"
   ```

   Expect `jobs: created PAUSED (practice default)`, `hold: off`, `mode shadow (ramp week1; set by install-default
   ...)`, `plugin ruby_feedback: enabled` and finally `VERIFY OK`.

   If you see `plugin enable failed` or `VERIFY FAILED`, stop here. Files and paused jobs may already exist. Keep them paused. To remove the partial practice install, preview with `"$HERMES_PY" core/rubyctl.py uninstall --dry-run --hermes-home "$SANDBOX/hermes"`, check that it targets the temporary profile, then repeat without `--dry-run`.

4. Look around (all read-only):

   ```
   "$HERMES_PY" core/rubyctl.py status --hermes-home "$SANDBOX/hermes"
   "$HERMES_PY" core/rubyctl.py mode --hermes-home "$SANDBOX/hermes"
   "$HERMES_PY" core/rubyctl.py rhythm status --hermes-home "$SANDBOX/hermes"
   ```

   With no Telegram credentials, `status` ends with `telegram admin check skipped: no Telegram credentials / home
   chat`. The Daily Rhythm (morning brief, midday check, wrap-up) ships `off`.

5. Run one tick by hand, the way the paused `[ruby] Tick` job would:

   ```
   P="$SANDBOX/hermes/profiles/ruby"
   HERMES_HOME="$P" "$HERMES_PY" "$P/scripts/ruby_tick.py"
   sqlite3 "$P/workspace/ruby.db" "SELECT decision, reason FROM ticks"
   ```

   With no sources and no model configured, the tick records `ran_noop|s1_skeleton` and does nothing else.

6. Practise the emergency stop (details in [RECOVERY.md](RECOVERY.md)):

   ```
   "$HERMES_PY" core/rubyctl.py hold --hermes-home "$SANDBOX/hermes"
   HERMES_HOME="$P" "$HERMES_PY" "$P/scripts/ruby_tick.py"
   sqlite3 "$P/workspace/ruby.db" "SELECT decision, reason FROM ticks"
   "$HERMES_PY" core/rubyctl.py unhold --hermes-home "$SANDBOX/hermes"
   ```

   While the hold is on, the tick records `held|HOLD` and changes nothing else.

7. Uninstall and delete the throwaway home:

   ```
   "$HERMES_PY" core/rubyctl.py uninstall --dry-run --hermes-home "$SANDBOX/hermes"
   "$HERMES_PY" core/rubyctl.py uninstall --hermes-home "$SANDBOX/hermes"
   rm -rf "$SANDBOX"
   ```

   Uninstall ends with `UNINSTALL OK: verified Ruby jobs and package removed; plugin not enabled` after archiving
   Ruby's state under `profiles/ruby/ruby-archive/removed-<timestamp>/`.

To see what a prepared morning brief looks like without connecting anything, run the [demo](../demo/README.md).

## Part B: your real `ruby` profile, still in practice mode

1. Create the profile with Hermes (`hermes profile create ruby`). Ruby never creates profiles itself.

2. Dry run, install and check. Without `--hermes-home`, rubyctl uses `~/.hermes`:

   ```
   "$HERMES_PY" core/rubyctl.py install --dry-run
   "$HERMES_PY" core/rubyctl.py install
   "$HERMES_PY" core/rubyctl.py status
   ```

   Install copies Ruby's scripts into `~/.hermes/profiles/ruby/scripts/`, creates the three jobs paused in that
   profile's cron store and enables `ruby_feedback` for that profile only. The root cron store and root plugins
   directory are never touched. A second install is refused; use `upgrade` for a newer checkout.

3. Set the time zone (optional; the default is `America/New_York`). Ruby evaluates every hour, band, quiet
   window and job schedule on one runtime clock. It resolves that clock in this order:

   1. `RUBY_TZ` — an IANA zone name in the environment of the process that runs Ruby's jobs
      (`RUBY_TZ=America/Los_Angeles`);
   2. `~/.hermes/profiles/ruby/workspace/clock.json` — `{"timezone": "America/Los_Angeles"}`;
   3. `America/New_York`.

   `"$HERMES_PY" core/rubyctl.py status` prints the resolved zone and where it came from
   (`clock America/Los_Angeles (from /…/workspace/clock.json)`). An unknown zone, or a `clock.json` that cannot be
   read, is refused (`invalid:clock_timezone`) rather than guessed. Only the zone moves: the bands, slots and quiet
   hours are wall-clock values, so they stay where they are (`08:00` is still the morning brief). A saved
   `hours` block written for a different zone is refused, so re-save it in Ruby Controls after changing the clock.

4. Configure what Ruby may read. Each file lives in `~/.hermes/profiles/ruby/workspace/`; start from the examples in
   `core/config/` (`collectors.example.json`, `router.example.json`, `judge.example.json`, ...). A missing file means
   that part is off. The model router must be on loopback or an allow-listed private IP address.

5. Let the jobs run, still in practice mode. Job ids are printed by `rubyctl.py status`:

   ```
   HERMES_HOME=~/.hermes/profiles/ruby hermes cron resume <job id>
   ```

   In practice mode Ruby still prepares and stores messages only. The evening shadow digest (what Ruby would have
   sent) can only reach a messaging channel you configured; leave Telegram unconfigured while you explore.

5. Going live is a separate decision: read "Live mode safety" in [core/README.md](../core/README.md) first, then
   `"$HERMES_PY" core/rubyctl.py mode pilot`. Going back is `mode shadow`.

## Ruby Controls (optional)

Ruby Controls is a desktop control board for the `ruby` profile. Installing it, its preview -> Confirm save flow and
its rollback are described in [controls/README.md](../controls/README.md). It never changes Ruby's mode,
permissions, sources or grants.
