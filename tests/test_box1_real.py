"""Mode réel : câblage des modèles OpenCV, lecture recto/verso et attestations génériques.

Ces tests utilisent des images synthétiques : ils vérifient que le mode réel fonctionne
de bout en bout, pas la précision sur de vrais documents ou visages.
"""

from __future__ import annotations

from datetime import timedelta

import numpy as np
import pytest

pytest.importorskip("rapidocr_onnxruntime")
pytest.importorskip("cv2")
from box1 import synthetic as syn
from box1.certificates import validate_real_certificate
from box1.face_real import MODELS_DIR, FaceModelsMissing, OpenCvFaceEngine, check_models, head_turn_score
from box1.funds import load_fund
from box1.models import CaseStatus, IdentityDocumentKind
from box1.ocr import RapidOcrEngine
from box1.real_scan import scan_real_identity
from box1.scenarios import TODAY, make_service, valid_registry
from box1.service import Box1Error, verify_audit_chain

try:
    check_models()
    MODELS_OK = True
except FaceModelsMissing:
    MODELS_OK = False
needs_models = pytest.mark.skipif(not MODELS_OK, reason="modèles absents : tools/download_face_models.py")


@pytest.fixture(scope="module")
def ocr():
    return RapidOcrEngine()


@pytest.fixture(scope="module")
def real():
    return OpenCvFaceEngine()


def landmarks(nose_offsets: list[float], shift: float = 0) -> list[np.ndarray]:
    rows = []
    for index, offset in enumerate(nose_offsets):
        dx = shift * index
        rows.append(np.array([0, 0, 100, 100, 30 + dx, 40, 70 + dx, 40, 50 + offset + dx, 60, 0, 0, 0, 0, .9]))
    return rows


def test_head_turn_score_separates_turn_from_photo() -> None:
    assert head_turn_score(landmarks([0, 0, 0, 0, 0, 0])) == 0
    assert head_turn_score(landmarks([0, 0, 0, 0, 0, 0], shift=6)) == 0
    assert head_turn_score(landmarks([-8, -4, 0, 4, 8, 6])) >= .5
    assert head_turn_score(landmarks([0, 1, 2])) == 0


def test_missing_models_are_reported(tmp_path) -> None:
    with pytest.raises(FaceModelsMissing):
        check_models(tmp_path)
    (tmp_path / "face_detection_yunet_2023mar.onnx").write_bytes(b"faux")
    (tmp_path / "face_recognition_sface_2021dec.onnx").write_bytes(b"faux")
    with pytest.raises(FaceModelsMissing):
        check_models(tmp_path)


@needs_models
def test_real_engine_produces_normalized_embeddings(real) -> None:
    vector = real.embedding(syn.selfie("p001"))
    assert vector is not None and vector.shape == (128,) and abs(np.linalg.norm(vector) - 1) < 1e-6
    blank = syn.Image.new("RGB", (320, 400), (200, 200, 200))
    assert real.embedding(blank) is None and real.liveness([blank] * 6) is None
    assert real.liveness(syn.static_photo_attack("p001")) < real.liveness_threshold


@needs_models
@pytest.mark.parametrize("kind", [IdentityDocumentKind.NATIONAL_ID, IdentityDocumentKind.PASSPORT])
def test_real_scan_reads_mrz_on_back_or_passport_page(kind, ocr, real) -> None:
    person = syn.make_person(900)
    front = syn.capture_document(syn.render_identity_document(person, kind), "real-front")
    back = syn.capture_document(syn.render_identity_back(person), "real-back") if kind is IdentityDocumentKind.NATIONAL_ID else None
    output = scan_real_identity(front, back, person.applicant, ocr, real, TODAY, list(IdentityDocumentKind))
    values = {field.name: field.value for field in output.result.fields}
    assert output.result.kind is kind and values["document_number"] == person.document_number
    assert output.result.checks["front_number_matches_mrz"] and output.result.checks["name_matches_applicant"]
    assert not {issue.code for issue in output.result.issues} & {"MRZ_NOT_READABLE", "MRZ_CHECKSUM_FAILED", "APPLICANT_MISMATCH"}


@needs_models
def test_real_scan_flags_other_applicant(ocr, real) -> None:
    person = syn.make_person(901)
    output = scan_real_identity(syn.render_identity_document(person), syn.render_identity_back(person), syn.make_person(902).applicant, ocr, real, TODAY)
    assert "APPLICANT_MISMATCH" in {issue.code for issue in output.result.issues}


