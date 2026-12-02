"""Moteur facial réel : détection YuNet et comparaison SFace (modèles OpenCV, exécution locale).

Le seuil de correspondance 0,363 est celui publié par OpenCV pour SFace (similarité
cosinus). Il n'a pas été recalibré sur nos propres données : tout cas proche du seuil
part en revue humaine.
"""

from __future__ import annotations

import hashlib
import threading
from pathlib import Path

import numpy as np
from PIL import Image

MODELS_DIR = Path(__file__).resolve().parents[2] / "models"
MODEL_FILES = {
    "face_detection_yunet_2023mar.onnx": "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    "face_recognition_sface_2021dec.onnx": "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
}
MAX_SIDE = 1280


class FaceModelsMissing(RuntimeError):
    pass


def check_models(models_dir: Path = MODELS_DIR) -> None:
    for name, expected in MODEL_FILES.items():
        path = models_dir / name
        if not path.exists():
            raise FaceModelsMissing(f"modèle absent : {path} (lancer tools/download_face_models.py)")
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise FaceModelsMissing(f"empreinte inattendue pour {name}")


def head_turn_score(rows: list[np.ndarray]) -> float:
    """Mesure la rotation de la tête à partir des repères YuNet (yeux et nez).

    Une photo imprimée, même déplacée devant la caméra, garde la même géométrie :
    la position du nez par rapport aux yeux ne change pas. Une vraie tête qui tourne,
    si.
    """
    ratios = []
    for row in rows:
        right_eye, left_eye, nose = row[4:6], row[6:8], row[8:10]
        distance = abs(left_eye[0] - right_eye[0])
        if distance < 1:
            return 0.0
        ratios.append((nose[0] - (left_eye[0] + right_eye[0]) / 2) / distance)
    return float(np.clip((max(ratios) - min(ratios)) / .30, 0, 1)) if len(ratios) >= 4 else 0.0


class OpenCvFaceEngine:
    name = "opencv-yunet2023-sface2021"
    match_threshold = .363
    review_threshold = .30
    liveness_threshold = .5

    def __init__(self, models_dir: Path = MODELS_DIR) -> None:
        import cv2

        check_models(models_dir)
        self._cv2 = cv2
        self._detector = cv2.FaceDetectorYN.create(str(models_dir / "face_detection_yunet_2023mar.onnx"), "", (320, 320), .7, .3, 5000)
        self._recognizer = cv2.FaceRecognizerSF.create(str(models_dir / "face_recognition_sface_2021dec.onnx"), "")
        self._lock = threading.Lock()

    def _prepare(self, image: Image.Image) -> np.ndarray:
        rgb = image.convert("RGB")
        scale = min(1.0, MAX_SIDE / max(rgb.size))
        if scale < 1:
            rgb = rgb.resize((round(rgb.width * scale), round(rgb.height * scale)), Image.Resampling.LANCZOS)
        return np.ascontiguousarray(np.asarray(rgb)[:, :, ::-1])

    def _detect(self, pixels: np.ndarray) -> np.ndarray | None:
        with self._lock:
            self._detector.setInputSize((pixels.shape[1], pixels.shape[0]))
            _, faces = self._detector.detect(pixels)
        if faces is None or not len(faces):
            return None
        return max(faces, key=lambda row: row[2] * row[3])

    def embedding(self, image: Image.Image) -> np.ndarray | None:
        pixels = self._prepare(image)
        face = self._detect(pixels)
        if face is None:
            return None
        with self._lock:
            feature = self._recognizer.feature(self._recognizer.alignCrop(pixels, face)).ravel().astype(np.float64)
        norm = np.linalg.norm(feature)
        return feature / norm if norm else None

    def liveness(self, frames: list[Image.Image]) -> float | None:
        rows, vectors = [], []
        for frame in frames:
            pixels = self._prepare(frame)
            face = self._detect(pixels)
            if face is None:
                return None
            rows.append(face)
            with self._lock:
                feature = self._recognizer.feature(self._recognizer.alignCrop(pixels, face)).ravel()
            vectors.append(feature / max(np.linalg.norm(feature), 1e-9))
        if len(rows) < 4:
            return None
        if min(float(np.dot(vectors[0], vector)) for vector in vectors[1:]) < self.review_threshold:
            return 0.0  # La personne change au cours de la séquence.
        return head_turn_score(rows)
