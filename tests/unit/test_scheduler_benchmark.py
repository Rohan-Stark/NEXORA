"""Benchmark smoke test: the harness runs and decisions stay fast at fleet scale."""

import pytest
import scheduler_benchmark as bench

pytestmark = pytest.mark.unit


def test_the_fleet_generator_is_deterministic_and_mixed() -> None:
    first = bench.make_nodes(60)
    second = bench.make_nodes(60)
    assert [n.node_id for n in first] == [n.node_id for n in second]
    assert any(n.facts.gpu_present for n in first)
    assert len({n.facts.os_type for n in first}) == 3


def test_the_benchmark_reports_every_fleet_size() -> None:
    report = bench.run(iterations=5)
    assert [row["nodes"] for row in report["results"]] == [10, 50, 100, 500]
    assert all(row["feasible"] > 0 for row in report["results"])
    table = bench.render(report)
    assert "| 500 |" in table and "p95 ms" in table


def test_a_500_node_decision_is_well_under_a_second() -> None:
    row = bench.measure(500, 5)
    # A generous regression guard, not a performance claim; real numbers are in docs/testing/benchmarks.md.
    assert row["p95_ms"] < 1000
