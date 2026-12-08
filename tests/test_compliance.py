"""Agent Conformité : criblage sanctions, KYC du dirigeant, bénéficiaires effectifs, politique interne et RAG."""

from __future__ import annotations

import glob
import json
import re
from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from analysis.agent import AnalysisAgent, AnalysisError
from box1 import synthetic as syn
from box1.service import verify_audit_chain
from box2.intake import IntakeAgent
from box2.scenarios import INTAKE_SCENARIOS, intake_inputs
from compliance import policy as rules
from compliance.agent import AGENT_ID, ComplianceAgent, ComplianceError, committee_excluded
from compliance.policy import BeneficialOwnersError, FindingKind, KycEvidence, PriorBeneficiary, parse_beneficial_owners
from compliance.rag import PolicyIndex, load_policy
from compliance.screening import AlertLevel, MatchKind, Subject, SubjectRole, load_sanctions_list, screen
from core.models import AuditEventType, Client, DecisionType, DossierStatus

ROOT = Path(__file__).resolve().parents[1]
SENSITIVE = json.loads((ROOT / "fixtures" / "dossiers" / "_sensitive_list.json").read_text(encoding="utf-8"))["entries"]
SANCTIONS = load_sanctions_list()
POLICY = load_policy()
NOW = datetime(2026, 12, 8, 10, 0, tzinfo=timezone.utc)
SCENARIOS = {item.name: item for item in INTAKE_SCENARIOS}
REPRESENTATIVE = "Representant FICTIF-001"
FORM = {"legal_representative": REPRESENTATIVE, "activity_start_date": "2019-03-15", "requested_amount": "30000.00",
        "beneficial_owners": f"{REPRESENTATIVE}, 1985-01-01, 100 %"}
KYC = KycEvidence(REPRESENTATIVE, date(1985, 1, 1), verified=True)


def alerts_for(role: SubjectRole, name: str, **extra) -> list:
    return screen([Subject(role, name, **extra)], SANCTIONS)


# --- Criblage sanctions (article 2) --------------------------------------------------------------

def test_sanctions_list_is_fictitious() -> None:
    raw = json.loads((ROOT / "fixtures" / "compliance" / "sanctions_list.json").read_text(encoding="utf-8"))
    assert raw["_fictitious"] and all("FICT" in item["entry_id"] for item in raw["entries"])
    assert len(SANCTIONS.sha256) == 64 and SANCTIONS.version == "2026-12-01"


@pytest.mark.parametrize("role,name,match,level", [
    (SubjectRole.ORGANIZATION, "Trans Globex Holding (FICTIF) SARL", MatchKind.EXACT, AlertLevel.STRONG),   # forme juridique ignorée
    (SubjectRole.ORGANIZATION, "TRANSGLOBEX (fictif)", MatchKind.EXACT, AlertLevel.STRONG),                 # alias
    (SubjectRole.ORGANIZATION, "Trans-Globe Holding (FICTIF)", MatchKind.APPROXIMATE, AlertLevel.WEAK),
    (SubjectRole.ORGANIZATION, "Comptoir Zefir Import (FICTIF) SARL", MatchKind.APPROXIMATE, AlertLevel.WEAK),  # translittération
    (SubjectRole.APPLICANT, "OMBRE-FICTIF Karim", MatchKind.EXACT, AlertLevel.STRONG),                      # ordre des mots
    (SubjectRole.LEGAL_REPRESENTATIVE, "Karim Youssef Ombre-Fictif", MatchKind.APPROXIMATE, AlertLevel.WEAK),  # prénom en plus
    (SubjectRole.BENEFICIAL_OWNER, "Lina Brune", MatchKind.APPROXIMATE, AlertLevel.WEAK),                    # faute de frappe
])
def test_screening_matches(role, name, match, level) -> None:
    alerts = alerts_for(role, name)
    assert [(item.match, item.level) for item in alerts] == [(match, level)]
    assert alerts[0].entry_id.startswith("SANC-FICT-")


