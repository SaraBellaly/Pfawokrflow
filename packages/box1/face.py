"""Vérification faciale 1:1 et contrôle de vivacité, exécutés localement.

`HogFaceEngine` est une référence de démonstration, calibrée sur les visages
synthétiques de `box1.synthetic`. Il ne doit pas être utilisé sur de vrais visages :
un moteur validé se branche via le protocole `FaceEngine`.
"""

from __future__ import annotations

from typing import Protocol

import numpy as np
from PIL import Image, ImageFilter, ImageOps

from box1.models import FaceVerificationResult, Issue, ReviewStatus


LIVENESS_THRESHOLD = .4


class FaceEngine(Protocol):
    name: str
    match_threshold: float
    review_threshold: float
    liveness_threshold: float

    def embedding(self, image: Image.Image) -> np.ndarray | None: ...

    def liveness(self, frames: list[Image.Image]) -> float | None: ...


def locate_face(image: Image.Image) -> Image.Image | None:
    rgb = np.asarray(image.convert("RGB"), dtype=np.float32)
    h, w, _ = rgb.shape
    corners = np.concatenate((rgb[:12, :12].reshape(-1, 3), rgb[:12, -12:].reshape(-1, 3)))
    distance = np.abs(rgb - np.median(corners, axis=0)).sum(axis=2)
    mask = distance > 55
    rows, columns = mask.mean(axis=1) > .08, mask.mean(axis=0) > .08
    if not rows.any() or not columns.any():
        return None
    y, x = np.flatnonzero(rows), np.flatnonzero(columns)
    if (x[-1] - x[0]) < w * .25 or (y[-1] - y[0]) < h * .25:
        return None
    return image.crop((int(x[0]), int(y[0]), int(x[-1]) + 1, int(y[-1]) + 1))


class HogFaceEngine:
    name = "hog-synthetic-demo-v3"
    match_threshold = .875
    review_threshold = .70
    liveness_threshold = LIVENESS_THRESHOLD

    def liveness(self, frames: list[Image.Image]) -> float | None:
        return liveness_score(frames)

    def __init__(self) -> None:
        from box1.synthetic import render_face

        samples = [self._features(render_face(f"calibration-{index}", variant="calibration")) for index in range(40)]
        self._mean = np.mean([sample for sample in samples if sample is not None], axis=0)

    def _features(self, image: Image.Image) -> np.ndarray | None:
        face = locate_face(image)
        if face is None:
            return None
        width, height = face.size
        inner = face.crop((int(width * .12), int(height * .16), int(width * .88), int(height * .94)))
        normalized = ImageOps.autocontrast(ImageOps.grayscale(inner)).resize((96, 120), Image.Resampling.BILINEAR)
        pixels = np.asarray(normalized.filter(ImageFilter.GaussianBlur(1)), dtype=np.float32) / 255
        gy, gx = np.gradient(pixels)
        magnitude, angle = np.hypot(gx, gy), np.arctan2(gy, gx) % np.pi
        bins = np.minimum((angle / np.pi * 9).astype(int), 8)
        cells = [np.bincount(bins[y:y + 12, x:x + 12].ravel(), magnitude[y:y + 12, x:x + 12].ravel(), 9)
                 for y in range(0, 120, 12) for x in range(0, 96, 12)]
        vector = np.concatenate(cells)
        norm = np.linalg.norm(vector)
        return vector / norm if norm else None

    def embedding(self, image: Image.Image) -> np.ndarray | None:
        features = self._features(image)
        if features is None:
            return None
        vector = features - self._mean
        norm = np.linalg.norm(vector)
        return vector / norm if norm else None


def liveness_score(frames: list[Image.Image]) -> float | None:
    """Mesure un clignement : une variation locale des yeux, pas un simple mouvement global."""
    crops = [locate_face(frame) for frame in frames]
    if len(crops) < 4 or any(crop is None for crop in crops):
        return None
    arrays = [np.asarray(ImageOps.grayscale(crop).resize((96, 120)), dtype=np.float32) / 255 for crop in crops]
    eyes = np.array([frame[28:58, 12:84].std() for frame in arrays])
    return float(np.clip((eyes.max() - eyes.min()) / max(eyes.max(), 1e-6) / .25, 0, 1))


def verify_face(portrait: Image.Image | None, selfie: Image.Image, frames: list[Image.Image], engine: FaceEngine) -> FaceVerificationResult:
    issues: list[Issue] = []
    similarity = None
    reference = engine.embedding(portrait) if portrait is not None else None
    probe = engine.embedding(selfie)
    if reference is None or probe is None:
        issues.append(Issue(code="FACE_NOT_FOUND", message="Visage introuvable sur la pièce ou le selfie."))
    else:
        similarity = float(np.dot(reference, probe))
        if similarity < engine.review_threshold:
            issues.append(Issue(code="FACE_MISMATCH", message="Le selfie ne semble pas correspondre à la pièce."))
        elif similarity < engine.match_threshold:
            issues.append(Issue(code="FACE_UNCERTAIN", message="Correspondance faciale incertaine."))
    live = engine.liveness(frames)
    if live is None or live < engine.liveness_threshold:
        issues.append(Issue(code="LIVENESS_FAILED", message="La preuve de vivacité est insuffisante."))
    return FaceVerificationResult(status=ReviewStatus.MANUAL_REVIEW if issues else ReviewStatus.PASSED,
                                  similarity=None if similarity is None else f"{similarity:.4f}",
                                  liveness_score=None if live is None else f"{live:.4f}", engine=engine.name, issues=issues)
