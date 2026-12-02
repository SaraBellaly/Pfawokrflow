"""Génère la startup fictive de fixtures/startups/ (voir tools/README.md).

Usage :
    python tools/gen_startup.py            # (ré)écrit les fichiers
    python tools/gen_startup.py --check    # compare octet par octet sans écrire ; code retour 1 si écart
    python tools/gen_startup.py --out DIR  # écrit dans un autre répertoire que fixtures/startups/
"""

from __future__ import annotations

import argparse
import io
import json
import sys, json
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages"))

from pypdf import PdfReader, PdfWriter  # noqa: E402
from reportlab.lib.pagesizes import A4  # noqa: E402
from reportlab.pdfgen import canvas  # noqa: E402

from box1 import synthetic as syn  # noqa: E402
from box1.documents import build_form, fill_form, prefill_values  # noqa: E402
from box1.funds import load_fund  # noqa: E402
from box1.models import Applicant  # noqa: E402
from box2.synthetic_docs import BalanceSheet, Quote, balance_pdf, money_fr, quote_pdf  # noqa: E402

DEFAULT_OUT = ROOT / "fixtures" / "startups"
REFERENCE_DATE = date(2026, 12, 2)
NAME = "FICT-ENT-001"
APPLICATION_ID = "DOS-FICT-ENT-001"
ORGANIZATION = "Société FICTIVE Alpha SARL"
SUPPLIER = "Prestataire Beta Logiciels (FICTIF) SARL"
PERSON = syn.SyntheticPerson("fict-ent-001", "EXEMPLE", "NADIA", date(1988, 4, 12), "F", "FX1234567", date(2031, 6, 30))
APPLICANT = {
    "applicant_id": NAME, "surname": "EXEMPLE", "given_names": "NADIA", "birth_date": "1988-04-12",
    "email": "nadia.exemple@example.test", "organization_name": ORGANIZATION, "registration_number": "FICT-RC-ENT-001",
    "tax_id": "FICT-IF-ENT-001", "social_security_number": "FICT-CNSS-ENT-001", "country": "MA",
}
FORM = {
    "activity_start_date": "2019-03-15", "employees_count": "12", "project_title": "Plateforme de facturation interne",
    "project_description": "Logiciel de gestion pour PME : plateforme de facturation interne (projet fictif)",
    "project_total_cost": "32000.00", "requested_amount": "18500.00", "own_contribution": "13500.00",
}
BUDGET = [("Prestataire logiciel (devis TTC)", "14800.00"), ("Integration et parametrage", "7200.00"),
          ("Materiel et hebergement", "5500.00"), ("Formation", "4500.00")]
BALANCE = {"fiscal_year": 2025, "revenue": "480000.00", "net_income": "38400.00", "total_equity": "168000.00", "total_debt": "120000.00"}
QUOTE_EXCL_TAX = {False: "12333.33", True: "133333.33"}  # clé : variante sensible
DOCUMENTS = ("application_form", "tax_certificate", "social_certificate", "project_budget", "balance_sheet", "quote")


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
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(content)))
    for page in writer.pages:
        page.merge_page(PdfReader(io.BytesIO(buffer.getvalue())).pages[0])
        page.compress_content_streams()
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def make_quote(sensitive: bool) -> Quote:
    return Quote(SUPPLIER, ORGANIZATION, "FICT-DEV-ENT-001" + ("-S" if sensitive else ""), "2026-11-16", Decimal(QUOTE_EXCL_TAX[sensitive]))


def certificate(kind: str, identifier: str) -> bytes:
    return syn.text_pdf(syn.certificate_lines(PERSON, kind, REFERENCE_DATE, issued_days_ago=10, valid_days=90,
                                              organization=ORGANIZATION, identifier=identifier))


def budget_lines() -> list[str]:
    amounts = BUDGET + [("Cout total", FORM["project_total_cost"]), ("Subvention demandee", FORM["requested_amount"]),
                        ("Apport propre", FORM["own_contribution"])]
    return ["BUDGET PREVISIONNEL FICTIF", f"Raison sociale : {ORGANIZATION}", f"Projet : {FORM['project_title']}"] + [
        f"{label} : {money_fr(Decimal(value))} EUR" for label, value in amounts]


def build_documents() -> dict[str, bytes]:
    applicant = Applicant.model_validate_json(json.dumps(APPLICANT))
    template = build_form(load_fund(), APPLICATION_ID, prefill_values(applicant, "NADIA EXEMPLE"), "Formulaire de réponse")
    amounts = [Decimal(BALANCE[name]) for name in ("revenue", "net_income", "total_equity", "total_debt")]
    pdfs = {"application_form": fill_form(template, FORM),
            "tax_certificate": certificate("tax", applicant.tax_id),
            "social_certificate": certificate("social", applicant.social_security_number),
            "project_budget": syn.text_pdf(budget_lines()),
            "balance_sheet": balance_pdf(BalanceSheet(ORGANIZATION, BALANCE["fiscal_year"], *amounts)),
            "quote": quote_pdf(make_quote(False)),
            "quote-sensible": quote_pdf(make_quote(True))}
    files = {f"{NAME}/{name}.pdf": watermark(content) for name, content in pdfs.items()}
    files[f"{NAME}/identity_document.png"] = syn.to_png(syn.capture_document(syn.render_identity_document(PERSON), NAME))
    return files


