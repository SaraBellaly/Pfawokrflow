"""Cas synthétiques de l'agent Intake (utilisés par les tests et les exemples de la démo)."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from box2.synthetic_docs import BalanceSheet, Quote, balance_pdf, quote_pdf
from core.models import Client, Dossier, ExtractedField, OcrStatus, Piece, PieceType

SUPPLIER = "Fournisseur Omega Equipements (FICTIF) SAS"


@dataclass(frozen=True)
class IntakeScenario:
    name: str
    description: str
    expected_rules: tuple[str, ...]
    expected_status: str
    organization: str | None = None
    quote_client: str | None = None
    revenue: str = "250000.00"
    quote_excl_tax: str = "50000.00"
    scanned: bool = False
    blur: float = .35
    omit: tuple[str, ...] = ()
    expected_compliance: str = "compliance_cleared"  # après l'analyse : criblage sanctions (agent Conformité)


INTAKE_SCENARIOS = [
    IntakeScenario("intake_simple", "Bilan et devis cohérents : transmis à l'étape suivante.", ("R9",), "ready_for_analysis"),
    IntakeScenario("intake_scans", "Bilan et devis scannés, lisibles : transmis à l'étape suivante.", ("R9",), "ready_for_analysis", scanned=True),
    IntakeScenario("intake_devis_autre_societe", "Le devis est au nom d'une autre société.", ("R7",), "pending_human_review", quote_client="Autre Atelier (FICTIF)"),
    IntakeScenario("intake_forme_juridique", "Même nom, mais SAS sur le devis au lieu de SARL.", ("R7",), "pending_human_review",
                   organization="Atelier Kappa (FICTIF) SARL", quote_client="ATELIER KAPPA (FICTIF) S.A.S."),
    IntakeScenario("intake_devis_trop_eleve", "Devis TTC supérieur à 30 % du chiffre d'affaires.", ("R7",), "pending_human_review", revenue="150000.00"),
    IntakeScenario("intake_bilan_illisible", "Bilan et devis scannés trop flous.", ("R6",), "pending_human_review", scanned=True, blur=3.2),
    IntakeScenario("intake_liste_sensible", "Client présent sur la liste sensible (nom écrit autrement).", ("R1",), "pending_human_review",
                   organization="Import Rho (FICTIF) S.A.R.L."),
    IntakeScenario("intake_devis_manquant", "Devis absent : relance du client.", ("R4",), "awaiting_documents", omit=("quote",)),
    # Dossiers simples pour la Box 2, gelés ensuite par l'agent Conformité (liste de sanctions fictive).
    IntakeScenario("conformite_sanction", "Organisation inscrite sur la liste de sanctions : dossier gelé après l'analyse.", ("R9",), "ready_for_analysis",
                   organization="Trans Globex Holding (FICTIF) SARL", expected_compliance="compliance_hold"),
    IntakeScenario("conformite_nom_proche", "Nom proche d'une organisation sanctionnée : alerte faible, dossier gelé après l'analyse.", ("R9",),
                   "ready_for_analysis", organization="Comptoir Zefir Import (FICTIF) SARL", expected_compliance="compliance_hold"),
]


def financial_documents(organization: str, scenario: IntakeScenario, seed: str) -> dict[str, bytes]:
    revenue = Decimal(scenario.revenue)
    sheet = BalanceSheet(organization, 2025, revenue, (revenue * Decimal("0.08")).quantize(Decimal("0.01")),
                         (revenue * Decimal("0.35")).quantize(Decimal("0.01")), (revenue * Decimal("0.25")).quantize(Decimal("0.01")))
    quote = Quote(SUPPLIER, scenario.quote_client or organization, f"FICT-DEV-{int(hashlib.sha256(seed.encode()).hexdigest()[:8], 16) % 100000:05d}", "2026-11-02", Decimal(scenario.quote_excl_tax))
    documents = {"balance_sheet": balance_pdf(sheet, scanned=scenario.scanned, blur=scenario.blur, seed=f"{seed}-bilan"),
                 "quote": quote_pdf(quote, scanned=scenario.scanned, blur=scenario.blur, seed=f"{seed}-devis")}
    return {name: content for name, content in documents.items() if name not in scenario.omit}


def intake_inputs(scenario: IntakeScenario, index: int = 1, now: datetime | None = None) -> tuple[Client, Dossier, dict[str, bytes]]:
    now = now or datetime(2026, 11, 25, 9, 0, tzinfo=timezone.utc)
    organization = scenario.organization or f"Atelier Test {index} (FICTIF)"
    dossier_id = f"DOS-B2-{index:03d}"
    client = Client(client_id=f"CLI-B2-{index:03d}", legal_name=organization, registration_number=f"FICT-RC-B2{index:03d}",
                    legal_representative=f"Representant FICTIF-{index:03d}", country="MA")
    identity = Piece(piece_id=f"{dossier_id}-ID", piece_type=PieceType.IDENTITY_DOCUMENT, file_name="identity_document.verified",
                     received_at=now, ocr_status=OcrStatus.DONE,
                     extracted_fields=[ExtractedField(name=name, value=value, confidence=.99) for name, value in
                                       (("full_name", f"Representant FICTIF-{index:03d}"), ("document_number", f"FT{index:07d}"),
                                        ("birth_date", "1985-01-01"), ("expiry_date", "2031-01-01"), ("nationality", "UTO"))])
    documents = financial_documents(organization, scenario, f"{scenario.name}-{index}")
    pieces, files = [identity], {}
    for name, piece_type in (("balance_sheet", PieceType.BALANCE_SHEET), ("quote", PieceType.QUOTE)):
        if name in documents:
            piece_id = f"{dossier_id}-{name}"
            pieces.append(Piece(piece_id=piece_id, piece_type=piece_type, file_name=f"{name}.pdf", mime_type="application/pdf", received_at=now))
            files[piece_id] = documents[name]
    dossier = Dossier(dossier_id=dossier_id, client_id=client.client_id, created_at=now, updated_at=now, requested_amount=Decimal("30000.00"), pieces=pieces)
    return client, dossier, files
