"""Financial golden-file regressions against independent hand calculations (#17).

The JSON fixture is intentionally independent from production calculations:
never regenerate expected results from run_backtest in this test.
"""

import json
from dataclasses import replace
from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pytest

from wqf.backtest.costs import CostRates
from wqf.backtest.engine import MarketBar, TargetSignal, run_backtest
from wqf.backtest.ledger import reconcile

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "qa_issue17_expected.json"


def _scenario():
    expected = json.loads(FIXTURE.read_text(encoding="utf-8"))
    bars = [
        MarketBar(date.fromisoformat(b["date"]), b["asset"], D(b["open"]), D(b["close"]))
        for b in expected["bars"]
    ]
    signals = [
        TargetSignal(
            date.fromisoformat(s["date"]),
            date.fromisoformat(s["date"]),
            s["strategy"],
            s["asset"],
            s["target"],
        )
        for s in expected["signals"]
    ]
    rates = CostRates(
        other_rate=D(expected["rates"]["transaction"]),
        annual_borrow_rate=D(expected["rates"]["short_borrow_annual"]),
    )
    result = run_backtest(
        bars,
        signals,
        starting_cash=D(expected["starting_cash"]),
        rates=rates,
        monthly_first_session_only=True,
    )
    return expected, result


def test_golden_cash_nav_positions_and_fees():
    expected, result = _scenario()
    actual = [
        {
            "date": s.session.isoformat(),
            "cash": str(s.cash),
            "positions": dict(s.positions),
            "nav": str(s.nav),
            "transaction_costs": f"{s.transaction_costs:.2f}",
            "borrow_costs": f"{s.borrow_costs:.2f}",
        }
        for s in result.snapshots
    ]
    assert actual == expected["expected_snapshots"]
    reconcile(result, D(expected["starting_cash"]))
    assert result.final_account.cash == D("969.33")


def test_golden_execution_dates_quantities_and_single_charges():
    expected, result = _scenario()
    actual = [
        {
            "date": e.session.isoformat(),
            "asset": e.asset,
            "quantity_delta": e.quantity_delta,
            "transaction_cost": f"{e.transaction_cost:.2f}",
        }
        for e in result.events
        if e.kind == "trade"
    ]
    assert actual == expected["expected_trades"]
    assert sum((e.transaction_cost for e in result.events), D(0)) == D("0.53")
    assert [e.session for e in result.events if e.kind == "borrow"] == [
        date(2026, 2, 3),
        date(2026, 3, 2),
    ]


@pytest.mark.parametrize("field", ["cash", "nav", "transaction_costs"])
def test_reconcile_rejects_corrupted_financial_snapshot(field):
    _, result = _scenario()
    original = result.snapshots[1]
    corrupted = replace(original, **{field: getattr(original, field) + D("0.01")})
    snapshots = list(result.snapshots)
    snapshots[1] = corrupted
    with pytest.raises(ValueError, match="reconcile|NAV|Cash|positions|fees|interest"):
        reconcile(replace(result, snapshots=tuple(snapshots)), D(1000))


def test_reconcile_rejects_mutated_trade_price():
    _, result = _scenario()
    events = list(result.events)
    index = next(i for i, event in enumerate(events) if event.kind == "trade")
    events[index] = replace(events[index], price=events[index].price + D(1))
    with pytest.raises(ValueError, match="Trade cash delta"):
        reconcile(replace(result, events=tuple(events)), D(1000))


def test_golden_scenario_is_order_invariant():
    """Engine must normalize input ordering and produce identical financial results."""
    _, expected_run = _scenario()
    expected = json.loads(FIXTURE.read_text(encoding="utf-8"))
    bars = [
        MarketBar(date.fromisoformat(b["date"]), b["asset"], D(b["open"]), D(b["close"]))
        for b in reversed(expected["bars"])
    ]
    signals = [
        TargetSignal(
            date.fromisoformat(s["date"]),
            date.fromisoformat(s["date"]),
            s["strategy"],
            s["asset"],
            s["target"],
        )
        for s in reversed(expected["signals"])
    ]
    result = run_backtest(
        bars,
        signals,
        starting_cash=D(1000),
        rates=CostRates(other_rate=D("0.0015"), annual_borrow_rate=D("0.02")),
        monthly_first_session_only=True,
    )
    assert [s.nav for s in result.snapshots] == [s.nav for s in expected_run.snapshots]
    assert [(e.event_id, e.cash_delta) for e in result.events] == [
        (e.event_id, e.cash_delta) for e in expected_run.events
    ]
