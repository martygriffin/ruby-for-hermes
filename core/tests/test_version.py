"""Package and plugin versions move together (S9: S8 + secret scrubbing + notes scan window = 0.9.0; S9 repair: split-secret gate = 0.9.1; S12 dream cycle = 0.10.0; live out of the box = 0.11.0; S10 acting = 0.12.0; S10 repair, generic proposed actions = 0.12.1; S13 learned need-patterns = 0.13.0; S13.1 cooldown / WORK facts / recurring repair = 0.13.1; S14 deferral signal (observe) + energy facts = 0.14.0; S14.1 live bring-up budgets = 0.14.1; S14.2 ack cooldown + related_refs + gym pattern predicates = 0.14.2; S14.3 transient-offline resilience = 0.14.3; S14.4 follow-through = 0.14.4; S14.5 learn deny list exempts the closed vocabulary = 0.14.5; S15a Daily Rhythm slots = 0.15.0; S15a.1 interrupt-equivalence guard = 0.15.1; S16b Day Driver in shadow = 0.16.0; S16c Day Driver live (ask) = 0.17.0; S17 executor authority + phone STOP / go / global budget / taint = 0.18.0; S17 R6 HOLD refuses go + collector provenance taint end-to-end = 0.18.1; S17 R7 ask before removing a conflicting Ruby block = 0.18.2; S18 endpoint readiness (readiness: router|models|none) = 0.18.3; S18 public/DNS model hosts behind allow_public_hosts (endpoint_policy on every result) = 0.19.0)."""
from __future__ import annotations

import re

from conftest import REPO
import ruby


def test_package_and_plugin_versions_consistent():
    plugin = (REPO / "plugins" / "ruby_feedback" / "plugin.yaml").read_text()
    m = re.search(r"(?m)^version:\s*([\w.\-]+)\s*$", plugin)
    assert m and m.group(1) == ruby.__version__ == "0.19.0"
