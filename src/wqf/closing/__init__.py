"""Pacote de fechamento experimental reproduzível do Wolf Quant Fund (Issue #15)."""

from wqf.closing.cli import main
from wqf.closing.models import (
    CLOSING_SCHEMA_VERSION,
    AlertLevel,
    ClosingAlreadyExistsError,
    ClosingArtifactRecord,
    ClosingConfig,
    ClosingError,
    ClosingManifest,
    ClosingMetricsSummary,
    ClosingRiskSummary,
)
from wqf.closing.runner import (
    build_synthetic_closing_providers,
    run_experimental_closing,
    verify_closing_package,
)

__all__ = [
    "CLOSING_SCHEMA_VERSION",
    "AlertLevel",
    "ClosingAlreadyExistsError",
    "ClosingArtifactRecord",
    "ClosingConfig",
    "ClosingError",
    "ClosingManifest",
    "ClosingMetricsSummary",
    "ClosingRiskSummary",
    "build_synthetic_closing_providers",
    "main",
    "run_experimental_closing",
    "verify_closing_package",
]
