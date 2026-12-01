"""Causal single-asset Momentum validation using the existing backtest engine.

This is a testable reference rule, not a committee-approved allocation model.
For session t, the signal reads closes through t, then executes at t+1 open.
Candidate parameter selection reads *training sessions only*. No test-period
observations are used for fitting, selection or historical signal decisions.
"""

from __future__ import annotations

import csv
import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from wqf.backtest.costs import CostRates
from wqf.backtest.engine import MarketBar, TargetSignal, run_backtest
from wqf.backtest.ledger import BacktestResult, DailySnapshot


@dataclass(frozen=True)
class ValidationSplit:
    """Exclusive chronological boundaries: train <= train_end < validation <= val_end < test."""

    train_end: date
    validation_end: date

    def __post_init__(self) -> None:
        if not isinstance(self.train_end, date) or not isinstance(self.validation_end, date):
            raise TypeError("Split boundaries must be dates")
        if self.train_end >= self.validation_end:
            raise ValueError("train_end must precede validation_end")

    def partition(self, days: Iterable[date]) -> dict[str, tuple[date, ...]]:
        ordered = tuple(days)
        if not ordered or tuple(sorted(set(ordered))) != ordered:
            raise ValueError("Sessions must be nonempty, unique and chronologically ordered")
        partitions = {
            "train": tuple(day for day in ordered if day <= self.train_end),
            "validation": tuple(
                day for day in ordered if self.train_end < day <= self.validation_end
            ),
            "test": tuple(day for day in ordered if day > self.validation_end),
        }
        if any(not days for days in partitions.values()):
            raise ValueError("Training, validation and test periods must be nonempty")
        return partitions


@dataclass(frozen=True)
class MomentumParameters:
    lookback: int
    threshold: Decimal = Decimal(0)
    target_quantity: int = 1

    def __post_init__(self) -> None:
        if type(self.lookback) is not int or self.lookback < 1:
            raise ValueError("lookback must be a positive integer")
        if (
            not isinstance(self.threshold, Decimal)
            or not self.threshold.is_finite()
            or self.threshold < 0
        ):
            raise ValueError("threshold must be a finite nonnegative Decimal")
        if type(self.target_quantity) is not int or self.target_quantity <= 0:
            raise ValueError("target_quantity must be a positive integer")


@dataclass(frozen=True)
class PeriodMetrics:
    period: str
    start: date
    end: date
    sessions: int
    start_nav: Decimal
    end_nav: Decimal
    return_pct: Decimal
    max_drawdown_pct: Decimal
    trade_count: int
    transaction_costs: Decimal
    borrow_costs: Decimal

    def as_dict(self) -> dict[str, str | int]:
        return {
            "period": self.period,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "sessions": self.sessions,
            "start_nav": str(self.start_nav),
            "end_nav": str(self.end_nav),
            "return_pct": str(self.return_pct),
            "max_drawdown_pct": str(self.max_drawdown_pct),
            "trade_count": self.trade_count,
            "transaction_costs": str(self.transaction_costs),
            "borrow_costs": str(self.borrow_costs),
        }


@dataclass(frozen=True)
class ValidationReport:
    split: ValidationSplit
    parameters: MomentumParameters
    metrics: tuple[PeriodMetrics, ...]
    result: BacktestResult
    signals: tuple[TargetSignal, ...]


def _single_asset_bars(bars: Iterable[MarketBar]) -> tuple[MarketBar, ...]:
    values = tuple(sorted(bars, key=lambda bar: bar.session))
    if not values:
        raise ValueError("At least one bar is required")
    if any(not isinstance(bar, MarketBar) for bar in values):
        raise TypeError("bars must contain MarketBar")
    if len({bar.asset for bar in values}) != 1:
        raise ValueError("Reference Momentum validation requires exactly one asset")
    if len({bar.session for bar in values}) != len(values):
        raise ValueError("Duplicate market session")
    return values


def build_momentum_signals(
    bars: Iterable[MarketBar], parameters: MomentumParameters
) -> tuple[TargetSignal, ...]:
    """No signal before full lookback; never decide on last unexecutable bar.

    Compute trailing return close[t]/close[t-lookback]-1 (inclusive of t).
    The target is long or flat; there is no implicit short/leverage policy.
    """
    ordered = _single_asset_bars(bars)
    signals = []
    for index in range(parameters.lookback, len(ordered) - 1):
        current = ordered[index]
        past = ordered[index - parameters.lookback]
        trailing_return = current.close_price / past.close_price - Decimal(1)
        position = parameters.target_quantity if trailing_return > parameters.threshold else 0
        signals.append(
            TargetSignal(
                decision_date=current.session,
                available_at=current.session,
                strategy="momentum_reference",
                asset=current.asset,
                target_quantity=position,
            )
        )
    return tuple(signals)


