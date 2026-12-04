"""Exportação PDF reproduzível da lâmina e da carta.

Usa o reportlab (Python puro, versão fixada no ``uv.lock``) em modo
``invariant``: sem data de criação nem ID aleatório no arquivo, então a mesma
entrada gera o mesmo PDF byte a byte em qualquer máquina. Desenha as mesmas
seções e valores formatados do HTML.
"""

from __future__ import annotations

from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.graphics.shapes import Drawing, Line, PolyLine, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, TableStyle
from reportlab.platypus import Table as PdfTable

from wqf.reporting.document import Chart, ReportDocument, Section, Table, format_date
from wqf.reporting.html import chart_scale, format_axis_value

_STYLES = getSampleStyleSheet()
_NOTICE = ParagraphStyle(
    "Notice",
    parent=_STYLES["BodyText"],
    fontName="Helvetica-Bold",
    fontSize=9,
    backColor=colors.HexColor("#fff4d6"),
    borderColor=colors.HexColor("#e0b64a"),
    borderWidth=0.5,
    borderPadding=6,
    spaceAfter=12,
)


def _chart_drawing(chart: Chart, width: float = 16 * cm, height: float = 5.5 * cm) -> Drawing:
    pad_left, pad_right, pad_top, pad_bottom = 2.6 * cm, 0.3 * cm, 0.3 * cm, 0.7 * cm
    low, high = chart_scale(chart)
    plot_w, plot_h = width - pad_left - pad_right, height - pad_top - pad_bottom
    count = len(chart.points)

    def x(i: int) -> float:
        return pad_left + (plot_w * i / (count - 1) if count > 1 else plot_w / 2)

    def y(value: float) -> float:
        return pad_bottom + plot_h * (value - low) / (high - low)

    drawing = Drawing(width, height)
    grey = colors.HexColor("#9aa3ad")
    drawing.add(Line(pad_left, pad_bottom, pad_left, height - pad_top, strokeColor=grey))
    drawing.add(Line(pad_left, pad_bottom, width - pad_right, pad_bottom, strokeColor=grey))
    label = {"fontName": "Helvetica", "fontSize": 7, "fillColor": colors.HexColor("#56606b")}
    drawing.add(
        String(
            pad_left - 4,
            height - pad_top - 7,
            format_axis_value(high, chart.unit),
            textAnchor="end",
            **label,
        )
    )
    drawing.add(
        String(
            pad_left - 4, pad_bottom, format_axis_value(low, chart.unit), textAnchor="end", **label
        )
    )
    drawing.add(String(pad_left, 2, format_date(chart.points[0][0]), **label))
    drawing.add(
        String(width - pad_right, 2, format_date(chart.points[-1][0]), textAnchor="end", **label)
    )
    coords = [c for i, (_, v) in enumerate(chart.points) for c in (x(i), y(v))]
    drawing.add(PolyLine(coords, strokeColor=colors.HexColor("#1f5fa8"), strokeWidth=1.5))
    return drawing


def _table(table: Table) -> PdfTable:
    data = [list(table.headers), *[list(row) for row in table.rows]]
    flowable = PdfTable(data, colWidths=[9 * cm, 7 * cm], hAlign="LEFT")
    flowable.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
                ("FONTSIZE", (0, 0), (-1, -1), 9),
                ("ALIGN", (-1, 0), (-1, -1), "RIGHT"),
                ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#d0d5db")),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    return flowable


def _section_flowables(section: Section) -> list:
    flowables: list = [Paragraph(escape(section.title), _STYLES["Heading2"])]
    flowables += [Paragraph(escape(text), _STYLES["BodyText"]) for text in section.paragraphs]
    if section.paragraphs:
        flowables.append(Spacer(1, 4))
    if section.table is not None:
        flowables.append(_table(section.table))
    if section.chart is not None:
        flowables.append(_chart_drawing(section.chart))
    # Título e conteúdo na mesma página (o gráfico não fica órfão do título).
    return [KeepTogether(flowables)]


def render_pdf(document: ReportDocument, path: str | Path) -> Path:
    """Grava o PDF do documento em ``path`` e devolve o caminho."""
    target = Path(path)
    pdf = SimpleDocTemplate(
        str(target),
        pagesize=A4,
        leftMargin=2 * cm,
        rightMargin=2 * cm,
        topMargin=1.8 * cm,
        bottomMargin=1.8 * cm,
        title=document.title,
        subject=document.notice,
        author="Wolf Quant Fund (wqf.reporting)",
        creator="wqf.reporting",
        invariant=1,
        pageCompression=0,
    )
    story: list = [
        Paragraph(escape(document.notice), _NOTICE),
        Paragraph(escape(document.title), _STYLES["Title"]),
        Paragraph(escape(document.subtitle), _STYLES["BodyText"]),
        Spacer(1, 6),
    ]
    for section in document.sections:
        story += _section_flowables(section)
    pdf.build(story)
    return target
