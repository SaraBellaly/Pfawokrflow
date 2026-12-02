"""Lecture de vraies pièces : CNIE (recto + verso), titre de séjour ou passeport.

L'identité repose sur la MRZ (sommes de contrôle OACI), lue au verso de la CNIE ou sur
la page du passeport. Le recto sert à retrouver le portrait et à recouper le numéro et le nom.
Aucune image n'est conservée.
"""

from __future__ import annotations

from datetime import date

from PIL import Image

from box1.face import FaceEngine
from box1.models import Applicant, IdentityDocumentKind, IdentityScanResult, Issue, ReviewStatus
from box1.mrz import MrzData, clean_line, find_mrz_lines, parse_mrz
from box1.ocr import OcrEngine, OcrLine
from box1.scan import (MAX_GLARE_RATIO, MIN_BRIGHTNESS, MIN_SHARPNESS, ScanOutput, _kind, measure_quality, normalize_document,
                       normalized_name, ocr_key, read_mrz_grid)
from core.models import CONFIDENCE_THRESHOLD, ExtractedField

MAX_SIDE = 2000


def _resize(image: Image.Image) -> Image.Image:
    image = image.convert("RGB")
    scale = min(1.0, MAX_SIDE / max(image.size))
    return image.resize((round(image.width * scale), round(image.height * scale)), Image.Resampling.LANCZOS) if scale < 1 else image


def _is_mrz_like(line: OcrLine) -> bool:
    text = clean_line(line.text)
    return len(text) >= 20 and (text.count("<") >= 2 or sum(char.isdigit() for char in text) >= 10)


def read_real_mrz(image: Image.Image, engine: OcrEngine, today: date) -> tuple[MrzData | None, float, list[OcrLine]]:
    """Essaie la lecture directe des lignes, puis la lecture par grille sur la zone MRZ repérée."""
    document = normalize_document(image)
    lines = engine.read(document)
    candidates: list[tuple[MrzData, float]] = []
    direct = find_mrz_lines([line.text for line in lines])
    if direct:
        try:
            candidates.append((parse_mrz(direct, today), min(line.confidence for line in lines if _is_mrz_like(line))))
        except (ValueError, IndexError):
            pass
    zone = [line for line in lines if _is_mrz_like(line) and line.y >= document.height * .35]
    if zone:
        top, bottom = min(line.y for line in zone), max(line.y2 for line in zone)
        margin = max(8, int((bottom - top) * .15))
        crop = document.crop((0, max(0, int(top - margin)), document.width, min(document.height, int(bottom + margin))))
        grid = read_mrz_grid(crop, engine, band_top=0, ink_threshold=None)
        if grid:
            try:
                candidates.append((parse_mrz(grid[0], today), grid[1]))
            except (ValueError, IndexError):
                pass
    valid = [item for item in candidates if item[0].valid]
    best = (valid or candidates or [(None, 0.0)])[0]
    return best[0], best[1], lines


def scan_real_identity(front: Image.Image, back: Image.Image | None, applicant: Applicant, engine: OcrEngine,
                       face_engine: FaceEngine, today: date, accepted: list[IdentityDocumentKind] | None = None) -> ScanOutput:
    front, back = _resize(front), _resize(back) if back is not None else None
    issues: list[Issue] = []
    quality: dict[str, str] = {}
    for side, image in (("recto", front), ("verso", back)):
        if image is None:
            continue
        measures = measure_quality(normalize_document(image))
        quality |= {f"{side}_{key}": f"{value:.3f}" for key, value in measures.items()}
        if measures["sharpness"] < MIN_SHARPNESS:
            issues.append(Issue(code="QUALITY_BLUR", message=f"Photo du {side} trop floue."))
        if measures["brightness"] < MIN_BRIGHTNESS:
            issues.append(Issue(code="QUALITY_DARK", message=f"Photo du {side} trop sombre."))
        if measures["glare_ratio"] > MAX_GLARE_RATIO:
            issues.append(Issue(code="QUALITY_GLARE", message=f"Reflets trop importants sur le {side}."))
    mrz, confidence, mrz_lines = read_real_mrz(back if back is not None else front, engine, today)
    if mrz is None and back is not None:
        mrz, confidence, mrz_lines = read_real_mrz(front, engine, today)
    front_lines = mrz_lines if back is None else engine.read(normalize_document(front))
    front_text = ocr_key(" ".join(line.text for line in front_lines))
    checks: dict[str, bool] = {"mrz_found": mrz is not None}
    fields: list[ExtractedField] = []
    kind = _kind(mrz) if mrz else None
    if mrz is None:
        issues.append(Issue(code="MRZ_NOT_READABLE", message="Zone MRZ introuvable ou illisible (verso de la CNIE, page du passeport)."))
    else:
        checks.update({f"mrz_{name}": value for name, value in mrz.checks.items()})
        if not mrz.valid:
            issues.append(Issue(code="MRZ_CHECKSUM_FAILED", message="Une somme de contrôle MRZ est invalide."))
        if kind is None or (accepted is not None and kind not in accepted):
            issues.append(Issue(code="DOCUMENT_TYPE_NOT_ACCEPTED", message="Ce type de pièce n'est pas accepté par le fonds."))
        checks["not_expired"] = mrz.expiry_date >= today
        if not checks["not_expired"]:
            issues.append(Issue(code="DOCUMENT_EXPIRED", message="La pièce d'identité est expirée."))
        checks["front_number_matches_mrz"] = ocr_key(mrz.document_number) in front_text
        checks["front_name_matches_mrz"] = all(ocr_key(part) in front_text for part in mrz.surname.split())
        if not checks["front_number_matches_mrz"] and not checks["front_name_matches_mrz"]:
            issues.append(Issue(code="FRONT_MRZ_MISMATCH", message="Le recto ne reprend ni le numéro ni le nom de la MRZ."))
        checks["name_matches_applicant"] = (normalized_name(mrz.surname) == normalized_name(applicant.surname)
                                            and normalized_name(mrz.given_names) == normalized_name(applicant.given_names))
        checks["birth_date_matches_applicant"] = mrz.birth_date == applicant.birth_date
        if not checks["name_matches_applicant"] or not checks["birth_date_matches_applicant"]:
            issues.append(Issue(code="APPLICANT_MISMATCH", message="La pièce ne correspond pas à l'identité déclarée."))
        score = .99 if mrz.valid else min(confidence, .79)
        fields = [ExtractedField(name="full_name", value=f"{mrz.given_names} {mrz.surname}", confidence=score),
                  ExtractedField(name="document_number", value=mrz.document_number, confidence=score),
                  ExtractedField(name="birth_date", value=mrz.birth_date.isoformat(), confidence=score),
                  ExtractedField(name="expiry_date", value=mrz.expiry_date.isoformat(), confidence=score),
                  ExtractedField(name="nationality", value=mrz.nationality, confidence=score)]
        if score < CONFIDENCE_THRESHOLD:
            issues.append(Issue(code="LOW_CONFIDENCE", message="Lecture MRZ incertaine."))
    result = IdentityScanResult(status=ReviewStatus.MANUAL_REVIEW if issues else ReviewStatus.PASSED, kind=kind, fields=fields,
                                checks=checks, quality=quality, issues=issues)
    return ScanOutput(result, front, front)
