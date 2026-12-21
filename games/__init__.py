"""Registre des jeux disponibles."""
from __future__ import annotations

from pathlib import Path

from games.base import Game
from games.mystery_box import MysteryBoxGame
from games.petit_bac import PetitBacGame
from games.price import PriceGame
from games.quiz import QuizGame
from games.rebus import RebusGame
from games.rps import RpsGame
from games.tenues import TenuesGame
from games.werewolf import WerewolfGame

GAME_CLASSES: tuple[type[Game], ...] = (QuizGame, PriceGame, MysteryBoxGame, RpsGame, RebusGame, PetitBacGame,
                                       WerewolfGame, TenuesGame)


def build_registry(data_dir: Path) -> dict[str, Game]:
    return {cls.key: cls(data_dir) for cls in GAME_CLASSES}
