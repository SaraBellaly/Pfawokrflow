"""Tests de la Box 1 sur données synthétiques, avec le vrai moteur OCR local."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

pytest.importorskip("rapidocr_onnxruntime")
from fastapi import FastAPI
from fastapi.testclient import TestClient

from box1 import synthetic as syn
from box1.documents import read_form
from box1.face import HogFaceEngine, verify_face
from box1.models import CaseStatus, IdentityDocumentKind, ReviewStatus
from box1.mrz import build_td1, build_td3, check_digit, parse_mrz
from box1.ocr import RapidOcrEngine
from box1.portal import InvalidPortalToken, PortalTokens, create_portal_router
from box1.scenarios import (IDENTITY_SCENARIOS, NOW, RESPONSE_SCENARIOS, TEST_SECRET, TODAY, identity_inputs, issue_codes,
                            make_service, run_response_scenario, valid_registry)
from box1.service import Box1Error, ResponseAlreadyReceived, verify_audit_chain
from core.models import DossierStatus


@pytest.fixture(scope="session")
def ocr():
    return RapidOcrEngine()


@pytest.fixture(scope="session")
def face():
    return HogFaceEngine()


def test_check_digit_reference_values() -> None:
    assert check_digit("520727") == "3"
    assert check_digit("AB2134<<<") == "5"


@pytest.mark.parametrize("builder", ["td1", "td3"])
def test_mrz_round_trip_and_ocr_repair(builder: str) -> None:
    args = ("UTO", "AO3467994", date(1990, 1, 2), "F", date(2030, 3, 4), "UTO", "FICTIF-ZEPHYR", "NOA")
    lines = build_td1("I", *args) if builder == "td1" else build_td3(*args)
    parsed = parse_mrz(lines, TODAY)
    assert parsed.valid and parsed.document_number == "AO3467994" and parsed.birth_date == date(1990, 1, 2)
    damaged = [line.replace("AO3467994", "A03467994") for line in lines]
    repaired = parse_mrz(damaged, TODAY)
    assert repaired.checks["document_number"] and repaired.document_number == "AO3467994"


@pytest.mark.parametrize("scenario", IDENTITY_SCENARIOS, ids=lambda item: item.name)
def test_identity_scenarios(scenario, ocr, face) -> None:
    applicant, document, selfie, frames = identity_inputs(scenario)
    service = make_service(ocr, face)
    case = service.start_application("APP-ID", applicant, document, selfie, frames)
    codes = issue_codes(case.issues)
    assert scenario.expected <= codes
    if scenario.expected:
        assert case.status is CaseStatus.IDENTITY_REVIEW
        with pytest.raises(Box1Error):
            service.send_documents("APP-ID")
    else:
        assert not codes and case.status is CaseStatus.IDENTITY_VERIFIED
        assert case.identity.kind is scenario.kind
    assert verify_audit_chain(case.audit)


@pytest.mark.parametrize("scenario", RESPONSE_SCENARIOS, ids=lambda item: item.name)
def test_response_scenarios(scenario, ocr, face) -> None:
    service, case = run_response_scenario(scenario, ocr, face)
    codes = issue_codes(case.form.issues)
    assert codes == set(scenario.expected)
    assert case.status is (CaseStatus.RESPONSE_REJECTED if scenario.expected else CaseStatus.READY_FOR_INTAKE)
    assert case.form.status is (ReviewStatus.REJECTED if scenario.expected else ReviewStatus.PASSED)
    decision = case.audit[-2 if case.handoff else -1].payload
    assert decision["decision"] == ("auto_rejected" if scenario.expected else "auto_validated") and decision["decided_by"] == "box1-agent"
    assert (case.handoff is None) == bool(scenario.expected)
    assert read_form(case.final_form_pdf)["organization_name"] == case.applicant.organization_name
    assert verify_audit_chain(case.audit)


def test_face_engine_never_accepts_held_out_impostors(face) -> None:
    people = [syn.make_person(index) for index in range(400, 430)]
    portraits = {person.key: syn.render_face(person.key, variant="document").convert("L").convert("RGB") for person in people}
    selfies = {person.key: syn.selfie(person.key) for person in people}
    embeddings = {key: face.embedding(value) for key, value in portraits.items()}, {key: face.embedding(value) for key, value in selfies.items()}
    for left in people:
        assert embeddings[0][left.key] @ embeddings[1][left.key] >= face.match_threshold
        for right in people:
            if left.key != right.key:
                assert embeddings[0][left.key] @ embeddings[1][right.key] < face.match_threshold


def test_missing_face_requires_review(face) -> None:
    blank = syn.Image.new("RGB", (320, 400), (220, 220, 220))
    result = verify_face(blank, blank, [blank] * 6, face)
    assert result.status is ReviewStatus.MANUAL_REVIEW and {"FACE_NOT_FOUND", "LIVENESS_FAILED"} <= issue_codes(result.issues)


def test_audit_contains_no_personal_data_and_detects_tampering(ocr, face) -> None:
    service, case = run_response_scenario(RESPONSE_SCENARIOS[0], ocr, face, 301)
    text = " ".join(event.model_dump_json() for event in case.audit)
    for secret in (case.applicant.surname, case.applicant.given_names, case.applicant.email, case.applicant.tax_id):
        assert secret not in text
    forged = case.audit[1].model_copy(update={"payload": {"status": "passed"}})
    assert not verify_audit_chain([case.audit[0], forged, *case.audit[2:]])


def test_invalid_documents_are_rejected_without_human(ocr, face) -> None:
    scenario = next(item for item in RESPONSE_SCENARIOS if item.name == "champ_manquant")
    service, case = run_response_scenario(scenario, ocr, face, 302)
    assert case.status is CaseStatus.RESPONSE_REJECTED and case.handoff is None
    with pytest.raises(Box1Error):
        service.create_intake_dossier(case.application_id)
    with pytest.raises(ResponseAlreadyReceived):
        service.receive_response(case.application_id, case.response_files)
    mail = case.outbox[-1]
    assert mail["subject"].endswith("documents non conformes") and "Titre du projet" in mail["body"]
    assert case.audit[-1].payload["blocking_issues"] == ["FIELD_MISSING"] and verify_audit_chain(case.audit)


def test_valid_documents_go_to_intake_without_human(ocr, face) -> None:
    service, case = run_response_scenario(RESPONSE_SCENARIOS[0], ocr, face, 304)
    assert case.status is CaseStatus.READY_FOR_INTAKE and case.form.reviewed_by is None
    client, dossier = case.handoff
    assert dossier.status is DossierStatus.SUBMITTED and dossier.client_id == client.client_id
    assert {piece.piece_type.value for piece in dossier.pieces} == {"identity_document", "balance_sheet", "quote"}
    assert [event.event_type.value for event in case.audit[-2:]] == ["application_form_completed", "intake_handoff_created"]
    assert service.create_intake_dossier(case.application_id) == case.handoff  # pas de second dossier
    assert verify_audit_chain(case.audit)


def test_missing_financial_piece_is_left_to_intake(ocr, face) -> None:
    from box1.scenarios import ResponseScenario
    handed = []
    service, case = run_response_scenario(ResponseScenario("devis_absent", options={"omit": ("quote",)}), ocr, face, 305,
                                          on_handoff=handed.append)
    assert case.status is CaseStatus.READY_FOR_INTAKE and handed == [case]
    assert [(item.code, item.blocking) for item in case.form.issues] == [("DOCUMENT_MISSING", False)]
    assert {piece.piece_type.value for piece in case.handoff[1].pieces} == {"identity_document", "balance_sheet"}


def test_identity_review_can_unlock_sending(ocr, face) -> None:
    scenario = next(item for item in IDENTITY_SCENARIOS if item.name == "photo_immobile")
    applicant, document, selfie, frames = identity_inputs(scenario)
    service = make_service(ocr, face)
    service.start_application("APP-REVIEW", applicant, document, selfie, frames)
    service.approve_identity("APP-REVIEW", "reviewer-1", "Contrôle en présentiel fictif")
    assert service.send_documents("APP-REVIEW")


def test_portal_flow_and_security(ocr, face) -> None:
    person = syn.make_person(303)
    now = {"value": NOW}
    service = make_service(ocr, face, valid_registry(person), clock=lambda: now["value"])
    case = service.start_application("APP-PORTAL", person.applicant, syn.capture_document(syn.render_identity_document(person), "portal"), syn.selfie(person.key), syn.blink_sequence(person.key))
    token = service.send_documents("APP-PORTAL")
    assert case.outbox[0]["delivery"] == "simulated" and token in case.outbox[0]["body"]
    app = FastAPI()
    app.include_router(create_portal_router(service))
    client = TestClient(app)
    assert client.get("/box1/portal/invalid.token").status_code == 401
    assert client.get(f"/box1/portal/{token[:-2]}aa").status_code == 401
    assert client.get(f"/box1/portal/{token}/documents/secret.pdf").status_code == 404
    summary = client.get(f"/box1/portal/{token}").json()
    assert "formulaire_reponse.pdf" in summary["documents_to_download"]
    template = client.get(f"/box1/portal/{token}/documents/formulaire_reponse.pdf")
    assert read_form(template.content)["tax_id"] == person.applicant.tax_id
    assert client.post(f"/box1/portal/{token}/response", files={"unknown": ("a.pdf", b"%PDF-1.4")}).status_code == 422
    assert client.post(f"/box1/portal/{token}/response", files={"quote": ("a.pdf", b"not a pdf")}).status_code == 422
    files = syn.build_client_response(person, template.content, TODAY)
    response = client.post(f"/box1/portal/{token}/response", files={name: (f"{name}.pdf", content, "application/pdf") for name, content in files.items()})
    assert response.status_code == 200 and response.json() == {"status": "ready_for_intake", "issues": []}
    assert client.post(f"/box1/portal/{token}/response", files={"quote": ("q.pdf", files["quote"])}).status_code == 409
    now["value"] = NOW + timedelta(days=15)
    assert client.get(f"/box1/portal/{token}").status_code == 401
    with pytest.raises(ResponseAlreadyReceived):
        service.receive_response("APP-PORTAL", files)


def test_portal_token_rejects_short_secret_and_other_key() -> None:
    with pytest.raises(ValueError):
        PortalTokens("court")
    token = PortalTokens(TEST_SECRET).issue("APP", NOW + timedelta(days=1))
    with pytest.raises(InvalidPortalToken):
        PortalTokens("x" * 40).verify(token, NOW)


def test_all_identity_document_kinds_are_accepted_by_fund() -> None:
    from box1.funds import load_fund
    assert set(load_fund().accepted_identity_documents) == set(IdentityDocumentKind)
