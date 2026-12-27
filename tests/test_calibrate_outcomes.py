"""The outcome loop, and the two things it must never do.

`Calibration.adjust` enforced its bounds and journaled every change for a week
and nothing ever called it. Disclosed-but-dead code is worse than absent code:
the disclosure reads as a feature, and the reviewer who checks finds a mechanism
that has never run. This is the caller.

Two properties matter more than the arithmetic.

**It only ever raises.** Disagreement is observable. A delta tier one declined
that actually mattered is invisible to tier two. Each step needs evidence
specific to the current bar. The journal fixtures below are synthetic.

**It writes nothing to the journal.** A review entry carries no actions and no
error, which is exactly the shape `ledger.summarise` counts as restraint. One per
cycle would raise the single number this project asks to be judged on, once per
cycle, forever. Same trap publisher.py records for its receipts, and the same
answer: it rides in the cycle report instead.
"""

from __future__ import annotations

import asyncio

import pytest

from corner_watchdog.calibrate import MIN_EVIDENCE, outcomes_from, review
from corner_watchdog.schema import Calibration, Counts, JournalEntry, Snapshot, Tier1Verdict, Tier2Decision


def entry(significant=True, actions=None, tier2=True, error=None, slug="a", bar=15, change=15):
    e = {
        "slug": slug,
        "trigger": "cron",
        "runId": "synthetic",
        "tier1": {
            "significant": significant, "reason": "x", "basis": "triage", "byRule": False,
            "reports311Bar": bar, "reports311Change": change,
        },
        "actions": actions or [],
        "intents": [],
    }
    if tier2:
        e["tier2"] = {"reasoning": "y", "actions": actions or []}
    if error:
        e["error"] = error
    return e


def journal(escalations, declined, **kw):
    rows = [entry(actions=["rescore"], slug=f"c{i}", **kw) for i in range(escalations - declined)]
    rows += [entry(actions=[], slug=f"d{i}", **kw) for i in range(declined)]
    return rows


# ============================================================== the evidence floor

def test_it_refuses_on_thin_evidence_and_says_the_bar():
    r = review(journal(5, 4), Calibration())
    assert r.adjusted is False
    assert f"needs {MIN_EVIDENCE}" in r.reason
    assert "decision about the evidence, not a step that was skipped" in r.reason


def test_five_eligible_escalations_still_fall_below_the_floor():
    r = review(journal(5, 1), Calibration())
    assert r.escalations == 5
    assert r.adjusted is False


def test_with_enough_evidence_and_a_bad_rate_it_raises_the_bar():
    cal = Calibration()
    before = cal.reports_311_jump
    r = review(journal(MIN_EVIDENCE, MIN_EVIDENCE - 2), cal)
    assert r.adjusted is True
    assert cal.reports_311_jump > before
    assert r.before == before and r.after == cal.reports_311_jump


def test_a_healthy_rate_changes_nothing():
    cal = Calibration()
    before = cal.reports_311_jump
    r = review(journal(MIN_EVIDENCE, 2), cal)
    assert r.adjusted is False
    assert cal.reports_311_jump == before
    assert "did not exceed 50%" in r.reason


# ================================================================ the asymmetry

def test_it_never_lowers_a_threshold_however_good_the_rate():
    # The property the whole module turns on. A perfect rate is not evidence
    # that the bar could be lower: the deltas that would prove it were declined
    # at tier one and nothing ever looked at them again.
    cal = Calibration()
    before = cal.reports_311_jump
    for declined in (0, 1, 2):
        review(journal(MIN_EVIDENCE * 2, declined), cal)
    assert cal.reports_311_jump == before


def test_the_ceiling_still_refuses_and_the_reason_says_so():
    cal = Calibration()
    cal.reports_311_jump = 40  # the top of its bounds
    r = review(journal(MIN_EVIDENCE, MIN_EVIDENCE - 1), cal)
    assert r.adjusted is False
    assert "ceiling refused" in r.reason


# ================================================================== the evidence

def test_a_broken_deliberation_is_not_evidence_that_tier_one_was_wrong():
    rows = journal(MIN_EVIDENCE, MIN_EVIDENCE - 1, error="publish permanently_failed")
    out = outcomes_from(rows)
    assert out.escalations == 0, "the agent must not tune itself away from its own bugs"


def test_an_escalation_the_budget_stopped_carries_no_verdict():
    rows = [entry(actions=[], tier2=False) for _ in range(MIN_EVIDENCE)]
    assert outcomes_from(rows).escalations == 0


