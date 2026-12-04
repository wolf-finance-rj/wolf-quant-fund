"""Geração programática da lâmina e da carta (HTML e PDF) a partir do fechamento.

Uso mínimo::

    from wqf.reporting import generate_reports, load_report_input

    dados = load_report_input("tests/fixtures/report_input_example.json")
    generate_reports(dados, "data/reports/exemplo")

Os indicadores vêm sempre da entrada validada; os relatórios sinalizam que o
resultado é simulado e listam os dados ausentes. Redação editorial, aprovação e
publicação ficam fora deste pacote; a CLI da lâmina semanal é a Issue #19.
"""

from wqf.reporting.document import ReportDocument, build_carta, build_lamina
from wqf.reporting.generator import ReportOutputError, generate_reports
from wqf.reporting.html import render_html
from wqf.reporting.models import (
    NavPoint,
    ReportInput,
    ReportInputError,
    ReportMetrics,
    ReportRisk,
    load_report_input,
    report_input_from_mapping,
)
from wqf.reporting.pdf import render_pdf

__all__ = [
    "NavPoint",
    "ReportDocument",
    "ReportInput",
    "ReportInputError",
    "ReportMetrics",
    "ReportOutputError",
    "ReportRisk",
    "build_carta",
    "build_lamina",
    "generate_reports",
    "load_report_input",
    "render_html",
    "render_pdf",
    "report_input_from_mapping",
]
