# Security policy

## Supported versions

Ruby for Hermes is a pre-release beta. Only the latest beta (`v0.1.0-beta.2`) receives fixes.

## Reporting a vulnerability

Please report vulnerabilities privately through the repository host's private vulnerability reporting, not in a
public issue, discussion or pull request. Include the version, the steps to reproduce and what you expected.

Reproduce with invented data. Do not send real messages, calendar entries, mail, tokens, database files or logs from
your own Ruby profile. If a real file is the only way to show the problem, describe its shape (field names, sizes,
counts) instead of attaching it.

You will get an acknowledgement, and we will agree on a disclosure date with you before anything is published.

## What Ruby is designed to do

These are the protections the code is built around. Report anything that gets around one of them.

**Practice by default.** A fresh install is in practice mode (`shadow`) with every job paused. In practice mode
offers and briefs are stored, not sent; the evening shadow digest is still posted, to a Telegram chat you
configured. Live sending needs an
explicit `rubyctl.py mode pilot` or `install --live`, and Ruby's automatic safety can only ever switch back to
practice mode, never forward to live.

**No cloud model.** The model client talks only to a loopback address, or to a private-range IP literal you list
in `allowed_hosts` (including the 100.64.0.0/10 range). DNS names other than `localhost` and public addresses are
refused at configuration time. There is no cloud fallback.

This is the default and it is what every install gets. It can be changed only by the operator, explicitly, with
`"allow_public_hosts": true` in `router.json`: then a DNS name or a public address is admitted over **https only**,
`api_key_env` (a `HERMES_PROVIDER_…_API_KEY` name, never a value) must be set, and `readiness` must be `"models"` or
`"none"` (a public endpoint has no local model-status API). Ruby then sends your prompts and the model's answers to
that host, and every run record carries `endpoint_policy: "public"` instead of `"local"` so it can be audited. With the
key absent — the default — nothing above applies and no code path can reach a public or DNS host.

**The model cannot act.** Ruby's scheduled jobs run without an agent and with no toolsets. The model returns JSON
that Ruby's own code checks against a schema. The `ruby_feedback` plugin only observes: it records reactions and
replies as labels and adds Ruby's open offers as attributed data to Ruby's own chat turns. Ruby Controls registers no
model-facing tool, hook or command.

**Every outgoing line is checked in code.** Before any cap or send, `core/ruby/validate.py` drops a line that
carries something that looks like a credential, claims Ruby did something itself, names a street address or an
employee, names a protected work place, or breaks a pointer-only rule. Learned facts never store a credential.

**Protected work lane.** Records in the `work` lane (WORK) are the most restricted: their text is never written to
another lane's stores, unmapped notes default to it, and a message built from any WORK record is sent only over
iMessage. Without an iMessage binding it is held, not sent another way.

**Stops that stick.** `HOLD` stops every tick and the digest. An SMS/RCS downgrade on iMessage writes a service stop
that refuses every send on every channel until you remove it. See [docs/RECOVERY.md](docs/RECOVERY.md).

**Profile isolation.** `rubyctl.py` installs into `<Hermes home>/profiles/ruby` only. It never touches the root cron
store or the root plugins directory, and it refuses a Hermes home reached through a symbolic link.

**Credentials.** The Telegram bot token lives in the `ruby` profile's `.env`. Ruby never prints or logs it, and
`rubyctl.py` never copies credentials.

**Untrusted content.** Mail, notes and other source text is marked untrusted, capped, and kept in memory for a single
tick. Prompts tell the model never to follow instructions inside a record. That reduces prompt injection; it does
not rule it out, which is why the checks above are in code and do not depend on the model.

## Network access

Ruby opens a connection only to what you configure:

| Destination | When |
|---|---|
| Your local model router (loopback or allow-listed private IP) | `router.json` exists |
| Telegram Bot API | Telegram credentials are in the profile `.env`: sending in live mode, the shadow digest, and a read-only group-admin check in `rubyctl.py status` / `verify` |
| Todoist API | the Todoist collector is configured (read); the optional `ruby-hands` executor, once installed and allowed past practice level, writes there |
| Open-Meteo (weather) | the weather collector is configured |
| OpenStreetMap Nominatim and OSRM (travel time) | the travel collector is configured to use them |
| The local Hermes gateway on 127.0.0.1 | look-up-only questions to other assistant profiles are configured (`asks.json`) |

Calendar, Reminders, Apple Mail and Apple Notes are read locally: Calendar and Reminders through a separate macOS
helper app that is not part of this repository, Mail's index read-only, Notes through its scripting interface. Ruby
sends no telemetry or analytics. Ruby Controls makes no network request of its own.

## Known limitations

- The schedule clock is fixed to `America/New_York` in this beta.
- The model client checks that the router is idle before each request; another client can still load a different
  model between that check and the request (a one-round-trip window, documented in `core/ruby/router.py`).
- When session scanning is enabled (`scan.json`), Ruby reads the sessions of the other Hermes profiles you list,
  read-only.
