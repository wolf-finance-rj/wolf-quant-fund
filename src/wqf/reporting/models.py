"""Modelos de entrada validados para os relatórios (lâmina e carta).

Os campos de métricas e risco usam os mesmos nomes e convenções do resumo do
fechamento experimental (Issue #15): retornos, volatilidade, drawdown e
exposições são frações (0.05 = 5%), o drawdown máximo é uma perda positiva a
partir do pico e os valores em BRL são decimais.

Campos opcionais podem vir como ``None``: o relatório não inventa o valor e
sinaliza a ausência do dado. Campos obrigatórios ausentes ou valores
inconsistentes levantam ``ReportInputError``.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from itertools import pairwise
from pathlib import Path
from types import MappingProxyType
from typing import Any

ALERT_LEVELS = ("NORMAL", "ATENCAO", "REVISAO")

# Tolerâncias para comparar valores informados com os recalculados a partir da
# série de patrimônio (as métricas do fechamento são arredondadas em 8 casas).
RETURN_TOLERANCE = 1e-6
NAV_TOLERANCE = Decimal("0.01")


class ReportInputError(ValueError):
    """Dados de entrada ausentes ou inconsistentes para gerar um relatório."""


@dataclass(frozen=True)
class NavPoint:
    """Patrimônio líquido (PL) simulado ao fim de um pregão."""

    session: date
    nav_brl: Decimal


@dataclass(frozen=True)
class ReportMetrics:
    """Métricas de desempenho do período, já calculadas pelo fechamento."""

    starting_nav_brl: Decimal
    ending_nav_brl: Decimal
    total_return: float
    max_drawdown: float
    benchmark_return: float | None = None
    cdi_return: float | None = None
    annualized_volatility: float | None = None
    total_transaction_costs_brl: Decimal | None = None
    trade_events_count: int | None = None


@dataclass(frozen=True)
class ReportRisk:
    """Nível de alerta e exposições máximas do período (frações do PL)."""

    alert_level: str
    max_gross_exposure_ratio: float | None = None
    max_long_exposure_ratio: float | None = None
    max_short_exposure_ratio: float | None = None
    violations: tuple[str, ...] = ()


@dataclass(frozen=True)
class ReportInput:
    """Tudo o que a lâmina e a carta exibem; nada é digitado à mão no template."""

    fund_name: str
    closing_id: str
    period_start: date
    period_end: date
    simulated: bool
    metrics: ReportMetrics
    risk: ReportRisk
    nav_series: tuple[NavPoint, ...]
    data_source: str | None = None
    strategy_contributions: Mapping[str, float] | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "nav_series", tuple(self.nav_series))
        object.__setattr__(self, "risk", _frozen_risk(self.risk))
        if self.strategy_contributions is not None:
            object.__setattr__(
                self,
                "strategy_contributions",
                MappingProxyType(dict(self.strategy_contributions)),
            )
        errors = _consistency_errors(self)
        if errors:
            raise ReportInputError("Dados inconsistentes: " + "; ".join(errors))

    def missing_optional_fields(self) -> tuple[str, ...]:
        """Nomes dos campos opcionais sem valor, na ordem em que aparecem."""
        missing = [
            f"metrics.{name}" for name in _OPTIONAL_METRICS if getattr(self.metrics, name) is None
        ]
        missing += [f"risk.{name}" for name in _OPTIONAL_RISK if getattr(self.risk, name) is None]
        if self.data_source is None:
            missing.append("data_source")
        if self.strategy_contributions is None:
            missing.append("strategy_contributions")
        return tuple(missing)


_REQUIRED_TOP = ("fund_name", "closing_id", "period_start", "period_end", "simulated")
_REQUIRED_METRICS = ("starting_nav_brl", "ending_nav_brl", "total_return", "max_drawdown")
_OPTIONAL_METRICS = (
    "benchmark_return",
    "cdi_return",
    "annualized_volatility",
    "total_transaction_costs_brl",
    "trade_events_count",
)
_OPTIONAL_RISK = (
    "max_gross_exposure_ratio",
    "max_long_exposure_ratio",
    "max_short_exposure_ratio",
)


def _frozen_risk(risk: ReportRisk) -> ReportRisk:
    if isinstance(risk.violations, tuple):
        return risk
    return ReportRisk(
        alert_level=risk.alert_level,
        max_gross_exposure_ratio=risk.max_gross_exposure_ratio,
        max_long_exposure_ratio=risk.max_long_exposure_ratio,
        max_short_exposure_ratio=risk.max_short_exposure_ratio,
        violations=tuple(risk.violations),
    )


def _is_finite_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def _consistency_errors(data: ReportInput) -> list[str]:
    """Confere o que pode ser conferido sem recalcular a estratégia."""
    errors: list[str] = []
    metrics, risk = data.metrics, data.risk

    if not data.fund_name.strip():
        errors.append("fund_name vazio")
    if not data.closing_id.strip():
        errors.append("closing_id vazio")
    if data.simulated is not True:
        errors.append("os relatórios só podem ser gerados para resultados simulados")
    if data.period_start > data.period_end:
        errors.append("period_start posterior a period_end")

    for name in ("total_return", "max_drawdown", *_OPTIONAL_METRICS[:3]):
        value = getattr(metrics, name)
        if value is not None and not _is_finite_number(value):
            errors.append(f"metrics.{name} não é um número finito")
    for name in _OPTIONAL_RISK:
        value = getattr(risk, name)
        if value is None:
            continue
        if not _is_finite_number(value):
            errors.append(f"risk.{name} não é um número finito")
        elif value < 0:
            errors.append(f"risk.{name} negativo")

    for name in ("starting_nav_brl", "ending_nav_brl"):
        value = getattr(metrics, name)
        if not value.is_finite() or value <= 0:
            errors.append(f"metrics.{name} deve ser positivo")
    costs = metrics.total_transaction_costs_brl
    if costs is not None and (not costs.is_finite() or costs < 0):
        errors.append("metrics.total_transaction_costs_brl negativo ou inválido")
    trades = metrics.trade_events_count
    if trades is not None and (type(trades) is not int or trades < 0):
        errors.append("metrics.trade_events_count deve ser inteiro não negativo")
    vol = metrics.annualized_volatility
    if _is_finite_number(vol) and vol < 0:
        errors.append("metrics.annualized_volatility negativa")
    if risk.alert_level not in ALERT_LEVELS:
        errors.append(f"risk.alert_level deve ser um de {', '.join(ALERT_LEVELS)}")

    if errors:
        return errors

    if not 0 <= metrics.max_drawdown <= 1:
        errors.append("metrics.max_drawdown deve estar entre 0 e 1 (perda a partir do pico)")

    expected_return = float(metrics.ending_nav_brl / metrics.starting_nav_brl - 1)
    if abs(expected_return - metrics.total_return) > RETURN_TOLERANCE:
        errors.append(
            f"metrics.total_return ({metrics.total_return}) difere do PL final/inicial "
            f"({expected_return:.8f})"
        )

    errors += _nav_series_errors(data)

    if data.strategy_contributions is not None:
        contributions = data.strategy_contributions
        if not contributions:
            errors.append("strategy_contributions vazio (use null quando não houver dado)")
        elif not all(_is_finite_number(v) for v in contributions.values()):
            errors.append("strategy_contributions com valor não numérico")
        elif abs(sum(contributions.values()) - metrics.total_return) > RETURN_TOLERANCE:
            errors.append("a soma de strategy_contributions difere de metrics.total_return")
    return errors


def _nav_series_errors(data: ReportInput) -> list[str]:
    series = data.nav_series
    if len(series) < 2:
        return ["nav_series precisa de pelo menos 2 pregões"]
    errors: list[str] = []
    sessions = [point.session for point in series]
    if any(later <= earlier for earlier, later in pairwise(sessions)):
        errors.append("nav_series fora de ordem ou com pregão repetido")
    if sessions[0] < data.period_start or sessions[-1] > data.period_end:
        errors.append("nav_series tem pregão fora do período do relatório")
    if any(not point.nav_brl.is_finite() or point.nav_brl <= 0 for point in series):
        errors.append("nav_series tem PL não positivo")
        return errors
    if abs(series[-1].nav_brl - data.metrics.ending_nav_brl) > NAV_TOLERANCE:
        errors.append("o último PL de nav_series difere de metrics.ending_nav_brl")
    drawdown = series_max_drawdown(series)
    if abs(drawdown - data.metrics.max_drawdown) > RETURN_TOLERANCE:
        errors.append(
            f"metrics.max_drawdown ({data.metrics.max_drawdown}) difere do drawdown "
            f"da série de PL ({drawdown:.8f})"
        )
    return errors


def drawdown_series(series: tuple[NavPoint, ...]) -> tuple[tuple[date, float], ...]:
    """Queda do PL a partir do pico anterior, em fração (0.1 = 10% abaixo do pico)."""
    peak = float(series[0].nav_brl)
    points = []
    for point in series:
        nav = float(point.nav_brl)
        peak = max(peak, nav)
        points.append((point.session, (peak - nav) / peak))
    return tuple(points)


def series_max_drawdown(series: tuple[NavPoint, ...]) -> float:
    """Drawdown máximo com a mesma convenção do fechamento experimental (#15)."""
    return max(value for _, value in drawdown_series(series))


def report_input_from_mapping(raw: Mapping[str, Any]) -> ReportInput:
    """Monta e valida um ``ReportInput`` a partir de um dicionário (ex.: JSON).

    Lista todos os campos obrigatórios ausentes de uma vez, em vez de parar no
    primeiro, para facilitar a correção do arquivo de entrada.
    """
    metrics_raw = raw.get("metrics") or {}
    risk_raw = raw.get("risk") or {}
    missing = [name for name in _REQUIRED_TOP if raw.get(name) is None]
    missing += [f"metrics.{name}" for name in _REQUIRED_METRICS if metrics_raw.get(name) is None]
    if risk_raw.get("alert_level") is None:
        missing.append("risk.alert_level")
    if not raw.get("nav_series"):
        missing.append("nav_series")
    if missing:
        raise ReportInputError("Campos obrigatórios ausentes: " + ", ".join(missing))

    try:
        metrics = ReportMetrics(
            starting_nav_brl=_decimal(metrics_raw["starting_nav_brl"]),
            ending_nav_brl=_decimal(metrics_raw["ending_nav_brl"]),
            total_return=metrics_raw["total_return"],
            max_drawdown=metrics_raw["max_drawdown"],
            benchmark_return=metrics_raw.get("benchmark_return"),
            cdi_return=metrics_raw.get("cdi_return"),
            annualized_volatility=metrics_raw.get("annualized_volatility"),
            total_transaction_costs_brl=_optional_decimal(
                metrics_raw.get("total_transaction_costs_brl")
            ),
            trade_events_count=metrics_raw.get("trade_events_count"),
        )
        risk = ReportRisk(
            alert_level=risk_raw["alert_level"],
            max_gross_exposure_ratio=risk_raw.get("max_gross_exposure_ratio"),
            max_long_exposure_ratio=risk_raw.get("max_long_exposure_ratio"),
            max_short_exposure_ratio=risk_raw.get("max_short_exposure_ratio"),
            violations=tuple(risk_raw.get("violations") or ()),
        )
        nav_series = tuple(
            NavPoint(session=_date(point["session"]), nav_brl=_decimal(point["nav_brl"]))
            for point in raw["nav_series"]
        )
        return ReportInput(
            fund_name=str(raw["fund_name"]),
            closing_id=str(raw["closing_id"]),
            period_start=_date(raw["period_start"]),
            period_end=_date(raw["period_end"]),
            simulated=raw["simulated"],
            metrics=metrics,
            risk=risk,
            nav_series=nav_series,
            data_source=raw.get("data_source"),
            strategy_contributions=raw.get("strategy_contributions"),
        )
    except (KeyError, TypeError) as exc:
        raise ReportInputError(f"Entrada malformada: {exc!r}") from exc


def load_report_input(path: str | Path) -> ReportInput:
    """Lê um arquivo JSON de entrada e devolve o ``ReportInput`` validado."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ReportInputError("O JSON de entrada deve ser um objeto")
    return report_input_from_mapping(raw)


def _decimal(value: object) -> Decimal:
    if isinstance(value, float | bool):
        # float perderia centavos; o fechamento grava BRL como texto.
        raise ReportInputError(f"Valor em BRL deve ser texto ou inteiro, não {value!r}")
    try:
        return Decimal(str(value))
    except InvalidOperation as exc:
        raise ReportInputError(f"Valor em BRL inválido: {value!r}") from exc


def _optional_decimal(value: object) -> Decimal | None:
    return None if value is None else _decimal(value)


def _date(value: object) -> date:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError as exc:
        raise ReportInputError(f"Data inválida (use AAAA-MM-DD): {value!r}") from exc


__all__ = [
    "ALERT_LEVELS",
    "NavPoint",
    "ReportInput",
    "ReportInputError",
    "ReportMetrics",
    "ReportRisk",
    "drawdown_series",
    "load_report_input",
    "report_input_from_mapping",
    "series_max_drawdown",
]
