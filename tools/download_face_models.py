"""Télécharge les modèles OpenCV YuNet et SFace (licence Apache 2.0) dans models/ et vérifie leur empreinte."""

from __future__ import annotations

import hashlib
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages"))

from box1.face_real import MODEL_FILES, MODELS_DIR  # noqa: E402

BASE = "https://github.com/opencv/opencv_zoo/raw/main/models/"
PATHS = {"face_detection_yunet_2023mar.onnx": "face_detection_yunet/", "face_recognition_sface_2021dec.onnx": "face_recognition_sface/"}


def main() -> int:
    MODELS_DIR.mkdir(exist_ok=True)
    for name, expected in MODEL_FILES.items():
        target = MODELS_DIR / name
        if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest() == expected:
            print(f"déjà présent : {name}")
            continue
        with urllib.request.urlopen(BASE + PATHS[name] + name, timeout=300) as response:
            content = response.read()
        if hashlib.sha256(content).hexdigest() != expected:
            print(f"empreinte inattendue pour {name} : fichier refusé", file=sys.stderr)
            return 1
        target.write_bytes(content)
        print(f"téléchargé : {name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
