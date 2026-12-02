"""Génération des PDF envoyés au client et du formulaire final."""

from __future__ import annotations

import io

from pypdf import PdfReader, PdfWriter
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from box1.models import Applicant, FundProfile


def _canvas(title: str) -> tuple[io.BytesIO, canvas.Canvas]:
    output = io.BytesIO()
    pdf = canvas.Canvas(output, pagesize=A4, invariant=1)
    pdf.setTitle(title)
    return output, pdf


def _header(pdf: canvas.Canvas, title: str, subtitle: str) -> float:
    pdf.setFont("Helvetica-Bold", 15)
    pdf.drawString(45, 795, title)
    pdf.setFont("Helvetica", 9)
    pdf.drawString(45, 778, subtitle)
    pdf.drawString(45, 765, "DOCUMENT FICTIF - données de démonstration")
    return 710


def build_checklist(fund: FundProfile, application_id: str, deadline: str) -> bytes:
    output, pdf = _canvas("Pièces demandées")
    y = _header(pdf, "Pièces à transmettre", f"{fund.program_name} - dossier {application_id}")
    pdf.setFont("Helvetica", 11)
    pdf.drawString(45, y, f"Date limite de réponse : {deadline}")
    y -= 28
    for document in fund.required_documents:
        pdf.rect(47, y - 2, 9, 9)
        pdf.drawString(65, y, document.label)
        y -= 22
    pdf.save()
    return output.getvalue()


def build_form(fund: FundProfile, application_id: str, values: dict[str, str], title: str) -> bytes:
    output, pdf = _canvas(title)
    y = _header(pdf, title, f"{fund.program_name} - dossier {application_id}")
    form = pdf.acroForm
    for field in fund.form_fields:
        pdf.setFont("Helvetica", 9)
        pdf.drawString(45, y + 22, field.label)
        form.textfield(name=field.name, value=values.get(field.name, ""), x=45, y=y, width=500, height=19,
                       fontSize=10, borderWidth=1, forceBorder=True, fieldFlags="")
        y -= 50
    pdf.save()
    return output.getvalue()


def prefill_values(applicant: Applicant, legal_representative: str) -> dict[str, str]:
    return {"organization_name": applicant.organization_name, "registration_number": applicant.registration_number,
            "tax_id": applicant.tax_id, "social_security_number": applicant.social_security_number,
            "legal_representative": legal_representative}


def read_form(content: bytes) -> dict[str, str]:
    fields = PdfReader(io.BytesIO(content)).get_fields() or {}
    return {name: str(field.get("/V", "") or "").strip() for name, field in fields.items()}


def fill_form(content: bytes, values: dict[str, str]) -> bytes:
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(content)))
    for page in writer.pages:
        writer.update_page_form_field_values(page, values, auto_regenerate=False)
    writer.set_need_appearances_writer(True)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()
