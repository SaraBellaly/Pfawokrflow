"""Contrats de données de la Box 1 (voir docs/box1.md)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from enum import Enum

from pydantic import Field

from core.models import ExtractedField, Identifier, StrictModel, UtcDatetime


class IdentityDocumentKind(str, Enum):
    NATIONAL_ID = "national_id"
    PASSPORT = "passport"
    RESIDENCE_PERMIT = "residence_permit"


class ReviewStatus(str, Enum):
    PASSED = "passed"
    MANUAL_REVIEW = "manual_review"
    REJECTED = "rejected"


class CaseStatus(str, Enum):
    IDENTITY_REVIEW = "identity_review"
    IDENTITY_VERIFIED = "identity_verified"
    DOCUMENTS_SENT = "documents_sent"
    RESPONSE_REJECTED = "response_rejected"
    READY_FOR_INTAKE = "ready_for_intake"


class Issue(StrictModel):
    code: str = Field(pattern=r"^[A-Z][A-Z0-9_]*$")
    message: str
    # Un signalement bloquant invalide les documents ; les autres sont tracés sans arrêter le dossier.
    blocking: bool = True


class Applicant(StrictModel):
    """Identité déclarée par le demandeur, à confronter à sa pièce."""

    applicant_id: Identifier
    surname: str = Field(min_length=1, max_length=100)
    given_names: str = Field(min_length=1, max_length=100)
    birth_date: date
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+$", max_length=200)
    organization_name: str = Field(min_length=1, max_length=200)
    registration_number: str = Field(min_length=1, max_length=64)
    tax_id: str = Field(min_length=1, max_length=64)
    social_security_number: str = Field(min_length=1, max_length=64)
    country: str = Field(pattern=r"^[A-Z]{2}$")


class IdentityScanResult(StrictModel):
    status: ReviewStatus
    kind: IdentityDocumentKind | None = None
    fields: list[ExtractedField] = Field(default_factory=list)
    checks: dict[str, bool] = Field(default_factory=dict)
    quality: dict[str, str] = Field(default_factory=dict)
    issues: list[Issue] = Field(default_factory=list)


class FaceVerificationResult(StrictModel):
    status: ReviewStatus
    similarity: str | None = None
    liveness_score: str | None = None
    engine: str
    issues: list[Issue] = Field(default_factory=list)


class RequiredDocument(StrictModel):
    document_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    label: str
    kind: str = Field(pattern=r"^(application_form|tax_certificate|social_certificate|attachment)$")


class FormField(StrictModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    label: str
    required: bool = True
    field_type: str = Field(default="text", pattern=r"^(text|amount|integer|date)$")


class FundProfile(StrictModel):
    fund_id: Identifier
    fund_name: str
    program_name: str
    currency: str = Field(pattern=r"^EUR$")
    min_amount: Decimal = Field(gt=0, decimal_places=2)
    max_amount: Decimal = Field(gt=0, decimal_places=2)
    max_funding_rate_percent: int = Field(gt=0, le=100)
    allowed_countries: list[str]
    accepted_identity_documents: list[IdentityDocumentKind]
    certificate_max_age_days: int = Field(gt=0)
    response_deadline_days: int = Field(gt=0)
    required_documents: list[RequiredDocument]
    form_fields: list[FormField]


class FormValue(StrictModel):
    name: str
    value: str | None = None
    source: str
    confidence: float = Field(ge=0.0, le=1.0)


class ApplicationForm(StrictModel):
    application_id: Identifier
    fund_id: Identifier
    status: ReviewStatus
    values: list[FormValue]
    received_documents: list[str]
    issues: list[Issue] = Field(default_factory=list)
    completed_at: UtcDatetime
    reviewed_by: str | None = None

    def value(self, name: str) -> str | None:
        return next((item.value for item in self.values if item.name == name), None)