def test_tier_two_agreeing_and_being_budget_blocked_is_not_a_decline():
    """Tier two chose to act and the daily action budget refused every action.

    That is agreement stopped by money, not tier two declining the escalation.
    Counting it as a decline would let a starved action budget, rather than
    tier two's own judgment, argue for raising the threshold -- and with enough
    of these entries `review` would raise the bar on evidence that never spoke
    to whether tier one's escalations were any good.
    """
    rows = []
    for i in range(MIN_EVIDENCE):
        e = entry(actions=[], slug=f"blocked{i}")
        e["intents"] = ["daily action budget spent; wanted to rescore"]
        rows.append(e)

    out = outcomes_from(rows)
    assert out.escalations == MIN_EVIDENCE
    assert out.declined_at_tier_two == 0

    r = review(rows, Calibration())
    assert r.escalations == MIN_EVIDENCE
    assert r.decline_rate == 0
    assert r.adjusted is False, (
        "a 100 percent 'decline' rate made entirely of budget-blocked acts must "
        "not raise the threshold; nothing here says tier one escalated too much"
    )


def test_a_decline_at_tier_one_is_not_an_outcome():
    rows = [entry(significant=False) for _ in range(MIN_EVIDENCE)]
    assert outcomes_from(rows).escalations == 0


# ============================================================== the restraint rate

def test_a_cycle_writes_no_journal_entry_for_the_review(tmp_path):
    """The one that would have shipped. Caught by the rehearsal containment tests."""
    from corner_watchdog.runner import run_cycle
    from corner_watchdog.store import LocalJsonStore

    store = LocalJsonStore(tmp_path / "state")
    before = len(store.read_journal())
    report = asyncio.run(
        run_cycle([], state_dir=tmp_path / "state", outbox_dir=tmp_path / "outbox")
    )
    assert report.calibration, "the review still has to be reported"
    assert report.calibration["adjusted"] is False
    assert len(store.read_journal()) == before, (
        "a review entry has no actions and no error, which the ledger counts as "
        "restraint, so one per cycle would raise the headline number forever"
    )


# ======================================================== evidence for one step

def test_replaying_a_mandatory_severe_injury_batch_cannot_tune_311():
    # Previously these same twenty declines took the bar from 15 to 40
    # across five reviews, even if the city never changed another count.
    rows = journal(MIN_EVIDENCE, MIN_EVIDENCE)
    for row in rows:
        row["tier1"] = {"significant": True, "byRule": True, "basis": "rule_severe"}
    cal = Calibration()
    for _ in range(5):
        result = review(rows, cal)
        assert not result.adjusted
        assert result.escalations == 0
        assert result.to_dict()["declineRate"] is None
        assert result.to_dict()["excluded"] == {"outsideTriage": MIN_EVIDENCE}
    assert cal == Calibration()
    assert outcomes_from(rows).escalations == MIN_EVIDENCE  # still visible in the raw diagnostic


@pytest.mark.parametrize(("change", "eligible"), [
    (14, False), (15, True), (-15, True), (19, True), (-19, True), (20, False), (21, False),
])
def test_only_the_band_that_would_change_is_evidence(change, eligible):
    result = review(journal(MIN_EVIDENCE, MIN_EVIDENCE, change=change), Calibration())
    assert result.adjusted is eligible
    assert result.escalations == (MIN_EVIDENCE if eligible else 0)
    assert result.excluded == ({} if eligible else {"outsideStep": MIN_EVIDENCE})


def test_clamped_last_step_leaves_a_swing_at_the_ceiling_alone():
    cal = Calibration(reports_311_jump=38)
    rows = journal(MIN_EVIDENCE, MIN_EVIDENCE, bar=38, change=39)
    rows.append(entry(bar=38, change=40))
    result = review(rows, cal)
    assert result.adjusted
    assert result.proposed == result.after == 40
    assert cal.history[0]["requested"] == 43
    assert result.excluded == {"outsideStep": 1}
    assert "38 to 39" in cal.history[0]["evidence"]


@pytest.mark.parametrize(("total", "declines", "move"), [
    (19, 19, False), (20, 9, False), (20, 10, False), (20, 11, True), (21, 11, True),
])
def test_distinct_evidence_floor_and_strict_majority(total, declines, move):
    result = review(journal(total, declines), Calibration())
    assert result.escalations == total
    assert result.decline_rate == declines / total
    assert result.adjusted is move


