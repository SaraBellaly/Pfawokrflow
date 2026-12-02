"""Chargement des profils de fonds."""

from __future__ import annotations

from pathlib import Path

from box1.models import FundProfile

FUNDS_DIR = Path(__file__).resolve().parents[2] / "config" / "funds"


def load_fund(name: str = "subvention-innovation-fictive") -> FundProfile:
    return FundProfile.model_validate_json((FUNDS_DIR / f"{name}.json").read_text(encoding="utf-8"), strict=False)
