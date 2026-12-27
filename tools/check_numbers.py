"""Verify that the numbers in the documentation still match the repository.

Added after the documentation drifted from the code within a single working day.
Three files quoted an evaluation count and a test count that had been true when
written and were stale by the time anyone read them. Nothing failed, nothing
warned, and the numbers were wrong on exactly the pages that ask to be trusted.

That is the same failure this whole project is written against, committed by the
project itself, which is why it is now a build step rather than a resolution.

    python tools/check_numbers.py

Each rule names the evidence its figure describes. The historical ledger and
submission do not grow when today's suite or local journal grows.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import subprocess
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


# Both artefacts come from f41240e5e01b25b070d37e1f357086e6c241d81c.
# The receipt is the full pytest collection by file at that revision.
# CONTRIBUTING.md gives the independent reproduction, including a full run.
# Pin the inputs, so a partial ledger and a matching edit to its headline
# cannot pass together. Reading text normalises CRLF in Windows checkouts.
LEDGER = "docs/ledger.html"
RECEIPT = "tools/evidence/f41240e-pytest.txt"
DIGESTS = {
    LEDGER: "2a8c2f65171d9cbfe5764f2694211af9413fe5ad8062a8a3f36f606d3991a408",
    RECEIPT: "e922c84620e01d4bd31d93c1d74a5922a2500adbe9ff442a6c4021291287f696",
}


def _read_archive(name: str) -> str:
    text = (REPO / name).read_text(encoding="utf-8")
    if hashlib.sha256(text.encode()).hexdigest() != DIGESTS[name]:
        raise ValueError(f"{name} differs from the archived evidence. See CONTRIBUTING.md to reproduce it.")
    return text


def archived_tests(text: str) -> int:
    """Sum a real pytest --collect-only -qq receipt, with one row per module."""
    counts: dict[str, int] = {}
    for line in text.splitlines():
        match = re.fullmatch(r"(tests/test_\w+\.py): ([1-9]\d*)", line)
        if not match or match[1] in counts:
            raise ValueError(f"{RECEIPT}: malformed or repeated module: {line!r}")
        counts[match[1]] = int(match[2])
    if "tests/test_server.py" not in counts:
        raise ValueError(f"{RECEIPT}: cloud tests missing from the archived collection")
    return sum(counts.values())


def ledger_facts(text: str) -> dict[str, int]:
    """Read this frozen render's escaped JSON, independently of its headline.

    The historical renderer emits one trace per article. Some records predate
    run IDs, but every sweep in this snapshot has its own timestamp and visits
    every corner once. Require that shape instead of counting HTML fragments.
    """
    journal, marker, rehearsal = text.partition('<section class="rehearsal">')
    if not marker or marker in rehearsal or not text.rstrip().endswith("</html>"):
        raise ValueError(f"{LEDGER}: incomplete ledger or missing rehearsal boundary")

    sweeps: dict[datetime, set[str]] = defaultdict(set)
    seen = set()
    by_rule = triaged = deliberated = 0
    for section, constructed in ((journal, False), (rehearsal, True)):
        records = re.findall(
            r'<details class="trace"><summary>[^<]+</summary><pre>([^<]+)</pre></details>', section
        )
        if not records or not (
            len(records) == section.count('<article class="entry ')
            == section.count('</article>') == section.count('<details class="trace">')
        ):
            raise ValueError(f"{LEDGER}: missing or incomplete journal trace")
        for raw in records:
            entry = json.loads(html.unescape(raw))
            if not isinstance(entry, dict):
                raise ValueError(f"{LEDGER}: a journal record must be an object")
            ts, slug, trigger = entry.get("ts"), entry.get("slug"), entry.get("trigger")
            instant = datetime.fromisoformat(ts) if isinstance(ts, str) else None
            tier = entry.get("tier1")
            if (
                instant is None or instant.tzinfo is None
                or not isinstance(slug, str) or not slug.strip()
                or not isinstance(tier, dict) or type(tier.get("byRule")) is not bool
                or type(tier.get("significant")) is not bool
                or not isinstance(tier.get("reason"), str) or not tier["reason"].strip()
                or not isinstance(entry.get("actions"), list) or not isinstance(entry.get("intents"), list)
            ):
                raise ValueError(f"{LEDGER}: incomplete journal record")
            allowed = ("rehearsal",) if constructed else ("cron", "manual", "hourly")
            if trigger not in allowed:
                raise ValueError(f"{LEDGER}: trigger and ledger section disagree")
            if (instant, slug) in seen:
                raise ValueError(f"{LEDGER}: duplicate observation for {slug} at {ts}")
            seen.add((instant, slug))
            if constructed:
                continue
            sweeps[instant].add(slug)
            by_rule += tier["byRule"]
            triaged += not tier["byRule"]
            deliberated += bool(entry.get("tier2"))
    if not sweeps or len({frozenset(rows) for rows in sweeps.values()}) != 1:
        raise ValueError(f"{LEDGER}: incomplete sweep")
    return {
        "entries": sum(map(len, sweeps.values())), "rule_settled": by_rule,
        "triaged": triaged, "deliberated": deliberated,
    }


def live_facts() -> dict[str, int]:
    """Count dated claims from their archives and current claims from this checkout."""
    facts = ledger_facts(_read_archive(LEDGER))
    facts["submission_tests"] = archived_tests(_read_archive(RECEIPT))
    corners = len(json.loads((REPO / "data/watched.json").read_text())["corners"])

    # A partial collection is not a smaller suite, it is a broken interpreter,
    # and the difference is invisible in the output. Run under the wrong python
    # and five files fail to import: pytest prints "530 tests collected, 5 errors"
    # and exits non-zero, and a version of this function that read only the first
    # number wrote 530 into the README where 661 was true. Refuse instead. A
    # figure this file cannot stand behind must not be published as one.
    run = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "--collect-only"],
        capture_output=True, text=True, cwd=REPO,
    )
    found = re.search(r"^(\d+) tests collected in ", run.stdout, re.M)
    if run.returncode != 0 or not found:
        raise SystemExit(
            f"pytest could not collect the suite under {sys.executable}.\n"
            f"{run.stdout.strip().splitlines()[-1] if run.stdout.strip() else run.stderr.strip()}\n"
            "Run this through the project venv, .venv/bin/python, as tools/check.sh does. "
            "A count taken from a failed collection is a smaller number, not a smaller suite."
        )
    tests = int(found.group(1))

    if not re.search(r"^tests/test_server\.py::", run.stdout, re.M):
        raise ValueError('The full collection needs the cloud extra. Run pip install -e ".[dev,cloud]".')
    return {**facts, "corners": corners, "tests": tests}


# (document, fact, pattern). The pattern's first group is compared to the fact.
# Every occurrence must match; a document quoting the same fact twice with two
# different numbers is the exact drift this catches.
RULES = [
    ("README.md", "submission_tests", r"\|\s*Tests\s*\|\s*([\d,]+),"),
    # Repointed 2026-08-26. The quick-start comment used to carry the full suite
    # count beside `pip install -e ".[dev]"`, which does not install the Google
    # client libraries, so a judge following it saw 652 next to a promise of 678.
    # The pinned figure moved to the line that describes the full install; the
    # documented path now states its own number, which this rule leaves alone
    # because it is a different fact.
    ("README.md", "tests", r"then pytest -q reports the full ([\d,]+)"),
    ("README.md", "tests", r"using the dev extra and ([\d,]+) with the cloud extra"),
    ("README.md", "submission_tests", r"all ([\d,]+) tests green"),
    ("README.md", "tests", r"\|\s*`tests/`\s*\|\s*([\d,]+) of them"),
    ("README.md", "entries", r"\|\s*Evaluations journaled\s*\|\s*([\d,]+)\s*\|"),
    ("README.md", "rule_settled", r"made of: ([\d,]+) of the"),
    ("README.md", "entries", r"made of: [\d,]+ of the ([\d,]+) declines"),
    ("README.md", "triaged", r"real evaluations, tier one weighed ([\d,]+)"),
    ("README.md", "deliberated", r"Tier two received ([\d,]+)"),
    ("README.md", "entries", r"Across ([\d,]+) real evaluations"),
    ("README.md", "corners", r"\|\s*Corners watched\s*\|\s*([\d,]+)\s*\|"),
    ("docs/FAQ.md", "rule_settled", r"Almost\. ([\d,]+) of the"),
    ("docs/FAQ.md", "entries", r"Almost\. [\d,]+ of the ([\d,]+) declines"),
    ("docs/social_draft.md", "entries", r"It has made ([\d,]+) decisions"),
    ("docs/social_draft.md", "entries", r"intersections\. ([\d,]+) decisions so far"),
    # CONTRIBUTING.md used to pin the test count here. docs/COPY_MAP.md moved it
    # to a relative reference, "the full test suite", so there is no figure left
    # to check. The rule is removed rather than loosened: a pattern that matches
    # nothing would report a missing figure forever.
    ("docs/blog_draft.md", "entries", r"It has made ([\d,]+) decisions"),
    # The Devpost write-up quotes the suite size. Pinned for the same reason the
    # README's copy is: it is the figure a reader is most likely to check, and
    # the write-up is the document least likely to be reread before submission.
    ("docs/SUBMISSION.md", "entries", r"Across ([\d,]+) real evaluations"),
    ("docs/SUBMISSION.md", "submission_tests", r"([\d,]+) on the agent in"),
]



# ---------------------------------------------------------------- the scoreboard

# docs/PROGRESS.md prints a bar chart above four checklists, and the chart was
# wrong: it claimed 30 of 40 items at 75 percent while its own tables held 43
# rows and 29 done. Nobody noticed because the header and the evidence for it are
# four screens apart, which is the same distance that let every other figure in
# this repository drift. So the chart is rendered from the rows rather than
# written next to them, and this holds the two together.

PROGRESS = "docs/PROGRESS.md"

AXES = [
    ("Innovation and utility (40%)", "## Innovation and utility, 40 percent"),
    ("Architecture (30%)", "## Architecture, 30 percent"),
    ("Demo readiness (30%)", "## Demo readiness, 30 percent"),
    ("Bonuses", "## Bonuses"),
]


def _tally(block: str) -> tuple[int, int]:
    rows = [ln for ln in block.splitlines() if ln.startswith(("| done |", "| **not** |"))]
    return sum(1 for ln in rows if ln.startswith("| done |")), len(rows)


def progress_counts(text: str) -> list[tuple[str, int, int]]:
    """Each axis, counted from the checklist under it."""
    starts = [text.index(h) for _, h in AXES]
    ends = [*starts[1:], text.index("## What moves the number most")]
    return [
        (label, *_tally(text[a:b]))
        for (label, _), a, b in zip(AXES, starts, ends, strict=True)
    ]


def render_chart(text: str) -> str:
    """The bar chart, from the rows. The needs-line is prose and is preserved."""
    counts = progress_counts(text)
    old = {}
    for line in text[text.index("```") : text.index("```", text.index("```") + 3)].splitlines():
        if "needs:" in line:
            old[line.split("[")[0].strip()] = "   needs:" + line.split("needs:")[1]
        elif "nothing outstanding" in line:
            old[line.split("[")[0].strip()] = "   nothing outstanding"

    lines = []
    for label, done, total in counts:
        pct = round(100 * done / total) if total else 0
        bar = "#" * round(pct / 5) + "-" * (20 - round(pct / 5))
        lines.append(f"{label:<30}[{bar}] {pct:>3}%{old.get(label, '')}")
    lines.append("-" * 78)
    d = sum(c[1] for c in counts)
    t = sum(c[2] for c in counts)
    pct = round(100 * d / t)
    bar = "#" * round(pct / 5) + "-" * (20 - round(pct / 5))
    lines.append(f"{'OVERALL':<30}[{bar}] {pct:>3}%   {d} of {t} items")
    return "```\n" + "\n".join(lines) + "\n```"


def check_progress(fix: bool) -> list[str]:
    path = REPO / PROGRESS
    if not path.exists():
        return [f"{PROGRESS}: missing, but the scoreboard rule points at it"]
    text = path.read_text()
    start = text.index("```")
    end = text.index("```", start + 3) + 3
    want = render_chart(text)
    if text[start:end] == want:
        return []
    if fix:
        path.write_text(text[:start] + want + text[end:])
        return []
    return [f"{PROGRESS}: the bar chart disagrees with the checklists under it"]


def main(fix: bool = False) -> int:
    """Refresh current figures only. Historical evidence must pass even with --fix."""
    try:
        facts = live_facts()
    except (OSError, ValueError, KeyError) as exc:
        print(f"Cannot verify documentation: {exc}", file=sys.stderr)
        return 1
    problems: list[str] = []
    fixed = 0
    checked = 0

    for filename, fact, pattern in RULES:
        path = REPO / filename
        if not path.exists():
            problems.append(f"{filename}: missing, but a rule points at it")
            continue
        text = path.read_text()
        matches = re.findall(pattern, text)
        if not matches:
            problems.append(
                f"{filename}: no match for {fact} pattern {pattern!r}. Either the wording "
                "changed and the rule needs updating, or the figure was dropped."
            )
            continue

        if fix and fact in {"tests", "corners"}:
            def replace(match: re.Match[str], fact: str = fact) -> str:
                whole, stated = match.group(0), match.group(1)
                return whole.replace(stated, f"{facts[fact]:,}" if "," in stated else str(facts[fact]))

            updated = re.sub(pattern, replace, text)
            if updated != text:
                path.write_text(updated)
                fixed += 1
            continue

        for raw in matches:
            checked += 1
            stated = int(raw.replace(",", ""))
            if stated != facts[fact]:
                problems.append(
                    f"{filename}: says {fact} is {stated}, repository says {facts[fact]}"
                )

    problems += check_progress(fix)

    print(f"verified facts: {facts}")

    if fix:
        print(f"refreshed {fixed} current figure pattern(s)")

    print(f"{checked} stated figures checked across {len({r[0] for r in RULES})} documents")

    if problems:
        print()
        print("Documentation disagrees with the repository:")
        for p in problems:
            print(f"  {p}")
        print()
        print("Use --fix for current figures. Check dated claims against the evidence in CONTRIBUTING.md.")
        print("A number on a page that asks to be trusted is the last place a stale figure")
        print("should be allowed to sit.")
        return 1

    print("every stated figure matches")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(fix="--fix" in sys.argv))
