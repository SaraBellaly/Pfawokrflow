"""Règles de la politique de conformité fictive, appliquées en code.

Chaque constat cite l'article de `fixtures/compliance/politique-conformite-fictive.md` qu'il applique :

- une **alerte** gèle le dossier (article 1 : toute alerte, même faible) ;
- une **condition** ne gèle pas : elle est transmise au comité, qui l'inscrit dans sa décision ;
- une **information** est montrée au réviseur, sans effet sur le dossier.

L'article 2 (sanctions) vient de `screening.py` ; les articles 3 à 7 sont ici. Les seuils sont ceux
de la politique fictive, à valider par l'équipe (docs/open-questions.md, Q19 à Q21).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from enum import Enum
from pathlib import Path

from compliance.rag import Passage
from compliance.screening import Alert, AlertLevel, MatchKind, tokens
from core.models import Client
from core.names import name_key, normalize

DEFAULT_PRIOR = Path(__file__).resolve().parents[2] / "fixtures" / "compliance" / "prior_beneficiaries.json"

#: Article 4 : seuil de détention à déclarer (information affichée), total maximal.
BENEFICIAL_OWNER_THRESHOLD_PERCENT = Decimal("25")
#: Article 5 : délai pendant lequel une subvention antérieure déclenche une alerte.
PRIOR_FUNDING_MONTHS = 24
#: Article 6 : au-delà de ce montant, versement sur justificatifs de dépenses.
EXPENSE_PROOF_THRESHOLD_EUR = Decimal("30000.00")
#: Article 7 : en dessous de cette ancienneté, versement en deux tranches.
YOUNG_COMPANY_MONTHS = 12


class FindingKind(str, Enum):
    ALERT = "alert"
    CONDITION = "condition"
    INFO = "info"


@dataclass(frozen=True)
class Finding:
    kind: FindingKind
    code: str
    article_id: str
    message: str
    level: AlertLevel | None = None  # alertes seulement
    sanction: Alert | None = None    # article 2 seulement
    sources: tuple[Passage, ...] = ()

    @property
    def rag_hit(self) -> bool:
        """L'article appliqué par le code fait-il partie des passages retrouvés par le RAG ?"""
        return any(item.article_id == self.article_id for item in self.sources)


@dataclass(frozen=True)
class BeneficialOwner:
    name: str
    birth_date: date
    share: Decimal


@dataclass(frozen=True)
class KycEvidence:
    """Résultat de la vérification d'identité de la Box 1 (pièce d'identité, visage, vivacité)."""

    person_name: str
    birth_date: date
    verified: bool
    reviewed_by_human: bool = False


@dataclass(frozen=True)
class PriorBeneficiary:
    entry_id: str
    organization: str
    registration_number: str | None
    granted_on: date


class BeneficialOwnersError(ValueError):
    pass


def parse_beneficial_owners(text: str | None) -> list[BeneficialOwner]:
    """« Nom Prénom, AAAA-MM-JJ, 60 % ; Autre Nom, AAAA-MM-JJ, 40 % » (article 4). Liste vide si rien n'est déclaré."""
    owners = []
    for part in [item.strip() for item in (text or "").split(";") if item.strip()]:
        pieces = [item.strip() for item in part.split(",")]
        if len(pieces) != 3 or not pieces[0]:
            raise BeneficialOwnersError(f"format attendu « Nom Prénom, AAAA-MM-JJ, 60 % » : {part!r}")
        try:
            birth_date = date.fromisoformat(pieces[1])
            share = Decimal(re.sub(r"\s*%$", "", pieces[2]).replace(" ", ""))
        except (ValueError, InvalidOperation) as exc:
            raise BeneficialOwnersError(f"date ou pourcentage illisible : {part!r}") from exc
        if not Decimal("0") < share <= Decimal("100"):
            raise BeneficialOwnersError(f"pourcentage hors de 0 à 100 : {part!r}")
        owners.append(BeneficialOwner(pieces[0], birth_date, share))
    return owners


def load_prior_beneficiaries(path: Path = DEFAULT_PRIOR) -> list[PriorBeneficiary]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return [PriorBeneficiary(item["entry_id"], item["organization"], item.get("registration_number"), date.fromisoformat(item["granted_on"]))
            for item in data["entries"]]


def _months_between(start: date, end: date) -> int:
    return (end.year - start.year) * 12 + end.month - start.month - (end.day < start.day)


