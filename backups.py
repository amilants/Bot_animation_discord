"""Sauvegardes de la base SQLite : création et nettoyage des copies trop anciennes."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

from database import Database

log = logging.getLogger("bot.backups")

STAMP_FORMAT = "%Y%m%d-%H%M%S"


def backup_name(now: datetime, manual: bool = False) -> str:
    """bot-20261216-140000.sqlite3 (automatique) ou bot-20261216-140000-manuel.sqlite3."""
    return f"bot-{now.astimezone(timezone.utc).strftime(STAMP_FORMAT)}{'-manuel' if manual else ''}.sqlite3"


def backup_date(path: Path) -> datetime | None:
    """Date lue dans le nom du fichier (indépendante de la date de modification, qui change à la copie)."""
    stem = path.name.removeprefix("bot-").removesuffix(".sqlite3").removesuffix("-manuel")
    try:
        return datetime.strptime(stem, STAMP_FORMAT).replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def prune_backups(directory: Path, now: datetime, retention_days: int) -> list[Path]:
    """Supprime les sauvegardes plus vieilles que retention_days. Renvoie les fichiers supprimés."""
    limit = now - timedelta(days=retention_days)
    removed = []
    for path in directory.glob("bot-*.sqlite3"):
        date = backup_date(path)
        if date is not None and date < limit:  # nom inconnu : on n'y touche pas
            path.unlink(missing_ok=True)
            removed.append(path)
    return removed


def list_backups(directory: Path) -> list[Path]:
    """Sauvegardes reconnues, de la plus ancienne à la plus récente."""
    dated = [(backup_date(p), p) for p in directory.glob("bot-*.sqlite3")]
    return [p for d, p in sorted((d, p) for d, p in dated if d is not None)]


async def create_backup(db: Database, directory: Path, retention_days: int, *,
                        manual: bool = False, now: datetime | None = None) -> Path:
    """Copie cohérente de la base (même pendant une partie), puis nettoyage des anciennes copies."""
    now = now or datetime.now(timezone.utc)
    destination = directory / backup_name(now, manual)
    await db.backup(destination)
    removed = prune_backups(directory, now, retention_days)
    log.info("Sauvegarde %s créée (%s ancienne(s) supprimée(s)).", destination.name, len(removed))
    return destination
