"""Reproducible offline data -> curated Parquet -> backtest -> ledger (#17)."""

import hashlib
import json
from datetime import UTC, date, datetime
from decimal import Decimal as D
from pathlib import Path

import polars as pl
import pytest

from wqf.backtest.costs import CostRates
from wqf.backtest.engine import MarketBar, TargetSignal, run_backtest
from wqf.backtest.ledger import reconcile
from wqf.data import (
    BenchmarkBar,
    CdiRatePoint,
    EquityBar,
    HistoricalIngestionError,
    InMemoryBenchmarkProvider,
    InMemoryCdiProvider,
    InMemoryEquitiesProvider,
    load_curated_dataset,
    run_historical_ingestion_pipeline,
)

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "qa_issue17_expected.json"
TIMESTAMP = datetime(2026, 3, 9, 12, tzinfo=UTC)


def _records(future_dividend="0"):
    spec = json.loads(FIXTURE.read_text(encoding="utf-8"))
    equities = []
    for row in spec["bars"]:
        opening, closing = float(row["open"]), float(row["close"])
        dividend = 0.5 if row["date"] == "2026-02-03" and row["asset"] == "PETR4" else 0.0
        if row["date"] == "2026-03-03" and row["asset"] == "PETR4":
            dividend = float(future_dividend)
        equities.append(
            EquityBar(
                date.fromisoformat(row["date"]),
                row["asset"],
                opening,
                max(opening, closing) + 1,
                min(opening, closing) - 1,
                closing,
                1_000_000,
                dividend,
            )
        )
    dates = sorted({row.date for row in equities})
    return (
        InMemoryEquitiesProvider(equities),
        InMemoryBenchmarkProvider(
            [BenchmarkBar(day, "IBOV", 130_000 + i * 1000) for i, day in enumerate(dates)]
        ),
        InMemoryCdiProvider([CdiRatePoint(day, 0.0) for day in dates]),
    )


def _ingest(directory, *, future_dividend="0"):
    providers = _records(future_dividend)
    return run_historical_ingestion_pipeline(
        *providers,
        date(2026, 1, 30),
        date(2026, 3, 3),
        directory,
        collected_at=TIMESTAMP,
    )


def _run(directory):
    equities = load_curated_dataset(directory, "equities", verify_hash=True)
    load_curated_dataset(directory, "benchmark", verify_hash=True)
    load_curated_dataset(directory, "cdi", verify_hash=True)
    bars = [
        MarketBar(row["date"], row["ticker"], D(str(row["open"])), D(str(row["close"])))
        for row in equities.iter_rows(named=True)
    ]
    by_key = {(bar.session, bar.asset): bar for bar in bars}
    d1, d2 = date(2026, 1, 30), date(2026, 2, 3)
    # These reference signals are decided using data available on their own date.
    # They exercise the execution path, not a production Momentum strategy.
    assert by_key[d1, "PETR4"].close_price == D(10)
    assert by_key[d1, "VALE3"].close_price == D(20)
    assert by_key[d2, "PETR4"].close_price == D(12)
    assert by_key[d2, "VALE3"].close_price == D(18)
    signals = [
        TargetSignal(d1, d1, "momentum", "PETR4", 10),
        TargetSignal(d1, d1, "pairs", "VALE3", -5),
        TargetSignal(d2, d2, "momentum", "PETR4", 5),
        TargetSignal(d2, d2, "pairs", "VALE3", 0),
    ]
    result = run_backtest(
        bars,
        signals,
        starting_cash=D(1000),
        rates=CostRates(other_rate=D("0.0015"), annual_borrow_rate=D("0.02")),
        monthly_first_session_only=True,
    )
    reconcile(result, D(1000))
    return equities, result


def _ledger_artifact(result):
    """Stable, documented JSON projection; avoids MappingProxyType serialization."""
    payload = {
        "snapshots": [
            {
                "date": s.session.isoformat(),
                "cash": str(s.cash),
                "positions": dict(sorted(s.positions.items())),
                "nav": str(s.nav),
                "event_ids": list(s.event_ids),
            }
            for s in result.snapshots
        ],
        "events": [
            {
                "event_id": e.event_id,
                "date": e.session.isoformat(),
                "cash_delta": str(e.cash_delta),
                "quantity_delta": e.quantity_delta,
                "transaction_cost": str(e.transaction_cost),
            }
            for e in result.events
        ],
    }
    return (json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n").encode()


def test_offline_pipeline_reproducible_parquet_manifest_and_ledger(tmp_path):
    dir_a, dir_b = tmp_path / "run_a", tmp_path / "run_b"
    manifest_a = _ingest(dir_a)
    manifest_b = _ingest(dir_b)
    assert manifest_a.to_dict() == manifest_b.to_dict()
    assert len(manifest_a.artifacts) == 6
    for item in manifest_a.artifacts:
        assert len(item.sha256) == 64
        assert (dir_a / item.relative_path).read_bytes() == (
            dir_b / item.relative_path
        ).read_bytes()
    assert (dir_a / "manifest.json").read_bytes() == (dir_b / "manifest.json").read_bytes()

    curated_a, result_a = _run(dir_a)
    curated_b, result_b = _run(dir_b)
    assert curated_a.equals(curated_b)
    assert result_a.snapshots[-1].cash == D("969.33")
    assert result_a.snapshots[-1].nav == D("1034.33")
    assert len([event for event in result_a.events if event.kind == "trade"]) == 4
    serialized_a = _ledger_artifact(result_a)
    serialized_b = _ledger_artifact(result_b)
    assert serialized_a == serialized_b
    assert hashlib.sha256(serialized_a).digest() == hashlib.sha256(serialized_b).digest()


def test_future_dividend_does_not_change_historical_curated_prefix(tmp_path):
    before, after = tmp_path / "before", tmp_path / "after"
    _ingest(before)
    _ingest(after, future_dividend="7")
    a = load_curated_dataset(before, "equities")
    b = load_curated_dataset(after, "equities")
    cutoff = date(2026, 3, 2)
    assert a.filter(pl.col("date") <= cutoff).equals(b.filter(pl.col("date") <= cutoff))
    assert not a.equals(b)
    # The backtest engine uses unadjusted OHLC and does not yet credit dividends
    # to cash; this test covers causal ingestion only.
    assert (
        a.filter((pl.col("ticker") == "PETR4") & (pl.col("date") == date(2026, 1, 30)))[
            "cumulative_dividend_factor"
        ].item()
        == 1.0
    )


def test_pipeline_refuses_modified_curated_parquet(tmp_path):
    _ingest(tmp_path)
    path = tmp_path / "curated" / "equities.parquet"
    path.write_bytes(path.read_bytes() + b"tampered")
    with pytest.raises(HistoricalIngestionError, match="integridade"):
        load_curated_dataset(tmp_path, "equities", verify_hash=True)
