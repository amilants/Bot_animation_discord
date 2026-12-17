"""Normalisation des réponses libres (Rébus, Petit bac).

Comparaison stricte après normalisation : jamais de correspondance approximative
qui accepterait un mot différent.
"""
from __future__ import annotations

import re
import unicodedata

LIGATURES = str.maketrans({"œ": "oe", "Œ": "oe", "æ": "ae", "Æ": "ae", "ß": "ss"})
ARTICLES = re.compile(r"^(le|la|les|l|un|une|des|du|de|the)\s+")


def simplify(text: str) -> str:
    """Minuscules, sans accents, apostrophes et ponctuation remplacées par des espaces."""
    text = unicodedata.normalize("NFKC", text or "").translate(LIGATURES).lower()
    text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return text.strip()


def normalize(text: str, *, strip_articles: bool = False) -> str:
    """Clé de comparaison : « L'Œuf-Dur ! » → « loeufdur ». Les espaces ne comptent pas."""
    words = simplify(text)
    if strip_articles:
        words = ARTICLES.sub("", words)
    return words.replace(" ", "")


def first_letter(text: str, *, strip_articles: bool = False) -> str:
    key = normalize(text, strip_articles=strip_articles)
    return key[:1].upper()
