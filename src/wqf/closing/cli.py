"""Interface de linha de comando (CLI) reproduzível para fechamento experimental (Issue #15)."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from wqf.closing.models import ClosingConfig
from wqf.closing.runner import run_experimental_closing, verify_closing_package


def build_parser() -> argparse.ArgumentParser:
    """Constrói o parser de argumentos de linha de comando para o fechamento experimental."""
    parser = argparse.ArgumentParser(
        prog="python -m wqf.closing",
        description="Executa ou audita uma rodada reproduzível de fechamento experimental.",
    )
    parser.add_argument(
        "--closing-id",
        required=True,
        help="Identificador único do fechamento (ex.: exp-2026-w01).",
    )
    parser.add_argument(
        "--output-root",
        type=Path,
        default=Path("data/closings"),
        help="Diretório base onde a pasta <closing_id> será criada.",
    )
    parser.add_argument(
        "--config-path",
        type=Path,
        default=Path("config/parametros.toml"),
        help="Caminho para o arquivo de parâmetros TOML do fundo.",
    )
    parser.add_argument(
        "--start-date",
        default="2026-01-02",
        help="Data inicial da janela (YYYY-MM-DD).",
    )
    parser.add_argument(
        "--end-date",
        default="2026-01-15",
        help="Data final da janela (YYYY-MM-DD).",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Apenas verifica a integridade SHA-256 de um pacote de fechamento já existente.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Ponto de entrada executável da CLI de fechamento experimental."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    closing_dir = Path(args.output_root) / args.closing_id.strip()
    if args.verify_only:
        manifest = verify_closing_package(closing_dir)
        print(
            f"[OK] Pacote de fechamento '{manifest.closing_id}' íntegro "
            f"({len(manifest.artifacts)} artefatos verificados)."
        )
        return 0

    config = ClosingConfig(
        closing_id=args.closing_id,
        output_root=Path(args.output_root),
        config_path=Path(args.config_path),
        start_date=date.fromisoformat(args.start_date),
        end_date=date.fromisoformat(args.end_date),
    )
    manifest = run_experimental_closing(config)
    print(
        f"[OK] Fechamento experimental '{manifest.closing_id}' concluído em '{closing_dir}'. "
        f"NAV final: R$ {manifest.metrics.ending_nav_brl} | Alerta: {manifest.risk.alert_level}"
    )
    return 0