def test_missing_legacy_or_corrupted_fields_cannot_be_read_as_declines():
    rows = journal(MIN_EVIDENCE - 1, MIN_EVIDENCE - 1)
    legacy = entry()
    del legacy["tier1"]["reports311Bar"]
    partial = entry()
    del partial["tier2"]["actions"]
    rows += [
        legacy, partial, entry(bar="15"), entry(change=True), entry(bar=10, change=15),
        entry(slug=" "), {**entry(), "runId": None},
        {**entry(), "trigger": "rehearsal"}, {**entry(), "trigger": "backfill"},
        {**entry(), "intents": None}, {**entry(), "actions": {}},
        {**entry(), "tier2": {"actions": [], "reasoning": "  "}}, entry(actions=[None]),
    ]
    result = review(rows, Calibration())
    assert not result.adjusted
    assert result.escalations == MIN_EVIDENCE - 1
    assert result.excluded == {
        "noIsolated311Evidence": 3, "incompleteOutcome": 5,
        "missingIdentity": 2, "unverifiedTrigger": 2, "differentBar": 1,
    }
    assert result.escalations + sum(result.excluded.values()) == len(rows)


def test_redelivery_counts_once_and_a_conflict_counts_neither_in_either_order():
    rows = journal(MIN_EVIDENCE - 1, MIN_EVIDENCE - 1)
    rows += [{**rows[0], "ts": "later"} for _ in range(3)]
    result = review(rows, Calibration())
    assert result.escalations == MIN_EVIDENCE - 1
    assert result.excluded == {"duplicate": 3}
    assert not result.adjusted

    rows += [entry(slug="same"), entry(slug="same", actions=["rescore"])]
    rows += [entry(slug="other"), entry(slug="other", change=-15)]
    result = review(rows, Calibration())
    assert result == review(list(reversed(rows)), Calibration())
    assert result.excluded == {"duplicate": 3, "conflict": 4}
    assert not result.adjusted

    rows.append({**rows[0], "runId": "another-sweep"})
    assert review(rows, Calibration()).adjusted


def test_311_evidence_stays_internal_to_the_journal():
    record = JournalEntry(
        ts="2026-08-20T00:00:00Z", slug="a", name="A", delta="synthetic",
        trigger="manual", tier1=Tier1Verdict(
            significant=True, reason="x", reports_311_bar=15, reports_311_change=-17,
        ),
    )
    assert record.to_ingest_payload()["tier1"] == {"significant": True, "reason": "x", "byRule": False}
    assert record.to_dict()["tier1"]["reports311Change"] == -17
    assert record.to_dict()["tier1"]["reports311Bar"] == 15


def test_a_quiet_sweep_cannot_reuse_the_previous_steps_outcomes(tmp_path, monkeypatch):
    """Synthetic snapshots through observer, JSON bus, actor, journal and persisted calibration."""
    from corner_watchdog.brains import RuleDecider
    from corner_watchdog.runner import run_cycle
    from corner_watchdog.store import LocalJsonStore

    async def decline(*args, **kwargs):
        return Tier2Decision(reasoning="Synthetic decline.")

    monkeypatch.setattr(RuleDecider, "decide", decline)
    store = LocalJsonStore(tmp_path / "state")
    mixed = ["injury", "district", "withdrawal", "fatal"]
    slugs = [f"c{i}" for i in range(MIN_EVIDENCE)] + mixed
    corners = [{"slug": slug, "name": slug} for slug in slugs]
    for slug in slugs:
        store.put_snapshot(Snapshot(slug, slug, Counts(collisions_5y=1, reports_311_3y=60, district=1)))

    class SyntheticSweep:
        def __init__(self, swing) -> None:
            self.swing = swing

        def describe(self) -> str:
            return "synthetic"

        async def fetch_all(self, corners):
            return [
                Snapshot(slug, slug, Counts(
                    collisions_5y={"injury": 2, "withdrawal": 0}.get(slug, 1),
                    fatal_5y=int(slug == "fatal"),
                    district=2 if slug == "district" else 1,
                    reports_311_3y=60 - self.swing,
                ))
                for slug in slugs
            ]

    def cycle(swing, run_id):
        return asyncio.run(run_cycle(
            corners, store=store, run_id=run_id, outbox_dir=tmp_path / "outbox",
            fetcher=SyntheticSweep(swing),
        )).calibration

    first = cycle(15, "first")
    assert first["escalations"] == MIN_EVIDENCE
    assert first["excluded"] == {"noIsolated311Evidence": 3, "outsideTriage": 1}
    assert first["after"] == 20
    entries = store.read_journal()
    assert entries[0]["tier1"]["reports311Change"] == -15
    assert all("reports311Bar" not in e["tier1"] for e in entries if e["slug"] in mixed)

    quiet = cycle(15, "quiet")
    assert quiet["escalations"] == 0
    assert quiet["excluded"]["differentBar"] == MIN_EVIDENCE
    assert store.get_calibration().reports_311_jump == 20
    assert len(store.get_calibration().history) == 1

    fresh = cycle(35, "fresh")
    assert fresh["after"] == 25
    assert fresh["excluded"]["differentBar"] == MIN_EVIDENCE
    assert len(store.get_calibration().history) == 2
