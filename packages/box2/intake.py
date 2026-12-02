"""Agent Intake (Box 2) : lit les pièces financières, gère les pièces manquantes et route le dossier.

L'agent transmet un dossier simple à l'étape suivante, escalade un dossier sensible et
relance le client ; il ne rejette jamais. Chaque étape est ajoutée au journal d'audit du dossier.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable

from box1.ocr import OcrEngine
from box2.extraction import extract_piece
from box2.routing import RoutingOutcome, route
from core.models import (AuditEvent, AuditEventType, AuthorType, Client, Decision, DecisionType, Dossier, DossierStatus, OcrStatus, Piece,
                         PieceType)
from db.audit import append_event

AGENT_ID = "intake-agent"
EXTRACTED_TYPES = {PieceType.BALANCE_SHEET, PieceType.QUOTE}


class IntakeError(RuntimeError):
    pass


@dataclass
class IntakeCase:
    client: Client
    dossier: Dossier
    files: dict[str, bytes]
    audit: list[AuditEvent]
    decisions: list[Decision] = field(default_factory=list)
    outcome: RoutingOutcome | None = None
    outbox: list[dict[str, str]] = field(default_factory=list)


class IntakeAgent:
    def __init__(self, ocr: OcrEngine | None, sensitive_entries: list[dict], clock: Callable[[], datetime] | None = None) -> None:
        self.ocr, self.sensitive_entries = ocr, sensitive_entries
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.cases: dict[str, IntakeCase] = {}

    def _event(self, case: IntakeCase, event_type: AuditEventType, payload: dict) -> None:
        append_event(case.audit, case.dossier.dossier_id, event_type, payload, self.clock())

    def _set_status(self, case: IntakeCase, status: DossierStatus, **updates) -> None:
        previous = case.dossier.status
        case.dossier = Dossier.model_validate(case.dossier.model_dump() | updates | {"status": status, "updated_at": self.clock()})
        if previous is not status:
            self._event(case, AuditEventType.STATUS_CHANGED, {"from": previous.value, "to": status.value})

    def open_case(self, client: Client, dossier: Dossier, files: dict[str, bytes], audit: list[AuditEvent] | None = None) -> IntakeCase:
        if dossier.dossier_id in self.cases:
            raise IntakeError("dossier déjà ouvert")
        if dossier.status is not DossierStatus.SUBMITTED:
            raise IntakeError("l'Intake attend un dossier au statut submitted")
        case = IntakeCase(client, dossier, dict(files), list(audit or []))
        self.cases[dossier.dossier_id] = case
        if not case.audit:
            self._event(case, AuditEventType.DOSSIER_SUBMITTED, {"client_id": client.client_id, "currency": dossier.currency.value,
                                                                 "requested_amount": f"{dossier.requested_amount}"})
        return self.process(case.dossier.dossier_id)

    def _extract(self, case: IntakeCase) -> None:
        pieces = []
        for piece in case.dossier.pieces:
            if piece.is_missing or piece.piece_type not in EXTRACTED_TYPES or piece.ocr_status is not OcrStatus.PENDING:
                pieces.append(piece)
                continue
            content = case.files.get(piece.piece_id)
            if content is None:
                result_status, text, fields, source = OcrStatus.FAILED, None, [], "missing_file"
            else:
                extraction = extract_piece(piece.piece_type, content, self.ocr)
                result_status, text, fields, source = extraction.ocr_status, extraction.ocr_text, extraction.fields, extraction.source
            piece = piece.model_copy(update={"ocr_status": result_status, "ocr_text": text, "extracted_fields": fields})
            pieces.append(Piece.model_validate(piece.model_dump()))
            if result_status is OcrStatus.FAILED:
                self._event(case, AuditEventType.OCR_FAILED, {"piece_id": piece.piece_id, "source": source})
                continue
            self._event(case, AuditEventType.OCR_COMPLETED, {"piece_id": piece.piece_id, "ocr_status": result_status.value, "source": source})
            self._event(case, AuditEventType.FIELDS_EXTRACTED, {"piece_id": piece.piece_id, "piece_type": piece.piece_type.value,
                        "confidences": {item.name: f"{item.confidence:.2f}" for item in fields},
                        "missing_fields": [item.name for item in fields if item.value is None]})
        case.dossier = case.dossier.model_copy(update={"pieces": pieces})

    def process(self, dossier_id: str) -> IntakeCase:
        case = self.cases[dossier_id]
        if case.dossier.status not in (DossierStatus.SUBMITTED, DossierStatus.AWAITING_DOCUMENTS):
            raise IntakeError("ce dossier n'est plus en cours d'Intake")
        self._set_status(case, DossierStatus.EXTRACTION_IN_PROGRESS)
        self._extract(case)
        self._set_status(case, DossierStatus.UNDER_REVIEW)
        outcome = route(case.client, case.dossier, self.sensitive_entries)
        case.outcome = outcome
        now = self.clock()
        justification = " ".join(hit.message for hit in outcome.hits)
        decision = Decision(decision_id=f"DEC-{uuid.uuid4().hex[:12].upper()}", decision_type=outcome.decision_type, author_type=AuthorType.AGENT,
                            author_id=AGENT_ID, justification=justification, routing=outcome.routing, triggered_rules=outcome.triggered_rules,
                            decided_at=now)
        case.decisions.append(decision)
        if outcome.routing is None:
            for piece_type in outcome.missing_pieces:
                self._event(case, AuditEventType.MISSING_PIECE_DETECTED, {"piece_type": piece_type.value})
            reminder = case.dossier.reminder_count + 1
            labels = ", ".join(item.value for item in outcome.missing_pieces)
            case.outbox.append({"to_client_id": case.client.client_id, "subject": f"Relance {reminder} : pièces manquantes",
                                "body": f"Merci de transmettre : {labels}.", "delivery": "simulated"})
            self._event(case, AuditEventType.CLIENT_REMINDER_SENT, {"reminder_number": reminder, "missing": [item.value for item in outcome.missing_pieces]})
            self._record(case, decision)
            self._set_status(case, DossierStatus.AWAITING_DOCUMENTS, reminder_count=reminder)
            return case
        self._event(case, AuditEventType.ROUTING_DECIDED, {"routing": outcome.routing.value, "triggered_rules": outcome.triggered_rules})
        self._record(case, decision)
        if outcome.status is DossierStatus.PENDING_HUMAN_REVIEW:
            self._event(case, AuditEventType.ESCALATED_TO_HUMAN, {"triggered_rules": outcome.triggered_rules})
            self._set_status(case, DossierStatus.PENDING_HUMAN_REVIEW)
        else:
            self._set_status(case, DossierStatus.READY_FOR_ANALYSIS, final_decision=decision.model_dump())
        return case

    def _record(self, case: IntakeCase, decision: Decision) -> None:
        self._event(case, AuditEventType.DECISION_RECORDED, {"decision_id": decision.decision_id, "decision_type": decision.decision_type.value,
                    "author_type": decision.author_type.value, "author_id": decision.author_id, "triggered_rules": decision.triggered_rules})

    def add_documents(self, dossier_id: str, documents: dict[PieceType, bytes]) -> IntakeCase:
        """Le client envoie les pièces manquantes ; le dossier est retraité."""
        case = self.cases[dossier_id]
        if case.dossier.status is not DossierStatus.AWAITING_DOCUMENTS:
            raise IntakeError("aucune pièce n'est attendue pour ce dossier")
        now, pieces = self.clock(), list(case.dossier.pieces)
        for piece_type, content in documents.items():
            if not content.startswith(b"%PDF-"):
                raise IntakeError("les pièces doivent être des PDF")
            piece_id = f"{dossier_id}-{piece_type.value}-{len(pieces) + 1}"[:64]
            pieces = [item for item in pieces if item.piece_type is not piece_type]
            pieces.append(Piece(piece_id=piece_id, piece_type=piece_type, file_name=f"{piece_type.value}.pdf", mime_type="application/pdf", received_at=now))
            case.files[piece_id] = content
            self._event(case, AuditEventType.PIECE_RECEIVED, {"piece_id": piece_id, "piece_type": piece_type.value,
                        "sha256": hashlib.sha256(content).hexdigest()})
        case.dossier = case.dossier.model_copy(update={"pieces": pieces})
        return self.process(dossier_id)

    def human_decision(self, dossier_id: str, reviewer_id: str, approve: bool, justification: str) -> IntakeCase:
        case = self.cases[dossier_id]
        if case.dossier.status is not DossierStatus.PENDING_HUMAN_REVIEW:
            raise IntakeError("aucune validation humaine n'est attendue")
        if not justification.strip() or not reviewer_id.strip():
            raise IntakeError("validateur et justification obligatoires")
        decision = Decision(decision_id=f"DEC-{uuid.uuid4().hex[:12].upper()}", decision_type=DecisionType.HUMAN_APPROVE if approve else DecisionType.HUMAN_REJECT,
                            author_type=AuthorType.HUMAN, author_id=reviewer_id, justification=justification, decided_at=self.clock())
        case.decisions.append(decision)
        self._record(case, decision)
        self._set_status(case, DossierStatus.READY_FOR_ANALYSIS if approve else DossierStatus.REJECTED, final_decision=decision.model_dump())
        return case
