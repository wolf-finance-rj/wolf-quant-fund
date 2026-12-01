"""Offline, deterministic integration tests against the real #9 engine."""

import json
from datetime import date, timedelta
from decimal import Decimal as D

import pytest

from wqf.backtest.costs import CostRates
from wqf.backtest.engine import MarketBar
from wqf.validation import (
    MomentumParameters,
    ValidationSplit,
    build_momentum_signals,
    run_momentum_validation,
    write_report,
)

RATES = CostRates(other_rate=D(0), annual_borrow_rate=D(0))


def bars(closes):
    start = date(2026, 1, 1)
    return tuple(
        MarketBar(start + timedelta(days=i), "PETR4", D(str(value)), D(str(value)))
        for i, value in enumerate(closes)
    )


def split():
    return ValidationSplit(date(2026, 1, 5), date(2026, 1, 8))


def candidate(lookback=1, threshold="0"):
    return MomentumParameters(lookback, D(threshold), 1)


def run(data, candidates=None):
    if candidates is None:
        candidates = (candidate(),)

    return run_momentum_validation(
        data,
        split(),
        candidates,
        starting_cash=D(1000),
        rates=RATES,
    )


def test_chronological_split_and_no_overlap():
    sections = split().partition(tuple(b.session for b in bars(range(1, 12))))
    assert [len(sections[p]) for p in ("train", "validation", "test")] == [5, 3, 3]
    assert sections["train"][-1] < sections["validation"][0]
    assert sections["validation"][-1] < sections["test"][0]


def test_validation_rejects_missing_period_or_bad_boundaries():
    with pytest.raises(ValueError, match="precede"):
        ValidationSplit(date(2026, 1, 8), date(2026, 1, 5))
    with pytest.raises(ValueError, match="nonempty"):
        split().partition(tuple(b.session for b in bars(range(1, 8))))
    with pytest.raises(ValueError, match="chronologically"):
        split().partition([date(2026, 1, 2), date(2026, 1, 1)])


def test_signal_uses_current_and_previous_closes_but_not_next_open():
    data = bars([10, 11, 12, 11, 13])
    signals = build_momentum_signals(data, candidate())
    assert [(s.decision_date.day, s.target_quantity) for s in signals] == [(2, 1), (3, 1), (4, 0)]
    assert all(s.available_at == s.decision_date for s in signals)
    assert all(signal.decision_date < data[-1].session for signal in signals)


def test_anti_lookahead_injection_changes_neither_past_signals_nor_parameter_choice():
    original = bars([10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20])
    injected = original[:8] + tuple(
        MarketBar(day.session, day.asset, D(999), D(999)) for day in original[8:]
    )
    options = (candidate(1), candidate(2), candidate(3))
    base = run(original, options)
    changed = run(injected, options)
    assert base.parameters == changed.parameters
    cutoff = original[7].session
    past = lambda report: [
        (s.decision_date, s.target_quantity) for s in report.signals if s.decision_date <= cutoff
    ]
    assert past(base) == past(changed)
    assert [s.nav for s in base.result.snapshots[:8]] == [
        s.nav for s in changed.result.snapshots[:8]
    ]
    assert base.metrics[0] == changed.metrics[0]
    assert base.metrics[1] == changed.metrics[1]


def test_metrics_at_boundaries_use_previous_nav_and_no_cross_period_double_counting():
    result = run(bars([10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20]))
    train, validation, test = result.metrics
    assert [m.sessions for m in result.metrics] == [5, 3, 3]
    assert train.start_nav == D(1000)
    assert validation.start_nav == train.end_nav
    assert test.start_nav == validation.end_nav
    assert sum(m.trade_count for m in result.metrics) == sum(
        event.kind == "trade" for event in result.result.events
    )
    assert train.return_pct == (train.end_nav / D(1000) - 1) * 100
    assert test.return_pct == (test.end_nav / validation.end_nav - 1) * 100


def test_train_selection_unaffected_by_any_validation_or_test_data():
    original = bars([10, 12, 11, 13, 15, 10, 9, 8, 7, 6, 5])
    modified = original[:5] + tuple(
        MarketBar(b.session, b.asset, D(100 + i), D(100 + i)) for i, b in enumerate(original[5:])
    )
    options = (candidate(1), candidate(2), candidate(3))
    assert run(original, options).parameters == run(modified, options).parameters


def test_training_must_contain_real_executable_signal():
    with pytest.raises(ValueError, match="executable signal"):
        run(bars(range(10, 21)), (candidate(4),))


def test_report_is_structured_and_reproducible(tmp_path):
    report = run(bars(range(10, 21)))
    json_file, csv_file = write_report(report, tmp_path)
    before = (json_file.read_bytes(), csv_file.read_bytes())
    write_report(report, tmp_path)
    assert before == (json_file.read_bytes(), csv_file.read_bytes())
    parsed = json.loads(before[0])
    assert [item["period"] for item in parsed["periods"]] == ["train", "validation", "test"]
    assert parsed["parameters"]["lookback"] == 1
    assert parsed["train_end"] == "2026-01-05"
    assert csv_file.read_text().count("\n") == 4
