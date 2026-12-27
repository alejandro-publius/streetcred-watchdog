"""The actor half: deliberate on what was escalated, then act or decline.

It receives an envelope off the bus and nothing else. No store reads for extra
context, no reaching back into the observer, because on Cloud Run it is a
separate service behind a push subscription and anything not in the envelope is
not available to it. Keeping that discipline locally is the only way the local
run says anything true about the deployed one.

Declines land in the journal in exactly the same shape as actions, with the same
fields and the same prominence. That is not a stylistic choice. If a decline
were journaled more thinly than an action, the diary would quietly become a
highlight reel again by way of the schema.
"""

from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass, field
from typing import Any

from .budget import ActionBudget, Cost, TokenBudget
from .ports import Actuator, Decider, DeliberationError, DeliberationRequest, Store
from .schema import Counts, Delta, JournalEntry, Tier1Verdict, Tier2Decision


@dataclass
class ActorResult:
    deliberated: int = 0
    acted: int = 0
    declined: int = 0
    blocked: int = 0
    # Deliberations that produced no decision at all. Kept apart from `declined`
    # for the same reason the ledger keeps them apart: an agent that broke and an
    # agent that chose to do nothing both end with an empty actions list, and
    # only one of them is restraint.
    errored: int = 0
    actions_taken: list[str] = field(default_factory=list)
    intents: list[str] = field(default_factory=list)
    artefacts: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "deliberated": self.deliberated,
            "acted": self.acted,
            "declined": self.declined,
            "blocked": self.blocked,
            "errored": self.errored,
            "actions_taken": self.actions_taken,
            "intents": self.intents,
            "artefacts": self.artefacts,
        }


def _delta_from_wire(d: dict[str, Any]) -> Delta:
    return Delta(
        slug=d.get("slug", ""),
        name=d.get("name", ""),
        new_collisions=int(d.get("new_collisions") or 0),
        new_fatal=int(d.get("new_fatal") or 0),
        new_severe=int(d.get("new_severe") or 0),
        reports_311_change=int(d.get("reports_311_change") or 0),
        district_changed=bool(d.get("district_changed")),
        empty=bool(d.get("empty", True)),
        unreliable=bool(d.get("unreliable", False)),
        note=d.get("note", ""),
    )


def _counts_from_wire(d: dict[str, Any]) -> Counts:
    return Counts(
        collisions_5y=int(d.get("collisions_5y") or 0),
        fatal_5y=int(d.get("fatal_5y") or 0),
        severe_5y=int(d.get("severe_5y") or 0),
        reports_311_3y=int(d.get("reports_311_3y") or 0),
        district=d.get("district"),
    )