def sanction_findings(alerts: list[Alert]) -> list[Finding]:
    return [Finding(FindingKind.ALERT, "SANCTIONS_NOT_SCREENED" if alert.match is MatchKind.MISSING_DATA else f"SANCTIONS_{alert.match.value.upper()}",
                    "Art. 2", alert.message, alert.level, alert) for alert in alerts]


def evaluate(client: Client, form_values: dict[str, str | None], requested_amount: Decimal, kyc: KycEvidence | None,
             owners: list[BeneficialOwner] | None, owners_error: str | None, prior: list[PriorBeneficiary], today: date) -> list[Finding]:
    """Articles 3 à 7. `owners` vaut None si la déclaration est illisible (`owners_error` dit pourquoi)."""
    findings: list[Finding] = []
    weak = AlertLevel.WEAK
    # Article 3 : KYC du dirigeant.
    representative = form_values.get("legal_representative") or client.legal_representative
    if kyc is None or not kyc.verified:
        findings.append(Finding(FindingKind.ALERT, "KYC_UNAVAILABLE", "Art. 3", "KYC du dirigeant : la vérification d'identité "
                                "(pièce d'identité, visage) n'est pas disponible pour ce dossier.", weak))
    else:
        if representative and sorted(tokens(representative, False)) != sorted(tokens(kyc.person_name, False)):
            findings.append(Finding(FindingKind.ALERT, "KYC_REPRESENTATIVE_NOT_VERIFIED", "Art. 3", "KYC du dirigeant : le représentant légal "
                                    "déclaré n'est pas la personne dont l'identité a été vérifiée.", weak))
        if kyc.reviewed_by_human:
            findings.append(Finding(FindingKind.INFO, "KYC_REVIEWED_BY_HUMAN", "Art. 3", "KYC du dirigeant : identité validée après "
                                    "une revue humaine lors de la vérification d'identité."))
    # Article 4 : bénéficiaires effectifs.
    if owners_error is not None:
        findings.append(Finding(FindingKind.ALERT, "BENEFICIAL_OWNERS_INVALID", "Art. 4", "Déclaration des bénéficiaires effectifs "
                                f"illisible ({owners_error}).", weak))
    elif not owners:
        findings.append(Finding(FindingKind.ALERT, "BENEFICIAL_OWNERS_MISSING", "Art. 4", "Aucun bénéficiaire effectif déclaré : la "
                                f"déclaration des détenteurs de plus de {BENEFICIAL_OWNER_THRESHOLD_PERCENT} % du capital est obligatoire.", weak))
    elif sum(item.share for item in owners) > Decimal("100"):
        findings.append(Finding(FindingKind.ALERT, "BENEFICIAL_OWNERS_OVER_100", "Art. 4", "Bénéficiaires effectifs : le total de "
                                "détention déclaré dépasse 100 % du capital.", weak))
    # Article 5 : double financement.
    core = name_key(client.legal_name).core
    for entry in prior:
        same = (client.registration_number and entry.registration_number
                and normalize(client.registration_number) == normalize(entry.registration_number)) or name_key(entry.organization).core == core
        if same and _months_between(entry.granted_on, today) < PRIOR_FUNDING_MONTHS:
            findings.append(Finding(FindingKind.ALERT, "PRIOR_FUNDING", "Art. 5", f"Double financement : l'organisation a déjà bénéficié "
                                    f"d'une subvention du fonds il y a moins de {PRIOR_FUNDING_MONTHS} mois ({entry.entry_id}).", AlertLevel.STRONG))
    # Article 6 : garantie d'emploi des fonds.
    if requested_amount > EXPENSE_PROOF_THRESHOLD_EUR:
        findings.append(Finding(FindingKind.CONDITION, "EXPENSE_PROOF_REQUIRED", "Art. 6", "Subvention supérieure à 30 000,00 € : versement "
                                "conditionné aux justificatifs de dépenses (factures acquittées) du devis financé."))
    # Article 7 : jeunes entreprises.
    try:
        start = date.fromisoformat(form_values.get("activity_start_date") or "")
    except ValueError:
        findings.append(Finding(FindingKind.ALERT, "ACTIVITY_START_UNKNOWN", "Art. 7", "Date de début d'activité absente ou illisible : "
                                "l'ancienneté de l'entreprise ne peut pas être contrôlée.", weak))
    else:
        if _months_between(start, today) < YOUNG_COMPANY_MONTHS:
            findings.append(Finding(FindingKind.CONDITION, "YOUNG_COMPANY_TRANCHES", "Art. 7", "Jeune entreprise (moins de 12 mois "
                                    "d'activité) : subvention versée en deux tranches, la seconde sur rapport d'avancement."))
    return findings