def certificate(lines: list[str]) -> bytes:
    return syn.text_pdf(lines)


def test_real_certificate_always_requires_human_verification() -> None:
    person = syn.make_person(903)
    applicant, fund = person.applicant, load_fund()
    issued = (TODAY - timedelta(days=5)).strftime("%d/%m/%Y")
    good = certificate(["ATTESTATION DE REGULARITE FISCALE", f"La societe {applicant.organization_name}",
                        f"identifiant fiscal {applicant.tax_id}", "est en situation reguliere", f"Fait le {issued}"])
    assert [issue.code for issue in validate_real_certificate("TAX", good, applicant.tax_id, applicant, fund, None, TODAY)] == ["TAX_VERIFICATION_NOT_AVAILABLE"]
    bad = certificate(["ATTESTATION", f"La societe {applicant.organization_name}", f"identifiant fiscal {applicant.tax_id}",
                       "situation non reguliere", "Fait le 01/01/2020"])
    codes = {issue.code for issue in validate_real_certificate("TAX", bad, applicant.tax_id, applicant, fund, None, TODAY)}
    assert {"TAX_NOT_REGULAR", "TAX_EXPIRED", "TAX_VERIFICATION_NOT_AVAILABLE"} <= codes
    other = certificate(["ATTESTATION", "Autre entreprise", "en regle", f"Fait le {issued}"])
    codes = {issue.code for issue in validate_real_certificate("SOCIAL", other, applicant.social_security_number, applicant, fund, None, TODAY)}
    assert {"SOCIAL_ORGANIZATION_NOT_FOUND", "SOCIAL_IDENTIFIER_NOT_FOUND"} <= codes


def test_real_mode_refused_without_models(ocr) -> None:
    from box1.face import HogFaceEngine
    service = make_service(ocr, HogFaceEngine())
    person = syn.make_person(904)
    with pytest.raises(Box1Error):
        service.start_application("APP-R0", person.applicant, syn.render_identity_document(person), syn.selfie(person.key), syn.blink_sequence(person.key), mode="real")


@needs_models
def test_real_mode_end_to_end_with_automatic_document_check(ocr, real) -> None:
    from box1.face import HogFaceEngine
    from box1.scenarios import NOW
    from box1.certificates import InMemoryCertificateRegistry
    from box1.portal import PortalTokens
    from box1.scenarios import TEST_SECRET
    from box1.service import Box1Service
    person = syn.make_person(905)
    service = Box1Service(load_fund(), ocr, HogFaceEngine(), InMemoryCertificateRegistry(valid_registry(person)), PortalTokens(TEST_SECRET),
                          clock=lambda: NOW, real_face=real)
    case = service.start_application("APP-REAL", person.applicant, syn.render_identity_document(person), syn.selfie(person.key),
                                     syn.blink_sequence(person.key), document_back=syn.render_identity_back(person), mode="real")
    assert case.mode == "real" and case.face.engine == real.name
    assert case.audit[0].payload["mode"] == "real"
    if case.status is CaseStatus.IDENTITY_REVIEW:
        service.approve_identity("APP-REAL", "validateur", "Contrôle humain de test")
    service.send_documents("APP-REAL")
    files = syn.build_client_response(person, case.package["formulaire_reponse.pdf"], TODAY)
    case = service.receive_response("APP-REAL", files)
    codes = {issue.code for issue in case.form.issues}
    assert {"TAX_VERIFICATION_NOT_AVAILABLE", "SOCIAL_VERIFICATION_NOT_AVAILABLE"} <= codes
    assert not codes & {"TAX_ORGANIZATION_NOT_FOUND", "TAX_IDENTIFIER_NOT_FOUND", "TAX_NOT_REGULAR", "TAX_EXPIRED"}
    # Décision automatique sur le contenu : l'authenticité non vérifiable est tracée mais ne bloque pas.
    assert not [issue.code for issue in case.form.issues if issue.blocking]
    assert case.status is CaseStatus.READY_FOR_INTAKE and case.handoff is not None
    client, dossier = case.handoff
    assert dossier.status.value == "submitted" and verify_audit_chain(case.audit)
    for secret in (person.surname, person.applicant.email, person.document_number):
        assert secret not in " ".join(event.model_dump_json() for event in case.audit)