class Actor:
    def __init__(
        self,
        store: Store,
        decider: Decider,
        actuator: Actuator,
        budget: ActionBudget,
        *,
        degraded: str | None = None,
        run_id: str | None = None,
        tokens: TokenBudget | None = None,
    ) -> None:
        self.tokens = tokens or TokenBudget()
        self.run_id = run_id
        self.store = store
        self.decider = decider
        self.actuator = actuator
        self.budget = budget
        self.degraded = degraded
        self.result = ActorResult()

    async def handle(self, envelope: dict[str, Any]) -> None:
        corner = envelope.get("corner") or {}
        delta = _delta_from_wire(envelope.get("delta") or {})
        counts = _counts_from_wire(envelope.get("counts") or {})
        t1 = envelope.get("tier1") or {}
        tier1 = Tier1Verdict(
            significant=bool(t1.get("significant")),
            reason=t1.get("reason", ""),
            confidence=t1.get("confidence"),
            by_rule=bool(t1.get("byRule")),
            basis=t1.get("basis"),
            # Carried across the bus rather than re-derived. The actor has no way
            # to know which tier one implementation ran, and the entries that
            # cross this boundary are exactly the ones a model most likely
            # decided, so dropping the label here would lose it on the only
            # entries where it is interesting.
            decided_by=t1.get("decidedBy"),
            reports_311_bar=t1.get("reports311Bar"),
            reports_311_change=t1.get("reports311Change"),
        )

        projected = Cost.for_tiers("tier2")
        if not self.tokens.take(projected):
            # Not deliberated, not declined. Nothing looked at it, and the entry
            # has to say that rather than let an unspent thought read as restraint.
            note = self.tokens.exhausted_note("deliberation")
            self.result.intents.append(note)
            self.store.append_journal(
                JournalEntry(
                    ts=_now(), slug=corner.get("slug"), name=corner.get("name"),
                    delta=envelope.get("delta_summary") or delta.summary(),
                    trigger=envelope.get("trigger", "manual"), tier1=tier1,
                    intents=[note], degraded=self.degraded,
                    run_id=envelope.get("runId") or self.run_id,
                    cost=Cost().to_dict(),
                )
            )
            return

        self.result.deliberated += 1

        # The ADK decider enforces the daily action budget and the injection
        # screen inside its own callbacks, and writes the journal entry where the
        # decision is signed. It needs the corner, the trigger and tier one's
        # verdict to do that, none of which the Decider protocol carries, so they
        # are handed over here rather than by widening the protocol and dragging
        # the ADK's shape onto the deterministic stand-in.
        handshake = getattr(self.decider, "begin", None)
        if callable(handshake):
            handshake(
                DeliberationRequest(
                    slug=corner.get("slug"),
                    name=corner.get("name"),
                    delta_summary=envelope.get("delta_summary") or delta.summary(),
                    trigger=envelope.get("trigger", "manual"),
                    tier1=tier1,
                    degraded=self.degraded,
                    run_id=envelope.get("runId") or self.run_id,
                    cost=_merge_cost(envelope.get("cost"), projected),
                )
            )

        try:
            decision: Tier2Decision = await self.decider.decide(delta, corner, counts, tier1.reason)
        except DeliberationError as e:
            # Journaled, not swallowed and not converted. The entry carries an
            # `error` field, which is what keeps the ledger from counting it as a
            # decline, and it is written here rather than raised out of the sweep
            # because one broken deliberation must not end the morning for the
            # other twenty four corners.
            self.result.errored += 1
            self.store.append_journal(
                JournalEntry(
                    ts=_now(),
                    slug=corner.get("slug"),
                    name=corner.get("name"),
                    delta=envelope.get("delta_summary") or delta.summary(),
                    trigger=envelope.get("trigger", "manual"),
                    tier1=tier1,
                    degraded=self.degraded,
                    run_id=envelope.get("runId") or self.run_id,
                    cost=_merge_cost(envelope.get("cost"), projected),
                    error=str(e),
                )
            )
            return

        outcome = getattr(self.decider, "outcome", None)
        guarded = bool(getattr(outcome, "journaled", False))

        if guarded:
            # The callbacks already spent the budget and wrote the entry. Running
            # the budget again here would charge twice for one decision, and
            # writing again would put two records in an append-only file for one
            # deliberation.
            taken = list(outcome.taken)
            intents = list(outcome.intents)
            for action in taken:
                artefact = await self._run(action, corner, counts, delta, decision.reasoning)
                if artefact:
                    self.result.artefacts.append(artefact)
        else:
            taken = []
            intents = []
            for action in decision.actions:
                if not self.budget.take(action):
                    intents.append(ActionBudget.intent_for(action))
                    continue
                artefact = await self._run(action, corner, counts, delta, decision.reasoning)
                taken.append(action)
                if artefact:
                    self.result.artefacts.append(artefact)

        if taken:
            self.result.acted += 1
        elif intents:
            # It chose to act, or wanted to think, and a budget refused. Counting
            # either as a decline would let an exhausted budget inflate the
            # restraint rate.
            self.result.blocked += 1
        elif decision.actions:
            self.result.blocked += 1
        else:
            self.result.declined += 1
        self.result.actions_taken.extend(taken)
        self.result.intents.extend(intents)

        if guarded:
            return

        self.store.append_journal(
            JournalEntry(
                ts=_now(),
                slug=corner.get("slug"),
                name=corner.get("name"),
                delta=envelope.get("delta_summary") or delta.summary(),
                trigger=envelope.get("trigger", "manual"),
                tier1=tier1,
                tier2=decision,
                actions=taken,  # type: ignore[arg-type]
                intents=intents,
                degraded=self.degraded,
                run_id=envelope.get("runId") or self.run_id,
                cost=_merge_cost(envelope.get("cost"), projected),
            )
        )

    async def _run(
        self, action: str, corner: dict[str, Any], counts: Counts, delta: Delta, reasoning: str
    ) -> str | None:
        if action == "rescore":
            return await self.actuator.rescore(corner, counts, reasoning)
        if action == "regenerate_letter":
            return await self.actuator.regenerate_letter(corner, counts, delta, reasoning)
        if action == "reaudit_imagery":
            return await self.actuator.reaudit_imagery(corner, counts, delta, reasoning)
        if action == "flag":
            return await self.actuator.flag(corner, reasoning)
        # An action the actuator does not implement is a bug in the decider, and
        # silently ignoring it would hide that bug behind a clean-looking run.
        raise ValueError(f"decider returned an action with no actuator verb: {action!r}")


def _merge_cost(tier1_cost: dict[str, Any] | None, tier2: Cost) -> dict[str, Any]:
    """Tier one's projection travels on the envelope; tier two's is added here."""
    if not tier1_cost:
        return tier2.to_dict()
    merged = dict(tier1_cost)
    merged["projectedPromptTokens"] = merged.get("projectedPromptTokens", 0) + tier2.projected_prompt_tokens
    merged["projectedOutputTokens"] = merged.get("projectedOutputTokens", 0) + tier2.projected_output_tokens
    merged["tiersConsulted"] = list(merged.get("tiersConsulted", [])) + list(tier2.tiers_consulted)
    merged["projectionOnly"] = merged.get("actualTokens", 0) == 0
    return merged


def _now() -> str:
    return _dt.datetime.now(_dt.UTC).isoformat(timespec="seconds")
