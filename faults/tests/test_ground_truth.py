"""Incidents open with an inject line and close with an end line, in an append-only file."""

from faults import ground_truth


def test_an_incident_is_open_until_it_ends(tmp_path):
    path = tmp_path / "ground-truth.jsonl"
    incident = ground_truth.start({"fault": "F07", "severity": "low"}, path)
    assert ground_truth.open_incidents(ground_truth.read(path)) == [incident]

    ground_truth.end(incident, "reset", path)
    assert ground_truth.open_incidents(ground_truth.read(path)) == []


def test_records_are_appended_not_rewritten(tmp_path):
    path = tmp_path / "ground-truth.jsonl"
    first = ground_truth.start({"fault": "F07"}, path)
    ground_truth.end(first, "duration over", path)
    second = ground_truth.start({"fault": "F07"}, path)

    records = ground_truth.read(path)
    assert [(r["event"], r["incident"]) for r in records] == [
        ("inject", first),
        ("end", first),
        ("inject", second),
    ]
    assert records[0]["fault"] == "F07" and records[0]["time"].endswith("Z")
    assert ground_truth.open_incidents(records) == [second]


def test_a_missing_file_means_no_incidents(tmp_path):
    assert ground_truth.read(tmp_path / "none.jsonl") == []
