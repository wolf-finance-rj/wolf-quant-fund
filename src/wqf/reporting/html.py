"""Renderização HTML da lâmina e da carta (template da stdlib + SVG inline)."""

from __future__ import annotations

from html import escape
from importlib import resources
from string import Template

from wqf.reporting.document import Chart, ReportDocument, Section, Table, format_date

CHART_WIDTH = 640
CHART_HEIGHT = 220
_PAD_LEFT, _PAD_RIGHT, _PAD_TOP, _PAD_BOTTOM = 90, 16, 12, 28


def _template() -> Template:
    text = resources.files("wqf.reporting").joinpath("templates/report.html").read_text("utf-8")
    return Template(text)


def chart_scale(chart: Chart) -> tuple[float, float]:
    """Faixa do eixo vertical; evita divisão por zero em série constante."""
    values = [value for _, value in chart.points]
    low, high = min(values), max(values)
    if high == low:
        low, high = low - 1, high + 1
    return low, high


def format_axis_value(value: float, unit: str) -> str:
    value += 0.0  # normaliza -0.0 para não exibir "-0,00%"
    if unit == "R$":
        text = f"{value:,.0f}".replace(",", ".")
        return f"R$ {text}"
    return f"{value:.2f}".replace(".", ",") + unit


def render_chart_svg(chart: Chart) -> str:
    """Gráfico de linha determinístico em SVG (mesma entrada, mesmos bytes)."""
    low, high = chart_scale(chart)
    plot_w = CHART_WIDTH - _PAD_LEFT - _PAD_RIGHT
    plot_h = CHART_HEIGHT - _PAD_TOP - _PAD_BOTTOM
    count = len(chart.points)

    def x(i: int) -> float:
        return _PAD_LEFT + (plot_w * i / (count - 1) if count > 1 else plot_w / 2)

    def y(value: float) -> float:
        return _PAD_TOP + plot_h * (high - value) / (high - low)

    coords = " ".join(f"{x(i):.2f},{y(v):.2f}" for i, (_, v) in enumerate(chart.points))
    first, last = chart.points[0][0], chart.points[-1][0]
    bottom = _PAD_TOP + plot_h
    label = escape(f"{chart.title} ({chart.unit})")
    return (
        f'<svg class="chart" role="img" aria-label="{label}" '
        f'viewBox="0 0 {CHART_WIDTH} {CHART_HEIGHT}" width="{CHART_WIDTH}" '
        f'height="{CHART_HEIGHT}" xmlns="http://www.w3.org/2000/svg">'
        f'<line x1="{_PAD_LEFT}" y1="{_PAD_TOP}" x2="{_PAD_LEFT}" y2="{bottom}" class="axis"/>'
        f'<line x1="{_PAD_LEFT}" y1="{bottom}" x2="{CHART_WIDTH - _PAD_RIGHT}" '
        f'y2="{bottom}" class="axis"/>'
        f'<text x="{_PAD_LEFT - 6}" y="{_PAD_TOP + 10}" text-anchor="end">'
        f"{escape(format_axis_value(high, chart.unit))}</text>"
        f'<text x="{_PAD_LEFT - 6}" y="{bottom}" text-anchor="end">'
        f"{escape(format_axis_value(low, chart.unit))}</text>"
        f'<text x="{_PAD_LEFT}" y="{CHART_HEIGHT - 8}">{format_date(first)}</text>'
        f'<text x="{CHART_WIDTH - _PAD_RIGHT}" y="{CHART_HEIGHT - 8}" text-anchor="end">'
        f"{format_date(last)}</text>"
        f'<polyline points="{coords}" class="line"/>'
        "</svg>"
    )


def _render_table(table: Table) -> str:
    head = "".join(f"<th>{escape(h)}</th>" for h in table.headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{escape(cell)}</td>" for cell in row) + "</tr>" for row in table.rows
    )
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def _render_section(section: Section) -> str:
    parts = [f'<section id="{escape(section.key)}">', f"<h2>{escape(section.title)}</h2>"]
    parts += [f"<p>{escape(text)}</p>" for text in section.paragraphs]
    if section.table is not None:
        parts.append(_render_table(section.table))
    if section.chart is not None:
        parts.append(render_chart_svg(section.chart))
    parts.append("</section>")
    return "\n".join(parts)


def render_html(document: ReportDocument) -> str:
    """Documento HTML completo e autocontido (sem CSS, fonte ou script externo)."""
    return _template().substitute(
        kind=escape(document.kind),
        title=escape(document.title),
        subtitle=escape(document.subtitle),
        notice=escape(document.notice),
        body="\n".join(_render_section(s) for s in document.sections),
    )
