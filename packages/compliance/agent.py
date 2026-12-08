"""Agent Conformité : KYC du dirigeant, bénéficiaires effectifs, sanctions et politique interne, avant le comité.

Placé après l'agent Analyse (cahier des charges, §5 étape 4) :

    analyzed → contrôles → aucune alerte : compliance_cleared (auto_forward), conditions transmises → comité
                         → au moins une alerte, même faible : compliance_hold (escalate) → revue humaine
                              → gel levé : compliance_cleared (human_approve) → comité (sans le réviseur, art. 8)
                              → rejet : rejected (human_reject)

Le code décide (règles de `policy.py`, criblage de `screening.py`) ; le RAG (`rag.py`) retrouve seulement
les articles de la politique à montrer au réviseur. L'agent ne rejette jamais et ne lève jamais un gel.
Le client n'est pas prévenu du gel (art. 9). L'audit ne contient aucun nom de personne.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Callable

from box1.models import Applicant, ReviewStatus
from box2.intake import IntakeCase
from compliance import policy as rules
from compliance.policy import BeneficialOwner, BeneficialOwnersError, Finding, FindingKind, KycEvidence, PriorBeneficiary
from compliance.rag import PolicyIndex
from compliance.screening import SanctionsList, Subject, SubjectRole, screen
from core.models import AuditEventType, AuthorType, Decision, DecisionType, Dossier, DossierStatus
from db.audit import append_event

if TYPE_CHECKING:
    from box1.service import ApplicationCase

AGENT_ID = "compliance-agent"


class ComplianceError(RuntimeError):
    pass


@dataclass(frozen=True)
class ComplianceReport:
    dossier_id: str
    sanctions_list: str      # « SANCTIONS-FICT 2026-12-01 »
    sanctions_sha256: str
    policy: str              # « POL-CONF-FICT 2026-12-01 »
    policy_sha256: str
    rag_method: str
    subjects: list[Subject]
    findings: list[Finding]
    screened_at: datetime

    @property
    def alerts(self) -> list[Finding]:
        return [item for item in self.findings if item.kind is FindingKind.ALERT]

    @property
    def conditions(self) -> list[Finding]:
        return [item for item in self.findings if item.kind is FindingKind.CONDITION]

    @property
    def frozen(self) -> bool:
        return bool(self.alerts)


def kyc_from_box1(application: ApplicationCase) -> KycEvidence:
    """Le dossier n'arrive ici que si la Box 1 a vérifié l'identité (directement ou après revue humaine)."""
    person = application.applicant
    reviewed = application.identity.status is not ReviewStatus.PASSED or application.face.status is not ReviewStatus.PASSED
    return KycEvidence(f"{person.given_names} {person.surname}", person.birth_date, verified=application.handoff is not None, reviewed_by_human=reviewed)


def subjects_for(case: IntakeCase, form_values: dict[str, str | None], applicant: Applicant | None = None,
                 owners: list[BeneficialOwner] | None = None) -> list[Subject]:
    """L'organisation, son représentant légal, le demandeur s'il est connu et chaque bénéficiaire effectif."""
    client = case.client
    identifiers = {key: value for key, value in (("registration_number", client.registration_number or form_values.get("registration_number")),
                                                 ("tax_id", form_values.get("tax_id") or (applicant.tax_id if applicant else None))) if value}
    subjects = [Subject(SubjectRole.ORGANIZATION, client.legal_name, identifiers=identifiers),
                Subject(SubjectRole.LEGAL_REPRESENTATIVE, form_values.get("legal_representative") or client.legal_representative)]
    if applicant is not None:
        subjects.append(Subject(SubjectRole.APPLICANT, f"{applicant.given_names} {applicant.surname}", birth_date=applicant.birth_date))
    subjects += [Subject(SubjectRole.BENEFICIAL_OWNER, owner.name, birth_date=owner.birth_date, index=rank)
                 for rank, owner in enumerate(owners or [], 1)]
    return subjects


def _finding_payload(item: Finding) -> dict:
    payload = {"kind": item.kind.value, "code": item.code, "article": item.article_id, "level": item.level.value if item.level else None,
               "rag_hit": item.rag_hit}
    if item.sanction is not None:
        alert = item.sanction
        payload |= {"role": alert.subject.role.value, "subject_index": alert.subject.index, "entry_id": alert.entry_id,
                    "match": alert.match.value, "score": f"{alert.score:.2f}"}
    return payload


def committee_excluded(case: IntakeCase) -> set[str]:
    """Article 8 : les réviseurs qui ont levé un gel conformité ne siègent pas au comité de ce dossier."""
    excluded, after_hold = set(), False
    for decision in case.decisions:
        if decision.author_id == AGENT_ID and decision.decision_type is DecisionType.ESCALATE:
            after_hold = True
        elif after_hold and decision.author_type is AuthorType.HUMAN and decision.decision_type is DecisionType.HUMAN_APPROVE:
            excluded.add(decision.author_id)
            after_hold = False
    return excluded


class ComplianceAgent:
    def __init__(self, sanctions: SanctionsList, index: PolicyIndex, prior: list[PriorBeneficiary],
                 clock: Callable[[], datetime] | None = None) -> None:
        self.sanctions, self.index, self.prior = sanctions, index, prior
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.reports: dict[str, ComplianceReport] = {}

    def _event(self, case: IntakeCase, event_type: AuditEventType, payload: dict) -> None:
        append_event(case.audit, case.dossier.dossier_id, event_type, payload, self.clock())

    def _set_status(self, case: IntakeCase, status: DossierStatus, **updates) -> None:
        previous = case.dossier.status
        case.dossier = Dossier.model_validate(case.dossier.model_dump() | updates | {"status": status, "updated_at": self.clock()})
        self._event(case, AuditEventType.STATUS_CHANGED, {"from": previous.value, "to": status.value})

    def _record(self, case: IntakeCase, decision: Decision, **extra) -> None:
        case.decisions.append(decision)
        self._event(case, AuditEventType.DECISION_RECORDED, {"decision_id": decision.decision_id, "decision_type": decision.decision_type.value,
                    "author_type": decision.author_type.value, "author_id": decision.author_id, "stage": "compliance"} | extra)

    def check(self, case: IntakeCase, form_values: dict[str, str | None], kyc: KycEvidence | None, applicant: Applicant | None = None) -> ComplianceReport:
        if case.dossier.status is not DossierStatus.ANALYZED:
            raise ComplianceError("le contrôle de conformité attend un dossier analysé")
        now = self.clock()
        try:
            owners, owners_error = rules.parse_beneficial_owners(form_values.get("beneficial_owners")), None
        except BeneficialOwnersError as exc:
            owners, owners_error = None, str(exc)
        subjects = subjects_for(case, form_values, applicant, owners)
        findings = rules.sanction_findings(screen(subjects, self.sanctions))
        findings += rules.evaluate(case.client, form_values, case.dossier.requested_amount, kyc, owners, owners_error, self.prior, now.date())
        findings = [replace(item, sources=tuple(self.index.search(item.message))) for item in findings]
        policy = self.index.policy
        report = ComplianceReport(case.dossier.dossier_id, f"{self.sanctions.list_id} {self.sanctions.version}", self.sanctions.sha256,
                                  f"{policy.policy_id} {policy.version}", policy.sha256, self.index.method, subjects, findings, now)
        self.reports[case.dossier.dossier_id] = report
        self._event(case, AuditEventType.COMPLIANCE_SCREENING_COMPLETED, {
            "sanctions_list": report.sanctions_list, "sanctions_sha256": report.sanctions_sha256, "policy": report.policy,
            "policy_sha256": report.policy_sha256, "rag_method": report.rag_method,
            "subjects": [{"role": item.role.value, "index": item.index} for item in subjects],
            "findings": [_finding_payload(item) for item in findings], "result": "hold" if report.frozen else "clear"})
        conditions = " ".join(f"{item.article_id} : {item.message}" for item in report.conditions)
        if not report.frozen:
            text = f"Aucune alerte (liste {report.sanctions_list}, politique {report.policy}) : dossier transmis au comité."
            decision = Decision(decision_id=f"DEC-{uuid.uuid4().hex[:12].upper()}", decision_type=DecisionType.AUTO_FORWARD, author_type=AuthorType.AGENT,
                                author_id=AGENT_ID, justification=text + (f" Conditions à reprendre par le comité. {conditions}" if conditions else ""),
                                decided_at=now)
            self._record(case, decision, conditions=[item.code for item in report.conditions])
            self._set_status(case, DossierStatus.COMPLIANCE_CLEARED)
            return report
        text = "Dossier gelé, revue conformité requise. " + " ".join(f"{item.article_id} : {item.message}" for item in report.alerts)
        decision = Decision(decision_id=f"DEC-{uuid.uuid4().hex[:12].upper()}", decision_type=DecisionType.ESCALATE, author_type=AuthorType.AGENT,
                            author_id=AGENT_ID, justification=text[:4000], decided_at=now)
        self._record(case, decision, alert_count=len(report.alerts))
        self._event(case, AuditEventType.ESCALATED_TO_HUMAN, {"stage": "compliance", "alert_count": len(report.alerts)})
        self._set_status(case, DossierStatus.COMPLIANCE_HOLD)
        return report

    def review(self, case: IntakeCase, reviewer_id: str, lift: bool, justification: str) -> IntakeCase:
        """Un réviseur conformité lève le gel (le dossier passe au comité) ou rejette le dossier (art. 8)."""
        if case.dossier.status is not DossierStatus.COMPLIANCE_HOLD:
            raise ComplianceError("aucune revue conformité n'est attendue")
        if not reviewer_id.strip() or not justification.strip():
            raise ComplianceError("réviseur et justification obligatoires")
        report = self.reports[case.dossier.dossier_id]
        decision = Decision(decision_id=f"DEC-{uuid.uuid4().hex[:12].upper()}",
                            decision_type=DecisionType.HUMAN_APPROVE if lift else DecisionType.HUMAN_REJECT, author_type=AuthorType.HUMAN,
                            author_id=reviewer_id, justification=justification, decided_at=self.clock())
        self._event(case, AuditEventType.COMPLIANCE_REVIEW_COMPLETED, {"reviewer_id": reviewer_id, "result": "lifted" if lift else "rejected",
                    "reviewed_alerts": [item.code for item in report.alerts]})
        self._record(case, decision)
        if lift:
            self._set_status(case, DossierStatus.COMPLIANCE_CLEARED)
        else:
            self._set_status(case, DossierStatus.REJECTED, final_decision=decision.model_dump())
        return case
