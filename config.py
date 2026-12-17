"""Configuration globale du bot (variables d'environnement et constantes de jeu)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
BACKUP_DIR = DATA_DIR / "backups"

DEFAULT_TIMEZONE = "Europe/Brussels"
DEFAULT_CURRENCY = "crédits RP"

# Barème d'XP (modifiable).
XP_PARTICIPATION = 10
XP_WIN = 50
XP_MISSION = 25
XP_PER_LEVEL = 100

# Jeux temporairement indisponibles (on ne peut plus les lancer).
# Pour réactiver un jeu, retire son nom de la liste puis redémarre le bot.
# Noms possibles : "quiz", "juste_prix", "boite_mystere".
DISABLED_GAMES = {"boite_mystere"}

# Récompenses en argent (registre des gains, option « recompense », commandes /recompense).
# False = désactivées : les parties ne rapportent que de l'XP. Mettre True puis redémarrer pour réactiver.
REWARDS_ENABLED = False

# Message automatique invitant à jouer, posté dans le salon des animations.
# Mettre INVITES_ENABLED = False pour le couper. Il n'est pas envoyé pendant une partie en cours.
INVITES_ENABLED = True
INVITE_INTERVAL_HOURS = 4

# Personne à contacter, indiquée dans la réponse automatique aux messages privés envoyés au bot.
SUPPORT_CONTACT = "Khaez HARLOW"

# Sauvegardes automatiques de la base SQLite (dossier data/backups/).
# Une copie toutes les BACKUP_INTERVAL_HOURS heures (et une à chaque démarrage du bot) ;
# les copies plus vieilles que BACKUP_RETENTION_DAYS jours sont supprimées automatiquement.
# /sauvegarde permet aussi aux organisateurs d'en faire une à la demande et de la télécharger.
BACKUP_INTERVAL_HOURS = 2
BACKUP_RETENTION_DAYS = 30


@dataclass(frozen=True)
class Settings:
    token: str
    test_guild_id: int | None
    database_path: Path


def load_settings() -> Settings:
    load_dotenv(BASE_DIR / ".env")

    token = os.getenv("DISCORD_TOKEN", "").strip()
    if not token or token == "remplacer_par_le_token":
        raise SystemExit(
            "DISCORD_TOKEN manquant : copie .env.example en .env et colle le token de ton bot."
        )

    guild_raw = os.getenv("TEST_GUILD_ID", "").strip()
    test_guild_id: int | None = None
    if guild_raw:
        if not guild_raw.isdigit():
            raise SystemExit("TEST_GUILD_ID doit être un identifiant numérique de serveur.")
        test_guild_id = int(guild_raw)

    db_path = Path(os.getenv("DATABASE_PATH", "data/bot.sqlite3").strip() or "data/bot.sqlite3")
    if not db_path.is_absolute():
        db_path = BASE_DIR / db_path

    return Settings(token=token, test_guild_id=test_guild_id, database_path=db_path)
