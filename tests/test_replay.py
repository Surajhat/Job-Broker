from pathlib import Path

import pytest

from app.config import Settings
from scripts.replay_trace import load_trace, percentile, simulate

TRACE = str(Path(__file__).parent.parent / "data" / "01a_trace.csv")


def test_trace_cleaning():
    jobs, report = load_trace(TRACE)
    assert report["rows"] == 494
    assert [bad["gpus"] for bad in report["invalid_gpus"]] == [3, 16]
    assert report["duplicates_dropped"] == 14
    assert len(jobs) == 494 - 2 - 14
    assert jobs == sorted(jobs, key=lambda j: j.submitted_at)


def test_percentile():
    assert percentile([4, 1, 3, 2], 50) == 2
    assert percentile([4, 1, 3, 2], 99) == 4


def test_replay_finishes_every_job_and_costs_match_the_bill():
    jobs, _ = load_trace(TRACE)
    result = simulate(jobs, Settings(), seed=1)
    assert result["waits"]["ALL"]["jobs"] == len(jobs)
    assert result["peak_nodes"] <= 10
    reported = result["cost"]["totals"]["total_cost"]
    assert reported == pytest.approx(result["provider_bill"], abs=0.01)
    expected_gpu_hours = sum(j.gpus * j.actual_minutes for j in jobs) / 60
    assert result["cost"]["totals"]["gpu_hours"] == pytest.approx(expected_gpu_hours, abs=0.01)
