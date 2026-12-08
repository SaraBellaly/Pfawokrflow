"""Startup fictive FOC : un dossier de subvention complet et prérempli, de la Box 1 à l'analyse.

Toutes les informations sont inventées (personne, entreprise, numéros, montants). Les pièces
portent l'État fictif UTO et les documents la mention « DOCUMENT FICTIF » ou « SPECIMEN ».
"""

from __future__ import annotations

import io
import json
from datetime import date, timedelta
from decimal import Decimal

from pypdf import PdfReader, PdfWriter
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from box1 import synthetic as syn
from box1.documents import build_form, fill_form, prefill_values
from box1.funds import load_fund
from box1.models import Applicant
from box2.synthetic_docs import BalanceSheet, Quote, balance_pdf, money_fr, quote_pdf

NAME = "FOC"
ORGANIZATION = "FOC (FICTIF) SARL"
SUPPLIER = "Nova Data Services (FICTIF) SAS"
PERSON = syn.SyntheticPerson("foc-fondatrice", "FICTIF-FOC", "SALMA", date(1994, 6, 21), "F", "FC2468135", date(2033, 3, 14))
APPLICANT = {
    "applicant_id": "FOC-001", "surname": "FICTIF-FOC", "given_names": "SALMA", "birth_date": "1994-06-21",
    "email": "salma@foc.example.test", "organization_name": ORGANIZATION, "registration_number": "FICT-RC-FOC-2023",
    "tax_id": "FICT-IF-FOC-001", "social_security_number": "FICT-CNSS-FOC-001", "country": "MA",
}
STARTUP = {
    "entity_id": NAME, "legal_name": ORGANIZATION, "legal_representative": "Salma Fictif-Foc", "city": "Casablanca", "country": "MA",
    "founded": "2023-02-01", "sector": "Logiciel d'optimisation des tournées de livraison pour le e-commerce",
    "pitch": "FOC (Flux Optimisés de Commandes, nom fictif) aide les commerçants en ligne à planifier leurs livraisons urbaines.",
}
FORM = {
    "activity_start_date": "2023-02-01", "employees_count": "8", "project_title": "Module d'optimisation des tournées par IA",
    "project_description": "Prévision de la demande et calcul automatique des tournées (projet fictif)",
    "project_total_cost": "75000.00", "requested_amount": "42000.00", "own_contribution": "33000.00",
    "beneficial_owners": "Salma Fictif-Foc, 1994-06-21, 70 %; Yanis Fictif-Foc, 1991-09-02, 30 %",
}
QUOTE_EXCL_TAX = Decimal("40000.00")  # TTC : 48 000,00
BUDGET = [("Developpement du module (devis TTC)", "48000.00"), ("Recrutement data scientist (6 mois)", "15000.00"),
          ("Serveurs et hebergement", "7000.00"), ("Formation des equipes", "5000.00")]
BALANCE = {"fiscal_year": 2025, "revenue": "420000.00", "net_income": "29400.00", "total_equity": "140000.00", "total_debt": "98000.00"}
EXPECTED = {
    "box1_status": "ready_for_intake", "routing": "simple", "triggered_rules": ["R9"], "intake_status": "ready_for_analysis",
    "compliance": {"status": "compliance_cleared", "alerts": [], "conditions": ["EXPENSE_PROOF_REQUIRED"]},
    "analysis": {"grid_version": "grille-subvention-v1", "score": 86, "max_score": 100, "recommendation": "favorable",
                 "criteria": {"net_margin": 15, "debt_to_equity": 15, "project_weight": 15, "own_contribution": 15,
                              "company_age": 10, "employees": 6, "quote_within_cost": 10}},
}


def watermark(content: bytes) -> bytes:
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4, invariant=1)
    pdf.saveState()
    pdf.translate(300, 420)
    pdf.rotate(40)
    pdf.setFillColorRGB(.75, .3, .3, alpha=.2)
    pdf.setFont("Helvetica-Bold", 52)
    pdf.drawCentredString(0, 0, "SPECIMEN FICTIF")
    pdf.restoreState()
    pdf.save()
    stamp = PdfReader(io.BytesIO(buffer.getvalue())).pages[0]
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(content)))
    for page in writer.pages:
        page.merge_page(stamp)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def applicant() -> Applicant:
    return Applicant.model_validate_json(json.dumps(APPLICANT))


