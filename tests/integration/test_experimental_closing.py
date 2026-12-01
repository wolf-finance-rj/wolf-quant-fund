"""Testes de integração para o comando reproduzível de fechamento experimental (Issue #15)."""

from datetime import UTC, datetime
from pathlib import Path

import polars as pl
import pytest

from wqf.closing import (
    ClosingAlreadyExistsError,
    ClosingConfig,
    ClosingError,
    main,
    run_experimental_closing,
    verify_closing_package,
)


def test_single_command_generates_complete_closing_package(tmp_path: Path) -> None:
    """Verifica se um único comando gera o pacote completo e auditável com fixture sintética."""
    cfg = ClosingConfig(
        closing_id="close-2026-w01",
        output_root=tmp_path,
    )
    fixed_ts = datetime(2026, 1, 15, 18, 30, tzinfo=UTC)

    manifest = run_experimental_closing(
        cfg,
        created_at=fixed_ts,
        git_commit="abc1234567890def",
    )

    closing_dir = tmp_path / "close-2026-w01"
    assert closing_dir.exists()
    assert (closing_dir / "closing_manifest.json").exists()
    assert (closing_dir / "parameters.json").exists()
    assert (closing_dir / "signals.json").exists()
    assert (closing_dir / "nav_ledger.parquet").exists()
    assert (closing_dir / "ledger_events.json").exists()
    assert (closing_dir / "metrics_and_risk.json").exists()
    assert (closing_dir / "data" / "manifest.json").exists()

    assert manifest.closing_id == "close-2026-w01"
    assert manifest.git_commit == "abc1234567890def"
    assert manifest.metrics.sessions_count == 6
    assert manifest.metrics.trade_events_count > 0
    assert manifest.risk.alert_level in ("NORMAL", "ATENCAO", "REVISAO")

    nav_df = pl.read_parquet(closing_dir / "nav_ledger.parquet")
    assert nav_df.height == 6

    verified = verify_closing_package(closing_dir)
    assert verified.to_dict() == manifest.to_dict()


def test_existing_closing_is_never_overwritten_silently(tmp_path: Path) -> None:
    """Garante que artefatos existentes jamais são sobrescritos silenciosamente."""
    cfg = ClosingConfig(
        closing_id="close-immutable-01",
        output_root=tmp_path,
    )
    run_experimental_closing(cfg)

    manifest_path = tmp_path / "close-immutable-01" / "closing_manifest.json"
    original_bytes = manifest_path.read_bytes()

    with pytest.raises(ClosingAlreadyExistsError, match="já existe"):
        run_experimental_closing(cfg)

    assert manifest_path.read_bytes() == original_bytes


def test_reexecution_produces_equivalent_results_and_hashes(tmp_path: Path) -> None:
    """Garante reprodutibilidade bit a bit ao reexecutar o fechamento com os mesmos insumos."""
    fixed_ts = datetime(2026, 1, 15, 18, 30, tzinfo=UTC)
    cfg_a = ClosingConfig(closing_id="close-repro", output_root=tmp_path / "run_a")
    cfg_b = ClosingConfig(closing_id="close-repro", output_root=tmp_path / "run_b")

    manifest_a = run_experimental_closing(cfg_a, created_at=fixed_ts, git_commit="commit-fixed")
    manifest_b = run_experimental_closing(cfg_b, created_at=fixed_ts, git_commit="commit-fixed")

    assert manifest_a.to_dict() == manifest_b.to_dict()
    assert manifest_a.metrics == manifest_b.metrics
    assert manifest_a.risk == manifest_b.risk
    assert manifest_a.artifacts == manifest_b.artifacts


def test_closing_detects_artifact_tampering(tmp_path: Path) -> None:
    """Verifica que qualquer alteração pós-fechamento em um artefato quebra a auditoria SHA-256."""
    cfg = ClosingConfig(closing_id="close-audit", output_root=tmp_path)
    run_experimental_closing(cfg)

    closing_dir = tmp_path / "close-audit"
    signals_file = closing_dir / "signals.json"
    signals_file.write_text("[]\n", encoding="utf-8")

    with pytest.raises(ClosingError, match="Violação de integridade"):
        verify_closing_package(closing_dir)


def test_cli_entrypoint_executes_and_verifies(tmp_path: Path) -> None:
    """Testa a execução completa e a verificação de pacote via linha de comando (CLI)."""
    rc_run = main(
        [
            "--closing-id",
            "cli-close-01",
            "--output-root",
            str(tmp_path),
        ]
    )
    assert rc_run == 0
    assert (tmp_path / "cli-close-01" / "closing_manifest.json").exists()

    rc_verify = main(
        [
            "--closing-id",
            "cli-close-01",
            "--output-root",
            str(tmp_path),
            "--verify-only",
        ]
    )
    assert rc_verify == 0