def test_identifier_match_is_strong_even_with_another_name() -> None:
    alerts = alerts_for(SubjectRole.ORGANIZATION, "Société Sans Rapport (FICTIF)", identifiers={"registration_number": "fict-rc-sanc-001"})
    assert [(item.match, item.level, item.entry_id) for item in alerts] == [(MatchKind.IDENTIFIER, AlertLevel.STRONG, "SANC-FICT-001")]


def test_homonym_with_another_birth_date_is_still_an_alert() -> None:
    same = alerts_for(SubjectRole.APPLICANT, "Karim Ombre-Fictif", birth_date=date(1971, 3, 9))
    other = alerts_for(SubjectRole.APPLICANT, "Karim Ombre-Fictif", birth_date=date(1990, 1, 1))
    assert same[0].level is AlertLevel.STRONG
    assert other[0].level is AlertLevel.WEAK and "homonyme" in other[0].message


def test_people_and_organizations_are_compared_with_their_own_entries() -> None:
    assert alerts_for(SubjectRole.ORGANIZATION, "Karim Ombre-Fictif") == []
    assert alerts_for(SubjectRole.APPLICANT, "Trans Globex Holding (FICTIF)") == []


def test_missing_name_is_an_alert() -> None:
    alerts = alerts_for(SubjectRole.LEGAL_REPRESENTATIVE, None)
    assert [(item.match, item.level) for item in alerts] == [(MatchKind.MISSING_DATA, AlertLevel.WEAK)]


def test_no_false_positive_on_the_test_data() -> None:
    """Aucun nom des fixtures, startups et personnes synthétiques ne doit sortir, sauf les cas conformité voulus."""
    subjects = []
    for path in glob.glob(str(ROOT / "fixtures" / "dossiers" / "DOS-*.json")):
        client = json.loads(Path(path).read_text(encoding="utf-8"))["client"]
        subjects += [Subject(SubjectRole.ORGANIZATION, client["legal_name"]), Subject(SubjectRole.LEGAL_REPRESENTATIVE, client["legal_representative"])]
    for path in glob.glob(str(ROOT / "fixtures" / "startups" / "*.json")):
        startup = json.loads(Path(path).read_text(encoding="utf-8"))["startup"]
        subjects += [Subject(SubjectRole.ORGANIZATION, startup["legal_name"]), Subject(SubjectRole.LEGAL_REPRESENTATIVE, startup["legal_representative"])]
    for index in range(1000):
        person = syn.make_person(index)
        subjects += [Subject(SubjectRole.APPLICANT, f"{person.given_names} {person.surname}"), Subject(SubjectRole.ORGANIZATION, person.applicant.organization_name)]
    subjects += [Subject(SubjectRole.ORGANIZATION, item.organization) for item in INTAKE_SCENARIOS if item.organization and item.expected_compliance == "compliance_cleared"]
    subjects += [Subject(SubjectRole.ORGANIZATION, f"Atelier Test {index} (FICTIF)") for index in range(1, 50)]
    assert [(item.subject.name, item.entry_id) for item in screen(subjects, SANCTIONS)] == []


# --- Politique interne (articles 3 à 7) ----------------------------------------------------------

def client(**changes) -> Client:
    return Client(**({"client_id": "CLI-T", "legal_name": "Atelier Test 1 (FICTIF)", "registration_number": "FICT-RC-T",
                      "legal_representative": REPRESENTATIVE, "country": "MA"} | changes))


def evaluate(form=None, kyc=KYC, amount="30000.00", prior=(), owners_text=None, **client_changes) -> list:
    values = FORM | (form or {})
    text = values["beneficial_owners"] if owners_text is None else owners_text
    try:
        owners, error = parse_beneficial_owners(text), None
    except BeneficialOwnersError as exc:
        owners, error = None, str(exc)
    return rules.evaluate(client(**client_changes), values, Decimal(amount), kyc, owners, error, list(prior), NOW.date())


def codes(findings) -> list[tuple[str, str]]:
    return [(item.kind.value, item.code) for item in findings]


def test_compliant_dossier_has_no_finding() -> None:
    assert evaluate() == []


