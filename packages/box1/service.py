"""Orchestration de la Box 1, de la pièce d'identité au dossier pour l'Intake."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Callable

from PIL import Image

from box1.certificates import CertificateRegistry, parse_certificate, validate_certificate, validate_real_certificate
from box1.documents import build_checklist, build_form, prefill_values, read_form
from box1.face import FaceEngine, verify_face
from box1.models import (Applicant, ApplicationForm, CaseStatus, FaceVerificationResult, FormValue, FundProfile,
                         IdentityScanResult, Issue, ReviewStatus)
from box1.ocr import OcrEngine
from box1.portal import PortalTokens
from box1.real_scan import scan_real_identity
from box1.scan import scan_identity_document
from core.models import (GENESIS_HASH, AuditEvent, AuditEventType, Client, Dossier, OcrStatus, Piece, PieceType)
from db.audit import compute_audit_hash


AGENT_ID = "box1-agent"
# Pièces financières laissées à l'Intake si elles manquent : la Box 2 relance le client (R4, décision D3).
INTAKE_HANDLED_DOCUMENTS = {"balance_sheet", "quote"}


class Box1Error(RuntimeError):
    pass


class ResponseAlreadyReceived(Box1Error):
    pass


@dataclass
class ApplicationCase:
    application_id: str
    applicant: Applicant
    fund: FundProfile
    status: CaseStatus
    identity: IdentityScanResult
    face: FaceVerificationResult
    created_at: datetime
    mode: str = "synthetic"
    audit: list[AuditEvent] = field(default_factory=list)
    package: dict[str, bytes] = field(default_factory=dict)
    outbox: list[dict[str, str]] = field(default_factory=list)
    response_files: dict[str, bytes] = field(default_factory=dict)
    form: ApplicationForm | None = None
    final_form_pdf: bytes | None = None
    handoff: tuple | None = None

    @property
    def issues(self) -> list[Issue]:
        return self.identity.issues + self.face.issues + (self.form.issues if self.form else [])


def verify_audit_chain(events: list[AuditEvent]) -> bool:
    previous = GENESIS_HASH
    for index, event in enumerate(events):
        expected = compute_audit_hash(dossier_id=event.dossier_id, event_id=event.event_id, event_type=event.event_type.value,
                                      occurred_at=event.occurred_at, payload=event.payload, previous_hash=previous, sequence=index)
        if event.sequence != index or event.previous_hash != previous or event.current_hash != expected:
            return False
        previous = event.current_hash
    return True


class Box1Service:
    def __init__(self, fund: FundProfile, ocr: OcrEngine, face: FaceEngine, registry: CertificateRegistry,
                 tokens: PortalTokens, portal_base_url: str = "http://localhost:8000/box1/portal",
                 clock: Callable[[], datetime] | None = None, real_face: FaceEngine | None = None,
                 on_handoff: Callable[[ApplicationCase], None] | None = None) -> None:
        self.fund, self.ocr, self.face_engine, self.registry, self.tokens = fund, ocr, face, registry, tokens
        self.real_face_engine = real_face
        # Appelé dès qu'un dossier validé est transmis à l'Intake (par exemple pour ouvrir le dossier Box 2).
        self.on_handoff = on_handoff
        self.portal_base_url = portal_base_url.rstrip("/")
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.cases: dict[str, ApplicationCase] = {}

    def _audit(self, case: ApplicationCase, event_type: AuditEventType, payload: dict) -> None:
        sequence = len(case.audit)
        previous = case.audit[-1].current_hash if case.audit else GENESIS_HASH
        event_id = f"EVT-{case.application_id}-{sequence:04d}"[:64]
        occurred_at = self.clock()
        current = compute_audit_hash(dossier_id=case.application_id, event_id=event_id, event_type=event_type.value,
                                     occurred_at=occurred_at, payload=payload, previous_hash=previous, sequence=sequence)
        case.audit.append(AuditEvent(event_id=event_id, dossier_id=case.application_id, sequence=sequence, event_type=event_type,
                                     payload=payload, occurred_at=occurred_at, previous_hash=previous, current_hash=current))

    def start_application(self, application_id: str, applicant: Applicant, document: Image.Image, selfie: Image.Image,
                          liveness_frames: list[Image.Image], *, document_back: Image.Image | None = None,
                          mode: str = "synthetic") -> ApplicationCase:
        if application_id in self.cases:
            raise Box1Error("dossier déjà existant")
        if mode not in ("synthetic", "real"):
            raise Box1Error("mode inconnu")
        if mode == "real" and self.real_face_engine is None:
            raise Box1Error("mode réel indisponible : modèles faciaux absents (tools/download_face_models.py)")
        now = self.clock()
        if mode == "real":
            engine = self.real_face_engine
            scan = scan_real_identity(document, document_back, applicant, self.ocr, engine, now.date(), self.fund.accepted_identity_documents)
        else:
            engine = self.face_engine
            scan = scan_identity_document(document, applicant, self.ocr, now.date(), self.fund.accepted_identity_documents)
        face = verify_face(scan.portrait, selfie, liveness_frames, engine)
        passed = scan.result.status is ReviewStatus.PASSED and face.status is ReviewStatus.PASSED
        status = CaseStatus.IDENTITY_VERIFIED if passed else CaseStatus.IDENTITY_REVIEW
        case = ApplicationCase(application_id, applicant, self.fund, status, scan.result, face, now, mode)
        self.cases[application_id] = case
        self._audit(case, AuditEventType.IDENTITY_DOCUMENT_SCANNED, {"mode": mode, "status": scan.result.status.value,
                    "document_kind": scan.result.kind.value if scan.result.kind else None,
                    "checks": scan.result.checks, "issues": [item.code for item in scan.result.issues]})
        self._audit(case, AuditEventType.FACE_VERIFICATION_COMPLETED, {"status": face.status.value, "engine": face.engine,
                    "similarity": face.similarity, "liveness_score": face.liveness_score, "issues": [item.code for item in face.issues]})
        return case

    def approve_identity(self, application_id: str, reviewer_id: str, justification: str) -> ApplicationCase:
        case = self.cases[application_id]
        if case.status is not CaseStatus.IDENTITY_REVIEW:
            raise Box1Error("aucune revue d'identité en attente")
        if not justification.strip():
            raise Box1Error("une justification est obligatoire")
        case.status = CaseStatus.IDENTITY_VERIFIED
        self._audit(case, AuditEventType.IDENTITY_REVIEW_COMPLETED, {"reviewer_id": reviewer_id,
                    "justification_sha256": hashlib.sha256(justification.encode()).hexdigest()})
        return case

    def send_documents(self, application_id: str) -> str:
        case = self.cases[application_id]
        if case.status is not CaseStatus.IDENTITY_VERIFIED:
            raise Box1Error("l'identité doit être vérifiée avant l'envoi")
        now = self.clock()
        expires_at = now + timedelta(days=self.fund.response_deadline_days)
        name = f"{case.applicant.given_names} {case.applicant.surname}"
        case.package = {"pieces_demandees.pdf": build_checklist(self.fund, application_id, expires_at.date().isoformat()),
                        "formulaire_reponse.pdf": build_form(self.fund, application_id, prefill_values(case.applicant, name), "Formulaire de réponse")}
        token = self.tokens.issue(application_id, expires_at)
        link = f"{self.portal_base_url}/{token}"
        case.outbox.append({"to": case.applicant.email, "subject": f"{self.fund.program_name} : pièces à transmettre",
                            "body": f"Bonjour,\n\nMerci de déposer vos pièces avant le {expires_at.date().isoformat()} : {link}\n", "delivery": "simulated"})
        case.status = CaseStatus.DOCUMENTS_SENT
        self._audit(case, AuditEventType.DOCUMENTS_SENT_TO_CLIENT, {"fund_id": self.fund.fund_id, "delivery": "simulated",
                    "documents": sorted(case.package), "expires_at": expires_at.isoformat()})
        return token

    def case_from_token(self, token: str) -> ApplicationCase:
        from box1.portal import InvalidPortalToken

        application_id = self.tokens.verify(token, self.clock())
        if application_id not in self.cases:
            raise InvalidPortalToken
        return self.cases[application_id]

    def receive_response(self, application_id: str, files: dict[str, bytes]) -> ApplicationCase:
        """Contrôle les documents du client et décide seul, sans validateur humain.

        Aucun signalement bloquant : documents validés, dossier transmis aussitôt à l'Intake.
        Au moins un signalement bloquant : documents invalidés, le client reçoit les motifs.
        """
        case = self.cases[application_id]
        if case.status is not CaseStatus.DOCUMENTS_SENT:
            raise ResponseAlreadyReceived("réponse déjà reçue ou dossier non prêt")
        now = self.clock()
        case.response_files = dict(files)
        self._audit(case, AuditEventType.CLIENT_RESPONSE_RECEIVED, {"documents": {name: hashlib.sha256(content).hexdigest() for name, content in sorted(files.items())}})
        case.form = self._build_form(case, files, now)
        case.final_form_pdf = build_form(self.fund, application_id, {item.name: item.value or "" for item in case.form.values}, "Formulaire de demande")
        validated = case.form.status is ReviewStatus.PASSED
        blocking = [item for item in case.form.issues if item.blocking]
        case.status = CaseStatus.READY_FOR_INTAKE if validated else CaseStatus.RESPONSE_REJECTED
        self._audit(case, AuditEventType.APPLICATION_FORM_COMPLETED, {"status": case.form.status.value, "issues": [item.code for item in case.form.issues],
                    "blocking_issues": [item.code for item in blocking], "decision": "auto_validated" if validated else "auto_rejected",
                    "decided_by": AGENT_ID, "form_sha256": hashlib.sha256(case.final_form_pdf).hexdigest()})
        if not validated:
            reasons = "\n".join(f"- {item.message}" for item in blocking)
            case.outbox.append({"to": case.applicant.email, "subject": f"{self.fund.program_name} : documents non conformes",
                                "body": f"Bonjour,\n\nVos documents n'ont pas pu être validés :\n{reasons}\n", "delivery": "simulated"})
            return case
        self.create_intake_dossier(application_id)
        if self.on_handoff is not None:
            self.on_handoff(case)
        return case

    def _build_form(self, case: ApplicationCase, files: dict[str, bytes], now: datetime) -> ApplicationForm:
        issues: list[Issue] = []
        fund = self.fund
        missing = [item for item in fund.required_documents if item.document_id not in files]
        issues += [Issue(code="DOCUMENT_MISSING", message=f"Pièce manquante : {item.label}.", blocking=item.document_id not in INTAKE_HANDLED_DOCUMENTS)
                   for item in missing]
        for item in fund.required_documents:
            content = files.get(item.document_id)
            if content is not None and not content.startswith(b"%PDF-"):
                issues.append(Issue(code="DOCUMENT_INVALID", message=f"Fichier invalide : {item.label}."))
        try:
            raw = read_form(files["application_form"]) if "application_form" in files else {}
        except Exception:
            raw, issues = {}, issues + [Issue(code="FORM_UNREADABLE", message="Le formulaire est illisible.")]
        values = [FormValue(name=item.name, value=raw.get(item.name) or None, source="client_form", confidence=1.0 if raw.get(item.name) else 0.0) for item in fund.form_fields]
        by_name = {item.name: item.value for item in values}
        issues += self._validate_form(case, by_name)
        applicant = case.applicant
        for prefix, kind, expected in (("TAX", "tax_certificate", applicant.tax_id), ("SOCIAL", "social_certificate", applicant.social_security_number)):
            document = next(item.document_id for item in fund.required_documents if item.kind == kind)
            if document in files and case.mode == "real":
                issues += validate_real_certificate(prefix, files[document], expected, applicant, fund, self.ocr, now.date())
            elif document in files:
                try:
                    data = parse_certificate(files[document], self.ocr)
                except Exception:
                    data = None
                issues += validate_certificate(prefix, data, expected, applicant, fund, self.registry, now.date())
        status = ReviewStatus.REJECTED if any(item.blocking for item in issues) else ReviewStatus.PASSED
        return ApplicationForm(application_id=case.application_id, fund_id=fund.fund_id, status=status, values=values,
                               received_documents=sorted(files), issues=issues, completed_at=now)

    def _validate_form(self, case: ApplicationCase, values: dict[str, str | None]) -> list[Issue]:
        issues, amounts = [], {}
        today = self.clock().date()
        for item in self.fund.form_fields:
            value = values.get(item.name)
            if item.required and not value:
                issues.append(Issue(code="FIELD_MISSING", message=f"Champ manquant : {item.label}."))
                continue
            try:
                if value and item.field_type == "amount":
                    amounts[item.name] = Decimal(value)
                    if amounts[item.name] <= 0 or amounts[item.name].as_tuple().exponent < -2:
                        raise InvalidOperation
                elif value and item.field_type == "integer" and (not value.isdigit()):
                    raise ValueError
                elif value and item.field_type == "date" and datetime.strptime(value, "%Y-%m-%d").date() > today:
                    raise ValueError
            except (ValueError, InvalidOperation):
                issues.append(Issue(code="FIELD_INVALID", message=f"Valeur invalide : {item.label}."))
        applicant = case.applicant
        for name, expected in (("organization_name", applicant.organization_name), ("registration_number", applicant.registration_number),
                               ("tax_id", applicant.tax_id), ("social_security_number", applicant.social_security_number)):
            if values.get(name) and values[name] != expected:
                issues.append(Issue(code="PREFILLED_VALUE_CHANGED", message=f"Valeur différente du dossier : {name}."))
        if applicant.country not in self.fund.allowed_countries:
            issues.append(Issue(code="COUNTRY_NOT_ELIGIBLE", message="Pays non éligible à ce programme."))
        requested, total, own = amounts.get("requested_amount"), amounts.get("project_total_cost"), amounts.get("own_contribution")
        if requested is not None and not self.fund.min_amount <= requested <= self.fund.max_amount:
            issues.append(Issue(code="AMOUNT_OUT_OF_RANGE", message="Montant hors des limites du programme."))
        if requested is not None and total is not None and requested * 100 > total * self.fund.max_funding_rate_percent:
            issues.append(Issue(code="FUNDING_RATE_EXCEEDED", message="Le taux maximal de subvention est dépassé."))
        if requested is not None and total is not None and own is not None and requested + own != total:
            issues.append(Issue(code="BUDGET_NOT_BALANCED", message="Subvention + apport propre différent du coût total."))
        return issues

    def create_intake_dossier(self, application_id: str) -> tuple[Client, Dossier]:
        """Dossier `submitted` pour l'Intake. Appelé automatiquement à la validation ; rappelé, il renvoie le même dossier."""
        case = self.cases[application_id]
        if case.handoff is not None:
            return case.handoff
        if case.status is not CaseStatus.READY_FOR_INTAKE or case.form is None:
            raise Box1Error("le dossier n'est pas prêt pour l'Intake")
        now = self.clock()
        applicant = case.applicant
        client = Client(client_id=applicant.applicant_id, legal_name=applicant.organization_name, registration_number=applicant.registration_number,
                        legal_representative=case.form.value("legal_representative"), country=applicant.country)
        identity = Piece(piece_id=f"{application_id}-ID"[:64], piece_type=PieceType.IDENTITY_DOCUMENT, file_name="identity_document.verified",
                         received_at=case.created_at, extracted_fields=case.identity.fields,
                         ocr_status=OcrStatus.DONE if case.identity.status is ReviewStatus.PASSED else OcrStatus.UNREADABLE)
        pieces = [identity]
        for piece_type, name in ((PieceType.BALANCE_SHEET, "balance_sheet"), (PieceType.QUOTE, "quote")):
            if name in case.response_files:  # une pièce absente est laissée à l'Intake (R4)
                pieces.append(Piece(piece_id=f"{application_id}-{name}"[:64], piece_type=piece_type, file_name=f"{name}.pdf", mime_type="application/pdf", received_at=now))
        dossier = Dossier(dossier_id=application_id, client_id=client.client_id, created_at=now, updated_at=now,
                          requested_amount=Decimal(case.form.value("requested_amount")), pieces=pieces)
        self._audit(case, AuditEventType.INTAKE_HANDOFF_CREATED, {"dossier_id": dossier.dossier_id, "pieces": [item.piece_id for item in pieces]})
        case.handoff = (client, dossier)
        return client, dossier

    def intake_files(self, application_id: str) -> dict[str, bytes]:
        """Contenu des pièces financières transmises à l'Intake, indexé par piece_id."""
        case = self.cases[application_id]
        if case.handoff is None:
            raise Box1Error("le dossier n'a pas encore été transmis")
        return {piece.piece_id: case.response_files[piece.piece_type.value] for piece in case.handoff[1].pieces
                if piece.piece_type in (PieceType.BALANCE_SHEET, PieceType.QUOTE)}
