"""Criblage d'une organisation et de personnes contre une liste de sanctions (agent Conformité).

Entièrement déterministe : aucun LLM. Trois sortes de correspondance, toutes sont des alertes :

- identifiant identique (n° de registre, identifiant fiscal) : alerte forte ;
- nom identique après normalisation, mots dans n'importe quel ordre : alerte forte (faible si les
  deux dates de naissance sont connues et différentes : probable homonyme, mais un humain tranche) ;
- nom proche (faute de frappe, translittération, mot manquant ou collé) : alerte faible.

Contrairement à R1 et R7 (Q16, pas de similarité approximative), le criblage sanctions accepte
volontairement des faux positifs : une alerte, même faible, gèle le dossier et un humain tranche.
Les seuils sont provisoires (voir docs/open-questions.md, Q19).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date
from difflib import SequenceMatcher
from enum import Enum
from pathlib import Path

from core.names import name_key, normalize

DEFAULT_LIST = Path(__file__).resolve().parents[2] / "fixtures" / "compliance" / "sanctions_list.json"

#: Score minimal d'un nom proche (0 à 1). Provisoire (Q19).
APPROXIMATE_THRESHOLD = 0.85
#: Score minimal de chaque mot quand on compare mot à mot (nom avec un mot en plus ou en moins).
TOKEN_THRESHOLD = 0.80
#: Mots ignorés : marqueurs des données fictives, ils ne distinguent personne.
NOISE_TOKENS = frozenset({"FICTIF", "FICTIVE"})
IDENTIFIER_LABELS = {"registration_number": "numéro de registre", "tax_id": "identifiant fiscal"}


class SubjectRole(str, Enum):
    ORGANIZATION = "organization"
    LEGAL_REPRESENTATIVE = "legal_representative"
    APPLICANT = "applicant"
    BENEFICIAL_OWNER = "beneficial_owner"


ROLE_LABELS = {SubjectRole.ORGANIZATION: "l'organisation", SubjectRole.LEGAL_REPRESENTATIVE: "le représentant légal",
               SubjectRole.APPLICANT: "le demandeur", SubjectRole.BENEFICIAL_OWNER: "le bénéficiaire effectif"}


class MatchKind(str, Enum):
    IDENTIFIER = "identifier"
    EXACT = "exact"
    APPROXIMATE = "approximate"
    MISSING_DATA = "missing_data"  # la personne ou l'organisation n'a pas pu être criblée


class AlertLevel(str, Enum):
    STRONG = "strong"
    WEAK = "weak"


@dataclass(frozen=True)
class Subject:
    """Organisation ou personne à cribler. `name` vide : donnée manquante, donc alerte."""

    role: SubjectRole
    name: str | None
    birth_date: date | None = None
    identifiers: dict[str, str] = field(default_factory=dict)
    index: int = 0  # rang du bénéficiaire effectif (1, 2…) ; 0 pour les autres rôles

    @property
    def is_organization(self) -> bool:
        return self.role is SubjectRole.ORGANIZATION

    @property
    def label(self) -> str:
        return f"{ROLE_LABELS[self.role]} n° {self.index}" if self.index else ROLE_LABELS[self.role]


@dataclass(frozen=True)
class SanctionsEntry:
    entry_id: str
    entity_type: str  # organization | person
    names: tuple[str, ...]
    program: str
    birth_date: date | None = None
    identifiers: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class SanctionsList:
    list_id: str
    version: str
    sha256: str
    entries: tuple[SanctionsEntry, ...]


@dataclass(frozen=True)
class Alert:
    subject: Subject
    match: MatchKind
    level: AlertLevel
    score: float
    message: str
    entry_id: str | None = None
    listed_name: str | None = None
    program: str | None = None


def load_sanctions_list(path: Path = DEFAULT_LIST) -> SanctionsList:
    raw = path.read_bytes()
    data = json.loads(raw.decode("utf-8"))
    entries = tuple(SanctionsEntry(entry_id=item["entry_id"], entity_type=item["entity_type"], names=tuple(item["names"]), program=item["program"],
                                   birth_date=date.fromisoformat(item["birth_date"]) if item.get("birth_date") else None,
                                   identifiers=dict(item.get("identifiers", {}))) for item in data["entries"])
    if any(item.entity_type not in ("organization", "person") or not item.names for item in entries):
        raise ValueError("entrée de liste de sanctions invalide")
    return SanctionsList(data["list_id"], data["version"], hashlib.sha256(raw).hexdigest(), entries)


def tokens(name: str, organization: bool) -> list[str]:
    """Mots du nom normalisé. Pour une organisation, la forme juridique est retirée (comme R1)."""
    text = name_key(name).core if organization else normalize(name)
    return [token for token in text.split() if token not in NOISE_TOKENS]


def _ratio(left: str, right: str) -> float:
    return SequenceMatcher(None, left, right, autojunk=False).ratio()


def similarity(left: list[str], right: list[str]) -> float:
    """Score de 0 à 1, insensible à l'ordre des mots ; 1 pour les mêmes mots (ou les mêmes lettres, aux espaces près)."""
    if not left or not right:
        return 0.0
    if sorted(left) == sorted(right):
        return 1.0
    scores = [_ratio(" ".join(sorted(left)), " ".join(sorted(right))),  # fautes, translittération
              _ratio("".join(left), "".join(right))]                      # mots collés ou coupés (« TransGlobex »)
    short, long = sorted((left, right), key=len)
    if len(short) >= 2:  # un mot en plus ou en moins (deuxième prénom, « Holding »)
        best = [max(_ratio(token, other) for other in long) for token in short]
        if min(best) >= TOKEN_THRESHOLD:  # plafonné : un mot en plus n'est jamais un nom « identique »
            scores.append(min(sum(best) / len(best), 0.99))
    return max(scores)


