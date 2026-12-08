"""RAG sur la politique de conformité fictive : retrouver les articles qui expliquent une alerte ou une condition.

Le RAG ne décide rien : les règles sont appliquées en code (`policy.py`), qui cite lui-même l'article.
Le RAG retrouve les passages de la politique à montrer au réviseur, et l'audit note si l'article
cité par le code fait partie des passages retrouvés (mesure simple de la qualité de la recherche).

- Embeddings Ollama (`OLLAMA_EMBED_MODEL`, par défaut `nomic-embed-text`) si le modèle est installé ;
- sinon recherche par mots (TF-IDF, cosinus), sans dépendance. L'index tient en mémoire : la politique
  compte quelques articles. Le stockage dans pgvector viendra avec la base de l'orchestrateur.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import httpx

from core.names import normalize

DEFAULT_POLICY = Path(__file__).resolve().parents[2] / "fixtures" / "compliance" / "politique-conformite-fictive.md"
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")
EMBED_MODEL = os.getenv("OLLAMA_EMBED_MODEL", "nomic-embed-text")
STOPWORDS = frozenset("""A AU AUX AVEC CE CES DANS DE DES DU EN ET IL ELLE EST LA LE LES LEUR NE NI OU PAR PAS POUR QUE QUI SA SE SES SI
SON SUR UN UNE D L QU S ETRE SONT DONT CETTE CELUI TOUT TOUTE TOUS PLUS""".split())


@dataclass(frozen=True)
class PolicyArticle:
    article_id: str  # « Art. 4 »
    title: str
    text: str


@dataclass(frozen=True)
class Policy:
    policy_id: str
    version: str
    sha256: str
    articles: tuple[PolicyArticle, ...]

    def article(self, article_id: str) -> PolicyArticle:
        return next(item for item in self.articles if item.article_id == article_id)


@dataclass(frozen=True)
class Passage:
    article_id: str
    title: str
    excerpt: str
    score: float


def load_policy(path: Path = DEFAULT_POLICY) -> Policy:
    raw = path.read_bytes()
    text = raw.decode("utf-8")
    header = dict(re.findall(r"^(\w+): (.+)$", text.split("---")[1], re.MULTILINE))
    articles = tuple(PolicyArticle(f"Art. {number}", title.strip(), body.strip())
                     for number, title, body in re.findall(r"^## Article (\d+) : (.+?)\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL))
    if not articles:
        raise ValueError("politique sans article")
    return Policy(header["policy_id"], header["version"], hashlib.sha256(raw).hexdigest(), articles)


def words(text: str) -> list[str]:
    tokens = [token for token in normalize(text).split() if token not in STOPWORDS and not token.isdigit()]
    return [token[:-1] if len(token) > 4 and token.endswith("S") else token for token in tokens]  # pluriel simple


class Embedder(Protocol):
    name: str

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class OllamaEmbedder:
    def __init__(self, model: str = EMBED_MODEL, url: str = OLLAMA_URL, timeout: float = 60) -> None:
        self.model, self.url, self.timeout = model, url.rstrip("/"), timeout
        self.name = f"embeddings:{model}"

    def available(self) -> bool:
        try:
            names = [item["name"] for item in httpx.get(f"{self.url}/api/tags", timeout=3).json().get("models", [])]
        except (httpx.HTTPError, ValueError):
            return False
        return any(name == self.model or name.split(":")[0] == self.model for name in names)

    def embed(self, texts: list[str]) -> list[list[float]]:
        response = httpx.post(f"{self.url}/api/embed", json={"model": self.model, "input": texts}, timeout=self.timeout)
        response.raise_for_status()
        return response.json()["embeddings"]


def _cosine(left: list[float] | dict[str, float], right: list[float] | dict[str, float]) -> float:
    if isinstance(left, dict):
        dot = sum(value * right.get(key, 0.0) for key, value in left.items())
        norms = math.sqrt(sum(v * v for v in left.values())) * math.sqrt(sum(v * v for v in right.values()))
    else:
        dot = sum(a * b for a, b in zip(left, right))
        norms = math.sqrt(sum(a * a for a in left)) * math.sqrt(sum(b * b for b in right))
    return dot / norms if norms else 0.0


class PolicyIndex:
    """Index des articles. Si les embeddings échouent, l'index bascule sur la recherche par mots."""

    def __init__(self, policy: Policy, embedder: Embedder | None = None) -> None:
        self.policy, self.embedder = policy, embedder
        documents = [f"{item.title}. {item.text}" for item in policy.articles]
        counts = [Counter(words(text)) for text in documents]
        frequency = Counter(token for count in counts for token in count)
        self._idf = {token: math.log((1 + len(documents)) / (1 + df)) + 1 for token, df in frequency.items()}
        self._lexical = [self._weights(count) for count in counts]
        self._vectors = None
        if embedder is not None:
            try:
                self._vectors = embedder.embed(documents)
            except (httpx.HTTPError, KeyError, ValueError):
                self._vectors = None

    @property
    def method(self) -> str:
        return self.embedder.name if self._vectors is not None else "lexical:tfidf"

    def _weights(self, count: Counter) -> dict[str, float]:
        return {token: (1 + math.log(n)) * self._idf.get(token, 0.0) for token, n in count.items()}

    def search(self, query: str, k: int = 2) -> list[Passage]:
        scores = None
        if self._vectors is not None:
            try:
                vector = self.embedder.embed([query])[0]
                scores = [_cosine(vector, item) for item in self._vectors]
            except (httpx.HTTPError, KeyError, ValueError, IndexError):
                self._vectors, scores = None, None  # bascule définitive : `method` reste exact
        if scores is None:
            weights = self._weights(Counter(words(query)))
            scores = [_cosine(weights, item) for item in self._lexical]
        ranked = sorted(zip(self.policy.articles, scores), key=lambda pair: -pair[1])[:k]
        return [Passage(item.article_id, item.title, _excerpt(item.text), round(score, 3)) for item, score in ranked if score > 0]


def _excerpt(text: str, limit: int = 320) -> str:
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"
