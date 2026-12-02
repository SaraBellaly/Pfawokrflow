"""Le moteur de routage reproduit le résultat attendu des 27 fixtures (critère de réussite du MVP)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from box2.routing import route
from core.models import Client, Dossier
from core.names import NameComparison, compare_names, name_key

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "dossiers"
FILES = sorted(FIXTURES.glob("DOS-FICT-*.json"))
SENSITIVE = json.loads((FIXTURES / "_sensitive_list.json").read_text(encoding="utf-8"))["entries"]


def processed_dossier(fixture: dict) -> Dossier:
    """Dossier tel qu'après OCR et extraction : on injecte les valeurs attendues des pièces."""
    expected = {piece["piece_id"]: piece for piece in fixture["expected"]["pieces"]}
    pieces = []
    for piece in fixture["dossier"]["pieces"]:
        result = expected[piece["piece_id"]]
        pieces.append(piece | {"ocr_status": result["ocr_status"], "ocr_text": result["ocr_text"], "extracted_fields": result["extracted_fields"]})
    return Dossier.model_validate_json(json.dumps(fixture["dossier"] | {"pieces": pieces}))


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.stem)
def test_routing_matches_every_fixture(path: Path) -> None:
    fixture = json.loads(path.read_text(encoding="utf-8"))
    outcome = route(Client.model_validate_json(json.dumps(fixture["client"])), processed_dossier(fixture), SENSITIVE)
    expected = fixture["expected"]
    assert (outcome.routing.value if outcome.routing else None) == expected["routing"]
    assert outcome.triggered_rules == expected["triggered_rules"]
    assert outcome.status.value == expected["status"]
    assert outcome.decision_type.value == expected["decision_type"]
    assert [item.value for item in outcome.missing_pieces] == sorted(expected["missing_pieces"])


@pytest.mark.parametrize("left,right,result", [
    ("Atelier Noa SARL", "ATELIER NOA S.A.R.L.", NameComparison.SAME),
    ("Société Générale d'Emballage", "Societe Generale d Emballage", NameComparison.SAME),
    ("Atlas  Pack   SARL", "Atlas Pack SARL", NameComparison.SAME),
    ("Atlas Pack SARL", "Atlas Pack SARL AU", NameComparison.LEGAL_FORM_DIFFERS),
    ("Atlas Pack SARL", "Atlas Pack", NameComparison.SAME),
    ("Atlas Pack SARL", "Atlas Pak SARL", NameComparison.DIFFERENT),
    ("Atlas Pack SARL", "Atlas Print SARL", NameComparison.DIFFERENT),
    ("Verrerie Kappa (FICTIF) SARL", "Verrerie Kappa (FICTIF) SAS", NameComparison.LEGAL_FORM_DIFFERS),
])
def test_name_comparison_option_c(left: str, right: str, result: NameComparison) -> None:
    assert compare_names(left, right) is result
    assert compare_names(right, left) is result


def test_name_key_extracts_canonical_legal_form() -> None:
    assert name_key("Négoce Sigma (FICTIF) S.A.R.L.") == name_key("NEGOCE SIGMA FICTIF SARL")
    assert name_key("Atlas Pack S.A.R.L. A.U.").legal_form == "SARLAU"
