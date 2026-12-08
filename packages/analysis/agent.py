"""Agent Analyse : du dossier `ready_for_analysis` à la décision du comité."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Callable

from analysis.llm import LlmClient, SynthesisNote, write_note
from analysis.scoring import AnalysisInput, ScoreCard, score
from box2.intake import IntakeCase
from compliance.agent import committee_excluded
from core.models import AuditEventType, AuthorType, Decision, DecisionType, Dossier, DossierStatus, PieceType
from db.audit import append_event

AGENT_ID = "analysis-agent"


class AnalysisError(RuntimeError):
    pass


@dataclass(frozen=True)
class AnalysisReport:
    dossier_id: str
    card: ScoreCard
    note: SynthesisNote
    analysed_at: datetime


def _decimal(value: str | None) -> Decimal | None:
    try:
        return Decimal(value) if value not in (None, "") else None
    except InvalidOperation:
        return None


def build_input(case: IntakeCase, form_values: dict[str, str | None]) -> AnalysisInput:
    fields = {(piece.piece_type, item.name): item.value for piece in case.dossier.pieces for item in piece.extracted_fields}
    try:
        start = date.fromisoformat(form_values.get("activity_start_date") or "")
    except ValueError:
        start = None
    employees = form_values.get("employees_count")
    return AnalysisInput(
        organization=case.client.legal_name,
        revenue=_decimal(fields.get((PieceType.BALANCE_SHEET, "revenue"))),
        net_income=_decimal(fields.get((PieceType.BALANCE_SHEET, "net_income"))),
        total_equity=_decimal(fields.get((PieceType.BALANCE_SHEET, "total_equity"))),
        total_debt=_decimal(fields.get((PieceType.BALANCE_SHEET, "total_debt"))),
        quote_incl_tax=_decimal(fields.get((PieceType.QUOTE, "total_amount_incl_tax"))),
        project_total_cost=_decimal(form_values.get("project_total_cost")),
        requested_amount=_decimal(form_values.get("requested_amount")) or case.dossier.requested_amount,
        own_contribution=_decimal(form_values.get("own_contribution")),
        employees=int(employees) if employees and employees.isdigit() else None,
        activity_start=start,
    )


class AnalysisAgent:
    def __init__(self, llm: LlmClient | None, clock: Callable[[], datetime] | None = None) -> None:
        self.llm = llm
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.reports: dict[str, AnalysisReport] = {}

    def _set_status(self, case: IntakeCase, status: DossierStatus, **updates) -> None:
        previous = case.dossier.status
        case.dossier = Dossier.model_validate(case.dossier.model_dump() | updates | {"status": status, "updated_at": self.clock()})
        append_event(case.audit, case.dossier.dossier_id, AuditEventType.STATUS_CHANGED, {"from": previous.value, "to": status.value}, self.clock())

    def analyse(self, case: IntakeCase, form_values: dict[str, str | None]) -> AnalysisReport:
        if case.dossier.status is not DossierStatus.READY_FOR_ANALYSIS:
            raise AnalysisError("l'analyse attend un dossier ready_for_analysis")
        now = self.clock()
        card = score(build_input(case, form_values), now.date())
        note = write_note(case.client.legal_name, card, self.llm)
        report = AnalysisReport(case.dossier.dossier_id, card, note, now)
        self.reports[case.dossier.dossier_id] = report
        append_event(case.audit, case.dossier.dossier_id, AuditEventType.ANALYSIS_COMPLETED, {
            "grid_version": card.grid_version, "score": f"{card.score}/{card.max_score}", "recommendation": card.recommendation,
            "criteria": {item.key: f"{item.points}/{item.max_points}" for item in card.criteria},
            "note_source": note.source, "llm_status": note.status, "llm_model": note.model}, now)
        self._set_status(case, DossierStatus.ANALYZED)
        return report

    def committee_decision(self, case: IntakeCase, reviewer_id: str, approve: bool, justification: str) -> IntakeCase:
        if case.dossier.status is not DossierStatus.COMPLIANCE_CLEARED:  # le comité attend le feu vert de l'agent Conformité
            raise AnalysisError("aucune décision du comité n'est attendue (criblage conformité non terminé ou dossier gelé)")
        if not reviewer_id.strip() or not justification.strip():
            raise AnalysisError("membre du comité et justification obligatoires")
        if reviewer_id in committee_excluded(case):  # politique de conformité, article 8
            raise AnalysisError("le réviseur qui a levé le gel conformité ne peut pas siéger au comité de ce dossier")
        decision = Decision(decision_id=f"DEC-{uuid.uuid4().hex[:12].upper()}", decision_type=DecisionType.HUMAN_APPROVE if approve else DecisionType.HUMAN_REJECT,
                            author_type=AuthorType.HUMAN, author_id=reviewer_id, justification=justification, decided_at=self.clock())
        case.decisions.append(decision)
        append_event(case.audit, case.dossier.dossier_id, AuditEventType.DECISION_RECORDED, {"decision_id": decision.decision_id,
                     "decision_type": decision.decision_type.value, "author_type": "human", "author_id": reviewer_id, "stage": "committee"}, self.clock())
        self._set_status(case, DossierStatus.APPROVED if approve else DossierStatus.REJECTED, final_decision=decision.model_dump())
        return case
