"""Bounded review of the 311 escalation threshold.

A tier-two decline measures disagreement. Neither tier supplies ground truth
about a street, and tier two never sees what tier one missed. This heuristic
can only raise the bar, using decisions in the range that the proposed step
would change under the deterministic policy. A model may depart from that policy.

The observer records the bar at decision time. A new bar needs its own
evidence, even when the same journal is read again on every quiet cycle.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any

from .schema import Calibration

# A policy floor. Observations from the same street can be correlated.
MIN_EVIDENCE = 20
MAX_DECLINE_RATE = 0.5
STEP = 5


@dataclass(frozen=True)
class CalibrationReview:
    """What the outcomes said, and what was done about it."""

    escalations: int
    declined_at_tier_two: int
    adjusted: bool
    reason: str
    key: str | None = None
    before: int | None = None
    after: int | None = None
    proposed: int | None = None
    excluded: dict[str, int] = field(default_factory=dict)

    @property
    def decline_rate(self) -> float | None:
        return self.declined_at_tier_two / self.escalations if self.escalations else None

    @property
    def false_positive_rate(self) -> float | None:
        """Historical name for the observed decline share. No external labels exist."""
        return self.decline_rate

    def to_dict(self) -> dict[str, Any]:
        return {
            "escalations": self.escalations,
            "declinedAtTierTwo": self.declined_at_tier_two,
            "declineRate": self.decline_rate,
            "adjusted": self.adjusted,
            "reason": self.reason,
            "key": self.key,
            "before": self.before,
            "after": self.after,
            "proposed": self.proposed,
            "excluded": dict(self.excluded),
        }

    def summary(self) -> str:
        return self.reason


@dataclass
class Outcomes:
    """The two numbers the journal can actually support."""

    escalations: int = 0
    declined_at_tier_two: int = 0
    corners: set[str] = field(default_factory=set)
    excluded: Counter[str] = field(default_factory=Counter)


def _declined(entry: dict[str, Any]) -> bool:
    # A budget-blocked act is agreement, even when the outbox is empty.
    return not (entry["tier2"].get("actions") or entry.get("actions") or entry.get("intents"))


def _exclusion(entry: dict[str, Any], before: int, proposed: int) -> str | None:
    """Explain why a two-tier record cannot inform this particular step."""
    tier1 = entry["tier1"]
    if entry.get("trigger") not in ("cron", "hourly", "manual"):
        return "unverifiedTrigger"
    if tier1.get("basis") != "triage" or tier1.get("byRule") is not False:
        return "outsideTriage"
    bar, change = tier1.get("reports311Bar"), tier1.get("reports311Change")
    if type(bar) is not int or type(change) is not int:
        return "noIsolated311Evidence"
    if bar != before:
        return "differentBar"
    if not before <= abs(change) < proposed:
        return "outsideStep"
    if not all(isinstance(entry.get(k), str) and entry[k].strip() for k in ("runId", "slug")):
        return "missingIdentity"
    # Every journal writer records a signed choice and both execution lists.
    # A partial record must never supply a decline by default.
    reasoning = entry["tier2"].get("reasoning")
    if not isinstance(reasoning, str) or not reasoning.strip():
        return "incompleteOutcome"
    for items in (entry["tier2"].get("actions"), entry.get("actions"), entry.get("intents")):
        if not isinstance(items, list) or not all(isinstance(s, str) and s.strip() for s in items):
            return "incompleteOutcome"
    return None


def outcomes_from(
    journal: list[dict[str, Any]], *, step: tuple[int, int] | None = None,
) -> Outcomes:
    """Count judged escalations, optionally restricting them to a proposed step.

    Without a step this is the historical diagnostic across all signals.
    A review always supplies one. Errors and escalations that never reached
    tier two carry no decision and are outside both counts.
    """
    out = Outcomes()
    groups: dict[tuple[str, str], list[tuple[int, bool]]] = defaultdict(list)
    for entry in journal:
        if not isinstance(entry, dict) or entry.get("error"):
            continue
        tier1, tier2 = entry.get("tier1"), entry.get("tier2")
        if not isinstance(tier1, dict) or tier1.get("significant") is not True:
            continue
        if not isinstance(tier2, dict) or not tier2:
            continue
        if step is None:
            out.escalations += 1
            out.declined_at_tier_two += int(_declined(entry))
            if isinstance(entry.get("slug"), str) and entry["slug"]:
                out.corners.add(entry["slug"])
            continue

        why = _exclusion(entry, *step)
        if why:
            out.excluded[why] += 1
            continue
        groups[entry["runId"], entry["slug"]].append((tier1["reports311Change"], _declined(entry)))

    # One observation per corner per sweep. A redelivery can get a new
    # timestamp and even a different verdict. Never let row order settle it.
    for (_, slug), rows in groups.items():
        if len(set(rows)) != 1:
            out.excluded["conflict"] += len(rows)
            continue
        if len(rows) > 1:
            out.excluded["duplicate"] += len(rows) - 1
        out.escalations += 1
        _, declined = rows[0]
        out.declined_at_tier_two += int(declined)
        out.corners.add(slug)
    return out


def review(
    journal: list[dict[str, Any]],
    calibration: Calibration,
    *,
    min_evidence: int = MIN_EVIDENCE,
) -> CalibrationReview:
    """Read the outcomes, and move at most one threshold, upward, or refuse."""
    if min_evidence <= 0:
        raise ValueError("min_evidence must be positive")
    key = "reports_311_jump"
    before = calibration.reports_311_jump
    proposed = min(before + STEP, calibration.bounds[key][1])
    out = outcomes_from(journal, step=(before, proposed))

    def result(reason: str, *, adjusted: bool = False) -> CalibrationReview:
        return CalibrationReview(
            out.escalations, out.declined_at_tier_two, adjusted, reason,
            key=key, before=before, after=calibration.reports_311_jump,
            proposed=proposed, excluded=dict(out.excluded),
        )

    if proposed <= before:
        return result(f"{key} is already at {before} and its ceiling refused the move.")

    band = f"311-only swings of {before} to {proposed - 1} at the current bar of {before}"
    if out.escalations < min_evidence:
        return result(
            f"{out.escalations} distinct escalation(s) reached tier two for {band}. "
            f"This review needs {min_evidence} before it will move a threshold. Nothing was "
            "adjusted. That is a decision about the evidence, not a step that was skipped."
        )

    rate = out.declined_at_tier_two / out.escalations
    evidence = (
        f"Tier two declined {out.declined_at_tier_two} of {out.escalations} escalations "
        f"for {band} across {len(out.corners)} corner(s) ({rate:.1%})."
    )
    if rate <= MAX_DECLINE_RATE:
        return result(f"{evidence} The share did not exceed {MAX_DECLINE_RATE:.0%}. Nothing was adjusted.")

    moved = calibration.adjust(key, before + STEP, evidence=evidence)
    if not moved:
        return result(f"{evidence} Calibration refused the move.")
    return result(
        f"{evidence} Raised {key} from {before} to {proposed}. "
        "This measures disagreement. Missed escalations remain unobserved.",
        adjusted=True,
    )