def _metrics(
    label: str,
    selected: tuple[DailySnapshot, ...],
    baseline: Decimal,
    result: BacktestResult,
) -> PeriodMetrics:
    if baseline <= 0:
        raise ValueError("Period baseline NAV must be positive")
    navs = (baseline, *(snapshot.nav for snapshot in selected))
    peak = navs[0]
    max_drawdown = Decimal(0)
    for nav in navs[1:]:
        peak = max(peak, nav)
        max_drawdown = min(max_drawdown, nav / peak - Decimal(1))
    days = {snapshot.session for snapshot in selected}
    return PeriodMetrics(
        period=label,
        start=selected[0].session,
        end=selected[-1].session,
        sessions=len(selected),
        start_nav=baseline,
        end_nav=selected[-1].nav,
        return_pct=(selected[-1].nav / baseline - Decimal(1)) * 100,
        max_drawdown_pct=max_drawdown * 100,
        trade_count=sum(event.kind == "trade" and event.session in days for event in result.events),
        transaction_costs=sum((snap.transaction_costs for snap in selected), Decimal(0)),
        borrow_costs=sum((snap.borrow_costs for snap in selected), Decimal(0)),
    )


def _period_metrics(
    result: BacktestResult, split: ValidationSplit, starting_cash: Decimal
) -> tuple[PeriodMetrics, ...]:
    snapshots = result.snapshots
    dates = tuple(snapshot.session for snapshot in snapshots)
    partitions = split.partition(dates)
    by_date = {snapshot.session: snapshot for snapshot in snapshots}
    output = []
    previous_nav = starting_cash
    for label, days in partitions.items():
        selected = tuple(by_date[day] for day in days)
        output.append(_metrics(label, selected, previous_nav, result))
        previous_nav = selected[-1].nav
    return tuple(output)


def run_momentum_validation(
    bars: Iterable[MarketBar],
    split: ValidationSplit,
    candidates: Iterable[MomentumParameters],
    *,
    starting_cash: Decimal,
    rates: CostRates,
) -> ValidationReport:
    """Fit only on training data; then run one continuous causal portfolio.

    Candidate selection maximizes net training return, ties resolved by input
    order. Validation/test are never used to choose a parameter. Continuous
    backtesting keeps holdings and costs across period boundaries. Returns are
    calculated from the *prior period's final NAV*, never reset to initial cash.
    """
    ordered = _single_asset_bars(bars)
    if not isinstance(starting_cash, Decimal) or starting_cash <= 0:
        raise ValueError("starting_cash must be a positive Decimal")
    partitions = split.partition(tuple(bar.session for bar in ordered))
    train_end = partitions["train"][-1]
    training = tuple(bar for bar in ordered if bar.session <= train_end)
    options = tuple(candidates)
    if not options or any(not isinstance(p, MomentumParameters) for p in options):
        raise ValueError("Provide at least one valid MomentumParameters candidate")
    if any(p.lookback >= len(training) - 1 for p in options):
        raise ValueError("Training set must allow at least one executable signal per candidate")
    if not isinstance(rates, CostRates):
        raise TypeError("rates must be CostRates")

    best = None
    best_return = None
    for params in options:
        candidate_signals = build_momentum_signals(training, params)
        train_result = run_backtest(
            training, candidate_signals, starting_cash=starting_cash, rates=rates
        )
        training_return = train_result.snapshots[-1].nav / starting_cash - Decimal(1)
        if best_return is None or training_return > best_return:
            best, best_return = params, training_return

    assert best is not None
    signals = build_momentum_signals(ordered, best)
    result = run_backtest(ordered, signals, starting_cash=starting_cash, rates=rates)
    metrics = _period_metrics(result, split, starting_cash)
    return ValidationReport(split, best, metrics, result, signals)


def write_report(report: ValidationReport, output_dir: str | Path) -> tuple[Path, Path]:
    """Write deterministic JSON and CSV; no prices or proprietary market data exported."""
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    rows = [metric.as_dict() for metric in report.metrics]
    payload = {
        "train_end": report.split.train_end.isoformat(),
        "validation_end": report.split.validation_end.isoformat(),
        "parameters": {
            "lookback": report.parameters.lookback,
            "threshold": str(report.parameters.threshold),
            "target_quantity": report.parameters.target_quantity,
        },
        "periods": rows,
    }
    json_path = directory / "momentum_validation.json"
    csv_path = directory / "momentum_validation.csv"
    json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    with csv_path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return json_path, csv_path