def test_beneficial_owners_parsing() -> None:
    owners = parse_beneficial_owners("Salma Fictif-Foc, 1994-06-21, 70 %; Yanis Fictif-Foc, 1991-09-02, 30%")
    assert [(item.name, item.share) for item in owners] == [("Salma Fictif-Foc", Decimal("70")), ("Yanis Fictif-Foc", Decimal("30"))]
    assert parse_beneficial_owners("  ") == []
    for text in ("Salma Fictif-Foc 70 %", "Salma, 21/06/1994, 70 %", "Salma, 1994-06-21, 0 %", "Salma, 1994-06-21, 120 %"):
        with pytest.raises(BeneficialOwnersError):
            parse_beneficial_owners(text)


@pytest.mark.parametrize("kwargs,expected", [
    ({"kyc": None}, [("alert", "KYC_UNAVAILABLE")]),
    ({"kyc": replace(KYC, verified=False)}, [("alert", "KYC_UNAVAILABLE")]),
    ({"form": {"legal_representative": "Autre Personne FICTIVE"}}, [("alert", "KYC_REPRESENTATIVE_NOT_VERIFIED")]),
    ({"form": {"legal_representative": "FICTIF-001 Representant"}}, []),  # même personne, ordre inversé
    ({"kyc": replace(KYC, reviewed_by_human=True)}, [("info", "KYC_REVIEWED_BY_HUMAN")]),
    ({"owners_text": ""}, [("alert", "BENEFICIAL_OWNERS_MISSING")]),
    ({"owners_text": "Nom sans date"}, [("alert", "BENEFICIAL_OWNERS_INVALID")]),
    ({"owners_text": "A Fictif, 1980-01-01, 60 %; B Fictif, 1981-01-01, 60 %"}, [("alert", "BENEFICIAL_OWNERS_OVER_100")]),
    ({"amount": "30000.01"}, [("condition", "EXPENSE_PROOF_REQUIRED")]),
    ({"form": {"activity_start_date": "2026-01-09"}}, [("condition", "YOUNG_COMPANY_TRANCHES")]),
    ({"form": {"activity_start_date": "2025-12-08"}}, []),  # 12 mois exactement : pas une jeune entreprise
    ({"form": {"activity_start_date": None}}, [("alert", "ACTIVITY_START_UNKNOWN")]),
])
def test_policy_rules(kwargs, expected) -> None:
    assert codes(evaluate(**kwargs)) == expected


def test_prior_funding_within_24_months() -> None:
    recent = PriorBeneficiary("BEN-T-1", "Atelier Test 1 (FICTIF) SARL", None, date(2025, 1, 10))
    old = PriorBeneficiary("BEN-T-2", "Atelier Test 1 (FICTIF)", None, date(2024, 12, 1))
    by_number = PriorBeneficiary("BEN-T-3", "Ancien Nom (FICTIF)", "FICT-RC-T", date(2026, 1, 1))
    assert codes(evaluate(prior=[recent])) == [("alert", "PRIOR_FUNDING")]
    assert codes(evaluate(prior=[old])) == []
    assert codes(evaluate(prior=[by_number])) == [("alert", "PRIOR_FUNDING")]


# --- Politique et RAG ----------------------------------------------------------------------------

def test_policy_document_covers_every_article_cited_in_code() -> None:
    cited = set(re.findall(r'"(Art\. \d+)"', (ROOT / "packages" / "compliance" / "policy.py").read_text(encoding="utf-8")))
    assert cited and cited <= {item.article_id for item in POLICY.articles}
    assert POLICY.policy_id == "POL-CONF-FICT" and len(POLICY.articles) == 9


