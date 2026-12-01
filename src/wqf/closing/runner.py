"""Orquestrador reproduzível de fechamento experimental (Issue #15)."""

from __future__ import annotations

import json
import math
import subprocess
import tomllib
from dataclasses import asdict
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import polars as pl

from wqf.backtest.costs import load_cost_rates
from wqf.backtest.engine import MarketBar, TargetSignal, run_backtest
from wqf.backtest.ledger import BacktestResult
from wqf.closing.models import (
    CLOSING_SCHEMA_VERSION,
    AlertLevel,
    ClosingAlreadyExistsError,
    ClosingArtifactRecord,
    ClosingConfig,
    ClosingError,
    ClosingManifest,
    ClosingMetricsSummary,
    ClosingRiskSummary,
)
from wqf.data.pipelines.historical_ingestion import (
    compute_file_sha256,
    load_curated_dataset,
    run_historical_ingestion_pipeline,
)
from wqf.data.providers.base import (
    BenchmarkBar,
    BenchmarkProvider,
    CdiProvider,
    CdiRatePoint,
    EquitiesProvider,
    EquityBar,
    InMemoryBenchmarkProvider,
    InMemoryCdiProvider,
    InMemoryEquitiesProvider,
)
from wqf.strategies.pairs.spread import PricePoint, analyze_pair_spread


def build_synthetic_closing_providers() -> tuple[
    InMemoryEquitiesProvider,
    InMemoryBenchmarkProvider,
    InMemoryCdiProvider,
]:
    """Cria fixture sintética determinística end-to-end para fechamento sem rede."""
    sessions = [
        date(2026, 1, 2),
        date(2026, 1, 5),
        date(2026, 1, 6),
        date(2026, 1, 7),
        date(2026, 1, 8),
        date(2026, 1, 9),
    ]
    petr_closes = [36.00, 36.20, 36.10, 39.50, 36.40, 36.50]
    vale_closes = [68.00, 68.10, 68.05, 67.80, 68.20, 68.30]
    ibov_closes = [128_000.0, 128_500.0, 128_300.0, 129_100.0, 129_400.0, 129_800.0]

    equity_bars: list[EquityBar] = []
    for idx, session in enumerate(sessions):
        p_close = petr_closes[idx]
        v_close = vale_closes[idx]
        equity_bars.append(
            EquityBar(
                date=session,
                ticker="PETR4",
                open=round(p_close - 0.15, 2),
                high=round(p_close + 0.40, 2),
                low=round(p_close - 0.35, 2),
                close=p_close,
                volume=45_000_000.0,
                dividend=0.50 if idx == 4 else 0.0,
            )
        )
        equity_bars.append(
            EquityBar(
                date=session,
                ticker="VALE3",
                open=round(v_close - 0.20, 2),
                high=round(v_close + 0.50, 2),
                low=round(v_close - 0.40, 2),
                close=v_close,
                volume=32_000_000.0,
                dividend=0.0,
            )
        )

    benchmark_bars = [
        BenchmarkBar(date=sessions[i], symbol="IBOV", close=ibov_closes[i])
        for i in range(len(sessions))
    ]
    cdi_points = [CdiRatePoint(date=s, daily_rate=0.0004) for s in sessions]

    return (
        InMemoryEquitiesProvider(equity_bars, source_name="fixture-equities-closing-v1"),
        InMemoryBenchmarkProvider(benchmark_bars, source_name="fixture-ibov-closing-v1"),
        InMemoryCdiProvider(cdi_points, source_name="fixture-cdi-closing-v1"),
    )


