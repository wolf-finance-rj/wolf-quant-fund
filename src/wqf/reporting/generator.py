"""Geração dos arquivos da lâmina e da carta a partir de um ``ReportInput``."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from wqf.reporting.document import build_carta, build_lamina
from wqf.reporting.html import render_html
from wqf.reporting.models import ReportInput
from wqf.reporting.pdf import render_pdf

FORMATS = ("html", "pdf")


class ReportOutputError(FileExistsError):
    """O arquivo de saída já existe e ``overwrite`` não foi pedido."""


def generate_reports(
    data: ReportInput,
    output_dir: str | Path,
    *,
    formats: Iterable[str] = FORMATS,
    overwrite: bool = False,
) -> dict[str, Path]:
    """Gera ``lamina`` e ``carta`` nos formatos pedidos e devolve os caminhos.

    As chaves do resultado são ``"<documento>.<formato>"``, por exemplo
    ``"lamina.pdf"``. Nenhum arquivo é sobrescrito sem ``overwrite=True``.
    """
    chosen = tuple(dict.fromkeys(formats))
    unknown = [f for f in chosen if f not in FORMATS]
    if unknown or not chosen:
        raise ValueError(f"Formatos aceitos: {', '.join(FORMATS)}; recebido: {chosen}")

    out = Path(output_dir)
    documents = {"lamina": build_lamina(data), "carta": build_carta(data)}
    targets = {f"{name}.{fmt}": out / f"{name}.{fmt}" for name in documents for fmt in chosen}
    existing = [str(p) for p in targets.values() if p.exists()]
    if existing and not overwrite:
        raise ReportOutputError(f"Arquivos já existem (use overwrite=True): {existing}")

    out.mkdir(parents=True, exist_ok=True)
    for key, path in targets.items():
        name, fmt = key.split(".")
        if fmt == "html":
            path.write_text(render_html(documents[name]), encoding="utf-8", newline="\n")
        else:
            render_pdf(documents[name], path)
    return targets
