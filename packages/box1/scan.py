"""Lecture et contrôle d'une pièce d'identité à partir d'une image."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date

import numpy as np
from PIL import Image, ImageDraw, ImageOps

from box1.models import Applicant, IdentityDocumentKind, IdentityScanResult, Issue, ReviewStatus
from box1.mrz import MrzData, clean_line, parse_mrz
from box1.ocr import OcrEngine, OcrLine
from box1.synthetic import photo_zone
from core.models import CONFIDENCE_THRESHOLD, ExtractedField

MIN_SHARPNESS = 45.0
MIN_BRIGHTNESS = 70.0
MAX_GLARE_RATIO = 0.18
_VISUAL_LABELS = {"surname": "NOM", "given_names": "PRENOM", "document_number": "NUMERO",
                  "birth_date": "NAISSANCE", "expiry_date": "EXPIRATION", "nationality": "NATIONALITE"}


@dataclass(frozen=True)
class ScanOutput:
    result: IdentityScanResult
    document: Image.Image
    portrait: Image.Image | None


def normalize_document(image: Image.Image) -> Image.Image:
    """Détecte le document clair sur son fond et le redresse."""
    import cv2

    rgb = np.asarray(image.convert("RGB"))
    corners = np.concatenate((rgb[:10, :10], rgb[:10, -10:], rgb[-10:, :10], rgb[-10:, -10:])).reshape(-1, 3)
    distance = np.abs(cv2.GaussianBlur(rgb, (5, 5), 0).astype(np.int16) - np.median(corners, axis=0)).sum(axis=2)
    mask = (distance > 45).astype(np.uint8) * 255
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((25, 25), np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return image.convert("RGB")
    contour = max(contours, key=cv2.contourArea)
    if cv2.contourArea(contour) < rgb.shape[0] * rgb.shape[1] * .35:
        return image.convert("RGB")
    corners = _order_corners(cv2.boxPoints(cv2.minAreaRect(contour)))
    width = int(max(np.linalg.norm(corners[1] - corners[0]), np.linalg.norm(corners[2] - corners[3])))
    height = int(max(np.linalg.norm(corners[3] - corners[0]), np.linalg.norm(corners[2] - corners[1])))
    target = np.array([[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]], dtype=np.float32)
    matrix = cv2.getPerspectiveTransform(corners.astype(np.float32), target)
    warped = Image.fromarray(cv2.warpPerspective(rgb, matrix, (width, height)))
    inset = max(3, round(width * .004))
    return warped.crop((inset, inset, width - inset, height - inset))


def _order_corners(points: np.ndarray) -> np.ndarray:
    total, difference = points.sum(axis=1), np.diff(points, axis=1).ravel()
    return np.array([points[total.argmin()], points[difference.argmin()], points[total.argmax()], points[difference.argmax()]])


def measure_quality(image: Image.Image) -> dict[str, float]:
    gray = np.asarray(ImageOps.grayscale(image.resize((1000, int(1000 * image.height / image.width)))), dtype=np.float32)
    laplacian = gray[:-2, 1:-1] + gray[2:, 1:-1] + gray[1:-1, :-2] + gray[1:-1, 2:] - 4 * gray[1:-1, 1:-1]
    return {"sharpness": float(laplacian.var()), "brightness": float(gray.mean()), "glare_ratio": float((gray > 250).mean())}


def otsu_threshold(gray: np.ndarray) -> float:
    histogram = np.bincount(gray.ravel(), minlength=256).astype(np.float64)
    weights = np.cumsum(histogram)
    means = np.cumsum(histogram * np.arange(256))
    total, mean_total = weights[-1], means[-1]
    between = (mean_total * weights - means * total) ** 2 / np.maximum(weights * (total - weights), 1)
    return float(np.argmax(between))


def read_mrz_grid(document: Image.Image, engine: OcrEngine, band_top: float = .69,
                  ink_threshold: float | None = 115) -> tuple[list[str], float] | None:
    """Repère les chevrons par géométrie, puis confie à l'OCR les seuls caractères utiles."""
    gray = np.asarray(ImageOps.grayscale(document), dtype=np.uint8)
    top = int(gray.shape[0] * band_top)
    threshold = otsu_threshold(gray[top:]) if ink_threshold is None else ink_threshold
    band = gray[top:] < threshold
    rows = _ink_runs(band.sum(axis=1) > band.shape[1] * .08, minimum=max(8, band.shape[0] // 28))
    rows = [row for row in rows if np.ptp(np.flatnonzero(band[row[0]:row[1]].any(axis=0))) > band.shape[1] * .75]
    if len(rows) not in (2, 3):
        return None
    size = 44 if len(rows) == 2 else 30
    lines, scores = [], []
    columns = np.flatnonzero(np.any([band[start:end].any(axis=0) for start, end in rows], axis=0))
    left, right = int(columns[0]), int(columns[-1]) + 1
    pitch = (right - left) / (size - .12)
    for start, end in rows:
        line = band[start:end]
        keep, crops, known = [], [], {}
        rgb_row = gray[top + max(0, start - 5):top + end + 5]
        for index in range(size):
            x0, x1 = int(left + (index - .1) * pitch), int(left + (index + .9) * pitch)
            cell = line[:, max(0, x0 + 1):min(line.shape[1], x1 - 1)]
            if index == 0 and _is_vertical_bar(cell):
                known[index] = "I"  # Un « I » isolé en tête de ligne est mal lu par l'OCR de texte.
            elif cell.any() and not _is_chevron(cell):
                keep.append(index)
                crops.append(rgb_row[:, max(0, x0):min(line.shape[1], x1)])
        if not crops:
            return None
        crop = Image.fromarray(np.hstack([item[:, :int(round(pitch))] for item in crops]))
        read = engine.read_line(ImageOps.expand(crop, 10, fill=240).convert("RGB"))
        text = clean_line(read.text) if read else ""
        if read is None or len(text) != len(keep):
            return None
        output = ["<"] * size
        for index, char in known.items():
            output[index] = char
        for index, char in zip(keep, text):
            output[index] = char
        lines.append("".join(output))
        scores.append(read.confidence)
    return lines, float(min(scores)) if scores else 0.0


def _ink_runs(mask: np.ndarray, minimum: int) -> list[tuple[int, int]]:
    edges = np.diff(np.concatenate(([0], mask.astype(np.int8), [0])))
    return [(int(a), int(b)) for a, b in zip(np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)) if b - a >= minimum]


def _is_vertical_bar(cell: np.ndarray) -> bool:
    if not cell.any():
        return False
    ys, xs = np.flatnonzero(cell.any(axis=1)), np.flatnonzero(cell.any(axis=0))
    return bool((xs[-1] - xs[0] + 1) / (ys[-1] - ys[0] + 1) < .42)


def _is_chevron(cell: np.ndarray) -> bool:
    if cell.size == 0 or not cell.any():
        return False
    ys, xs = np.flatnonzero(cell.any(axis=1)), np.flatnonzero(cell.any(axis=0))
    glyph = cell[ys[0]:ys[-1] + 1, xs[0]:xs[-1] + 1]
    height, width = glyph.shape
    if height < 5 or width < 5 or not .55 <= width / height <= 1.35:
        return False
    third_h, third_w = max(1, height // 3), max(1, width // 3)
    if glyph[:third_h, :third_w].mean() > .12 or glyph[-third_h:, :third_w].mean() > .12:
        return False
    if glyph[third_h:height - third_h, -third_w:].mean() > .12:
        return False
    template = Image.new("1", (width, height))
    stroke = max(2, round(height * .2))
    ImageDraw.Draw(template).line((width - 1, 0, 0, height / 2, width - 1, height - 1), fill=1, width=stroke)
    shape = np.asarray(template, dtype=bool)
    return bool((glyph & shape).sum() / max(1, (glyph | shape).sum()) >= .42)


def _visual_values(lines: list[OcrLine]) -> dict[str, tuple[str, float]]:
    values: dict[str, tuple[str, float]] = {}
    for line in lines:
        text = line.text.strip()
        for key, label in _VISUAL_LABELS.items():
            pattern = label.replace("O", "[O0]").replace("I", "[I1]")
            match = re.fullmatch(rf"{pattern}\s*[:：;.]?\s*(.+)", text, re.IGNORECASE)
            if match and key not in values:
                values[key] = (match.group(1).strip(), line.confidence)
    return values


def normalized_name(value: str) -> str:
    text = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().upper()
    return re.sub(r"[^A-Z0-9]", "", text)


def ocr_key(value: str) -> str:
    """Forme de comparaison tolérante aux confusions classiques de l'OCR."""
    return normalized_name(value).translate(str.maketrans("01258", "OIZSB"))


def _kind(mrz: MrzData) -> IdentityDocumentKind | None:
    if mrz.format == "TD3" and mrz.document_code.startswith("P"):
        return IdentityDocumentKind.PASSPORT
    if mrz.format == "TD1" and mrz.document_code.startswith("A"):
        return IdentityDocumentKind.RESIDENCE_PERMIT
    if mrz.format == "TD1" and mrz.document_code.startswith("I"):
        return IdentityDocumentKind.NATIONAL_ID
    return None


def _issue(code: str, message: str) -> Issue:
    return Issue(code=code, message=message)


def scan_identity_document(image: Image.Image, applicant: Applicant, engine: OcrEngine, today: date,
                           accepted: list[IdentityDocumentKind] | None = None) -> ScanOutput:
    document = normalize_document(image)
    quality = measure_quality(document)
    issues: list[Issue] = []
    if quality["sharpness"] < MIN_SHARPNESS:
        issues.append(_issue("QUALITY_BLUR", "Image trop floue : nouvelle capture requise."))
    if quality["brightness"] < MIN_BRIGHTNESS:
        issues.append(_issue("QUALITY_DARK", "Image trop sombre : nouvelle capture requise."))
    if quality["glare_ratio"] > MAX_GLARE_RATIO:
        issues.append(_issue("QUALITY_GLARE", "Reflets trop importants : nouvelle capture requise."))
    visual = _visual_values(engine.read(document))
    if len(visual) < len(_VISUAL_LABELS):
        panel = document.crop((int(document.width * .24), int(document.height * .12), document.width, int(document.height * .69)))
        panel = panel.resize((int(panel.width * 1.5), int(panel.height * 1.5)), Image.Resampling.BICUBIC)
        visual = _visual_values(engine.read(panel)) | visual
    grid = read_mrz_grid(document, engine)
    mrz, mrz_confidence = None, 0.0
    if grid:
        try:
            mrz = parse_mrz(grid[0], today)
            mrz_confidence = grid[1]
        except ValueError:
            mrz = None
    checks: dict[str, bool] = {"mrz_found": mrz is not None}
    fields: list[ExtractedField] = []
    kind = _kind(mrz) if mrz else None
    if mrz is None:
        issues.append(_issue("MRZ_NOT_READABLE", "La zone MRZ est absente ou illisible."))
    else:
        checks.update({f"mrz_{name}": value for name, value in mrz.checks.items()})
        if not mrz.valid:
            issues.append(_issue("MRZ_CHECKSUM_FAILED", "Une somme de contrôle MRZ est invalide."))
        if kind is None or (accepted is not None and kind not in accepted):
            issues.append(_issue("DOCUMENT_TYPE_NOT_ACCEPTED", "Ce type de pièce n'est pas accepté par le fonds."))
        checks["not_expired"] = mrz.expiry_date >= today
        if not checks["not_expired"]:
            issues.append(_issue("DOCUMENT_EXPIRED", "La pièce d'identité est expirée."))
        pairs = {"surname": mrz.surname, "given_names": mrz.given_names, "document_number": mrz.document_number,
                 "birth_date": mrz.birth_date.isoformat(), "expiry_date": mrz.expiry_date.isoformat(), "nationality": mrz.nationality}
        same = all(key in visual and ocr_key(visual[key][0]) == ocr_key(value) for key, value in pairs.items())
        checks["visual_matches_mrz"] = same
        if not same:
            issues.append(_issue("VISUAL_MRZ_MISMATCH", "La zone visuelle ne correspond pas à la MRZ."))
        checks["name_matches_applicant"] = (normalized_name(mrz.surname) == normalized_name(applicant.surname)
                                            and normalized_name(mrz.given_names) == normalized_name(applicant.given_names))
        checks["birth_date_matches_applicant"] = mrz.birth_date == applicant.birth_date
        if not checks["name_matches_applicant"] or not checks["birth_date_matches_applicant"]:
            issues.append(_issue("APPLICANT_MISMATCH", "La pièce ne correspond pas à l'identité déclarée."))
        trusted = mrz.valid and same
        confidence = lambda key: .99 if trusted else min(mrz_confidence, visual.get(key, ("", 0.0))[1])
        fields = [ExtractedField(name="full_name", value=f"{mrz.given_names} {mrz.surname}", confidence=min(confidence("surname"), confidence("given_names"))),
                  ExtractedField(name="document_number", value=mrz.document_number, confidence=confidence("document_number")),
                  ExtractedField(name="birth_date", value=mrz.birth_date.isoformat(), confidence=confidence("birth_date")),
                  ExtractedField(name="expiry_date", value=mrz.expiry_date.isoformat(), confidence=confidence("expiry_date")),
                  ExtractedField(name="nationality", value=mrz.nationality, confidence=confidence("nationality"))]
        if any(field.confidence < CONFIDENCE_THRESHOLD for field in fields):
            issues.append(_issue("LOW_CONFIDENCE", "Au moins un champ est sous le seuil de confiance."))
    box = photo_zone(document.size)
    inset_x, inset_y = int((box[2] - box[0]) * .025), int((box[3] - box[1]) * .025)
    portrait = document.crop((box[0] + inset_x, box[1] + inset_y, box[2] - inset_x, box[3] - inset_y)) if mrz is not None else None
    status = ReviewStatus.MANUAL_REVIEW if issues else ReviewStatus.PASSED
    result = IdentityScanResult(status=status, kind=kind, fields=fields, checks=checks,
                                quality={key: f"{value:.3f}" for key, value in quality.items()}, issues=issues)
    return ScanOutput(result, document, portrait)
