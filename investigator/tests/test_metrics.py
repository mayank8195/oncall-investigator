"""The metric catalog and the summary of a series."""

import math
from datetime import UTC, datetime, timedelta

import pytest

from app.metrics import CATALOG, summarize
from app.source import STEP, Series

T0 = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)


def series(values, start=T0):
    return Series({}, [(start + i * STEP, value) for i, value in enumerate(values)])


def test_every_metric_renders_for_every_target():
    for metric in CATALOG.values():
        for target in metric.targets:
            query = metric.query(target)
            # Nothing left to fill in, and the target's label value is in it
            assert "$" not in query, (metric.name, target)
            assert metric.targets[target] in query


def test_a_target_outside_the_list_never_reaches_promql():
    # The target comes from the model: only names from the list are used
    with pytest.raises(ValueError, match="gateway, orders, payments"):
        CATALOG["error_ratio"].query('orders"} or vector(1) or up{x="')


def test_the_bank_is_never_a_target():
    # Another company's API: only our side of the calls to it (D78)
    assert all("mock-bank" not in metric.targets for metric in CATALOG.values())


def test_a_flat_series_has_no_change():
    summary = summarize(series([0.07] * 40), floor=0.05)
    assert summary.change is None
    assert summary.typical == 0.07


def test_a_step_is_found_where_it_happens():
    values = [0.07] * 30 + [2.9] * 10
    summary = summarize(series(values), floor=0.05)
    assert summary.change.at == T0 + 30 * STEP
    assert (summary.change.before, summary.change.after) == (0.07, 2.9)
    assert summary.high == (T0 + 30 * STEP, 2.9)


def test_a_step_through_noise_is_found_near_where_it_happens():
    noise = [0.01 * ((i * 7) % 5 - 2) for i in range(40)]
    values = [0.07 + n for n in noise[:25]] + [0.6 + n for n in noise[25:]]
    change = summarize(series(values), floor=0.05).change
    assert change.at == T0 + 25 * STEP


def test_a_change_below_the_floor_is_not_reported():
    # Error ratio 0 -> 0.5%: real, but too small to matter
    summary = summarize(series([0.0] * 30 + [0.005] * 10), floor=0.01)
    assert summary.change is None


def test_a_change_within_the_noise_is_not_reported():
    # Swings of +-1 around 10, then around 10.8: inside the noise
    values = [10 + (1 if i % 2 else -1) for i in range(30)]
    values += [10.8 + (1 if i % 2 else -1) for i in range(10)]
    assert summarize(series(values), floor=0.5).change is None


def test_a_short_blip_at_the_edge_is_not_a_level():
    # Under a minute of points is not a level of its own
    assert summarize(series([1.0] * 37 + [9.0] * 3), floor=0.5).change is None


def test_points_without_a_value_are_skipped():
    # A p95 with no requests is NaN
    summary = summarize(series([math.nan] * 4 + [0.07] * 10), floor=0.05)
    assert summary.first == T0 + 4 * STEP


def test_a_series_that_goes_quiet_shows_when():
    summary = summarize(series([5.0] * 10 + [math.nan] * 30), floor=1)
    assert summary.last == T0 + 9 * STEP


def test_no_data_at_all_gives_no_summary():
    assert summarize(series([math.nan] * 10), floor=1) is None
    assert summarize(series([]), floor=1) is None


def test_the_window_keeps_its_labels():
    labelled = Series({"http_route": "/charges"}, series([1.0] * 10).points)
    assert summarize(labelled, floor=1).labels == {"http_route": "/charges"}


def test_one_point_every_step():
    # The live source and a snapshot must agree on spacing
    assert STEP == timedelta(seconds=15)
