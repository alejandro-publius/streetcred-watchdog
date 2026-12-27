# What this is, in the vocabulary you already have

Six patterns, named the way they are usually named, each with the part of this
repository that implements it and the test that fails if the claim stops being
true. A pattern nobody can fail is a label, not a property, so every paragraph
below ends with what breaks.

Where the honest answer is narrower than the pattern's usual claim, the
paragraph says so rather than rounding up. Three of them are narrower.

## Sequential orchestration, and why the order is the point

The two tiers are an Agent Development Kit `SequentialAgent` over a custom
`BaseAgent` for triage and an `LlmAgent` for judgment. Sequential is not chosen
because the work happens to be ordered. It is chosen because **tier one exists
to stop tier two running**, and that is only expressible as a gate between two
stages. The gate is a `before_agent_callback` on tier two rather than
`end_invocation` on tier one, because every sub-agent runs against its own copy
of the invocation context: a triage agent that ends its own invocation does not
end the sequence, and tier two runs anyway. A callback that returns content is
checked before the second agent is entered at all, so a quiet corner costs
nothing rather than costing a little. Across the 175 evaluations in the real
journal, four would have reached tier two.
*Guarded by* `tests/test_adk_graph.py::test_a_declined_delta_never_reaches_tier_two`,
which asserts the expensive agent was never constructed, not merely that it
returned early.

## Crash recovery, from per-corner snapshots

The sweep commits each corner's snapshot to Firestore as it finishes that
corner, inside the loop, not as a batch at the end. A run that dies at corner
twelve has eleven committed baselines, and the next run diffs the remaining
corners from where it stopped rather than re-deciding the ones already settled.
The recovery property depends on a second rule that is easy to miss: an
incomplete fetch does **not** overwrite the baseline. Writing a partial snapshot
would make the next comparison read a failed read as a drop to zero, which is
the most dangerous wrong answer this system can produce, because a corner's
collisions falling to zero looks exactly like good news.
*Guarded by* `tests/test_delta.py::test_incomplete_fetch_is_not_a_drop_to_zero`
and `tests/test_diff_exhaustive.py::test_an_incomplete_snapshot_hides_even_a_fatality`.

## Human approval as a boundary, not a step

The letter is drafted in full, with the corner's real figures, and it is never
sent. `DryRunActuator` renders what would go out and opens no socket.
`LiveActuator` exists, implements the same protocol so the interface cannot rot,
and refuses every verb with a named blocker; it does not read the credential at
all, because a module that reads a token in order to decline to use it is one
edit from using it. This is a boundary rather than an approval step: there is no
"approve" button that would flip it, and turning it on is a code change that has
to pass the same gate as any other. `flag` is a first-class tool beside the
four actions, so asking for a human is a decision the agent can make and sign,
not an absence of one.
*Guarded by* an import rule in `tools/check.sh` asserting the decision path
never imports `ingest.py`, plus the refusal tests on every `LiveActuator` verb.

## Idempotency, at four different layers

Each of these solves a different double-write, and none of them substitutes for
another. **Skip-existing**: a corner whose frame is already cached and whose tier
does not warrant an audit short-circuits without regenerating imagery.
**Hash coherence**: a before-and-after pair is served only when both halves carry
the same `frameSha`, so a refreshed source photograph cannot silently pair
today's before with yesterday's after. **Append-only journal**: entries are
written with `create()` rather than `set()`, so a retried write fails instead of
overwriting a decision. **Duplicate-id rejection**: every published decision
carries a stable `decisionId` built from the run, the corner and the timestamp,
and StreetCred accepts the first and answers a repeat with `duplicate: true`,
which the publisher counts as success rather than failure, because a second
landing means the first one worked.
*Guarded by* `a duplicate decision id is accepted once and stored once` and
`republishing the same render cannot duplicate the state` in the StreetCred
suite, and `test_a_duplicate_is_a_success_not_a_failure` here.

## Memory, which is not the same as persistence

Persistence is writing state down. Memory is state that changes what happens
next, and only some of what this agent stores does that. **Snapshots are memory**:
there is no decision without them, because the thing being judged is the
difference between what the city says now and what the agent itself recorded
last time, and a corner with no stored baseline is journaled as a first sighting
rather than as no change. **Calibration is memory**: the thresholds tier one
judges against are read from the store on every corner, they persist across
runs and processes, and they are bounded so no single week can move them past a
floor or a ceiling.