def _resolve_git_commit() -> str:
    """Obtém o hash do commit Git atual do repositório ou 'unknown' fora de ambiente Git."""
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
        commit = proc.stdout.strip()
        return commit if commit else "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _generate_pair_signals(
    equities_df: pl.DataFrame,
    pair_assets: tuple[str, str],
    window: int,
    threshold: float,
    unit_quantity: int,
) -> list[TargetSignal]:
    """Gera sinais de Pairs Trading sem look-ahead a partir do dataset tratado de ações."""
    asset_a, asset_b = pair_assets
    df_a = equities_df.filter(pl.col("ticker") == asset_a).sort("date")
    df_b = equities_df.filter(pl.col("ticker") == asset_b).sort("date")

    series_a = [
        PricePoint(trading_date=row["date"], price=float(row["close"]))
        for row in df_a.iter_rows(named=True)
    ]
    series_b = [
        PricePoint(trading_date=row["date"], price=float(row["close"]))
        for row in df_b.iter_rows(named=True)
    ]

    spread_points = analyze_pair_spread(
        series_a=series_a,
        series_b=series_b,
        window=window,
        method="log_ratio",
    )

    signals: list[TargetSignal] = []
    # Sinais decididos no fechamento de D executam na abertura de D+1; não emite sinal na última sessão
    for point in spread_points[:-1]:
        if point.z_score is None:
            continue
        if point.z_score >= threshold:
            qty_a = -unit_quantity
            qty_b = unit_quantity
        elif point.z_score <= -threshold:
            qty_a = unit_quantity
            qty_b = -unit_quantity
        else:
            qty_a = 0
            qty_b = 0

        signals.append(
            TargetSignal(
                decision_date=point.trading_date,
                available_at=point.trading_date,
                strategy="pairs_experimental",
                asset=asset_a,
                target_quantity=qty_a,
            )
        )
        signals.append(
            TargetSignal(
                decision_date=point.trading_date,
                available_at=point.trading_date,
                strategy="pairs_experimental",
                asset=asset_b,
                target_quantity=qty_b,
            )
        )
    return signals


def _compute_metrics_and_risk(
    result: BacktestResult,
    starting_cash: Decimal,
    benchmark_df: pl.DataFrame,
    cdi_df: pl.DataFrame,
) -> tuple[ClosingMetricsSummary, ClosingRiskSummary]:
    """Calcula métricas financeiras e limites/alertas de risco sobre o ledger do backtest."""
    snapshots = result.snapshots
    if not snapshots:
        raise ClosingError("Backtest não produziu snapshots para cálculo de métricas.")

    ending_nav = snapshots[-1].nav
    total_return = float((ending_nav / starting_cash) - Decimal(1))

    bm_sorted = benchmark_df.sort("date")
    if bm_sorted.height >= 2:
        bm_first = float(bm_sorted.row(0, named=True)["close"])
        bm_last = float(bm_sorted.row(-1, named=True)["close"])
        benchmark_return = (bm_last / bm_first) - 1.0
    else:
        benchmark_return = 0.0

    cdi_sorted = cdi_df.sort("date")
    if cdi_sorted.height >= 1:
        cdi_return = float(cdi_sorted.row(-1, named=True)["cdi_accumulated_index"]) - 1.0
    else:
        cdi_return = 0.0

    # Retornos diários do NAV e volatilidade anualizada (base 252 dias úteis)
    nav_values = [float(s.nav) for s in snapshots]
    daily_returns: list[float] = []
    for i in range(1, len(nav_values)):
        prev_nav = nav_values[i - 1]
        daily_returns.append((nav_values[i] / prev_nav) - 1.0 if prev_nav > 0 else 0.0)

    if len(daily_returns) >= 2:
        mean_ret = sum(daily_returns) / len(daily_returns)
        variance = sum((r - mean_ret) ** 2 for r in daily_returns) / (len(daily_returns) - 1)
        annualized_vol = math.sqrt(variance) * math.sqrt(252.0)
    else:
        annualized_vol = 0.0

    # Max Drawdown e exposições long/short em relação ao NAV
    peak_nav = nav_values[0]
    max_drawdown = 0.0
    max_long_ratio = 0.0
    max_short_ratio = 0.0
    max_gross_ratio = 0.0

    for snap in snapshots:
        nav_f = float(snap.nav)
        peak_nav = max(peak_nav, nav_f)
        if peak_nav > 0:
            dd = (peak_nav - nav_f) / peak_nav
            max_drawdown = max(max_drawdown, dd)

        long_val = 0.0
        short_val = 0.0
        for asset, qty in snap.positions.items():
            mkt_val = float(Decimal(abs(qty)) * snap.closing_prices[asset])
            if qty > 0:
                long_val += mkt_val
            elif qty < 0:
                short_val += mkt_val

        if nav_f > 0:
            max_long_ratio = max(max_long_ratio, long_val / nav_f)
            max_short_ratio = max(max_short_ratio, short_val / nav_f)
            max_gross_ratio = max(max_gross_ratio, (long_val + short_val) / nav_f)

    total_tx_costs = sum((s.transaction_costs for s in snapshots), Decimal("0.00"))
    trade_count = sum(1 for e in result.events if e.kind == "trade")

    # Níveis de alerta do manual (docs/fundo.md): Atenção > 8% DD, Revisão > 15% DD
    if max_drawdown > 0.15:
        alert_level: AlertLevel = "REVISAO"
    elif max_drawdown > 0.08:
        alert_level = "ATENCAO"
    else:
        alert_level = "NORMAL"

    violations: list[str] = []
    if max_long_ratio > 1.50:
        violations.append(f"Exposição long máxima ({max_long_ratio:.2%}) excedeu limite de 150%.")
    if max_short_ratio > 1.00:
        violations.append(f"Exposição short máxima ({max_short_ratio:.2%}) excedeu limite de 100%.")

    metrics = ClosingMetricsSummary(
        starting_nav_brl=f"{starting_cash:.2f}",
        ending_nav_brl=f"{ending_nav:.2f}",
        total_return=round(total_return, 8),
        benchmark_return=round(benchmark_return, 8),
        cdi_return=round(cdi_return, 8),
        annualized_volatility=round(annualized_vol, 8),
        max_drawdown=round(max_drawdown, 8),
        total_transaction_costs_brl=f"{total_tx_costs:.2f}",
        trade_events_count=trade_count,
        sessions_count=len(snapshots),
    )
    risk = ClosingRiskSummary(
        max_gross_exposure_ratio=round(max_gross_ratio, 8),
        max_long_exposure_ratio=round(max_long_ratio, 8),
        max_short_exposure_ratio=round(max_short_ratio, 8),
        max_drawdown=round(max_drawdown, 8),
        alert_level=alert_level,
        violations=violations,
    )
    return metrics, risk


