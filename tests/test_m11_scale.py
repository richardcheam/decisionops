import json

import pytest

from evals.scale.m11_scale import Journal, recall_at_ten


def test_recall_credits_ties_without_duplicating_results():
    assert recall_at_ten([0, 0, 1, 2, 3, 4, 5, 6, 10, 11], [1] * 10, 1) == 0.9


def test_recall_penalizes_results_beyond_the_exact_cutoff():
    assert recall_at_ten(list(range(10)), [1] * 8 + [2, 3], 1) == 0.8


def test_journal_recovers_a_torn_final_write(tmp_path):
    path = tmp_path / "run.jsonl"
    header = {"dataset": "one"}
    journal = Journal(path, header, resume=False)
    journal.append({"key": "query", "ids": [1]})
    with path.open("ab") as stream:
        stream.write(b'{"ke')

    resumed = Journal(path, header, resume=True)
    resumed.append({"key": "next", "ids": [2]})
    assert resumed.records["query"]["ids"] == [1]
    assert len([json.loads(line) for line in path.read_text().splitlines()]) == 3


def test_journal_refuses_mixed_run_identity(tmp_path):
    path = tmp_path / "run.jsonl"
    Journal(path, {"dataset": "one"}, resume=False)

    with pytest.raises(ValueError, match="different workload"):
        Journal(path, {"dataset": "two"}, resume=True)