One thing commonly grouped here is **not** memory in this build. The streak and
the per-corner history are computed from the journal for the ledger to render;
nothing reads them to decide anything.

### Which decisions can change the 311 threshold?

In a synthetic regression case, tier two declined 20 mandatory severe-injury
escalations. Repeating the same review five times used to push the unrelated
311 threshold from 15 to its ceiling of 40. The record contained no evidence
about 311. Now the threshold stays at 15.

`calibrate.review` considers one upward step of at most 5 per cycle. At the
default threshold of 15, only absolute swings of 15 through 19 would cross
from escalation to decline under the proposed rule. A swing of 20 would
still qualify. The observer records the signed `tier1.reports311Change` and
the decision-time `tier1.reports311Bar` only when 311 was the sole change
in the snapshot counts. These fields travel with the escalation to the
journal and stay out of the public diary payload.

The review requires at least 20 eligible decisions and a strict majority of
declines. It uses successful two-tier decisions from manual, cron and hourly
sweeps. Each run ID and corner slug counts once. Manual run IDs include a
UUID for the invocation and the cycle number, so separate commands keep
their own evidence and dry-run outboxes. A redelivered message keeps its
original ID. Conflicting signals or choices among eligible repeats
disqualify the group. A requested
action blocked by the budget still counts as agreement. Earlier bars,
mixed changes and legacy entries without provenance cannot support a step.
The original five reported outcomes remain part of the historical record.

Check `calibration` in the cycle report for the eligible count
(`escalations`), `declinedAtTierTwo`, `declineRate` (null without evidence),
`excluded` counts by reason, and the threshold before, proposed and after.
Errors and cases that never reached tier two fall outside this comparison.
The review adds no entry to the restraint ledger.

**Limits.** This measures disagreement between tiers. A model can depart
from the suggested threshold, repeated observations can be correlated and
tier two never sees missed escalations. The policy cannot estimate accuracy
or the impact of raising the threshold on public safety. The review assumes
the usual raise-only history and uses the journal window returned by the store.

Run the synthetic regression cases offline with
`python -m pytest -q tests/test_calibrate_outcomes.py tests/test_calibration.py`.

## The metric-gaming line

The headline number is a restraint rate, and a restraint rate is trivially
gamed: an agent that declines everything scores one hundred percent. That is not
a flaw to be argued away, it is the reason the number is never published alone.
Every decline is a tool call carrying its own reasoning, in the same shape an
action lands in, rendered at the same visual weight, and linked to the raw
journal record. So the claim being made is not "it restrained itself" but "here
is every occasion it did, with what it said at the time, and you can read them."
Three things are kept out of the numerator, each found by breaking the page on
purpose and reading what it then claimed. An entry that **errored** has an empty
action list and looks identical to a decline, so it is pulled out first: the
agent's own bugs must not raise its score. An entry where the decider **wanted to
act and the budget refused** is the opposite of restraint and is counted
separately. And declines settled by a **rule observing there was nothing to
compare** are split out from declines where a tier weighed a real change, because
a rate that adds them together describes a quiet city while reading as a careful
agent. The page prints that split above the number. A corner nobody looked at is
not a corner judged unimportant.
*Guarded by* `tests/test_cost.py::test_a_budget_exhausted_entry_never_counts_as_restraint`,
with the error and unjudged splits computed in `ledger.summarise` and rendered
beside the rate rather than folded into it.

The same distinction runs through `doctor`'s publish check. Its pass or fail
state answers "is it publishing now", over a 24 hour window it names in its own
output, and a separate line answers "has it ever failed to publish", over the
whole log, with the count and the date. It used to answer only the second
question and call the result a failure, which meant that after one bad batch it
could never be green again. A check that can only fail is a check people learn
to skip. Nothing is deleted and nothing is forgiven by age: an old failure stays
on the page as an old failure, which is a different claim from a current one.
*Guarded by* the window tests in `tests/test_doctor_publish.py`, mutation tested
both ways: remove the window and the historical batch fails a healthy agent
again, remove the history line and the record disappears.
