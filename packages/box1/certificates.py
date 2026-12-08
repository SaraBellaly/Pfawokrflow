"""Lecture et contrôle des attestations fiscale et sociale fictives."""

from __future__ import annotations

import io
import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Protocol

from PIL import Image
from pypdf import PdfReader

from box1.models import Applicant, FundProfile, Issue
from box1.ocr import OcrEngine
from box1.scan import normalized_name, ocr_key

_LABELS = {"organization": "RAISON SOCIALE", "identifier": "IDENTIFIANT", "status": "SITUATION",
           "issued": "DATE DE DELIVRANCE", "valid_until": "VALABLE JUSQU AU", "code": "CODE DE VERIFICATION"}


@dataclass(frozen=True)
class CertificateData:
    organization: str
    identifier: str
    status: str
    issued: date
    valid_until: date
    code: str
    confidence: float
    source: str


class CertificateRegistry(Protocol):
    def status(self, code: str) -> str: ...


class InMemoryCertificateRegistry:
    """Simule le service de vérification de l'organisme émetteur."""

    def __init__(self, statuses: dict[str, str] | None = None) -> None:
        self.statuses = statuses or {}

    def status(self, code: str) -> str:
        return self.statuses.get(code, "unknown")


def _extract_lines(content: bytes, engine: OcrEngine | None) -> tuple[list[str], float, str]:
    reader = PdfReader(io.BytesIO(content))
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    if text.strip():
        return text.splitlines(), 1.0, "pdf_text"
    if engine is None or not reader.pages or not reader.pages[0].images:
        return [], 0.0, "none"
    image = Image.open(io.BytesIO(reader.pages[0].images[0].data)).convert("RGB")
    lines = engine.read(image)
    return [line.text for line in lines], min((line.confidence for line in lines), default=0.0), "ocr"


def parse_certificate(content: bytes, engine: OcrEngine | None) -> CertificateData | None:
    lines, confidence, source = _extract_lines(content, engine)
    values: dict[str, str] = {}
    for line in lines:
        label, separator, value = line.partition(":")
        if not separator:
            continue
        clean_label = re.sub(r"[^A-Z ]", " ", normalized_label(label)).strip()
        clean_label = re.sub(r"\s+", " ", clean_label)
        for key, expected in _LABELS.items():
            if clean_label.replace(" ", "") == expected.replace(" ", ""):
                values[key] = value.strip()
    if set(values) != set(_LABELS):
        return None
    try:
        return CertificateData(values["organization"], values["identifier"], normalized_name(values["status"]),
                               date.fromisoformat(values["issued"]), date.fromisoformat(values["valid_until"]),
                               values["code"], confidence, source)
    except ValueError:
        return None


def normalized_label(value: str) -> str:
    import unicodedata

    return unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().upper().replace("0", "O")


def validate_certificate(prefix: str, data: CertificateData | None, expected_id: str, applicant: Applicant,
                         fund: FundProfile, registry: CertificateRegistry, today: date) -> list[Issue]:
    def issue(code: str, message: str) -> Issue:
        return Issue(code=f"{prefix}_{code}", message=message)

    if data is None:
        return [issue("UNREADABLE", "Attestation illisible ou incomplète.")]
    issues = []
    if ocr_key(data.organization) != ocr_key(applicant.organization_name):
        issues.append(issue("ORGANIZATION_MISMATCH", "La raison sociale ne correspond pas au dossier."))
    if ocr_key(data.identifier) != ocr_key(expected_id):
        issues.append(issue("IDENTIFIER_MISMATCH", "L'identifiant ne correspond pas au dossier."))
    if data.status != "REGULIERE":
        issues.append(issue("NOT_REGULAR", "L'attestation n'indique pas une situation régulière."))
    if data.valid_until < today or data.issued < today - timedelta(days=fund.certificate_max_age_days):
        issues.append(issue("EXPIRED", "L'attestation est expirée ou trop ancienne."))
    if data.issued > today:
        issues.append(issue("FUTURE_DATE", "La date de délivrance est dans le futur."))
    verification = registry.status(data.code)
    if verification != "valid":
        issues.append(issue("VERIFICATION_FAILED", f"Code de vérification : {verification}."))
    if data.confidence < .8:
        issues.append(issue("LOW_CONFIDENCE", "Lecture de l'attestation sous le seuil de confiance."))
    return issues


_DATE_PATTERNS = (re.compile(r"\b(\d{2})[/.-](\d{2})[/.-](\d{4})\b"), re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"))


def _dates(text: str) -> list[date]:
    found = []
    for match in _DATE_PATTERNS[0].finditer(text):
        try:
            found.append(date(int(match.group(3)), int(match.group(2)), int(match.group(1))))
        except ValueError:
            pass
    for match in _DATE_PATTERNS[1].finditer(text):
        try:
            found.append(date(int(match.group(1)), int(match.group(2)), int(match.group(3))))
        except ValueError:
            pass
    return found


def validate_real_certificate(prefix: str, content: bytes, expected_id: str, applicant: Applicant, fund: FundProfile,
                              engine: OcrEngine | None, today: date) -> list[Issue]:
    """Contrôle générique d'une vraie attestation, quel que soit son modèle.

    Sans accès au service de l'organisme émetteur, l'authenticité ne peut pas être
    confirmée : un signalement non bloquant le trace, et la décision repose sur le contenu lu.
    """
    def issue(code: str, message: str) -> Issue:
        return Issue(code=f"{prefix}_{code}", message=message)

    try:
        lines, confidence, _ = _extract_lines(content, engine)
    except Exception:
        lines, confidence = [], 0.0
    if not lines:
        return [issue("UNREADABLE", "Attestation illisible.")]
    text = " ".join(lines)
    key, plain = ocr_key(text), normalized_name(text)
    issues = []
    if ocr_key(applicant.organization_name) not in key:
        issues.append(issue("ORGANIZATION_NOT_FOUND", "La raison sociale du dossier n'apparaît pas sur l'attestation."))
    if ocr_key(expected_id) not in key:
        issues.append(issue("IDENTIFIER_NOT_FOUND", "L'identifiant du dossier n'apparaît pas sur l'attestation."))
    if any(word in plain for word in ("NONREGULIER", "IRREGULIER", "NESTPASENREGLE", "NONAJOUR")):
        issues.append(issue("NOT_REGULAR", "L'attestation indique une situation non régulière."))
    elif not any(word in plain for word in ("REGULIER", "ENREGLE", "AJOUR")):
        issues.append(issue("STATUS_NOT_FOUND", "La mention de régularité est introuvable."))
    past = [value for value in _dates(text) if value <= today]
    if not past:
        issues.append(issue("DATE_NOT_FOUND", "Date de délivrance introuvable."))
    elif max(past) < today - timedelta(days=fund.certificate_max_age_days):
        issues.append(issue("EXPIRED", "L'attestation est trop ancienne."))
    if confidence < .8:
        issues.append(issue("LOW_CONFIDENCE", "Lecture de l'attestation sous le seuil de confiance."))
    issues.append(Issue(code=f"{prefix}_VERIFICATION_NOT_AVAILABLE", blocking=False,
                        message="Authenticité non vérifiable auprès de l'organisme émetteur : seul le contenu a été contrôlé."))
    return issues
