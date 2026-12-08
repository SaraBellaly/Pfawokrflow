"""Exemple secondaire FICT-ENT-001 : chargement, limites du fonds, équilibre du budget et rejeu Box 1 puis Box 2.

La startup de référence commune du projet est FOC (voir tests/test_foc.py).
"""

import json
from datetime import datetime, time, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from PIL import Image
from pypdf import PdfReader

from box1 import synthetic as syn
from box1.certificates import InMemoryCertificateRegistry
from box1.face import HogFaceEngine
from box1.funds import load_fund
from box1.models import Applicant
from box1.portal import PortalTokens
from box1.service import Box1Service, verify_audit_chain
from box2.extraction import parse_amount
from box2.intake import IntakeAgent

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures"
STARTUPS_DIR = FIXTURES_DIR / "startups"
NAMES = ("FICT-ENT-001", "FICT-ENT-001-sensible")


@pytest.fixture(params=NAMES)
def startup(request) -> dict:
    return json.loads((STARTUPS_DIR / f"{request.param}.json").read_text(encoding="utf-8"))


def test_startup_loads_and_is_fictitious(startup: dict) -> None:
    assert startup["_fictitious"] is True
    assert startup["fixture_id"] in NAMES
    assert all((STARTUPS_DIR / path).is_file() for path in startup["pieces"].values())


def test_fund_limits_are_the_expected_ones() -> None:
    fund = load_fund()
    assert (fund.min_amount, fund.max_amount) == (Decimal("5000"), Decimal("50000"))
    assert fund.max_funding_rate_percent == 60 and fund.allowed_countries == ["MA"]


def test_amounts_respect_the_fund(startup: dict) -> None:
    fund, project = load_fund(), startup["project"]
    requested, total = Decimal(project["requested_amount"]), Decimal(project["total_cost"])
    assert startup["fund_id"] == fund.fund_id
    assert fund.min_amount <= requested <= fund.max_amount
    assert requested * 100 <= total * fund.max_funding_rate_percent
    assert startup["startup"]["country"] in fund.allowed_countries
    assert startup["applicant"]["country"] == startup["startup"]["country"]


def test_budget_equals_total_cost(startup: dict) -> None:
    project = startup["project"]
    total = Decimal(project["total_cost"])
    assert sum(Decimal(line["amount"]) for line in startup["budget"]) == total
    assert Decimal(project["requested_amount"]) + Decimal(project["own_contribution"]) == total
    text = PdfReader(STARTUPS_DIR / startup["pieces"]["project_budget"]).pages[0].extract_text()
    line = next(item for item in text.splitlines() if item.startswith("Cout total"))
    assert Decimal(parse_amount(line.split(":", 1)[1])) == total


def test_replay_box1_then_box2(startup: dict) -> None:
    pytest.importorskip("rapidocr_onnxruntime")
    from box1.ocr import RapidOcrEngine

    now = datetime.combine(datetime.fromisoformat(startup["reference_date"]), time(9), timezone.utc)
    expected, application_id = startup["expected"], startup["application_id"]
    files = {name: (STARTUPS_DIR / path).read_bytes() for name, path in startup["pieces"].items() if name != "identity_document"}
    registry = InMemoryCertificateRegistry({item["verification_code"]: item["registry_status"] for item in startup["certificates"].values()})
    ocr = RapidOcrEngine()
    box1 = Box1Service(load_fund(), ocr, HogFaceEngine(), registry, PortalTokens("synthetic-test-secret-not-for-production"), clock=lambda: now)
    applicant = Applicant.model_validate_json(json.dumps(startup["applicant"]))
    face_key = startup["identity"]["synthetic_face_key"]
    with Image.open(STARTUPS_DIR / startup["pieces"]["identity_document"]) as image:
        document = image.convert("RGB")

    case = box1.start_application(application_id, applicant, document, syn.selfie(face_key), syn.blink_sequence(face_key))
    assert case.status.value == "identity_verified" and not case.issues
    box1.send_documents(application_id)
    case = box1.receive_response(application_id, files)
    assert case.status.value == expected["box1_status"] and not case.issues

    client, dossier = box1.create_intake_dossier(application_id)
    sensitive = json.loads((FIXTURES_DIR / "dossiers" / "_sensitive_list.json").read_text(encoding="utf-8"))["entries"]
    result = IntakeAgent(ocr, sensitive, clock=lambda: now).open_case(client, dossier, box1.intake_files(application_id), case.audit)
    assert result.outcome.routing.value == expected["routing"]
    assert result.outcome.triggered_rules == expected["triggered_rules"]
    assert result.decisions[-1].decision_type.value == expected["decision_type"]
    assert result.dossier.status.value == expected["status"]
    assert result.decisions[-1].decided_at == now
    assert verify_audit_chain(result.audit)