def all_findings() -> list:
    owners = parse_beneficial_owners("Lina Brune, 1980-07-15, 100 %")
    alerts = screen([Subject(SubjectRole.ORGANIZATION, "Trans Globex Holding (FICTIF)"), Subject(SubjectRole.LEGAL_REPRESENTATIVE, None),
                     Subject(SubjectRole.BENEFICIAL_OWNER, owners[0].name, index=1),
                     Subject(SubjectRole.ORGANIZATION, "Autre Nom (FICTIF)", identifiers={"tax_id": "FICT-IF-SANC-002"})], SANCTIONS)
    findings = rules.sanction_findings(alerts)
    for kwargs in ({"kyc": None}, {"form": {"legal_representative": "Autre Personne"}}, {"kyc": replace(KYC, reviewed_by_human=True)},
                   {"owners_text": ""}, {"owners_text": "x"}, {"owners_text": "A B, 1980-01-01, 80 %; C D, 1980-01-01, 30 %"},
                   {"amount": "45000.00"}, {"form": {"activity_start_date": "2026-06-01"}}, {"form": {"activity_start_date": ""}},
                   {"prior": [PriorBeneficiary("BEN-T", "Atelier Test 1 (FICTIF)", None, date(2026, 1, 1))]}):
        findings += evaluate(**kwargs)
    return findings


def test_lexical_rag_retrieves_the_article_applied_by_the_code() -> None:
    index = PolicyIndex(POLICY)
    assert index.method == "lexical:tfidf"
    findings = all_findings()
    assert len({item.code for item in findings}) == 14  # tous les codes de constat
    misses = [(item.code, item.article_id, [source.article_id for source in index.search(item.message)])
              for item in findings if not replace(item, sources=tuple(index.search(item.message))).rag_hit]
    assert misses == []


class FakeEmbedder:
    name = "embeddings:fake"

    def __init__(self, fail_on_query: bool = False) -> None:
        self.fail_on_query, self.calls = fail_on_query, 0

    def embed(self, texts):
        self.calls += 1
        if self.fail_on_query and self.calls > 1:
            raise ValueError("modèle indisponible")
        return [[1.0 if "sanction" in text.lower() else 0.0, 1.0] for text in texts]


def test_embeddings_are_used_and_fall_back_to_lexical_search() -> None:
    index = PolicyIndex(POLICY, FakeEmbedder())
    assert index.method == "embeddings:fake" and index.search("liste de sanctions")[0].article_id in ("Art. 1", "Art. 2", "Art. 9")
    broken = PolicyIndex(POLICY, FakeEmbedder(fail_on_query=True))
    assert broken.search("bénéficiaires effectifs")[0].article_id == "Art. 4"
    assert broken.method == "lexical:tfidf"


# --- Agent de bout en bout -----------------------------------------------------------------------

@pytest.fixture(scope="module")
def ocr():
    pytest.importorskip("rapidocr_onnxruntime")
    from box1.ocr import RapidOcrEngine
    return RapidOcrEngine()


def analysed_case(ocr, organization: str | None = None, index: int = 1):
    scenario = replace(SCENARIOS["intake_simple"], organization=organization) if organization else SCENARIOS["intake_simple"]
    client_, dossier, files = intake_inputs(scenario, index, NOW)
    case = IntakeAgent(ocr, SENSITIVE, clock=lambda: NOW).open_case(client_, dossier, files)
    assert case.dossier.status is DossierStatus.READY_FOR_ANALYSIS
    analysis = AnalysisAgent(None, clock=lambda: NOW)
    rep = case.client.legal_representative
    form = FORM | {"legal_representative": rep, "beneficial_owners": f"{rep}, 1985-01-01, 100 %"}
    analysis.analyse(case, form)
    return analysis, case, form, KycEvidence(rep, date(1985, 1, 1), verified=True)


def agent() -> ComplianceAgent:
    return ComplianceAgent(SANCTIONS, PolicyIndex(POLICY), rules.load_prior_beneficiaries(), clock=lambda: NOW)


def test_clear_dossier_goes_to_the_committee(ocr) -> None:
    analysis, case, form, kyc = analysed_case(ocr)
    report = agent().check(case, form, kyc)
    assert not report.frozen and report.findings == [] and case.dossier.status is DossierStatus.COMPLIANCE_CLEARED
    assert (case.decisions[-1].decision_type, case.decisions[-1].author_id) == (DecisionType.AUTO_FORWARD, AGENT_ID)
    analysis.committee_decision(case, "comite-1", True, "Dossier solide")
    assert case.dossier.status is DossierStatus.APPROVED and verify_audit_chain(case.audit)


