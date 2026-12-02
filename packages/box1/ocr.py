"""Interface OCR locale. Aucun document n'est envoyé à un service externe."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import numpy as np
from PIL import Image


@dataclass(frozen=True)
class OcrLine:
    text: str
    confidence: float
    x: float
    y: float
    x2: float = 0.0
    y2: float = 0.0


class OcrEngine(Protocol):
    name: str

    def read(self, image: Image.Image) -> list[OcrLine]: ...

    def read_line(self, image: Image.Image) -> OcrLine | None: ...


class OcrUnavailable(RuntimeError):
    pass


class RapidOcrEngine:
    name = "rapidocr-onnxruntime"

    def __init__(self) -> None:
        try:
            from rapidocr_onnxruntime import RapidOCR
        except ImportError as exc:
            raise OcrUnavailable("installer requirements-ocr.txt") from exc
        self._engine = RapidOCR()

    def read(self, image: Image.Image) -> list[OcrLine]:
        pixels = np.asarray(image.convert("RGB"))[:, :, ::-1]
        result, _ = self._engine(pixels)
        lines = []
        for box, text, score in result or []:
            xs, ys = [p[0] for p in box], [p[1] for p in box]
            lines.append(OcrLine(text, float(score), min(xs), min(ys), max(xs), max(ys)))
        return sorted(lines, key=lambda line: (round(line.y / 12), line.x))

    def read_line(self, image: Image.Image) -> OcrLine | None:
        pixels = np.asarray(image.convert("RGB"))[:, :, ::-1]
        result, _ = self._engine(pixels, use_det=False, use_cls=False, use_rec=True)
        if not result:
            return None
        text, score = result[0]
        return OcrLine(text, float(score), 0.0, 0.0)