def quote() -> Quote:
    return Quote(SUPPLIER, ORGANIZATION, "FICT-DEV-FOC-2026-014", "2026-11-20", QUOTE_EXCL_TAX)


def balance_sheet() -> BalanceSheet:
    return BalanceSheet(ORGANIZATION, BALANCE["fiscal_year"], *(Decimal(BALANCE[key]) for key in ("revenue", "net_income", "total_equity", "total_debt")))


def certificate_codes() -> dict[str, str]:
    return {syn.certificate_code(PERSON, "tax"): "valid", syn.certificate_code(PERSON, "social"): "valid"}


def budget_lines() -> list[str]:
    rows = BUDGET + [("Cout total", FORM["project_total_cost"]), ("Subvention demandee", FORM["requested_amount"]), ("Apport propre", FORM["own_contribution"])]
    return ["BUDGET PREVISIONNEL - DOCUMENT FICTIF", f"Raison sociale : {ORGANIZATION}", f"Projet : {FORM['project_title']}"] + [
        f"{label} : {money_fr(Decimal(value))} EUR" for label, value in rows]


def response_documents(issued: date) -> dict[str, bytes]:
    """Les 6 PDF que le client renvoie à l'étape 4, attestations délivrées à la date `issued`."""
    person = applicant()
    template = build_form(load_fund(), "DOS-FOC", prefill_values(person, "SALMA FICTIF-FOC"), "Formulaire de réponse")
    certificate = lambda kind, identifier: syn.text_pdf(syn.certificate_lines(PERSON, kind, issued, issued_days_ago=0, valid_days=90,
                                                                             organization=ORGANIZATION, identifier=identifier))
    documents = {"application_form": fill_form(template, FORM), "tax_certificate": certificate("tax", person.tax_id),
                 "social_certificate": certificate("social", person.social_security_number), "project_budget": syn.text_pdf(budget_lines()),
                 "balance_sheet": balance_pdf(balance_sheet()), "quote": quote_pdf(quote())}
    return {name: watermark(content) for name, content in documents.items()}


def box1_files(issued: date) -> dict[str, bytes]:
    """Tous les fichiers à déposer dans la démo, de l'étape 1 à l'étape 4 (chemins relatifs)."""
    def jpeg(image) -> bytes:
        buffer = io.BytesIO()
        image.convert("RGB").save(buffer, "JPEG", quality=93)
        return buffer.getvalue()

    files = {"demandeur.json": (json.dumps(APPLICANT, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
             "1_piece_identite.jpg": jpeg(syn.capture_document(syn.render_identity_document(PERSON), NAME)),
             "2_selfie.jpg": jpeg(syn.selfie(PERSON.key))}
    for index, frame in enumerate(syn.blink_sequence(PERSON.key), 1):
        files[f"3_vivacite/image_{index}.jpg"] = jpeg(frame)
    for name, content in response_documents(issued).items():
        files[f"4_reponse_client/{name}.pdf"] = content
    return files


def profile(reference: date) -> dict:
    q = quote()
    return {
        "_fictitious": True,
        "_notice": "Startup entièrement fictive : personne, entreprise, numéros, montants et documents sont inventés.",
        "fixture_id": NAME, "scenario": "complete_simple",
        "description": "Startup de référence du projet : dossier complet et cohérent, de la Box 1 à l'analyse.",
        "reference_date": reference.isoformat(),
        "reference_note": "Attestations délivrées à cette date, valables 90 jours : fixer l'horloge à cette date pour rejouer le dossier.",
        "fund_id": load_fund().fund_id, "startup": STARTUP, "applicant": APPLICANT,
        "identity": {"kind": "national_id", "issuing_state": "UTO", "document_number": PERSON.document_number, "sex": PERSON.sex,
                     "expiry_date": PERSON.expiry_date.isoformat(), "synthetic_face_key": PERSON.key},
        "project": FORM, "budget": [{"label": label, "amount": amount} for label, amount in BUDGET], "balance_sheet": BALANCE,
        "quote": {"number": q.number, "date": q.date, "supplier": q.supplier, "client": q.client, "total_excl_tax": f"{q.excl_tax}",
                  "total_incl_tax": f"{q.incl_tax}"},
        "certificates": {"issued": reference.isoformat(), "valid_until": (reference + timedelta(days=90)).isoformat(), "codes": certificate_codes()},
        "files": sorted(box1_files(reference)),
        "expected": EXPECTED,
    }
