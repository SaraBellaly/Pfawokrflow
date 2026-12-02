"""Extraction des champs du bilan et du devis (PDF natif ou scan, OCR local)."""

from __future__ import annotations

import io
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from PIL import Image
from pypdf import PdfReader

from box1.ocr import OcrEngine
from core.models import CONFIDENCE_THRESHOLD, ExtractedField, OcrStatus, PieceType
from core.names import normalize

#: Libellés reconnus par champ (normalisés : majuscules, sans accents ni ponctuation).
LABELS: dict[PieceType, dict[str, tuple[str, ...]]] = {
    PieceType.BALANCE_SHEET: {
        "company_name": ("RAISON SOCIALE", "SOCIETE", "DENOMINATION"),
        "fiscal_year": ("EXERCICE",),
        "revenue": ("CHIFFRE D AFFAIRES", "CHIFFRE DAFFAIRES"),
        "net_income": ("RESULTAT NET",),
        "total_equity": ("CAPITAUX PROPRES",),
        "total_debt": ("TOTAL DES DETTES", "DETTES TOTALES"),
    },
    PieceType.QUOTE: {
        "supplier_name": ("FOURNISSEUR", "EMETTEUR"),
        "client_name": ("CLIENT",),
        "quote_number": ("DEVIS N", "DEVIS NO", "NUMERO DE DEVIS", "N DEVIS"),
        "quote_date": ("DATE",),
        "total_amount_excl_tax": ("TOTAL HT", "MONTANT HT"),
        "total_amount_incl_tax": ("TOTAL TTC", "MONTANT TTC", "NET A PAYER"),
    },
}
AMOUNTS = {"revenue", "net_income", "total_equity", "total_debt", "total_amount_excl_tax", "total_amount_incl_tax"}


@dataclass(frozen=True)
class Extraction:
    ocr_status: OcrStatus
    ocr_text: str | None
    fields: list[ExtractedField]
    source: str


def parse_amount(text: str) -> str | None:
    match = re.search(r"-?\d[\d\s.  ]*(?:[,.]\d{1,2})?", text)
    if not match:
        return None
    raw = re.sub(r"[\s  ]", "", match.group(0))
    if "," in raw:
        raw = raw.replace(".", "").replace(",", ".")
    elif raw.count(".") > 1 or re.search(r"\.\d{3}$", raw):
        raw = raw.replace(".", "")
    try:
        return f"{Decimal(raw).quantize(Decimal('0.01'))}"
    except InvalidOperation:
        return None


def parse_date(text: str) -> str | None:
    if match := re.search(r"(\d{2})[/.-](\d{2})[/.-](\d{4})", text):
        day, month, year = map(int, match.groups())
    elif match := re.search(r"(\d{4})-(\d{2})-(\d{2})", text):
        year, month, day = map(int, match.groups())
    else:
        return None
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def _lines(content: bytes, engine: OcrEngine | None) -> tuple[list[tuple[str, float]], str]:
    reader = PdfReader(io.BytesIO(content))
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    if text.strip():
        return [(line, .99) for line in text.splitlines() if line.strip()], "pdf_text"
    if engine is None or not reader.pages or not reader.pages[0].images:
        return [], "none"
    image = Image.open(io.BytesIO(reader.pages[0].images[0].data)).convert("RGB")
    return [(line.text, line.confidence) for line in engine.read(image)], "ocr"


def _value_after_label(line: str, label: str) -> str | None:
    if ":" in line:
        return line.split(":", 1)[1].strip() or None
    words = label.split()
    pattern = r"\W*".join(re.escape(word) for word in words)
    match = re.match(rf"\s*{pattern}\W*(.*)", normalize_keep(line), re.IGNORECASE)
    return match.group(1).strip() or None if match else None


def normalize_keep(value: str) -> str:
    import unicodedata
    return unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()


def extract_piece(piece_type: PieceType, content: bytes, engine: OcrEngine | None) -> Extraction:
    labels = LABELS[piece_type]
    try:
        lines, source = _lines(content, engine)
    except Exception:
        return Extraction(OcrStatus.FAILED, None, [], "error")
    if not lines:
        return Extraction(OcrStatus.FAILED, None, [], source)
    found: dict[str, tuple[str | None, float]] = {}
    for text, confidence in lines:
        key = normalize(text)
        for name, options in labels.items():
            if name in found:
                continue
            label = next((option for option in options if key.startswith(option + " ") or key == option), None)
            if label is None:
                continue
            raw = _value_after_label(text, label)
            if raw is None:
                continue
            if name in AMOUNTS:
                value = parse_amount(raw)
            elif name == "quote_date":
                value = parse_date(raw)
            elif name == "fiscal_year":
                value = match.group(0) if (match := re.search(r"\b(19|20)\d{2}\b", raw)) else None
            else:
                value = raw
            found[name] = (value, round(confidence, 2) if value is not None else 0.0)
    fields = [ExtractedField(name=name, value=found.get(name, (None, 0.0))[0], confidence=found.get(name, (None, 0.0))[1]) for name in labels]
    readable = all(item.value is not None and item.confidence >= CONFIDENCE_THRESHOLD for item in fields)
    return Extraction(OcrStatus.DONE if readable else OcrStatus.UNREADABLE, "\n".join(text for text, _ in lines), fields, source)
