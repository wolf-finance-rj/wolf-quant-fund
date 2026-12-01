"""Contratos e modelos imutáveis para o fechamento experimental reproduzível (Issue #15)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Literal

CLOSING_SCHEMA_VERSION = "1.0.0"
AlertLevel = Literal["NORMAL", "ATENCAO", "REVISAO"]


class ClosingError(ValueError):
    """Erro de validação, execução ou auditoria de um fechamento experimental."""


class ClosingAlreadyExistsError(ClosingError):
    """Lançado quando o diretório do closing_id já existe, prevenindo sobrescrita silenciosa."""


@dataclass(frozen=True)
class ClosingConfig:
    """Parâmetros de execução de uma rodada de fechamento experimental."""

    closing_id: str
    output_root: Path
    config_path: Path = Path("config/parametros.toml")
    start_date: date = date(2026, 1, 2)
    end_date: date = date(2026, 1, 15)
    pair_assets: tuple[str, str] = ("PETR4", "VALE3")
    zscore_window: int = 3
    entry_zscore_threshold: float = 0.75
    trade_unit_quantity: int = 1_000

    def __post_init__(self) -> None:
        clean_id = self.closing_id.strip()
        if not clean_id or "/" in clean_id or "\\" in clean_id or ".." in clean_id:
            raise ClosingError(f"closing_id inválido: '{self.closing_id}'")
        if self.start_date > self.end_date:
            raise ClosingError("start_date não pode ser posterior a end_date.")
        if self.zscore_window < 2:
            raise ClosingError("zscore_window deve ser pelo menos 2.")
        if self.entry_zscore_threshold <= 0:
            raise ClosingError("entry_zscore_threshold deve ser estritamente positivo.")
        if self.trade_unit_quantity <= 0:
            raise ClosingError("trade_unit_quantity deve ser estritamente positivo.")


@dataclass(frozen=True)
class ClosingMetricsSummary:
    """Resumo auditável de métricas de desempenho da rodada de fechamento."""

    starting_nav_brl: str
    ending_nav_brl: str
    total_return: float
    benchmark_return: float
    cdi_return: float
    annualized_volatility: float
    max_drawdown: float
    total_transaction_costs_brl: str
    trade_events_count: int
    sessions_count: int


@dataclass(frozen=True)
class ClosingRiskSummary:
    """Resumo de exposição, drawdown e nível de alerta conforme manual do fundo."""

    max_gross_exposure_ratio: float
    max_long_exposure_ratio: float
    max_short_exposure_ratio: float
    max_drawdown: float
    alert_level: AlertLevel
    violations: list[str]


@dataclass(frozen=True)
class ClosingArtifactRecord:
    """Registro e hash criptográfico SHA-256 de um artefato do pacote de fechamento."""

    name: str
    relative_path: str
    sha256: str


@dataclass(frozen=True)
class ClosingManifest:
    """Manifesto congelado e auditável de um fechamento experimental (ClosingManifest)."""

    closing_id: str
    schema_version: str
    status: str
    created_at: str
    git_commit: str
    config_path: str
    config_sha256: str
    data_manifest_sha256: str
    parameters: dict[str, object]
    metrics: ClosingMetricsSummary
    risk: ClosingRiskSummary
    artifacts: list[ClosingArtifactRecord]

    def to_dict(self) -> dict[str, object]:
        return asdict(self)
