"""Catalogue des cas synthétiques utilisés par les tests et l'évaluation."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Callable

from box1.certificates import InMemoryCertificateRegistry
from box1.face import HogFaceEngine
from box1.funds import load_fund
from box1.models import Applicant, IdentityDocumentKind as Kind
from box1.ocr import OcrEngine
from box1.portal import PortalTokens
from box1.service import Box1Service
from box1 import synthetic as syn

NOW = datetime(2026, 11, 18, 9, 0, tzinfo=timezone.utc)
TODAY = NOW.date()
TEST_SECRET = "synthetic-test-secret-not-for-production"


@dataclass(frozen=True)
class IdentityScenario:
    name: str
    person: int
    kind: Kind = Kind.NATIONAL_ID
    expected: frozenset[str] = frozenset()
    selfie_person: int | None = None
    frames: str = "blink"
    blur: float = 0
    brightness: float = 1
    expired: bool = False
    tampered_name: bool = False
    corrupt_mrz: bool = False
    wrong_applicant: bool = False


IDENTITY_SCENARIOS = [
    IdentityScenario("cin_valide", 200), IdentityScenario("passeport_valide", 201, Kind.PASSPORT),
    IdentityScenario("titre_sejour_valide", 202, Kind.RESIDENCE_PERMIT),
    IdentityScenario("image_floue", 203, expected=frozenset({"QUALITY_BLUR"}), blur=3.2),
    IdentityScenario("image_sombre", 204, expected=frozenset({"QUALITY_DARK"}), brightness=.3),
    IdentityScenario("piece_expiree", 205, expected=frozenset({"DOCUMENT_EXPIRED"}), expired=True),
    IdentityScenario("nom_visuel_modifie", 206, expected=frozenset({"VISUAL_MRZ_MISMATCH"}), tampered_name=True),
    IdentityScenario("mrz_alteree", 207, expected=frozenset({"MRZ_CHECKSUM_FAILED"}), corrupt_mrz=True),
    IdentityScenario("mauvais_demandeur", 208, expected=frozenset({"APPLICANT_MISMATCH"}), wrong_applicant=True),
    IdentityScenario("selfie_autre_personne", 209, expected=frozenset({"FACE_MISMATCH"}), selfie_person=210),
    IdentityScenario("photo_immobile", 211, expected=frozenset({"LIVENESS_FAILED"}), frames="static"),
    IdentityScenario("photo_deplacee", 212, expected=frozenset({"LIVENESS_FAILED"}), frames="moved"),
]


@dataclass(frozen=True)
class ResponseScenario:
    name: str
    expected: frozenset[str] = frozenset()
    options: dict = field(default_factory=dict)
    registry: dict[str, str] = field(default_factory=dict)


RESPONSE_SCENARIOS = [
    ResponseScenario("reponse_complete"),
    ResponseScenario("attestations_scannees", options={"scanned": True}),
    ResponseScenario("piece_manquante", frozenset({"DOCUMENT_MISSING"}), {"omit": ("project_budget",)}),
    ResponseScenario("champ_manquant", frozenset({"FIELD_MISSING"}), {"values": {"project_title": ""}}),
    ResponseScenario("montant_invalide", frozenset({"FIELD_INVALID"}), {"values": {"employees_count": "douze"}}),
    ResponseScenario("identifiant_modifie", frozenset({"PREFILLED_VALUE_CHANGED"}), {"values": {"tax_id": "FICT-IF-AUTRE"}}),
    ResponseScenario("montant_trop_eleve", frozenset({"AMOUNT_OUT_OF_RANGE", "FUNDING_RATE_EXCEEDED"}), {"values": {"requested_amount": "70000.00", "project_total_cost": "100000.00", "own_contribution": "30000.00"}}),
    ResponseScenario("taux_depasse", frozenset({"FUNDING_RATE_EXCEEDED"}), {"values": {"requested_amount": "40000.00", "project_total_cost": "50000.00", "own_contribution": "10000.00"}}),
    ResponseScenario("budget_desequilibre", frozenset({"BUDGET_NOT_BALANCED"}), {"values": {"own_contribution": "20000.00"}}),
    ResponseScenario("fiscal_non_regulier", frozenset({"TAX_NOT_REGULAR"}), {"tax": {"status": "NON REGULIERE"}}),
    ResponseScenario("fiscal_expire", frozenset({"TAX_EXPIRED"}), {"tax": {"issued_days_ago": 120, "valid_days": 30}}),
    ResponseScenario("cnss_autre_societe", frozenset({"SOCIAL_ORGANIZATION_MISMATCH"}), {"social": {"organization": "Autre Societe (FICTIF)"}}),
    ResponseScenario("cnss_autre_numero", frozenset({"SOCIAL_IDENTIFIER_MISMATCH"}), {"social": {"identifier": "FICT-CNSS-AUTRE"}}),
    ResponseScenario("code_revoque", frozenset({"TAX_VERIFICATION_FAILED"}), registry={"tax": "revoked"}),
    ResponseScenario("code_inconnu", frozenset({"SOCIAL_VERIFICATION_FAILED"}), registry={"social": "unknown"}),
]


def make_service(ocr: OcrEngine, face: HogFaceEngine, statuses: dict[str, str] | None = None, clock: Callable[[], datetime] | None = None) -> Box1Service:
    return Box1Service(load_fund(), ocr, face, InMemoryCertificateRegistry(statuses), PortalTokens(TEST_SECRET), clock=clock or (lambda: NOW))


def valid_registry(person: syn.SyntheticPerson) -> dict[str, str]:
    return {syn.certificate_code(person, "tax"): "valid", syn.certificate_code(person, "social"): "valid"}


def identity_inputs(scenario: IdentityScenario) -> tuple[Applicant, object, object, list]:
    person = syn.make_person(scenario.person)
    if scenario.expired:
        person = syn.with_expiry(person, TODAY - timedelta(days=5))
    applicant = syn.make_person(scenario.person + 100).applicant if scenario.wrong_applicant else person.applicant
    document = syn.render_identity_document(person, scenario.kind, visual_surname="FICTIF-AUTRE" if scenario.tampered_name else None, corrupt_mrz=scenario.corrupt_mrz)
    capture = syn.capture_document(document, scenario.name, blur=scenario.blur, brightness=scenario.brightness)
    face_key = syn.make_person(scenario.selfie_person).key if scenario.selfie_person is not None else person.key
    frames = {"blink": syn.blink_sequence, "static": syn.static_photo_attack, "moved": syn.moved_photo_attack}[scenario.frames](face_key)
    return applicant, capture, syn.selfie(face_key), frames


def issue_codes(items) -> set[str]:
    return {item.code for item in items}


def run_response_scenario(scenario: ResponseScenario, ocr: OcrEngine, face: HogFaceEngine, index: int = 300, on_handoff=None):
    person = syn.make_person(index)
    registry = valid_registry(person)
    for kind, status in scenario.registry.items():
        registry[syn.certificate_code(person, kind)] = status
    service = make_service(ocr, face, registry)
    service.on_handoff = on_handoff
    application_id = f"APP-{scenario.name}"[:64].replace("_", "-")
    case = service.start_application(application_id, person.applicant, syn.capture_document(syn.render_identity_document(person), scenario.name), syn.selfie(person.key), syn.blink_sequence(person.key))
    if case.status.value == "identity_review":  # Ces scénarios testent la réponse, pas la lecture de la pièce.
        service.approve_identity(application_id, "reviewer-synthetic", "Revue simulée pour isoler le test de réponse")
    service.send_documents(application_id)
    files = syn.build_client_response(person, case.package["formulaire_reponse.pdf"], TODAY, **scenario.options)
    return service, service.receive_response(application_id, files)