def run_experimental_closing(
    config: ClosingConfig,
    *,
    equities_provider: EquitiesProvider | None = None,
    benchmark_provider: BenchmarkProvider | None = None,
    cdi_provider: CdiProvider | None = None,
    created_at: datetime | None = None,
    git_commit: str | None = None,
) -> ClosingManifest:
    """Executa uma rodada completa e reproduzível de fechamento experimental.

    Congela todos os artefatos em `<config.output_root>/<config.closing_id>/` e
    rejeita sobrescrita caso o fechamento já exista.
    """
    closing_dir = Path(config.output_root) / config.closing_id.strip()
    if closing_dir.exists():
        raise ClosingAlreadyExistsError(
            f"O diretório de fechamento '{closing_dir}' já existe. "
            "Sobrescrita silenciosa bloqueada por governança."
        )

    if not config.config_path.exists():
        raise FileNotFoundError(f"Arquivo de configuração não encontrado: {config.config_path}")

    with config.config_path.open("rb") as f:
        toml_params = tomllib.load(f)

    config_sha256 = compute_file_sha256(config.config_path)
    starting_cash = Decimal(str(toml_params["fund"]["starting_capital_brl"])).quantize(
        Decimal("0.01")
    )
    cost_rates = load_cost_rates(config.config_path)

    if equities_provider is None or benchmark_provider is None or cdi_provider is None:
        eq_prov, bm_prov, cdi_prov = build_synthetic_closing_providers()
        equities_provider = equities_provider or eq_prov
        benchmark_provider = benchmark_provider or bm_prov
        cdi_provider = cdi_provider or cdi_prov

    closing_dir.mkdir(parents=True, exist_ok=False)
    data_dir = closing_dir / "data"
    ts = created_at or datetime.now(UTC)
    resolved_commit = git_commit if git_commit is not None else _resolve_git_commit()

    # 1. Ingestão histórica validada em camadas Parquet
    run_historical_ingestion_pipeline(
        equities_provider=equities_provider,
        benchmark_provider=benchmark_provider,
        cdi_provider=cdi_provider,
        start_date=config.start_date,
        end_date=config.end_date,
        output_dir=data_dir,
        collected_at=ts,
    )
    data_manifest_path = data_dir / "manifest.json"
    data_manifest_sha256 = compute_file_sha256(data_manifest_path)

    equities_df = load_curated_dataset(data_dir, "equities", verify_hash=True)
    benchmark_df = load_curated_dataset(data_dir, "benchmark", verify_hash=True)
    cdi_df = load_curated_dataset(data_dir, "cdi", verify_hash=True)

    # 2. Geração de sinais de Pairs Trading sem look-ahead
    signals = _generate_pair_signals(
        equities_df=equities_df,
        pair_assets=config.pair_assets,
        window=config.zscore_window,
        threshold=config.entry_zscore_threshold,
        unit_quantity=config.trade_unit_quantity,
    )

    # 3. Preparação das barras de mercado e CDI para o motor de backtest
    market_bars = [
        MarketBar(
            session=row["date"],
            asset=str(row["ticker"]),
            open_price=Decimal(f"{float(row['open']):.2f}"),
            close_price=Decimal(f"{float(row['close']):.2f}"),
        )
        for row in equities_df.sort(["date", "ticker"]).iter_rows(named=True)
    ]

    sessions_sorted = sorted({b.session for b in market_bars})
    cdi_by_date = {
        row["date"]: Decimal(str(row["daily_rate"]))
        for row in cdi_df.sort("date").iter_rows(named=True)
    }
    cash_interval_rates = {s: cdi_by_date.get(s, Decimal(0)) for s in sessions_sorted[1:]}

    backtest_result = run_backtest(
        bars=market_bars,
        signals=signals,
        starting_cash=starting_cash,
        rates=cost_rates,
        cash_interval_rates=cash_interval_rates,
    )

    # 4. Métricas e Risco
    metrics, risk = _compute_metrics_and_risk(
        result=backtest_result,
        starting_cash=starting_cash,
        benchmark_df=benchmark_df,
        cdi_df=cdi_df,
    )

    # 5. Persistência dos artefatos congelados do fechamento
    parameters_payload: dict[str, object] = {
        "closing_id": config.closing_id,
        "start_date": config.start_date.isoformat(),
        "end_date": config.end_date.isoformat(),
        "pair_assets": list(config.pair_assets),
        "zscore_window": config.zscore_window,
        "entry_zscore_threshold": config.entry_zscore_threshold,
        "trade_unit_quantity": config.trade_unit_quantity,
        "fund_toml": toml_params,
    }
    parameters_path = closing_dir / "parameters.json"
    parameters_path.write_text(
        json.dumps(parameters_payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    signals_payload = [
        {
            "decision_date": s.decision_date.isoformat(),
            "available_at": s.available_at.isoformat(),
            "strategy": s.strategy,
            "asset": s.asset,
            "target_quantity": s.target_quantity,
        }
        for s in signals
    ]
    signals_path = closing_dir / "signals.json"
    signals_path.write_text(
        json.dumps(signals_payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    nav_rows = [
        {
            "session": snap.session,
            "cash_brl": float(snap.cash),
            "net_market_value_brl": float(snap.net_market_value),
            "nav_brl": float(snap.nav),
            "transaction_costs_brl": float(snap.transaction_costs),
        }
        for snap in backtest_result.snapshots
    ]
    nav_parquet_path = closing_dir / "nav_ledger.parquet"
    pl.DataFrame(nav_rows).write_parquet(nav_parquet_path)

    events_payload = [
        {
            "event_id": ev.event_id,
            "session": ev.session.isoformat(),
            "kind": ev.kind,
            "cash_delta": f"{ev.cash_delta:.2f}",
            "asset": ev.asset,
            "quantity_delta": ev.quantity_delta,
            "price": f"{ev.price:.2f}" if ev.price is not None else None,
            "transaction_cost": f"{ev.transaction_cost:.2f}",
            "decision_date": ev.decision_date.isoformat() if ev.decision_date else None,
            "net_target_quantity": ev.net_target_quantity,
        }
        for ev in backtest_result.events
    ]
    events_path = closing_dir / "ledger_events.json"
    events_path.write_text(
        json.dumps(events_payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    metrics_risk_path = closing_dir / "metrics_and_risk.json"
    metrics_risk_path.write_text(
        json.dumps(
            {"metrics": asdict(metrics), "risk": asdict(risk)},
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    tracked_files: list[tuple[str, Path]] = [
        ("parameters", parameters_path),
        ("signals", signals_path),
        ("nav_ledger", nav_parquet_path),
        ("ledger_events", events_path),
        ("metrics_and_risk", metrics_risk_path),
        ("data_manifest", data_manifest_path),
        ("curated_equities", data_dir / "curated" / "equities.parquet"),
        ("curated_benchmark", data_dir / "curated" / "benchmark.parquet"),
        ("curated_cdi", data_dir / "curated" / "cdi.parquet"),
    ]

    artifacts = [
        ClosingArtifactRecord(
            name=name,
            relative_path=path.relative_to(closing_dir).as_posix(),
            sha256=compute_file_sha256(path),
        )
        for name, path in tracked_files
    ]

    manifest = ClosingManifest(
        closing_id=config.closing_id,
        schema_version=CLOSING_SCHEMA_VERSION,
        status="EXPERIMENTAL_FROZEN",
        created_at=ts.isoformat(),
        git_commit=resolved_commit,
        config_path=config.config_path.as_posix(),
        config_sha256=config_sha256,
        data_manifest_sha256=data_manifest_sha256,
        parameters=parameters_payload,
        metrics=metrics,
        risk=risk,
        artifacts=artifacts,
    )

    closing_manifest_path = closing_dir / "closing_manifest.json"
    closing_manifest_path.write_text(
        json.dumps(manifest.to_dict(), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return manifest


def verify_closing_package(closing_dir: str | Path) -> ClosingManifest:
    """Audita um diretório de fechamento verificando a integridade SHA-256 de todos os artefatos."""
    base = Path(closing_dir)
    manifest_file = base / "closing_manifest.json"
    if not manifest_file.exists():
        raise FileNotFoundError(f"closing_manifest.json não encontrado em: {base}")

    raw = json.loads(manifest_file.read_text(encoding="utf-8"))
    artifacts_raw = raw.get("artifacts", [])
    if not artifacts_raw:
        raise ClosingError("Manifesto de fechamento não contém artefatos registrados.")

    for item in artifacts_raw:
        art_path = base / item["relative_path"]
        if not art_path.exists():
            raise ClosingError(f"Artefato ausente no pacote de fechamento: {art_path}")
        actual_sha = compute_file_sha256(art_path)
        if actual_sha != item["sha256"]:
            raise ClosingError(
                f"Violação de integridade no artefato '{item['name']}' ({item['relative_path']}): "
                f"esperado {item['sha256']}, encontrado {actual_sha}."
            )

    return ClosingManifest(
        closing_id=raw["closing_id"],
        schema_version=raw["schema_version"],
        status=raw["status"],
        created_at=raw["created_at"],
        git_commit=raw["git_commit"],
        config_path=raw["config_path"],
        config_sha256=raw["config_sha256"],
        data_manifest_sha256=raw["data_manifest_sha256"],
        parameters=raw["parameters"],
        metrics=ClosingMetricsSummary(**raw["metrics"]),
        risk=ClosingRiskSummary(**raw["risk"]),
        artifacts=[ClosingArtifactRecord(**a) for a in artifacts_raw],
    )
