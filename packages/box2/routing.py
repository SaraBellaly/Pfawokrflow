"""Règles de routage R1 à R9 (docs/routing-rules.md), entièrement déterministes."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from core.models import (ALLOWED_COUNTRIES, CONFIDENCE_THRESHOLD, HIGH_AMOUNT_THRESHOLD_EUR, MANDATORY_PIECE_TYPES, MAX_REMINDERS,
                         Client, DecisionType, Dossier, DossierStatus, OcrStatus, Piece, PieceType, RoutingDecision)
from core.names import NameComparison, compare_names, name_key

R7_QUOTE_REVENUE_RATIO = Decimal("0.30")


@dataclass(frozen=True)
class RuleHit:
    rule: str
    message: str


@dataclass(frozen=True)
class RoutingOutcome:
    routing: RoutingDecision | None
    status: DossierStatus
    decision_type: DecisionType
    hits: list[RuleHit] = field(default_factory=list)
    missing_pieces: list[PieceType] = field(default_factory=list)

    @property
    def triggered_rules(self) -> list[str]:
        return sorted({hit.rule for hit in self.hits}, key=lambda rule: int(rule[1:]))


def _value(piece: Piece | None, name: str) -> str | None:
    if piece is None:
        return None
    return next((item.value for item in piece.extracted_fields if item.name == name), None)


def _amount(value: str | None) -> Decimal | None:
    try:
        return Decimal(value) if value is not None else None
    except InvalidOperation:
        return None


def piece_is_readable(piece: Piece) -> bool:
    if piece.ocr_status in (OcrStatus.FAILED, OcrStatus.UNREADABLE):
        return False
    return all(item.value is not None and item.confidence >= CONFIDENCE_THRESHOLD for item in piece.extracted_fields)


def is_listed(client: Client, entries: list[dict]) -> bool:
    """R1 : même client_id, ou même nom normalisé (la forme juridique est ignorée, Q16)."""
    core = name_key(client.legal_name).core
    return any(entry.get("client_id") == client.client_id or name_key(entry["legal_name"]).core == core for entry in entries)


def route(client: Client, dossier: Dossier, sensitive_entries: list[dict]) -> RoutingOutcome:
    pieces = {piece.piece_type: piece for piece in dossier.pieces if not piece.is_missing}
    missing = sorted(MANDATORY_PIECE_TYPES - set(pieces), key=lambda item: item.value)
    if missing and dossier.reminder_count < MAX_REMINDERS:  # R4, et Q12 : rien d'autre n'est évalué
        names = ", ".join(item.value for item in missing)
        return RoutingOutcome(None, DossierStatus.AWAITING_DOCUMENTS, DecisionType.REQUEST_DOCUMENTS,
                              [RuleHit("R4", f"Pièce obligatoire manquante ({names}) : relance du client.")], missing)
    hits: list[RuleHit] = []
    if is_listed(client, sensitive_entries):
        hits.append(RuleHit("R1", "Client présent sur la liste sensible."))
    if client.country not in ALLOWED_COUNTRIES:
        hits.append(RuleHit("R2", f"Pays hors périmètre ({client.country})."))
    if dossier.requested_amount > HIGH_AMOUNT_THRESHOLD_EUR:
        hits.append(RuleHit("R3", f"Montant demandé supérieur à {HIGH_AMOUNT_THRESHOLD_EUR} €."))
    if missing:
        hits.append(RuleHit("R5", f"Pièce toujours manquante après {dossier.reminder_count} relances."))
    else:
        unreadable = [piece.piece_type.value for piece_type, piece in pieces.items()
                      if piece_type in MANDATORY_PIECE_TYPES and not piece_is_readable(piece)]
        if unreadable:
            hits.append(RuleHit("R6", f"Pièce illisible ou OCR en échec : {', '.join(sorted(unreadable))}."))
        # R7 ne s'appuie que sur des pièces lisibles : une pièce illisible relève déjà de R6.
        readable = {piece_type: piece for piece_type, piece in pieces.items() if piece_is_readable(piece)}
        balance, quote = readable.get(PieceType.BALANCE_SHEET), readable.get(PieceType.QUOTE)
        names = [("demande", client.legal_name), ("bilan", _value(balance, "company_name")), ("devis", _value(quote, "client_name"))]
        known = [(label, value) for label, value in names if value]
        for (left_label, left), (right_label, right) in zip(known, known[1:]):
            comparison = compare_names(left, right)
            if comparison is NameComparison.DIFFERENT:
                hits.append(RuleHit("R7", f"Raison sociale différente entre {left_label} et {right_label}."))
            elif comparison is NameComparison.LEGAL_FORM_DIFFERS:
                hits.append(RuleHit("R7", f"Forme juridique différente entre {left_label} et {right_label}."))
        revenue, total = _amount(_value(balance, "revenue")), _amount(_value(quote, "total_amount_incl_tax"))
        if revenue is not None and total is not None and total > revenue * R7_QUOTE_REVENUE_RATIO:
            hits.append(RuleHit("R7", "Devis TTC supérieur à 30 % du chiffre d'affaires."))
    if hits:
        return RoutingOutcome(RoutingDecision.SENSITIVE, DossierStatus.PENDING_HUMAN_REVIEW, DecisionType.ESCALATE, hits, missing)
    return RoutingOutcome(RoutingDecision.SIMPLE, DossierStatus.READY_FOR_ANALYSIS, DecisionType.AUTO_FORWARD,
                          [RuleHit("R9", "Dossier complet, lisible, cohérent et sous le seuil.")], missing)
