"""Registre des jeux disponibles."""
from __future__ import annotations

from pathlib import Path

from games.base import Game
from games.mystery_box import MysteryBoxGame
from games.price import PriceGame
from games.quiz import QuizGame

GAME_CLASSES: tuple[type[Game], ...] = (QuizGame, PriceGame, MysteryBoxGame)


def build_registry(data_dir: Path) -> dict[str, Game]:
    return {cls.key: cls(data_dir) for cls in GAME_CLASSES}
