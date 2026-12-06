"""Agent Intake de bout en bout sur des bilans et devis synthétiques (PDF natifs et scans)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("rapidocr_onnxruntime")
from box1.ocr import RapidOcrEngine
from box1.service import verify_audit_chain
from box2.intake import IntakeAgent, IntakeError
from box2.scenarios import INTAKE_SCENARIOS, financial_documents, intake_inputs
from core.models import DossierStatus, PieceType

SENSITIVE = json.loads((Path(__file__).resolve().parents[1] / "fixtures" / "dossiers" / "_sensitive_list.json").read_text(encoding="utf-8"))["entries"]
SCENARIOS = {item.name: item for item in INTAKE_SCENARIOS}


@pytest.fixture(scope="module")
def ocr():
    return RapidOcrEngine()


def agent(ocr) -> IntakeAgent:
    return IntakeAgent(ocr, SENSITIVE)


@pytest.mark.parametrize("scenario", INTAKE_SCENARIOS, ids=lambda item: item.name)
def test_intake_scenarios(scenario, ocr) -> None:
    client, dossier, files = intake_inputs(scenario)
    case = agent(ocr).open_case(client, dossier, files)
    assert case.outcome.triggered_rules == list(scenario.expected_rules)
    assert case.dossier.status.value == scenario.expected_status
    assert verify_audit_chain(case.audit)
    events = [event.event_type.value for event in case.audit]
    assert events[0] == "dossier_submitted" and "decision_recorded" in events
    if scenario.expected_status == "pending_human_review":
        assert "escalated_to_human" in events
    text = " ".join(event.model_dump_json() for event in case.audit)
    assert client.legal_representative not in text


def test_extracted_values_reach_the_dossier(ocr) -> None:
    client, dossier, files = intake_inputs(SCENARIOS["intake_scans"], 2)
    case = agent(ocr).open_case(client, dossier, files)
    values = {(piece.piece_type.value, item.name): item.value for piece in case.dossier.pieces for item in piece.extracted_fields}
    assert values[("balance_sheet", "revenue")] == "250000.00" and values[("quote", "total_amount_incl_tax")] == "60000.00"
    assert case.dossier.final_decision.decision_type.value == "auto_forward"


def test_missing_quote_then_received(ocr) -> None:
    intake = agent(ocr)
    client, dossier, files = intake_inputs(SCENARIOS["intake_devis_manquant"], 3)
    case = intake.open_case(client, dossier, files)
    assert case.dossier.reminder_count == 1 and case.decisions[-1].decision_type.value == "request_documents"
    assert case.outbox[-1]["delivery"] == "simulated"
    quote = financial_documents(client.legal_name, SCENARIOS["intake_simple"], "relance")["quote"]
    case = intake.add_documents(dossier.dossier_id, {PieceType.QUOTE: quote})
    assert case.dossier.status is DossierStatus.READY_FOR_ANALYSIS and case.outcome.triggered_rules == ["R9"]
    assert verify_audit_chain(case.audit)


def test_two_reminders_without_answer_escalate(ocr) -> None:
    intake = agent(ocr)
    client, dossier, files = intake_inputs(SCENARIOS["intake_devis_manquant"], 4)
    intake.open_case(client, dossier, files)
    case = intake.process(dossier.dossier_id)
    assert case.dossier.reminder_count == 2 and case.dossier.status is DossierStatus.AWAITING_DOCUMENTS
    case = intake.process(dossier.dossier_id)
    assert case.outcome.triggered_rules == ["R5"] and case.dossier.status is DossierStatus.PENDING_HUMAN_REVIEW


@pytest.mark.parametrize("approve,status", [(True, DossierStatus.READY_FOR_ANALYSIS), (False, DossierStatus.REJECTED)])
def test_human_decision_on_sensitive_case(approve, status, ocr) -> None:
    intake = agent(ocr)
    client, dossier, files = intake_inputs(SCENARIOS["intake_devis_autre_societe"], 5 if approve else 6)
    intake.open_case(client, dossier, files)
    with pytest.raises(IntakeError):
        intake.human_decision(dossier.dossier_id, "validateur", approve, " ")
    case = intake.human_decision(dossier.dossier_id, "validateur", approve, "Contrôle humain de test")
    assert case.dossier.status is status and case.dossier.final_decision.author_type.value == "human"
    with pytest.raises(IntakeError):
        intake.human_decision(dossier.dossier_id, "validateur", approve, "Deuxième décision")
    assert verify_audit_chain(case.audit)


def test_agent_refuses_unexpected_calls(ocr) -> None:
    intake = agent(ocr)
    client, dossier, files = intake_inputs(SCENARIOS["intake_simple"], 7)
    intake.open_case(client, dossier, files)
    with pytest.raises(IntakeError):
        intake.open_case(client, dossier, files)
    with pytest.raises(IntakeError):
        intake.add_documents(dossier.dossier_id, {PieceType.QUOTE: b"%PDF-1.4"})
    with pytest.raises(IntakeError):
        intake.process(dossier.dossier_id)