def test_sanctioned_organization_is_frozen_then_lifted_by_a_reviewer(ocr) -> None:
    analysis, case, form, kyc = analysed_case(ocr, "Trans Globex Holding (FICTIF) SARL", 2)
    compliance = agent()
    report = compliance.check(case, form, kyc)
    assert report.frozen and [item.code for item in report.alerts] == ["SANCTIONS_EXACT"]
    assert case.dossier.status is DossierStatus.COMPLIANCE_HOLD and case.decisions[-1].decision_type is DecisionType.ESCALATE
    assert all(item.rag_hit for item in report.findings)
    events = [event.event_type for event in case.audit]
    assert AuditEventType.COMPLIANCE_SCREENING_COMPLETED in events and AuditEventType.ESCALATED_TO_HUMAN in events
    with pytest.raises(AnalysisError):
        analysis.committee_decision(case, "comite-1", True, "Trop tôt")
    with pytest.raises(ComplianceError):
        compliance.review(case, "conf-1", True, " ")
    compliance.review(case, "conf-1", True, "Homonyme : numéro de registre différent, vérifié auprès du registre")
    assert case.dossier.status is DossierStatus.COMPLIANCE_CLEARED and committee_excluded(case) == {"conf-1"}
    with pytest.raises(AnalysisError):  # article 8 : le réviseur ne siège pas au comité
        analysis.committee_decision(case, "conf-1", True, "Accordé")
    analysis.committee_decision(case, "comite-1", True, "Accordé")
    assert case.dossier.status is DossierStatus.APPROVED and verify_audit_chain(case.audit)
    text = " ".join(event.model_dump_json() for event in case.audit)
    assert "Trans Globex" not in text and case.client.legal_representative not in text  # aucun nom dans l'audit


def test_weak_alert_alone_freezes_and_reviewer_can_reject(ocr) -> None:
    analysis, case, form, kyc = analysed_case(ocr, "Comptoir Zefir Import (FICTIF) SARL", 3)
    compliance = agent()
    report = compliance.check(case, form, kyc)
    assert [(item.code, item.level) for item in report.alerts] == [("SANCTIONS_APPROXIMATE", AlertLevel.WEAK)]
    assert case.dossier.status is DossierStatus.COMPLIANCE_HOLD
    with pytest.raises(ComplianceError):
        compliance.check(case, form, kyc)
    compliance.review(case, "conf-2", False, "Correspondance confirmée")
    assert case.dossier.status is DossierStatus.REJECTED and case.dossier.final_decision.decision_type is DecisionType.HUMAN_REJECT
    with pytest.raises(ComplianceError):
        compliance.review(case, "conf-2", True, "Trop tard")


def test_beneficial_owner_on_the_list_and_conditions(ocr) -> None:
    _, case, form, kyc = analysed_case(ocr, index=4)
    form = form | {"beneficial_owners": f"{case.client.legal_representative}, 1985-01-01, 60 %; Karim Ombre-Fictif, 1971-03-09, 40 %",
                   "activity_start_date": "2026-06-01"}
    report = agent().check(case, form, kyc)
    assert [(item.kind, item.code) for item in report.findings] == [(FindingKind.ALERT, "SANCTIONS_EXACT"), (FindingKind.CONDITION, "YOUNG_COMPANY_TRANCHES")]
    assert report.alerts[0].sanction.subject.role is SubjectRole.BENEFICIAL_OWNER and report.alerts[0].sanction.subject.index == 2


def test_check_requires_an_analysed_dossier(ocr) -> None:
    client_, dossier, files = intake_inputs(SCENARIOS["intake_simple"], 5, NOW)
    case = IntakeAgent(ocr, SENSITIVE, clock=lambda: NOW).open_case(client_, dossier, files)
    with pytest.raises(ComplianceError):
        agent().check(case, FORM, KYC)
