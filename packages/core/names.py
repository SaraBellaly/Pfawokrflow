"""Comparaison des raisons sociales (Q16, option C retenue par l'équipe).

1. Normalisation : majuscules, sans accents, ponctuation remplacée par des espaces,
   espaces réduits.
2. La forme juridique est reconnue et ramenée à une forme canonique (« S.A.R.L. » → SARL),
   puis comparée séparément du nom.

Aucune similarité approximative : deux noms différents, même proches, sont différents.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from enum import Enum

#: Formes juridiques reconnues (après normalisation) → forme canonique.
LEGAL_FORMS: dict[tuple[str, ...], str] = {
    ("SARL", "AU"): "SARLAU", ("SARLAU",): "SARLAU", ("SARL",): "SARL", ("SASU",): "SASU", ("SAS",): "SAS",
    ("SA",): "SA", ("SNC",): "SNC", ("SCS",): "SCS", ("SPRL",): "SPRL", ("SRL",): "SRL", ("SUARL",): "SUARL",
    ("EURL",): "EURL", ("EIRL",): "EIRL", ("EI",): "EI", ("GIE",): "GIE", ("INC",): "INC", ("LTD",): "LTD",
    ("AUTO", "ENTREPRENEUR"): "AUTO-ENTREPRENEUR",
}
_LONGEST = max(len(key) for key in LEGAL_FORMS)


class NameComparison(str, Enum):
    SAME = "same"
    LEGAL_FORM_DIFFERS = "legal_form_differs"
    DIFFERENT = "different"


@dataclass(frozen=True)
class NameKey:
    core: str
    legal_form: str | None


def normalize(value: str) -> str:
    text = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().upper()
    return re.sub(r"\s+", " ", re.sub(r"[^A-Z0-9]+", " ", text)).strip()


def _join_initials(tokens: list[str]) -> list[str]:
    """« S A R L » (issu de « S.A.R.L. ») devient « SARL »."""
    output, buffer = [], []
    for token in tokens + [""]:
        if len(token) == 1 and token.isalpha():
            buffer.append(token)
            continue
        if len(buffer) >= 2:
            output.append("".join(buffer))
        else:
            output.extend(buffer)
        buffer = []
        if token:
            output.append(token)
    return output


def name_key(value: str) -> NameKey:
    tokens = _join_initials(normalize(value).split())
    core, form, index = [], None, 0
    while index < len(tokens):
        for size in range(_LONGEST, 0, -1):
            candidate = tuple(tokens[index:index + size])
            if len(candidate) == size and candidate in LEGAL_FORMS and form is None:
                form, index = LEGAL_FORMS[candidate], index + size
                break
        else:
            core.append(tokens[index])
            index += 1
    return NameKey(" ".join(core), form)


def compare_names(left: str, right: str) -> NameComparison:
    """Une forme juridique absente d'un côté n'est pas une différence (information manquante)."""
    a, b = name_key(left), name_key(right)
    if a.core != b.core:
        return NameComparison.DIFFERENT
    if a.legal_form and b.legal_form and a.legal_form != b.legal_form:
        return NameComparison.LEGAL_FORM_DIFFERS
    return NameComparison.SAME
