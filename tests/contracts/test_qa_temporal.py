"""Temporal contracts and deliberate regression probes for the Issue #9 engine (#17)."""

from datetime import date
from decimal import Decimal as D

import pytest

from wqf.backtest.costs import CostRates
from wqf.backtest.engine import MarketBar, TargetSignal, run_backtest

START = date(2026, 11, 2)
NEXT = date(2026, 11, 3)
LATER = date(2026, 11, 4)


def _bar(day, opening, closing):
    return MarketBar(day, "PETR4", D(opening), D(closing))


def test_signal_declaring_future_data_is_rejected():
    with pytest.raises(ValueError, match="not yet available"):
        TargetSignal(START, NEXT, "momentum", "PETR4", 10)


def test_decision_uses_close_but_executes_only_at_next_open():
    result = run_backtest(
        [_bar(START, "50", "1000"), _bar(NEXT, "10", "11")],
        [TargetSignal(START, START, "momentum", "PETR4", 1)],
        starting_cash=D(100),
        rates=CostRates(),
    )
    assert [s.nav for s in result.snapshots] == [D("100.00"), D("101.00")]
    assert result.events[0].price == D(10)
    assert result.events[0].decision_date == START
    assert result.events[0].session == NEXT


def test_future_price_injection_never_changes_past_ledger():
    signals = [TargetSignal(START, START, "momentum", "PETR4", 2)]
    prefix = [_bar(START, "10", "10"), _bar(NEXT, "10", "11")]
    original = run_backtest(
        prefix + [_bar(LATER, "12", "12")],
        signals,
        starting_cash=D(1000),
        rates=CostRates(),
    )
    mutated = run_backtest(
        prefix + [_bar(LATER, "999", "999")],
        signals,
        starting_cash=D(1000),
        rates=CostRates(),
    )
    assert original.snapshots[:2] == mutated.snapshots[:2]
    assert original.events == mutated.events
    assert original.snapshots[-1].nav != mutated.snapshots[-1].nav


def test_monthly_calendar_rejects_non_rebalance_session():
    jan = date(2026, 1, 30)
    feb_first = date(2026, 2, 2)
    feb_second = date(2026, 2, 3)
    with pytest.raises(ValueError, match="outside the rebalance calendar"):
        run_backtest(
            [_bar(jan, "10", "10"), _bar(feb_first, "10", "10"), _bar(feb_second, "10", "10")],
            [TargetSignal(feb_first, feb_first, "momentum", "PETR4", 5)],
            starting_cash=D(1000),
            rates=CostRates(),
            monthly_first_session_only=True,
        )
