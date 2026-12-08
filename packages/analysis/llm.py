"""Note de synthèse rédigée par un LLM local (Ollama), sous contrôle.

Le LLM ne reçoit que des chiffres déjà calculés. Sa réponse est rejetée si elle contient
un nombre absent de ces données : la note est alors rédigée à partir d'un modèle fixe.
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Protocol

import httpx

from analysis.scoring import ScoreCard

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")
DEFAULT_MODEL = os.getenv("OLLAMA_MODEL", "mistral:latest")
SCHEMA = {
    "type": "object",
    "properties": {"synthese": {"type": "string"}, "points_forts": {"type": "array", "items": {"type": "string"}},
                   "points_vigilance": {"type": "array", "items": {"type": "string"}}},
    "required": ["synthese", "points_forts", "points_vigilance"],
}
SYSTEM = (
    "Tu es analyste pour un fonds de subvention. Tu rédiges en français une note courte, factuelle et neutre "
    "destinée au comité. Règles strictes : utilise UNIQUEMENT les chiffres fournis, recopiés à l'identique ; "
    "ne calcule rien, n'invente aucun chiffre, aucune date, aucun nom ; recopie le nom de l'entreprise exactement ; "
    "ne donne pas de décision, le comité décide. "
    "Réponds en JSON : synthese (3 à 5 phrases), points_forts (liste), points_vigilance (liste, éventuellement vide)."
)


class LlmClient(Protocol):
    model: str

    def complete(self, system: str, prompt: str) -> str: ...


class LlmUnavailable(RuntimeError):
    pass


class OllamaClient:
    def __init__(self, model: str = DEFAULT_MODEL, url: str = OLLAMA_URL, timeout: float = 180) -> None:
        self.model, self.url, self.timeout = model, url.rstrip("/"), timeout

    def available(self) -> bool:
        try:
            names = [item["name"] for item in httpx.get(f"{self.url}/api/tags", timeout=3).json().get("models", [])]
        except (httpx.HTTPError, ValueError):
            return False
        return self.model in names

    def complete(self, system: str, prompt: str) -> str:
        body = {"model": self.model, "stream": False, "format": SCHEMA, "options": {"temperature": 0, "seed": 7},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}
        try:
            response = httpx.post(f"{self.url}/api/chat", json=body, timeout=self.timeout)
            response.raise_for_status()
            return response.json()["message"]["content"]
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise LlmUnavailable(str(exc)) from exc


@dataclass(frozen=True)
class SynthesisNote:
    summary: str
    strengths: list[str]
    concerns: list[str]
    source: str          # "llm" ou "template"
    status: str          # ok | unavailable | invalid_json | rejected_numbers | disabled
    model: str | None
    seconds: str | None
    rejected_numbers: list[str]


def facts(organization: str, card: ScoreCard) -> list[str]:
    lines = [f"Entreprise : {organization}"]
    lines += [f"{item.label} : {item.display} ({item.points}/{item.max_points} points). {item.comment}" for item in card.criteria]
    lines.append(f"Score total : {card.score}/{card.max_score} (grille {card.grid_version}), recommandation calculée : {card.recommendation}.")
    return lines


_NUMBER = re.compile(r"\d+(?:[   .]\d{3})*(?:[.,]\d+)?")


def _numbers(text: str) -> set[Decimal]:
    found = set()
    for match in _NUMBER.findall(text):
        raw = re.sub(r"[   ]", "", match)
        raw = raw.replace(",", ".") if raw.count(",") == 1 and "." not in raw else raw.replace(",", "")
        if re.fullmatch(r"\d{1,3}(\.\d{3})+", raw):
            raw = raw.replace(".", "")
        try:
            found.add(Decimal(raw).normalize())
        except InvalidOperation:
            pass
    return found


def unknown_numbers(text: str, allowed_text: str) -> list[str]:
    """Nombres présents dans la note mais absents des données fournies (hors 1 à 5, utilisés pour compter)."""
    allowed = _numbers(allowed_text) | {Decimal(value) for value in range(0, 6)}
    return sorted(str(value) for value in _numbers(text) - allowed)


def template_note(organization: str, card: ScoreCard, status: str, model: str | None, rejected: list[str] | None = None) -> SynthesisNote:
    summary = (f"{organization} obtient {card.score}/{card.max_score} sur la grille {card.grid_version}, "
               f"soit une recommandation calculée « {card.recommendation} ». "
               f"{len(card.strengths)} critère(s) solide(s) et {len(card.concerns)} point(s) de vigilance ont été relevés.")
    return SynthesisNote(summary, card.strengths, card.concerns, "template", status, model, None, rejected or [])


def write_note(organization: str, card: ScoreCard, client: LlmClient | None) -> SynthesisNote:
    if client is None:
        return template_note(organization, card, "disabled", None)
    prompt_lines = facts(organization, card)
    prompt = "Données du dossier (déjà calculées) :\n- " + "\n- ".join(prompt_lines)
    started = time.perf_counter()
    try:
        raw = client.complete(SYSTEM, prompt)
    except LlmUnavailable:
        return template_note(organization, card, "unavailable", client.model)
    seconds = f"{time.perf_counter() - started:.1f}"
    try:
        data = json.loads(raw)
        summary = str(data["synthese"]).strip()
        strengths = [str(item).strip() for item in data["points_forts"] if str(item).strip()]
        concerns = [str(item).strip() for item in data["points_vigilance"] if str(item).strip()]
        if not summary:
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return template_note(organization, card, "invalid_json", client.model)
    rejected = unknown_numbers(" ".join([summary, *strengths, *concerns]), " ".join(prompt_lines))
    if rejected:
        return template_note(organization, card, "rejected_numbers", client.model, rejected)
    return SynthesisNote(summary, strengths, concerns, "llm", "ok", client.model, seconds, [])
