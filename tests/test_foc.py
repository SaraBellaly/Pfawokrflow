"""Startup fictive FOC : fichiers à jour, parcours Box 1 → Box 2 → Analyse → comité."""

from __future__ import annotations

import io
import json
from datetime import datetime, time, timezone
from pathlib import Path

import pytest
from PIL import Image

pytest.importorskip("rapidocr_onnxruntime")
from analysis.agent import AnalysisAgent, AnalysisError
from box1.certificates import InMemoryCertificateRegistry
from box1.face import HogFaceEngine
from box1.funds import load_fund
from box1.models import Applicant
from box1.ocr import RapidOcrEngine
from box1.portal import PortalTokens
from box1.service import Box1Service, verify_audit_chain
from box2.intake import IntakeAgent
from compliance.agent import ComplianceAgent, kyc_from_box1
from compliance.policy import load_prior_beneficiaries
from compliance.rag import PolicyIndex, load_policy
from compliance.screening import load_sanctions_list
from core.models import DossierStatus

ROOT = Path(__file__).resolve().parents[1]
FOC_DIR = ROOT / "fixtures" / "startups" / "FOC"
PROFILE = json.loads((ROOT / "fixtures" / "startups" / "FOC.json").read_text(encoding="utf-8"))
SENSITIVE = json.loads((ROOT / "fixtures" / "dossiers" / "_sensitive_list.json").read_text(encoding="utf-8"))["entries"]
NOW = datetime.combine(datetime.fromisoformat(PROFILE["reference_date"]).date(), time(10), tzinfo=timezone.utc)


class FakeLlm:
    model = "fake"

    def __init__(self, answer: dict) -> None:
        self.answer = answer

    def complete(self, system: str, prompt: str) -> str:
        return json.dumps(self.answer)