def _compare(subject: Subject, entry: SanctionsEntry) -> Alert | None:
    who = subject.label[0].upper() + subject.label[1:]
    for key, value in subject.identifiers.items():
        listed = entry.identifiers.get(key)
        if value and listed and normalize(value) == normalize(listed):
            return Alert(subject, MatchKind.IDENTIFIER, AlertLevel.STRONG, 1.0,
                         f"{who} : {IDENTIFIER_LABELS.get(key, key)} identique à l'entrée {entry.entry_id} de la liste de sanctions.",
                         entry.entry_id, entry.names[0], entry.program)
    own = tokens(subject.name or "", subject.is_organization)
    best_score, best_name = 0.0, None
    for listed_name in entry.names:
        score = similarity(own, tokens(listed_name, subject.is_organization))
        if score > best_score:
            best_score, best_name = score, listed_name
    if best_score >= 1.0:
        homonym = subject.birth_date and entry.birth_date and subject.birth_date != entry.birth_date
        detail = " Date de naissance différente : homonyme possible, à vérifier." if homonym else ""
        return Alert(subject, MatchKind.EXACT, AlertLevel.WEAK if homonym else AlertLevel.STRONG, 1.0,
                     f"{who} : nom identique à l'entrée {entry.entry_id} de la liste de sanctions.{detail}",
                     entry.entry_id, best_name, entry.program)
    if best_score >= APPROXIMATE_THRESHOLD:
        return Alert(subject, MatchKind.APPROXIMATE, AlertLevel.WEAK, round(best_score, 2),
                     f"{who} : nom proche de l'entrée {entry.entry_id} de la liste de sanctions (score {best_score:.2f}).",
                     entry.entry_id, best_name, entry.program)
    return None


def screen(subjects: list[Subject], sanctions: SanctionsList) -> list[Alert]:
    """Toutes les alertes, au plus une par couple (sujet, entrée). Liste vide : rien trouvé."""
    alerts: list[Alert] = []
    for subject in subjects:
        if not (subject.name or "").strip() or not tokens(subject.name, subject.is_organization):
            alerts.append(Alert(subject, MatchKind.MISSING_DATA, AlertLevel.WEAK, 0.0,
                                f"Impossible de cribler {subject.label} : nom absent du dossier."))
            continue
        wanted = "organization" if subject.is_organization else "person"
        alerts += [alert for entry in sanctions.entries if entry.entity_type == wanted
                   if (alert := _compare(subject, entry)) is not None]
    return alerts
