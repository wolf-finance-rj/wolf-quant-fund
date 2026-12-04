"""Testes de integração do gerador de lâmina e carta (Issue #16)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from wqf.reporting import (
    ReportInputError,
    ReportOutputError,
    build_carta,
    build_lamina,
    generate_reports,
    load_report_input,
    report_input_from_mapping,
)
from wqf.reporting.document import EDITORIAL_PLACEHOLDER, MISSING, SIMULATION_NOTICE

FIXTURE = Path(__file__).parents[1] / "fixtures" / "report_input_example.json"


@pytest.fixture
def raw() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


@pytest.fixture
def generated(tmp_path: Path) -> dict[str, Path]:
    return generate_reports(load_report_input(FIXTURE), tmp_path / "out")


def _rows(document, key: str) -> dict[str, str]:
    section = next(s for s in document.sections if s.key == key)
    return dict(section.table.rows)


def test_generates_html_and_pdf_for_lamina_and_carta(generated: dict[str, Path]) -> None:
    assert set(generated) == {"lamina.html", "lamina.pdf", "carta.html", "carta.pdf"}
    for path in generated.values():
        assert path.is_file() and path.stat().st_size > 0
    for key in ("lamina.pdf", "carta.pdf"):
        content = generated[key].read_bytes()
        assert content.startswith(b"%PDF-") and content.rstrip().endswith(b"%%EOF")


def test_lamina_sections_values_and_units() -> None:
    lamina = build_lamina(load_report_input(FIXTURE))
    assert [s.key for s in lamina.sections] == [
        "identificacao",
        "desempenho",
        "risco",
        "grafico-pl",
        "grafico-drawdown",
        "dados-ausentes",
    ]
    performance = _rows(lamina, "desempenho")
    assert performance["Retorno do fundo no período"] == "0,95%"
    assert performance["CDI no período"] == "0,41%"
    assert performance["Ibovespa no período"] == "1,23%"
    assert performance["Volatilidade anualizada"] == "4,58% a.a."
    assert performance["Drawdown máximo"] == "0,71%"
    assert performance["PL inicial"] == "R$ 100.000.000,00"
    assert performance["PL final"] == "R$ 100.955.000,00"
    assert performance["Custos de transação"] == "R$ 15.000,00"
    assert performance["Operações executadas"] == "4"
    risk = _rows(lamina, "risco")
    assert risk["Nível de alerta"] == "Normal"
    assert risk["Exposição bruta máxima"] == "45,12% do PL"
    identification = _rows(lamina, "identificacao")
    assert identification["Período"] == "02/01/2026 a 15/01/2026"
    assert identification["Pregões na série"] == "10"


def test_charts_are_generated_from_the_nav_series() -> None:
    data = load_report_input(FIXTURE)
    lamina = build_lamina(data)
    nav = next(s.chart for s in lamina.sections if s.key == "grafico-pl")
    drawdown = next(s.chart for s in lamina.sections if s.key == "grafico-drawdown")
    assert [v for _, v in nav.points] == [float(p.nav_brl) for p in data.nav_series]
    assert min(v for _, v in drawdown.points) == pytest.approx(-data.metrics.max_drawdown * 100)
    assert drawdown.points[0][1] == 0


def test_html_flags_simulation_and_contains_tables_and_charts(
    generated: dict[str, Path],
) -> None:
    html = generated["lamina.html"].read_text(encoding="utf-8")
    assert html.startswith("<!DOCTYPE html>")
    assert 'id="aviso-simulacao"' in html
    assert SIMULATION_NOTICE in html
    assert '<meta name="wqf-simulated" content="true">' in html
    assert html.count("<svg") == 2 and html.count("<table>") == 3
    for text in ("R$ 100.955.000,00", "4,58% a.a.", "45,12% do PL", "02/01/2026"):
        assert text in html


def test_pdf_contains_notice_and_formatted_values(generated: dict[str, Path]) -> None:
    pdf = generated["lamina.pdf"].read_bytes()
    for text in (b"SIMULA", b"R$ 100.955.000,00", b"4,58% a.a.", b"45,12% do PL"):
        assert text in pdf


def test_carta_has_letter_structure_and_editorial_placeholder(
    generated: dict[str, Path],
) -> None:
    carta = build_carta(load_report_input(FIXTURE))
    assert [s.key for s in carta.sections] == [
        "resultado",
        "grafico-pl",
        "contribuicao",
        "risco",
        "alteracoes",
        "cenario",
        "dados-ausentes",
    ]
    contributions = _rows(carta, "contribuicao")
    assert contributions == {"Caixa (CDI)": "0,04%", "Pairs Trading": "0,91%", "Total": "0,95%"}
    html = generated["carta.html"].read_text(encoding="utf-8")
    assert html.count(EDITORIAL_PLACEHOLDER) == 3
    assert SIMULATION_NOTICE in html


def test_values_come_from_input_not_from_template(raw: dict, tmp_path: Path) -> None:
    raw["metrics"]["benchmark_return"] = -0.0456
    raw["risk"]["alert_level"] = "ATENCAO"
    paths = generate_reports(report_input_from_mapping(raw), tmp_path, formats=["html"])
    html = paths["lamina.html"].read_text(encoding="utf-8")
    assert "-4,56%" in html and "Atenção" in html
    assert "1,23%" not in html


def test_missing_optional_data_is_flagged(raw: dict, tmp_path: Path) -> None:
    raw["metrics"]["cdi_return"] = None
    del raw["metrics"]["annualized_volatility"]
    raw["strategy_contributions"] = None
    data = report_input_from_mapping(raw)
    assert data.missing_optional_fields() == (
        "metrics.cdi_return",
        "metrics.annualized_volatility",
        "strategy_contributions",
    )
    lamina = build_lamina(data)
    assert _rows(lamina, "desempenho")["CDI no período"] == MISSING
    assert _rows(lamina, "desempenho")["Volatilidade anualizada"] == MISSING
    paths = generate_reports(data, tmp_path)
    carta = paths["carta.html"].read_text(encoding="utf-8")
    assert "metrics.cdi_return, metrics.annualized_volatility, strategy_contributions" in carta
    assert "a entrada não traz a contribuição por estratégia" in carta


def test_complete_input_reports_no_missing_data() -> None:
    lamina = build_lamina(load_report_input(FIXTURE))
    section = next(s for s in lamina.sections if s.key == "dados-ausentes")
    assert section.paragraphs == ("Todos os campos previstos foram informados.",)


def test_missing_required_fields_are_all_listed(raw: dict) -> None:
    del raw["closing_id"]
    del raw["metrics"]["ending_nav_brl"]
    raw["risk"] = {}
    raw["nav_series"] = []
    with pytest.raises(ReportInputError) as error:
        report_input_from_mapping(raw)
    message = str(error.value)
    for name in ("closing_id", "metrics.ending_nav_brl", "risk.alert_level", "nav_series"):
        assert name in message


def _set(path: str, value):
    def change(raw: dict) -> None:
        *parents, leaf = path.split(".")
        target = raw
        for key in parents:
            target = target[key]
        target[leaf] = value

    return change


def _swap_first_sessions(raw: dict) -> None:
    series = raw["nav_series"]
    series[0]["session"], series[1]["session"] = series[1]["session"], series[0]["session"]


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (_set("metrics.total_return", 0.02), "PL final/inicial"),
        (_set("metrics.ending_nav_brl", "101000000.00"), "PL final/inicial"),
        (_set("metrics.max_drawdown", 0.05), "drawdown da série"),
        (_set("metrics.max_drawdown", -0.01), "entre 0 e 1"),
        (_set("metrics.annualized_volatility", -0.1), "volatility negativa"),
        (_set("metrics.cdi_return", float("nan")), "não é um número finito"),
        (_set("metrics.starting_nav_brl", 100000000.0), "texto ou inteiro"),
        (_set("metrics.total_transaction_costs_brl", "-1.00"), "transaction_costs"),
        (_set("metrics.trade_events_count", -2), "trade_events_count"),
        (_set("risk.alert_level", "VERMELHO"), "alert_level"),
        (_set("risk.max_short_exposure_ratio", -0.1), "negativo"),
        (_set("simulated", False), "simulados"),
        (_set("period_end", "2026-01-10"), "fora do período"),
        (_set("period_start", "2026-02-01"), "period_start posterior"),
        (_set("strategy_contributions", {"Pairs Trading": 0.5}), "strategy_contributions"),
        (_set("strategy_contributions", {}), "strategy_contributions vazio"),
        (_swap_first_sessions, "fora de ordem"),
        (_set("nav_series", [{"session": "2026-01-15", "nav_brl": "100955000.00"}]), "2 preg"),
    ],
)
def test_inconsistent_values_are_rejected(raw: dict, change, expected: str) -> None:
    change(raw)
    with pytest.raises(ReportInputError, match=expected):
        report_input_from_mapping(raw)


def test_inconsistent_series_end_is_rejected(raw: dict) -> None:
    raw["nav_series"][-1]["nav_brl"] = "100900000.00"
    with pytest.raises(ReportInputError, match="último PL"):
        report_input_from_mapping(raw)


def test_generation_is_reproducible(tmp_path: Path) -> None:
    first = generate_reports(load_report_input(FIXTURE), tmp_path / "a")
    second = generate_reports(load_report_input(FIXTURE), tmp_path / "b")
    for key in first:
        assert first[key].read_bytes() == second[key].read_bytes(), key


def test_existing_files_are_not_overwritten(tmp_path: Path) -> None:
    data = load_report_input(FIXTURE)
    generate_reports(data, tmp_path, formats=["html"])
    with pytest.raises(ReportOutputError):
        generate_reports(data, tmp_path, formats=["html"])
    assert set(generate_reports(data, tmp_path, formats=["html"], overwrite=True)) == {
        "lamina.html",
        "carta.html",
    }


def test_unknown_format_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="Formatos aceitos"):
        generate_reports(load_report_input(FIXTURE), tmp_path, formats=["docx"])