def test_generated_files_are_up_to_date() -> None:
    """Les fichiers de FOC correspondent à tools/gen_foc.py.

    Les PDF sont comparés sur leur contenu (texte extrait et valeurs des champs), pas sur leurs octets :
    les octets d'un PDF dépendent de la version de la bibliothèque (pypdf, ReportLab), alors que le contenu
    ne change pas. Les JSON restent comparés octet par octet.
    """
    import subprocess, sys
    result = subprocess.run([sys.executable, str(ROOT / "tools" / "gen_foc.py"), "--check"], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout


def test_profile_is_fictitious_and_balanced() -> None:
    from decimal import Decimal
    project = PROFILE["project"]
    assert PROFILE["_fictitious"] and "FICTIF" in PROFILE["startup"]["legal_name"]
    assert sum(Decimal(line["amount"]) for line in PROFILE["budget"]) == Decimal(project["project_total_cost"])
    assert Decimal(project["requested_amount"]) + Decimal(project["own_contribution"]) == Decimal(project["project_total_cost"])
    assert all((FOC_DIR / name).is_file() for name in PROFILE["files"])


def run_until_analysis(llm=None):
    ocr = RapidOcrEngine()
    service = Box1Service(load_fund(), ocr, HogFaceEngine(), InMemoryCertificateRegistry(PROFILE["certificates"]["codes"]),
                          PortalTokens("synthetic-test-secret-not-for-production"), clock=lambda: NOW)
    image = lambda name: Image.open(io.BytesIO((FOC_DIR / name).read_bytes())).convert("RGB")
    frames = [image(f"3_vivacite/image_{index}.jpg") for index in range(1, 7)]
    applicant = Applicant.model_validate_json((FOC_DIR / "demandeur.json").read_text(encoding="utf-8"))
    case = service.start_application("DOS-FOC", applicant, image("1_piece_identite.jpg"), image("2_selfie.jpg"), frames)
    assert case.status.value == "identity_verified", [issue.code for issue in case.issues]
    service.send_documents("DOS-FOC")
    files = {path.stem: path.read_bytes() for path in (FOC_DIR / "4_reponse_client").glob("*.pdf")}
    case = service.receive_response("DOS-FOC", files)
    assert case.status.value == PROFILE["expected"]["box1_status"], [issue.code for issue in case.form.issues]
    client, dossier = service.create_intake_dossier("DOS-FOC")
    intake = IntakeAgent(ocr, SENSITIVE, clock=lambda: NOW).open_case(client, dossier, service.intake_files("DOS-FOC"), list(case.audit))
    assert intake.outcome.triggered_rules == PROFILE["expected"]["triggered_rules"]
    assert intake.dossier.status.value == PROFILE["expected"]["intake_status"]
    agent = AnalysisAgent(llm, clock=lambda: NOW)
    run_until_analysis.box1 = case
    return agent, intake, {item.name: item.value for item in case.form.values}


def compliance_agent() -> ComplianceAgent:
    return ComplianceAgent(load_sanctions_list(), PolicyIndex(load_policy()), load_prior_beneficiaries(), clock=lambda: NOW)


def test_foc_full_path_with_template_note() -> None:
    agent, intake, form = run_until_analysis(None)
    report = agent.analyse(intake, form)
    expected = PROFILE["expected"]["analysis"]
    assert (report.card.score, report.card.recommendation) == (expected["score"], expected["recommendation"])
    assert {item.key: item.points for item in report.card.criteria} == expected["criteria"]
    assert report.note.source == "template" and report.note.status == "disabled"
    assert intake.dossier.status is DossierStatus.ANALYZED
    with pytest.raises(AnalysisError):
        agent.analyse(intake, form)
    with pytest.raises(AnalysisError):  # pas de comité avant le contrôle de conformité
        agent.committee_decision(intake, "comite-1", True, "Dossier solide")
    box1 = run_until_analysis.box1
    compliance = compliance_agent().check(intake, form, kyc_from_box1(box1), box1.applicant)
    expected = PROFILE["expected"]["compliance"]
    assert intake.dossier.status.value == expected["status"]
    assert [item.code for item in compliance.alerts] == expected["alerts"]
    assert [item.code for item in compliance.conditions] == expected["conditions"]
    assert len(compliance.subjects) == 5  # organisation, dirigeant, demandeur, 2 bénéficiaires effectifs
    with pytest.raises(AnalysisError):
        agent.committee_decision(intake, "comite", True, " ")
    agent.committee_decision(intake, "comite-1", True, "Dossier solide")
    assert intake.dossier.status is DossierStatus.APPROVED and intake.dossier.final_decision.author_id == "comite-1"
    assert verify_audit_chain(intake.audit)
    text = " ".join(event.model_dump_json() for event in intake.audit)
    assert "SALMA" not in text and "salma@" not in text


def test_llm_note_is_kept_when_numbers_are_from_the_data() -> None:
    llm = FakeLlm({"synthese": "Score de 86/100 avec une marge nette de 7,0 %.", "points_forts": ["Apport propre de 44,0 %"], "points_vigilance": []})
    agent, intake, form = run_until_analysis(llm)
    note = agent.analyse(intake, form).note
    assert (note.source, note.status, note.model) == ("llm", "ok", "fake")


@pytest.mark.parametrize("answer,status", [
    ({"synthese": "Le chiffre d'affaires atteindra 900 000 EUR en 2027.", "points_forts": [], "points_vigilance": []}, "rejected_numbers"),
    ({"pas": "le bon format"}, "invalid_json"),
])
def test_unsafe_llm_answers_fall_back_to_template(answer, status) -> None:
    agent, intake, form = run_until_analysis(FakeLlm(answer))
    note = agent.analyse(intake, form).note
    assert (note.source, note.status) == ("template", status)
    assert "86/100" in note.summary


def test_real_ollama_note_if_available() -> None:
    from analysis.llm import OllamaClient
    client = OllamaClient()
    if not client.available():
        pytest.skip("Ollama ou le modèle par défaut n'est pas disponible")
    agent, intake, form = run_until_analysis(client)
    note = agent.analyse(intake, form).note
    assert note.status in ("ok", "rejected_numbers", "invalid_json")  # jamais d'erreur ni de chiffre inventé conservé
    if note.source == "llm":
        assert not note.rejected_numbers and note.summary
