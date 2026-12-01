"""Causal Momentum validation on top of the Issue #9 backtest engine.

This long/flat single-asset rule is an illustrative reference, not a
committee-approved strategy. Train-only selection precedes OOS evaluation.
"""
from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Iterable

from wqf.backtest.costs import CostRates
from wqf.backtest.engine import MarketBar, TargetSignal, run_backtest
from wqf.backtest.ledger import BacktestResult, DailySnapshot


@dataclass(frozen=True)
class ValidationSplit:
    """Inclusive train_end and validation_end; test follows validation_end."""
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
        groups = {
            "train": tuple(d for d in ordered if d <= self.train_end),
            "validation": tuple(d for d in ordered if self.train_end < d <= self.validation_end),
            "test": tuple(d for d in ordered if d > self.validation_end),
        }
        if any(not subset for subset in groups.values()):
            raise ValueError("Training, validation and test periods must be nonempty")
        return groups


@dataclass(frozen=True)
class MomentumParameters:
    lookback: int
    threshold: Decimal = Decimal("0")
    target_quantity: int = 1

    def __post_init__(self) -> None:
        if type(self.lookback) is not int or self.lookback < 1:
            raise ValueError("lookback must be a positive integer")
        if (not isinstance(self.threshold, Decimal)
                or not self.threshold.is_finite() or self.threshold < 0):
            raise ValueError("threshold must be finite and nonnegative Decimal")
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
            "period": self.period, "start": self.start.isoformat(),
            "end": self.end.isoformat(), "sessions": self.sessions,
            "start_nav": str(self.start_nav), "end_nav": str(self.end_nav),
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


def _ordered_bars(bars: Iterable[MarketBar]) -> tuple[MarketBar, ...]:
    values = tuple(bars)
    if not values or any(not isinstance(b, MarketBar) for b in values):
        raise ValueError("At least one valid MarketBar is required")
    values = tuple(sorted(values, key=lambda bar: bar.session))
    if len({b.asset for b in values}) != 1:
        raise ValueError("Reference Momentum validation requires exactly one asset")
    if len({b.session for b in values}) != len(values):
        raise ValueError("Duplicate market session")
    return values


def build_momentum_signals(
    bars: Iterable[MarketBar], parameters: MomentumParameters
) -> tuple[TargetSignal, ...]:
    """Trailing close[t]/close[t-lookback]-1; execute at next open.

    Do not issue signals without full history or on the last session.
    """
    ordered = _ordered_bars(bars)
    signals = []
    for i in range(parameters.lookback, len(ordered) - 1):
        trailing = ordered[i].close_price / ordered[i - parameters.lookback].close_price - 1
        qty = parameters.target_quantity if trailing > parameters.threshold else 0
        signals.append(TargetSignal(
            decision_date=ordered[i].session,
            available_at=ordered[i].session,
            strategy="momentum_reference",
            asset=ordered[i].asset,
            target_quantity=qty,
        ))
    return tuple(signals)


def _metrics(
    name: str, selected: tuple[DailySnapshot, ...],
    baseline: Decimal, result: BacktestResult
) -> PeriodMetrics:
    if baseline <= 0:
        raise ValueError("Period baseline NAV must be positive")
    peak = baseline
    drawdown = Decimal(0)
    for snap in selected:
        peak = max(peak, snap.nav)
        drawdown = min(drawdown, snap.nav / peak - 1)
    days = {snap.session for snap in selected}
    return PeriodMetrics(
        period=name, start=selected[0].session, end=selected[-1].session,
        sessions=len(selected), start_nav=baseline, end_nav=selected[-1].nav,
        return_pct=(selected[-1].nav / baseline - 1) * 100,
        max_drawdown_pct=drawdown * 100,
        trade_count=sum(e.kind == "trade" and e.session in days for e in result.events),
        transaction_costs=sum((s.transaction_costs for s in selected), Decimal(0)),
        borrow_costs=sum((s.borrow_costs for s in selected), Decimal(0)),
    )


def run_momentum_validation(
    bars: Iterable[MarketBar],
    split: ValidationSplit,
    candidates: Iterable[MomentumParameters],
    *,
    starting_cash: Decimal,
    rates: CostRates,
) -> ValidationReport:
    """Select on train only; evaluate with a continuous portfolio across periods.

    Candidate with highest net training return wins. Ties keep input order.
    Validation/test never change the fitted parameters. Warmup observations
    are historical, never future, and the engine executes at next-session open.
    """
    ordered = _ordered_bars(bars)
    if not isinstance(starting_cash, Decimal) or starting_cash <= 0:
        raise ValueError("starting_cash must be a positive Decimal")
    if not isinstance(rates, CostRates):
        raise TypeError("rates must be CostRates")
    partitions = split.partition(tuple(b.session for b in ordered))
    train_days = set(partitions["train"])
    training = tuple(b for b in ordered if b.session in train_days)
    options = tuple(candidates)
    if not options or any(not isinstance(p, MomentumParameters) for p in options):
        raise ValueError("Provide at least one valid MomentumParameters candidate")
    if any(p.lookback >= len(training) - 1 for p in options):
        raise ValueError("Training set must allow an executable signal per candidate")
    chosen = None
    best_return = None
    for params in options:
        signals = build_momentum_signals(training, params)
        trained = run_backtest(training, signals, starting_cash=starting_cash, rates=rates)
        ret = trained.snapshots[-1].nav / starting_cash - 1
        if best_return is None or ret > best_return:
            chosen, best_return = params, ret
    assert chosen is not None
    signals = build_momentum_signals(ordered, chosen)
    result = run_backtest(ordered, signals, starting_cash=starting_cash, rates=rates)
    by_day = {snap.session: snap for snap in result.snapshots}
    baseline = starting_cash
    metrics = []
    for label, dates in partitions.items():
        selected = tuple(by_day[d] for d in dates)
        period = _metrics(label, selected, baseline, result)
        metrics.append(period)
        baseline = period.end_nav
    return ValidationReport(split, chosen, tuple(metrics), result, signals)


def write_report(report: ValidationReport, output_dir: str | Path) -> tuple[Path, Path]:
    """Deterministically export only period metrics and chosen parameters."""
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    rows = [m.as_dict() for m in report.metrics]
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
    json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
                         encoding="utf-8")
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return json_path, csv_path
