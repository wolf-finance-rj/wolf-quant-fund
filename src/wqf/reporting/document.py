"""Conteúdo da lâmina e da carta, montado por código a partir do ``ReportInput``.

O documento é uma lista de seções (texto, tabela e gráfico) independente do
formato final: o HTML e o PDF desenham exatamente os mesmos valores, já
formatados com unidade (%, % a.a., % do PL, R$) e no padrão pt-BR.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from wqf.reporting.models import ReportInput, drawdown_series

MISSING = "Dado indisponível"
SIMULATION_NOTICE = (
    "SIMULAÇÃO — resultados hipotéticos de operação simulada, sem capital real. "
    "Não constitui oferta, recomendação de investimento ou promessa de rentabilidade."
)
EDITORIAL_PLACEHOLDER = "[Texto editorial a ser redigido e revisado pelo Responsável pela Carta.]"
ALERT_LABELS = {"NORMAL": "Normal", "ATENCAO": "Atenção", "REVISAO": "Revisão"}


@dataclass(frozen=True)
class Table:
    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]


@dataclass(frozen=True)
class Chart:
    title: str
    unit: str
    points: tuple[tuple[date, float], ...]


@dataclass(frozen=True)
class Section:
    key: str
    title: str
    paragraphs: tuple[str, ...] = ()
    table: Table | None = None
    chart: Chart | None = None


@dataclass(frozen=True)
class ReportDocument:
    kind: str  # lamina | carta
    title: str
    subtitle: str
    notice: str
    sections: tuple[Section, ...]


def format_pct(value: float | None, suffix: str = "") -> str:
    """0.0123 -> '1,23%'; ``None`` -> 'Dado indisponível'."""
    if value is None:
        return MISSING
    text = f"{value * 100:.2f}".replace(".", ",")
    return f"{text}%{suffix}"


def format_brl(value: Decimal | None) -> str:
    """Decimal('1234567.8') -> 'R$ 1.234.567,80'."""
    if value is None:
        return MISSING
    text = f"{value:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return f"R$ {text}"


def format_date(value: date) -> str:
    return value.strftime("%d/%m/%Y")


def format_int(value: int | None) -> str:
    return MISSING if value is None else f"{value:,}".replace(",", ".")


def _period(data: ReportInput) -> str:
    return f"{format_date(data.period_start)} a {format_date(data.period_end)}"


def _identification(data: ReportInput) -> Section:
    return Section(
        key="identificacao",
        title="Identificação",
        table=Table(
            headers=("Campo", "Valor"),
            rows=(
                ("Fundo", data.fund_name),
                ("Fechamento", data.closing_id),
                ("Período", _period(data)),
                ("Pregões na série", format_int(len(data.nav_series))),
                ("Fonte dos dados", data.data_source or MISSING),
                ("Natureza", "Simulação (sem capital real)"),
            ),
        ),
    )


def _performance(data: ReportInput) -> Section:
    m = data.metrics
    rows = (
        ("Retorno do fundo no período", format_pct(m.total_return)),
        ("CDI no período", format_pct(m.cdi_return)),
        ("Ibovespa no período", format_pct(m.benchmark_return)),
        ("Volatilidade anualizada", format_pct(m.annualized_volatility, " a.a.")),
        ("Drawdown máximo", format_pct(m.max_drawdown)),
        ("PL inicial", format_brl(m.starting_nav_brl)),
        ("PL final", format_brl(m.ending_nav_brl)),
        ("Custos de transação", format_brl(m.total_transaction_costs_brl)),
        ("Operações executadas", format_int(m.trade_events_count)),
    )
    return Section(
        key="desempenho",
        title="Desempenho e benchmarks",
        table=Table(headers=("Indicador", "Valor"), rows=rows),
    )


def _risk(data: ReportInput) -> Section:
    r = data.risk
    rows = (
        ("Nível de alerta", ALERT_LABELS[r.alert_level]),
        ("Exposição bruta máxima", format_pct(r.max_gross_exposure_ratio, " do PL")),
        ("Exposição long máxima", format_pct(r.max_long_exposure_ratio, " do PL")),
        ("Exposição short máxima", format_pct(r.max_short_exposure_ratio, " do PL")),
    )
    paragraphs = tuple(f"Violação de limite: {v}" for v in r.violations) or (
        "Nenhuma violação de limite registrada no período.",
    )
    return Section(
        key="risco",
        title="Risco e nível de alerta",
        paragraphs=paragraphs,
        table=Table(headers=("Indicador", "Valor"), rows=rows),
    )


def _nav_chart(data: ReportInput) -> Section:
    points = tuple((p.session, float(p.nav_brl)) for p in data.nav_series)
    return Section(
        key="grafico-pl",
        title="Evolução do patrimônio simulado",
        chart=Chart(title="PL simulado", unit="R$", points=points),
    )


def _drawdown_chart(data: ReportInput) -> Section:
    points = tuple((d, -value * 100) for d, value in drawdown_series(data.nav_series))
    return Section(
        key="grafico-drawdown",
        title="Drawdown a partir do pico",
        chart=Chart(title="Drawdown", unit="%", points=points),
    )


def _contributions(data: ReportInput) -> Section:
    if data.strategy_contributions is None:
        return Section(
            key="contribuicao",
            title="Contribuição por estratégia",
            paragraphs=(f"{MISSING}: a entrada não traz a contribuição por estratégia.",),
        )
    rows = tuple(
        (name, format_pct(value)) for name, value in sorted(data.strategy_contributions.items())
    )
    rows += (("Total", format_pct(data.metrics.total_return)),)
    return Section(
        key="contribuicao",
        title="Contribuição por estratégia",
        table=Table(headers=("Estratégia", "Contribuição no retorno"), rows=rows),
    )


def _missing_data(data: ReportInput) -> Section:
    missing = data.missing_optional_fields()
    if not missing:
        text = ("Todos os campos previstos foram informados.",)
    else:
        text = (
            "Os campos abaixo não vieram na entrada e aparecem como "
            f"“{MISSING}”: " + ", ".join(missing) + ".",
        )
    return Section(key="dados-ausentes", title="Dados ausentes", paragraphs=text)


def build_lamina(data: ReportInput) -> ReportDocument:
    """Lâmina: resumo de uma página com números, risco e gráficos."""
    return ReportDocument(
        kind="lamina",
        title=f"Lâmina — {data.fund_name}",
        subtitle=f"Fechamento {data.closing_id} · {_period(data)}",
        notice=SIMULATION_NOTICE,
        sections=(
            _identification(data),
            _performance(data),
            _risk(data),
            _nav_chart(data),
            _drawdown_chart(data),
            _missing_data(data),
        ),
    )


def build_carta(data: ReportInput) -> ReportDocument:
    """Carta: estrutura da carta mensal (docs/fundo.md) com os dados preenchidos.

    O texto analítico fica como marcador: redação e aprovação não são geradas
    por código.
    """
    return ReportDocument(
        kind="carta",
        title=f"Carta aos cotistas — {data.fund_name}",
        subtitle=f"Fechamento {data.closing_id} · {_period(data)}",
        notice=SIMULATION_NOTICE,
        sections=(
            Section(
                key="resultado",
                title="Resultado do período vs. benchmarks",
                paragraphs=(EDITORIAL_PLACEHOLDER,),
                table=_performance(data).table,
            ),
            _nav_chart(data),
            _contributions(data),
            _risk(data),
            Section(
                key="alteracoes",
                title="Alterações e motivos",
                paragraphs=(EDITORIAL_PLACEHOLDER,),
            ),
            Section(
                key="cenario",
                title="Análise de cenário e aprendizados",
                paragraphs=(EDITORIAL_PLACEHOLDER,),
            ),
            _missing_data(data),
        ),
    )
