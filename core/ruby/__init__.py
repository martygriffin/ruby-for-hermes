"""Ruby — local-first proactive assistant for Hermes. Stdlib only.

S1 foundation (store, bands, caps, tick, rollup); S2 snapshot collectors; S3 session scan + learned profile + local
router client; S4 judgment in shadow mode (wake gate, prompt, local judgment, lane validator, wait-for-busy, bench).
S5 delivery (Telegram sender + offer state machine, pilot only), shadow digest, reaction feedback + open-offer
context (``plugins/ruby_feedback``), bench export of shadow labels. S6 clarification (one question/day, look-up-only
profile asks) + group home-chat reply capture; generic external sidecar intake and ``export_v1`` views.
S7 notes collectors (Obsidian vault, Apple Notes) for the snapshot and the optional memory pass; Mnemosyne
ingestion newest-first. S8 configurable extra read-only stores (``scan.json`` ``extra_stores``, per-store source
allowlist that may admit cron briefings; lanes personal/business only). S9 outbound secret gate
(``ruby.secrets``: validator rule ``secret``, cloud asks, learned facts; the local model still sees source text) and
a 30-day notes window for the learned-profile scan (``scan_since_h``). S12 overnight dream cycle (``ruby.dream``:
replay, consolidate learned facts, connect cross-source candidates, prepare tomorrow's queue, optional generic external
stages; never sends). v0.11 live-mode safety (live is the explicit ``install --live`` opt-in, pilot at the week-1 ramp; a fresh
install is practice mode; ``ruby.safety``:
stop conditions -> HOLD + shadow, first-day guard, automatic step-down on precision; one-time onboarding line).
S10 acting (``ruby.acting`` levels practice/ask/act + undo; ``ruby.actions`` generic, code-validated
``proposed_action`` on judged offers and dream-connect candidates — no behaviour-specific acting code) with a
separate ``ruby.hands`` executor for the ``ruby-hands`` profile (text-free requests, Todoist allowlist, drift re-check).
S13 learned need-patterns (``ruby.patterns``: generic, shareable library behind a deterministic genericness validator;
dream ``learn`` stage from outcomes, missed needs and train-only gym outcomes; top-K hints in judgment;
``rubyctl patterns``) and the ruby-gym harness seams (``docs/seams.md``).
S13.1 repair: generic per-topic cooldown + feedback mutes (``ruby.cooldown``), WORK / local_only learned facts in the
output validator's WORK context, and no reschedule misses from recurring / recurrence-unknown tasks
(``rubyctl patterns reaudit``).
S15a Daily Rhythm (``ruby.rhythm``): morning brief / midday delta / early wrap as a slot type in the existing tick,
own budget, cooldown dedupe with interrupts, per-slot feedback + auto-mute; ships ``rhythm.mode = "off"``.
"""

__version__ = "0.19.0"