def describe(sensitive: bool) -> dict:
    quote = make_quote(sensitive)
    data = {
        "_fictitious": True,
        "_notice": "Données entièrement fictives créées pour les tests : personne, entreprise, numéros et documents sont inventés.",
        "fixture_id": NAME + ("-sensible" if sensitive else ""),
        "scenario": "quote_revenue_inconsistency" if sensitive else "complete_simple",
        "description": ("Variante : devis de 160 000 EUR, supérieur à 30 % du chiffre d'affaires." if sensitive
                        else "Dossier complet et cohérent, de la Box 1 à la Box 2."),
    }
    if sensitive:
        data["intentional_inconsistency"] = {
            "rule": "R7", "quote_incl_tax": "160000.00", "threshold": "144000.00",
            "note": "Incohérence VOLONTAIRE pour tester R7 : le devis de 160 000 EUR dépasse 30 % du chiffre d'affaires "
                    "(480 000 EUR). Il dépasse aussi le coût du projet (32 000 EUR), ce qu'aucune règle ne contrôle.",
        }
    certificates = {name: {"issued": "2026-11-22", "valid_until": "2027-02-20",
                           "verification_code": syn.certificate_code(PERSON, kind), "registry_status": "valid"}
                    for name, kind in (("tax_certificate", "tax"), ("social_certificate", "social"))}
    pieces = {"identity_document": f"{NAME}/identity_document.png"}
    pieces |= {name: f"{NAME}/{'quote-sensible' if sensitive and name == 'quote' else name}.pdf" for name in DOCUMENTS}
    return data | {
        "reference_date": REFERENCE_DATE.isoformat(),
        "reference_note": "Fixer l'horloge à cette date pour rejouer le dossier : les attestations expirent le 2027-02-20.",
        "application_id": APPLICATION_ID, "fund_id": "FUND-FICT-SUBV-001",
        "startup": {"entity_id": NAME, "legal_name": ORGANIZATION, "legal_representative": "Nadia Exemple",
                    "city": "Casablanca", "country": "MA", "sector": "Logiciel de gestion pour PME"},
        "applicant": APPLICANT,
        "identity": {"kind": "national_id", "issuing_state": "UTO", "document_number": PERSON.document_number, "sex": PERSON.sex,
                     "expiry_date": PERSON.expiry_date.isoformat(), "synthetic_face_key": PERSON.key},
        "project": {"title": FORM["project_title"], "total_cost": FORM["project_total_cost"],
                    "requested_amount": FORM["requested_amount"], "own_contribution": FORM["own_contribution"],
                    "funding_rate_percent": "57.81"},
        "budget": [{"label": label, "amount": amount} for label, amount in BUDGET],
        "balance_sheet": BALANCE,
        "quote": {"number": quote.number, "date": quote.date, "supplier": quote.supplier, "client": quote.client,
                  "total_excl_tax": f"{quote.excl_tax}", "vat": f"{quote.incl_tax - quote.excl_tax}",
                  "total_incl_tax": f"{quote.incl_tax}"},
        "certificates": certificates,
        "pieces": pieces,
        "expected": {"box1_status": "ready_for_intake", "routing": "sensitive" if sensitive else "simple",
                     "decision_type": "escalate" if sensitive else "auto_forward",
                     "status": "pending_human_review" if sensitive else "ready_for_analysis",
                     "triggered_rules": ["R7" if sensitive else "R9"]},
    }


def build_all() -> dict[str, bytes]:
    files = build_documents()
    for sensitive in (False, True):
        data = describe(sensitive)
        files[f"{data['fixture_id']}.json"] = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    return files


def main() -> int:
    parser = argparse.ArgumentParser(description="Génère la startup fictive.")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="répertoire de sortie")
    parser.add_argument("--check", action="store_true", help="compare sans écrire (code 1 si écart)")
    args = parser.parse_args()
    files = build_all()
    if args.check:
        diffs = [name for name, content in files.items()
                 if not (args.out / name).is_file() or (args.out / name).read_bytes() != content]
        for name in diffs:
            print(f"ÉCART   {name}")
        print(f"{len(files)} fichiers attendus, {len(diffs)} écart(s)")
        return 1 if diffs else 0
    for name, content in files.items():
        (args.out / name).parent.mkdir(parents=True, exist_ok=True)
        (args.out / name).write_bytes(content)
    print(f"{len(files)} fichiers écrits dans {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
