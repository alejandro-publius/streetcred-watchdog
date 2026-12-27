"""A fresh clone and an empty local journal must still verify the dated evidence."""

from __future__ import annotations

import importlib.util
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def checker():
    spec = importlib.util.spec_from_file_location("numbers_tool", ROOT / "tools/check_numbers.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    return tool


def test_archived_counts_are_reproducible_from_the_tracked_files(checker):
    assert checker.ledger_facts(checker._read_archive(checker.LEDGER)) == {
        "entries": 175, "rule_settled": 171, "triaged": 4, "deliberated": 0,
    }
    assert checker.archived_tests(checker._read_archive(checker.RECEIPT)) == 698


def test_broken_or_repeated_records_do_not_produce_a_plausible_count(checker):
    ledger = checker._read_archive(checker.LEDGER)
    article = re.search(r'<article class="entry .*?</article>', ledger, re.S)[0]
    for replacement, message in [
        ("", "incomplete sweep"),
        (article * 2, "duplicate observation"),
        (article.replace("</pre>", ""), "incomplete journal trace"),
        (article.replace("&quot;ts&quot;", "&quot;other&quot;"), "incomplete journal record"),
        (article.replace("&quot;cron&quot;", "&quot;rehearsal&quot;"), "section disagree"),
    ]:
        with pytest.raises(ValueError, match=message):
            checker.ledger_facts(ledger.replace(article, replacement, 1))
    with pytest.raises(ValueError, match="incomplete ledger"):
        checker.ledger_facts(ledger.split('<section class="rehearsal">')[0])
    with pytest.raises(ValueError):
        checker.ledger_facts(ledger.replace("<pre>{", "<pre>broken", 1))


def test_duplicated_or_partial_collection_receipts_are_refused(checker):
    receipt = checker._read_archive(checker.RECEIPT)
    with pytest.raises(ValueError, match="repeated module"):
        checker.archived_tests(receipt + receipt)
    with pytest.raises(ValueError, match="cloud tests missing"):
        checker.archived_tests("tests/test_one.py: 123\n")


@pytest.fixture
def scratch(checker, tmp_path, monkeypatch):
    # No .git directory and no state/. Use a synthetic three-test checkout
    # so that copying today's number into the historical claim always fails.
    for name in {r[0] for r in checker.RULES} | {
        checker.PROGRESS, checker.RECEIPT, checker.LEDGER, "data/watched.json",
    }:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, path)
    checker.REPO = tmp_path
    collection = subprocess.CompletedProcess(
        [], 0, stdout="tests/test_server.py::test_a\n3 tests collected in 0.01s\n", stderr=""
    )
    monkeypatch.setattr(checker.subprocess, "run", lambda *args, **kwargs: collection)
    return checker


def test_fix_updates_current_counts_without_touching_the_archive_or_needing_local_state(scratch):
    submission = scratch.REPO / "docs/SUBMISSION.md"
    original = submission.read_bytes()
    assert scratch.main(fix=True) == 0
    readme = scratch.REPO / "README.md"
    assert "then pytest -q reports the full 3\n" in readme.read_text()
    assert "| Tests | 698," in readme.read_text()
    assert submission.read_bytes() == original
    assert scratch.main() == 0

    (scratch.REPO / "state").mkdir()
    (scratch.REPO / "state/journal.jsonl").write_text("{}\n")
    assert scratch.main() == 0
    readme.write_text(readme.read_text().replace("reports the full 3", "reports the full 9"))
    assert scratch.main() == 1


def test_fix_still_fails_on_a_changed_submission_or_missing_claim(scratch):
    path = scratch.REPO / "docs/SUBMISSION.md"
    original = path.read_text()
    for wrong in ("699 on the agent", "an unknown number on the agent"):
        changed = original.replace("698 on the agent", wrong)
        path.write_text(changed)
        assert scratch.main(fix=True) == 1
        assert path.read_text() == changed


def test_valid_looking_edits_to_either_source_invalidate_the_evidence(scratch):
    for name in (scratch.RECEIPT, scratch.LEDGER):
        path = scratch.REPO / name
        original = path.read_text()
        path.write_text(original + "\n")
        assert scratch.main(fix=True) == 1
        path.write_text(original)


def test_a_partial_collection_cannot_rewrite_the_full_suite_claim(scratch, monkeypatch):
    readme = scratch.REPO / "README.md"
    original = readme.read_bytes()
    result = subprocess.CompletedProcess([], 0, stdout="2 tests collected in 0.01s\n", stderr="")
    monkeypatch.setattr(scratch.subprocess, "run", lambda *args, **kwargs: result)
    assert scratch.main(fix=True) == 1
    result.returncode = 2
    with pytest.raises(SystemExit, match="could not collect"):
        scratch.main(fix=True)
    assert readme.read_bytes() == original
